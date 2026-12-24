"""Wikidata + OSM gazetteer.

Two-step lookup:

1. SPARQL query against Wikidata Query Service for an entity matching
   the place name. Pull ``wdt:P402`` (OSM relation ID) and
   ``wdt:P625`` (coordinate location) for each candidate.
2. Deref the OSM relation ID against the Overpass API to get the
   admin polygon.

Useful for non-administrative places that WKLS / Nominatim's admin
boundary indexes miss: cultural regions, historical entities,
informal areas. The fallback path (when P402 is absent) returns the
P625 point with no polygon.
"""

from __future__ import annotations

import functools
import logging
from typing import Any, Mapping, Optional

from .base import (
    GazetteerAmbiguousError,
    GazetteerBackendError,
    GazetteerCandidate,
    GazetteerNotFoundError,
    GazetteerResult,
)

log = logging.getLogger(__name__)

try:
    import requests
    REQUESTS_AVAILABLE = True
except ImportError:  # pragma: no cover
    REQUESTS_AVAILABLE = False

try:
    import shapely.geometry  # noqa: F401
    import shapely.ops  # noqa: F401
    SHAPELY_AVAILABLE = True
except ImportError:  # pragma: no cover
    SHAPELY_AVAILABLE = False

__all__ = ["REQUESTS_AVAILABLE", "SHAPELY_AVAILABLE", "WikidataGazetteer"]


_WIKIDATA_SPARQL_URL = "https://query.wikidata.org/sparql"
_OVERPASS_URL = "https://overpass-api.de/api/interpreter"
_DEFAULT_TIMEOUT = 30.0
_USER_AGENT = "siege-utilities-gazetteer (https://github.com/siege-analytics/siege_utilities)"


def _stitch_segments_into_rings(
    segments: "list[list[tuple[float, float]]]",
) -> "list[list[tuple[float, float]]]":
    """Stitch a list of OSM way segments into closed rings.

    OSM relations commonly split a boundary across multiple way
    members. Each way has its own start and end coordinate; rings are
    formed by chaining ways whose endpoints match (in either
    direction). Already-closed segments (start == end) become rings
    immediately. Open segments are walked greedily, reversing as
    needed, until the current ring closes or no more matching segments
    are found.

    Returns the list of closed rings. Segments that cannot be closed
    are dropped (they indicate a malformed relation rather than a
    valid hole).
    """
    rings: list[list[tuple[float, float]]] = []
    # Work on a queue we can pop from, preserving original lists.
    remaining = [list(seg) for seg in segments]

    # Pull off already-closed segments first; they are rings as-is.
    closed_only: list[list[tuple[float, float]]] = []
    open_only: list[list[tuple[float, float]]] = []
    for seg in remaining:
        if len(seg) >= 4 and seg[0] == seg[-1]:
            closed_only.append(seg)
        elif len(seg) >= 2:
            open_only.append(seg)
    rings.extend(closed_only)

    # Greedy stitch on the remaining open segments.
    while open_only:
        current = open_only.pop(0)
        progress = True
        while progress and current[0] != current[-1]:
            progress = False
            for idx, candidate in enumerate(open_only):
                if candidate[0] == current[-1]:
                    current.extend(candidate[1:])
                    open_only.pop(idx)
                    progress = True
                    break
                if candidate[-1] == current[-1]:
                    current.extend(reversed(candidate[:-1]))
                    open_only.pop(idx)
                    progress = True
                    break
                if candidate[-1] == current[0]:
                    current[:0] = candidate[:-1]
                    open_only.pop(idx)
                    progress = True
                    break
                if candidate[0] == current[0]:
                    current[:0] = list(reversed(candidate))[:-1]
                    open_only.pop(idx)
                    progress = True
                    break
        if current[0] == current[-1] and len(current) >= 4:
            rings.append(current)
        # else: dropped -- a malformed relation cannot close to a ring.

    return rings


# Find entities matching `?name` (English label, exact or alias), pull
# the OSM relation ID, coordinate location, and the P131 "located in the
# administrative territorial entity" region label if any exist (#1521: the
# region is what admin_hint filters on). Optional country filter pushed into
# the WHERE clause so it runs before LIMIT, preventing valid country-specific
# matches from being dropped outside the first page for common names.
# Several OPTIONALs (P17, P131, P402, P625) can each multiply the binding rows
# for one ?item, so callers MUST aggregate bindings by ?item (see
# _uncached_lookup) rather than treat each binding as a distinct entity.
_SPARQL_TEMPLATE = """
SELECT ?item ?itemLabel ?countryLabel ?regionLabel ?osmRel ?coord WHERE {
  ?item rdfs:label|skos:altLabel "%s"@en .
  OPTIONAL { ?item wdt:P17 ?country . }
  %s
  OPTIONAL { ?item wdt:P131 ?region . }
  OPTIONAL { ?item wdt:P402 ?osmRel . }
  OPTIONAL { ?item wdt:P625 ?coord . }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en". }
}
LIMIT %d
"""
# Country filter slot: empty when no hint, ISO-code match when hint given.
# P297 is ISO 3166-1 alpha-2, P298 is alpha-3. Matching either lets
# callers pass "US" or "USA" interchangeably.
_SPARQL_COUNTRY_FILTER = '?country wdt:P297|wdt:P298 "%s" .'


