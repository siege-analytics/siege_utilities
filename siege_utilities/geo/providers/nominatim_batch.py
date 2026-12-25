"""Nominatim batch geocoder backend.

Wraps Nominatim geocoding (public or self-hosted) behind the
:class:`BatchGeocoder` ABC with configurable rate limiting.

Nominatim does not return Census GEOIDs — those must be assigned
via spatial join if needed.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.parse
import urllib.request
from typing import Optional, Union

from .batch_geocoder import (
    AddressInput,
    BatchGeocoder,
    BatchGeocodingResult,
    GeocodingResult,
    MatchQuality,
    normalize_addresses,
)
from ..geocoding_core import US_WORK_COUNTRY_CODES, is_public_nominatim

log = logging.getLogger(__name__)


def _default_user_agent() -> str:
    """A policy-compliant User-Agent identifying the library + a contact URL."""
    try:
        from importlib.metadata import PackageNotFoundError, version
        ver = version("siege-utilities")
    except PackageNotFoundError:
        ver = "unknown"
    return (
        f"siege_utilities/{ver} "
        "(+https://github.com/siege-analytics/siege_utilities)"
    )

__all__ = [
    'DEFAULT_RATE_LIMIT',
    'PUBLIC_NOMINATIM_URL',
    'SELF_HOSTED_RATE_LIMIT',
    'NominatimBatchGeocoder',
]

PUBLIC_NOMINATIM_URL = "https://nominatim.openstreetmap.org"
DEFAULT_RATE_LIMIT = 1.0  # seconds between requests for public instance
SELF_HOSTED_RATE_LIMIT = 0.05


def _nominatim_match_quality(hit: dict) -> str:
    """Map one Nominatim ``format=jsonv2`` search result to a match quality.

    Nominatim reports what it matched through ``place_rank`` (its search
    rank), ``category`` (``class`` in ``format=json``), ``type`` and
    ``osm_type`` (#1411):

    ======================================================  ================
    Nominatim result                                         Match quality
    ======================================================  ================
    rank 30, category ``building``                           ``exact``
    rank 30, ``place``/``house``, ``osm_type`` ``node``      ``exact``
    rank 30, ``place``/``house``, ``osm_type`` ``way``       ``interpolated``
    other rank 30 (POIs, ``place``/``houses``)               ``approximate``
    rank 28 (house-number interpolation)                     ``interpolated``
    rank 26-27 (streets)                                     ``approximate``
    any other rank (localities, postcodes, cities, regions)  ``centroid``
    missing or non-integer ``place_rank``                    ``centroid``
    ======================================================  ================

    A mapped address point is a node tagged ``place=house``. An interpolated
    house number, from an OSM address-interpolation line or a US TIGER
    address range, is returned as ``place``/``house`` at rank 30 on a way,
    so ``osm_type`` is what tells the two apart. Sources: Nominatim's
    ``src/nominatim_api/results.py`` (``create_from_osmline_row`` and
    ``create_from_tiger_row`` build ``('place', 'house')`` with rank 30) and
    ``src/nominatim_api/v1/format_json.py`` (``place_rank`` is the search
    rank), and https://nominatim.org/release-docs/latest/customize/Ranking/
    (rank 26-27 streets, rank 28 interpolations, rank 30 house numbers and
    POIs). A rare address-only area tagged ``place=house`` is also a way and
    is labelled ``interpolated``, the lower tier.
    """
    rank = hit.get("place_rank")
    if isinstance(rank, str) and rank.isascii() and rank.isdigit():
        rank = int(rank)
    if isinstance(rank, bool) or not isinstance(rank, int):
        return MatchQuality.CENTROID.value
    category = hit.get("category") or hit.get("class")
    place_type = hit.get("type")
    if rank == 30:
        if category == "building":
            return MatchQuality.EXACT.value
        if category == "place" and place_type == "house":
            if hit.get("osm_type") == "node":
                return MatchQuality.EXACT.value
            return MatchQuality.INTERPOLATED.value
        return MatchQuality.APPROXIMATE.value
    if rank == 28:
        return MatchQuality.INTERPOLATED.value
    if rank in (26, 27):
        return MatchQuality.APPROXIMATE.value
    return MatchQuality.CENTROID.value


class NominatimBatchGeocoder(BatchGeocoder):
    """Nominatim geocoding backend with rate limiting.

    Uses the existing geocoding infrastructure to query Nominatim
    one address at a time (Nominatim has no true batch API).

    Args:
        server_url: Nominatim endpoint. Defaults to public instance.
        rate_limit: Seconds between requests. Default 1.0 for public,
            0.05 for self-hosted (auto-detected from URL).
        country_codes: Restrict results to these countries (e.g., ['us']).
        max_retries: Max retries per address on transient failure.
    """

    def __init__(
        self,
        server_url: Optional[str] = None,
        rate_limit: Optional[float] = None,
        country_codes: Optional[list[str]] = None,
        max_retries: int = 2,
        user_agent: Optional[str] = None,
    ):
        self._server_url = server_url or PUBLIC_NOMINATIM_URL
        if rate_limit is not None:
            self._rate_limit = rate_limit
        elif is_public_nominatim(self._server_url):
            # Any scheme / trailing slash of the public host keeps the 1 req/s
            # OSM usage-policy floor (#1545).
            self._rate_limit = DEFAULT_RATE_LIMIT
        else:
            self._rate_limit = SELF_HOSTED_RATE_LIMIT
        # Default to the mainland + US territories, which have their own ISO
        # codes in OSM/Nominatim (#1545); `["us"]` alone drops PR/GU/VI/AS/MP.
        self._country_codes = country_codes or list(US_WORK_COUNTRY_CODES)
        self._max_retries = max_retries
        self._user_agent = user_agent or _default_user_agent()

    @property
    def backend_name(self) -> str:
        return "nominatim"

    def geocode(
        self,
        addresses: Union[list[dict], list[str], list[AddressInput]],
    ) -> BatchGeocodingResult:
        """Geocode addresses via Nominatim (one at a time with rate limiting).

        Args:
            addresses: Addresses in any supported format.
        """
        normalized = normalize_addresses(addresses)
        if not normalized:
            return BatchGeocodingResult(backend=self.backend_name)

        result = BatchGeocodingResult(backend=self.backend_name)
        last_request_time = 0.0

        for addr in normalized:
            elapsed = time.monotonic() - last_request_time
            if elapsed < self._rate_limit:
                time.sleep(self._rate_limit - elapsed)

            gr = self._geocode_single(addr, result.errors)
            result.results.append(gr)
            last_request_time = time.monotonic()

        log.info(
            "Nominatim batch: %d/%d matched (%.1f%%)",
            result.matched_count,
            result.total,
            result.match_rate * 100,
        )
        return result

    def _geocode_single(
        self, addr: AddressInput, errors: Optional[list[str]] = None,
    ) -> GeocodingResult:
        """Geocode a single address via Nominatim HTTP API.

        A request or response failure that persists after retries gives an
        ``error`` result, so callers and the composite geocoder can tell an
        outage from an address Nominatim does not know (``no_match``).
        """
        query = ""
        try:
            query = addr.one_line
            hit = self._nominatim_request(query) if query else None
            if hit is not None:
                lat, lon, quality = hit
                return GeocodingResult(
                    input_address=query,
                    input_id=addr.input_id,
                    lat=lat,
                    lon=lon,
                    match_quality=quality,
                    backend=self.backend_name,
                )
        except (OSError, ValueError, TypeError, KeyError) as exc:
            # Confine the documented per-row failure modes to one row (#2039):
            # OSError (urllib URLError/HTTPError, socket timeout), ValueError
            # (JSONDecodeError, float() parse), KeyError (missing lat/lon in the
            # hit) from _nominatim_request after its retries, and a TypeError
            # from constructing the query of a malformed address (one_line). A
            # pure programming error (NameError/AttributeError) is NOT a subclass
            # of these, so it is NOT caught: it propagates instead of silently
            # degrading to an "error" result (#1107).
            # Exception text may contain the address or request URL.
            error = f"Nominatim geocode failed for {addr.input_id}: {type(exc).__name__}"
            log.warning("%s", error)
            if errors is not None:
                errors.append(error)
            return GeocodingResult(
                input_address=query,
                input_id=addr.input_id,
                match_quality=MatchQuality.ERROR.value,
                backend=self.backend_name,
            )

        return GeocodingResult(
            input_address=query,
            input_id=addr.input_id,
            match_quality=MatchQuality.NO_MATCH.value,
            backend=self.backend_name,
        )

    def _nominatim_request(self, query: str) -> Optional[tuple[float, float, str]]:
        """Make a single Nominatim search request.

        Returns ``(lat, lon, match_quality)`` for the first hit, with the
        quality from :func:`_nominatim_match_quality`, or None if no match.
        """
        params = urllib.parse.urlencode({
            "q": query,
            "format": "jsonv2",
            "limit": "1",
            "countrycodes": ",".join(self._country_codes),
        })
        url = f"{self._server_url}/search?{params}"

        req = urllib.request.Request(url, headers={
            "User-Agent": self._user_agent,
        })

        for attempt in range(self._max_retries + 1):
            try:
                with urllib.request.urlopen(req, timeout=10) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    if data and len(data) > 0:
                        hit = data[0]
                        lat = float(hit["lat"])
                        lon = float(hit["lon"])
                        return (lat, lon, _nominatim_match_quality(hit))
                    return None
            except (OSError, ValueError, KeyError):
                # Retry the documented transient/expected request-and-parse
                # failures up to max_retries, then re-raise the underlying error
                # unchanged: OSError (urllib URLError/HTTPError, socket timeout),
                # ValueError (JSONDecodeError, float() parse), KeyError (missing
                # lat/lon). A programming error (NameError/AttributeError/
                # TypeError) is NOT caught, so it propagates immediately instead
                # of being retried then swallowed (#1107).
                if attempt == self._max_retries:
                    raise
                time.sleep(self._rate_limit)

        return None