class WikidataGazetteer:
    """Wikidata SPARQL + OSM Overpass gazetteer.

    Args:
        timeout: Per-request HTTP timeout.
        cache_size: LRU cache for the (name, country) key.
        sparql_url / overpass_url: Override for self-hosted instances.
    """

    provider_name = "wikidata"

    def __init__(
        self,
        *,
        timeout: float = _DEFAULT_TIMEOUT,
        cache_size: int = 1024,
        sparql_url: str = _WIKIDATA_SPARQL_URL,
        overpass_url: str = _OVERPASS_URL,
    ) -> None:
        # Set the close-state sentinel FIRST so __del__/close() never
        # AttributeError on a partially-constructed instance when a dependency
        # guard below raises (#2295 geo lazy-load regression).
        self._closed = False
        if not REQUESTS_AVAILABLE:
            raise ImportError(
                "WikidataGazetteer requires requests. Install with: "
                "pip install 'requests>=2.28'."
            )
        if not SHAPELY_AVAILABLE:
            raise ImportError(
                "WikidataGazetteer requires shapely for geometry "
                "assembly from OSM relations. Install with: "
                "pip install 'siege-utilities[geo]'."
            )
        self._timeout = timeout
        self._sparql_url = sparql_url
        self._overpass_url = overpass_url
        self._session = requests.Session()
        self._session.headers.update({
            "Accept": "application/sparql-results+json",
            "User-Agent": _USER_AGENT,
        })
        self._cached_lookup = functools.lru_cache(maxsize=cache_size)(
            self._uncached_lookup
        )

    def close(self) -> None:
        """Close the underlying HTTP session."""
        # Defensive against a half-built instance (a dependency guard in
        # __init__ raised before _session/_closed were set): getattr fallbacks
        # make close()/__del__ a no-op rather than an AttributeError.
        if not getattr(self, "_closed", True):
            session = getattr(self, "_session", None)
            if session is not None:
                session.close()
            self._closed = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def __del__(self):
        self.close()

    def is_available(self) -> bool:
        return REQUESTS_AVAILABLE and SHAPELY_AVAILABLE

    # ------------------------------------------------------------------
    # Gazetteer protocol
    # ------------------------------------------------------------------

    def lookup(
        self,
        name: str,
        *,
        country_hint: Optional[str] = None,
        admin_hint: Optional[str] = None,
    ) -> GazetteerResult:
        if not name or not name.strip():
            raise ValueError("WikidataGazetteer.lookup: empty name")
        rows = self._cached_lookup(name.strip(), (country_hint or "").strip().upper() or None, 10)
        if admin_hint:
            admin_lower = admin_hint.strip().lower()

            def _matches_admin(r: Mapping[str, Any]) -> bool:
                # The P131 administrative region is the field admin_hint is
                # meant to select on (#1521); name/country stay as fallbacks.
                if admin_lower in (r.get("name") or "").lower():
                    return True
                for region in r.get("regions") or ():
                    if admin_lower in region.lower():
                        return True
                countries = r.get("countries") or (
                    {r["country"]} if r.get("country") else set()
                )
                for country in countries:
                    if admin_lower in country.lower():
                        return True
                return False

            rows = tuple(r for r in rows if _matches_admin(r))
        if not rows:
            raise GazetteerNotFoundError(
                f"Wikidata: no match for {name!r}"
                + (f" (country={country_hint!r})" if country_hint else "")
                + (f" (admin={admin_hint!r})" if admin_hint else "")
            )
        if len(rows) > 1:
            raise GazetteerAmbiguousError(
                f"Wikidata: {len(rows)} matches for {name!r}; "
                "pass country_hint/admin_hint or use search() and pick a candidate.",
                candidates=[self._row_to_candidate(r) for r in rows],
            )
        return self._row_to_result(rows[0])

    def search(
        self,
        name: str,
        *,
        country_hint: Optional[str] = None,
        limit: int = 10,
    ) -> list[GazetteerCandidate]:
        if limit < 0:
            raise ValueError(f"WikidataGazetteer.search: limit must be >= 0, got {limit}")
        if not name or not name.strip():
            return []
        rows = self._cached_lookup(
            name.strip(),
            (country_hint or "").strip().upper() or None,
            limit,
        )
        return [self._row_to_candidate(r) for r in rows]

    # ------------------------------------------------------------------
    # Internal: SPARQL + Overpass
    # ------------------------------------------------------------------

    def _uncached_lookup(
        self,
        name: str,
        country: Optional[str],
        limit: int,
    ) -> tuple[Mapping[str, Any], ...]:
        # SPARQL injection guard: the place name lands inside a double-
        # quoted literal. Reject embedded quotes and backslashes outright;
        # legitimate place names don't contain either. Same guard for
        # country_hint since it also lands in a literal.
        if '"' in name or '\\' in name:
            raise ValueError(
                f"WikidataGazetteer: name contains illegal character: {name!r}"
            )
        if country and ('"' in country or '\\' in country):
            raise ValueError(
                f"WikidataGazetteer: country contains illegal character: {country!r}"
            )
        country_clause = (_SPARQL_COUNTRY_FILTER % country) if country else ""
        query = _SPARQL_TEMPLATE % (name, country_clause, limit)
        try:
            resp = self._session.get(
                self._sparql_url,
                params={"query": query, "format": "json"},
                timeout=self._timeout,
            )
        except requests.exceptions.RequestException as exc:
            raise GazetteerBackendError(
                f"Wikidata SPARQL request for {name!r} failed: {exc}"
            ) from exc
        if resp.status_code != 200:
            raise GazetteerBackendError(
                f"Wikidata SPARQL returned {resp.status_code} for {name!r}"
            )
        try:
            data = resp.json()
        except ValueError as exc:
            raise GazetteerBackendError(
                f"Wikidata SPARQL returned non-JSON for {name!r}"
            ) from exc
        bindings = data.get("results", {}).get("bindings", [])
        # Aggregate bindings by ?item QID (#1521). The OPTIONAL clauses above
        # each multiply the binding rows for a single entity (several P625
        # coordinates, several P402 relations, several P17 countries, several
        # P131 regions, or a label+alias both matching), so without this a
        # single entity produced multiple rows and lookup() raised
        # GazetteerAmbiguousError for ONE place. Scalar fields keep the first
        # non-null; countries/regions accumulate into sets for admin_hint.
        by_item: dict[Any, dict[str, Any]] = {}
        order: list[Any] = []
        for i, b in enumerate(bindings):
            qid = b.get("item", {}).get("value")
            # Bindings with no QID cannot be proven to be the same entity, so
            # keep them distinct (keyed by position) rather than merging blindly.
            key = qid if qid else ("__noqid__", i)
            row = by_item.get(key)
            if row is None:
                row = {
                    "item": qid,
                    "name": b.get("itemLabel", {}).get("value") or name,
                    "country": b.get("countryLabel", {}).get("value"),
                    "countries": set(),
                    "regions": set(),
                    "osm_rel": b.get("osmRel", {}).get("value"),
                    "coord": b.get("coord", {}).get("value"),  # "Point(lon lat)"
                }
                by_item[key] = row
                order.append(key)
            else:
                # Prefer the first non-null for scalar fields.
                if not row["country"]:
                    row["country"] = b.get("countryLabel", {}).get("value")
                if not row["osm_rel"]:
                    row["osm_rel"] = b.get("osmRel", {}).get("value")
                if not row["coord"]:
                    row["coord"] = b.get("coord", {}).get("value")
            country_label = b.get("countryLabel", {}).get("value")
            if country_label:
                row["countries"].add(country_label)
            region_label = b.get("regionLabel", {}).get("value")
            if region_label:
                row["regions"].add(region_label)
        return tuple(by_item[k] for k in order)

    def _fetch_osm_relation_geometry(self, osm_rel_id: str) -> Any:
        """Pull an OSM relation polygon via Overpass."""
        # Reject anything that isn't a positive integer relation ID;
        # Overpass QL injection is a real concern even though the
        # endpoint normally rejects malformed input.
        try:
            rel = int(osm_rel_id)
        except (TypeError, ValueError) as exc:
            raise GazetteerBackendError(
                f"OSM relation id {osm_rel_id!r} is not numeric"
            ) from exc
        if rel <= 0:
            raise GazetteerBackendError(
                f"OSM relation id must be positive, got {osm_rel_id!r}"
            )
        ql = f"[out:json];relation({rel});out geom;"
        try:
            resp = self._session.post(
                self._overpass_url,
                data={"data": ql},
                timeout=self._timeout,
            )
        except requests.exceptions.RequestException as exc:
            raise GazetteerBackendError(
                f"Overpass request for relation {rel} failed: {exc}"
            ) from exc
        if resp.status_code != 200:
            raise GazetteerBackendError(
                f"Overpass returned {resp.status_code} for relation {rel}"
            )
        try:
            data = resp.json()
        except ValueError as exc:
            raise GazetteerBackendError(
                f"Overpass returned non-JSON for relation {rel}"
            ) from exc
        # Overpass returns members with geometry inline when `out geom;`
        # is used. OSM admin relations commonly split the exterior across
        # multiple way segments that must be stitched by matching shared
        # endpoints to form complete rings. Collect outer + inner
        # segments separately, stitch each into closed rings, and build
        # a (Multi)Polygon with holes.
        elements = data.get("elements") or []
        if not elements:
            raise GazetteerBackendError(
                f"Overpass returned no elements for relation {rel}"
            )
        relation = elements[0]
        outer_segments: list[list[tuple[float, float]]] = []
        inner_segments: list[list[tuple[float, float]]] = []
        for m in relation.get("members") or []:
            role = m.get("role")
            if role not in ("outer", "inner"):
                continue
            geom = m.get("geometry") or []
            if len(geom) < 2:
                continue
            segment = [(p["lon"], p["lat"]) for p in geom]
            (outer_segments if role == "outer" else inner_segments).append(segment)

        outer_rings = _stitch_segments_into_rings(outer_segments)
        inner_rings = _stitch_segments_into_rings(inner_segments)
        if not outer_rings:
            raise GazetteerBackendError(
                f"OSM relation {rel} has no closeable outer ring geometry "
                f"(received {len(outer_segments)} outer segment(s), none "
                f"could be stitched into a closed ring)"
            )

        from shapely.geometry import MultiPolygon, Polygon

        # Assign each inner (hole) to the smallest containing outer.
        # Building shells first lets us run the contains() check on the
        # polygon shell rather than re-implementing point-in-polygon.
        shells = [Polygon(ring) for ring in outer_rings]
        holes_for: list[list[list[tuple[float, float]]]] = [[] for _ in shells]
        for inner_ring in inner_rings:
            hole_poly = Polygon(inner_ring)
            # Smallest containing shell wins (handles nested outer rings).
            container_idx = None
            container_area = None
            for idx, shell in enumerate(shells):
                if shell.covers(hole_poly):
                    if container_area is None or shell.area < container_area:
                        container_idx = idx
                        container_area = shell.area
            if container_idx is not None:
                holes_for[container_idx].append(inner_ring)

        polys = []
        for idx in range(len(outer_rings)):
            poly = Polygon(outer_rings[idx], holes_for[idx])
            # OSM data is user-edited and sometimes self-intersects;
            # buffer(0) cleans non-self-intersecting topology errors
            # without changing the polygon's shape meaningfully. This
            # is the standard shapely defense for "almost-valid"
            # external geometry.
            if not poly.is_valid:
                poly = poly.buffer(0)
            polys.append(poly)
        return polys[0] if len(polys) == 1 else MultiPolygon(polys)

    @staticmethod
    def _parse_wkt_point(point_wkt: Optional[str]) -> Optional[tuple[float, float]]:
        if not point_wkt or not point_wkt.startswith("Point("):
            return None
        inside = point_wkt[len("Point("):].rstrip(")")
        parts = inside.split()
        if len(parts) != 2:
            return None
        try:
            return (float(parts[0]), float(parts[1]))
        except ValueError:
            return None

    def _row_to_candidate(self, row: Mapping[str, Any]) -> GazetteerCandidate:
        return GazetteerCandidate(
            name=str(row.get("name", "")),
            canonical_path=(str(row["country"]),) if row.get("country") else (),
            country=row.get("country"),
            source=self.provider_name,
        )

    def _row_to_result(self, row: Mapping[str, Any]) -> GazetteerResult:
        from shapely.geometry import Point

        coord = self._parse_wkt_point(row.get("coord"))

        if row.get("osm_rel"):
            try:
                geometry = self._fetch_osm_relation_geometry(row["osm_rel"])
                centroid = geometry.centroid
            except GazetteerBackendError:
                # Overpass failure on an entity with a P625 coordinate
                # should fall back to the point rather than escalating
                # to a hard error -- the caller asked for "where is X"
                # and we have a usable answer.
                if coord is None:
                    raise
                log.warning(
                    "Wikidata: Overpass failed for relation %s; "
                    "falling back to P625 point for %r",
                    row.get("osm_rel"), row.get("name"),
                )
                geometry = Point(coord)
                centroid = geometry
        else:
            if coord is None:
                raise GazetteerNotFoundError(
                    f"Wikidata: {row.get('name')!r} has neither OSM "
                    f"relation (P402) nor coordinate (P625); cannot "
                    f"resolve to geometry."
                )
            geometry = Point(coord)
            centroid = geometry

        return GazetteerResult(
            name=str(row.get("name", "")),
            canonical_path=(str(row["country"]),) if row.get("country") else (),
            geometry=geometry,
            centroid=centroid,
            country=row.get("country"),
            source=self.provider_name,
            raw=dict(row),
        )
