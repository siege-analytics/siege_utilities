"""
NCES Urban-Centric Locale Classification for siege_utilities.

Implements the National Center for Education Statistics (NCES) 12-code locale
classification system. Classifies arbitrary geographic points and polygons
into City/Suburb/Town/Rural categories with size/distance subtypes.

Two modes of operation:
1. Pre-computed: Uses NCES-published locale boundary shapefiles (fastest)
2. On-the-fly: Computes from caller-supplied UA/UC/Place and population inputs

See docs/design/nces-locale-classification.md for full algorithm description.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from enum import IntEnum
from numbers import Integral, Real
from typing import Any, Dict, List, Optional

from siege_utilities.conf import settings
from siege_utilities.config.nces_constants import (
    DISTANCE_THRESHOLDS,
    LOCALE_NUMERIC_CODES,
    POPULATION_THRESHOLDS,
    validate_locale_code,
)
from siege_utilities.geo._geographic_crs import (
    _geographic_geometries,
    _geographic_polygon,
)

log = logging.getLogger(__name__)

_VALID_METHODS = frozenset({"area_weighted", "majority", "distribution"})

__all__ = [
    "CITY_LARGE",
    "CITY_MIDSIZE",
    "CITY_SMALL",
    "RURAL_DISTANT",
    "RURAL_FRINGE",
    "RURAL_REMOTE",
    "SUBURB_LARGE",
    "SUBURB_MIDSIZE",
    "SUBURB_SMALL",
    "TOWN_DISTANT",
    "TOWN_FRINGE",
    "TOWN_REMOTE",
    "LocaleCode",
    "LocaleIndex",
    "LocaleType",
    "NCESLocaleClassifier",
    "locale_from_code",
]

# Meters per mile — used for distance conversion after CRS projection
_METERS_PER_MILE = 1_609.344

# ---------------------------------------------------------------------------
# LocaleType enum
# ---------------------------------------------------------------------------

class LocaleType(IntEnum):
    """NCES major locale types."""
    CITY = 1
    SUBURB = 2
    TOWN = 3
    RURAL = 4


# ---------------------------------------------------------------------------
# LocaleCode dataclass
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class LocaleCode:
    """An NCES 12-code locale classification result.

    Attributes:
        code: Integer locale code (11-43).
        category: Major type — ``city``, ``suburban``, ``town``, or ``rural``.
        subcategory: Full subtype — ``city_large``, ``rural_remote``, etc.
        label: Human-readable label — ``City-Large``, ``Rural-Remote``, etc.
    """
    code: int
    category: str
    subcategory: str
    label: str

    @classmethod
    def from_code(cls, code: int) -> "LocaleCode":
        """Construct a ``LocaleCode`` from an integer code (11-43).

        Raises:
            ValueError: If the code is not a valid NCES locale code.
        """
        if not validate_locale_code(code):
            raise ValueError(f"Invalid NCES locale code: {code}")

        subcategory = LOCALE_NUMERIC_CODES[code]
        # Derive category from the tens digit
        tens = code // 10
        category_map = {1: "city", 2: "suburban", 3: "town", 4: "rural"}
        category = category_map[tens]

        # Build human label: "City-Large", "Suburb-Midsize", "Rural-Remote"
        parts = subcategory.split("_", 1)
        type_label = parts[0].title()
        if type_label == "Suburb":
            type_label = "Suburb"
        subtype_label = parts[1].title() if len(parts) > 1 else ""
        label = f"{type_label}-{subtype_label}"

        return cls(code=code, category=category, subcategory=subcategory, label=label)


# Pre-built constants for all 12 locale codes
CITY_LARGE = LocaleCode.from_code(11)
CITY_MIDSIZE = LocaleCode.from_code(12)
CITY_SMALL = LocaleCode.from_code(13)
SUBURB_LARGE = LocaleCode.from_code(21)
SUBURB_MIDSIZE = LocaleCode.from_code(22)
SUBURB_SMALL = LocaleCode.from_code(23)
TOWN_FRINGE = LocaleCode.from_code(31)
TOWN_DISTANT = LocaleCode.from_code(32)
TOWN_REMOTE = LocaleCode.from_code(33)
RURAL_FRINGE = LocaleCode.from_code(41)
RURAL_DISTANT = LocaleCode.from_code(42)
RURAL_REMOTE = LocaleCode.from_code(43)

ALL_LOCALE_CODES: List[LocaleCode] = [
    CITY_LARGE, CITY_MIDSIZE, CITY_SMALL,
    SUBURB_LARGE, SUBURB_MIDSIZE, SUBURB_SMALL,
    TOWN_FRINGE, TOWN_DISTANT, TOWN_REMOTE,
    RURAL_FRINGE, RURAL_DISTANT, RURAL_REMOTE,
]

# Lookup from integer code → pre-built LocaleCode
_CODE_LOOKUP: Dict[int, LocaleCode] = {lc.code: lc for lc in ALL_LOCALE_CODES}


def locale_from_code(code: int) -> LocaleCode:
    """Fast lookup of a pre-built ``LocaleCode`` by integer code.

    Returns the pre-built constant when possible, avoiding dataclass construction.
    """
    result = _CODE_LOOKUP.get(code)
    if result is not None:
        return result
    return LocaleCode.from_code(code)


# ---------------------------------------------------------------------------
# NCESLocaleClassifier
# ---------------------------------------------------------------------------

class LocaleIndex:
    """Precomputed GEOID → LocaleCode mapping for fast lookup.

    Built from any data source that pairs GEOIDs with NCES locale codes
    (e.g., NCES district data, school locations, or Census tract assignments).
    """

    def __init__(self, mapping: Optional[Dict[str, int]] = None):
        self._mapping: Dict[str, int] = mapping or {}

    def add(self, geoid: str, locale_code: int) -> None:
        self._mapping[geoid] = locale_code

    def add_bulk(self, pairs: Dict[str, int]) -> None:
        self._mapping.update(pairs)

    def get(self, geoid: str) -> Optional[LocaleCode]:
        code = self._mapping.get(geoid)
        if code is None:
            return None
        return locale_from_code(code)

    def __len__(self) -> int:
        return len(self._mapping)

    def __contains__(self, geoid: str) -> bool:
        return geoid in self._mapping

    @classmethod
    def from_dataframe(
        cls,
        df: Any,
        geoid_col: str = "geoid",
        locale_col: str = "locale_code",
        geography_level: Optional[str] = None,
    ) -> "LocaleIndex":
        """Build an index from a GEOID/locale-code frame.

        When ``geography_level`` is given (e.g. ``"tract"``, ``"county"``) the
        GEOIDs are normalized with :func:`normalize_geoid`, restoring the
        leading zeros that a GEOID column read as int64/float would otherwise
        drop (every lookup for states 01-09 missed, and float columns produced
        ``"6037101100.0"`` keys — #1512). Rows whose GEOID cannot be normalized
        to that level are skipped. When ``geography_level`` is ``None`` the
        historical string behaviour is preserved, except that an integral
        numeric value no longer carries a spurious ``.0`` suffix.
        """
        from siege_utilities.geo.geoid_utils import normalize_geoid

        mapping = {}
        for _, row in df.iterrows():
            raw = row[geoid_col]
            if geography_level is not None:
                try:
                    geoid = normalize_geoid(raw, geography_level)
                except (ValueError, TypeError):
                    continue
            else:
                # Drop a trailing ".0" from an integral float so a numeric
                # column does not key on "6037101100.0".
                if isinstance(raw, Real) and not isinstance(raw, Integral):
                    if math.isfinite(raw) and raw == int(raw):
                        raw = int(raw)
                geoid = str(raw).strip()
            try:
                code = int(row[locale_col])
                if validate_locale_code(code):
                    mapping[geoid] = code
            except (ValueError, TypeError):
                continue
        return cls(mapping)


class NCESLocaleClassifier:
    """Classify geographic points and polygons into NCES locale codes.

    Uses Census TIGER spatial data (Urbanized Areas, Urban Clusters, Places)
    and population thresholds to implement the NCES urban-centric locale
    classification algorithm (12-code system).

    The classifier can be initialized with pre-loaded GeoDataFrames (for
    testing or custom data) or constructed from published NCES boundaries via
    ``from_nces_boundaries``. ``from_census_year`` raises until the required
    population and principal-city sources are implemented.

    Args:
        urbanized_areas: GeoDataFrame of UA polygons (pop >= 50,000).
            Must contain a ``geometry`` column and a population field.
        urban_clusters: GeoDataFrame of UC polygons (pop 2,500-49,999).
            Must contain a ``geometry`` column. May be ``None`` for 2020+
            Census data where UCs were eliminated.
        principal_cities: GeoDataFrame of Place polygons that are designated
            principal cities of CBSAs.
        place_populations: Dict mapping 7-digit place GEOIDs (2-digit state
            FIPS + 5-digit PLACEFP) to population counts. Used to classify
            City subtypes (Large/Midsize/Small). Principal-city boundaries
            must carry GEOID or both STATEFP and PLACEFP (including 10/20
            suffixed variants).
        ua_populations: Optional dict mapping UA identifiers to populations.
            Used to classify Suburb subtypes. If ``None``, reads from the
            ``urbanized_areas`` GeoDataFrame attributes.
        projection_crs: EPSG code for distance computations. Defaults to
            ``settings.PROJECTION_CRS`` (2163, US National Atlas Equal Area).
            Override for Alaska (3338) or Hawaii (26963).
    """

    def __init__(
        self,
        urbanized_areas: Any,
        urban_clusters: Optional[Any],
        principal_cities: Any,
        place_populations: Dict[str, int],
        ua_populations: Optional[Dict[str, int]] = None,
        projection_crs: Optional[int] = None,
    ):
        self._ua = urbanized_areas
        self._uc = urban_clusters
        self._principal_cities = principal_cities
        self._place_populations = place_populations
        self._ua_populations = ua_populations or {}
        self._projection_crs = projection_crs or settings.PROJECTION_CRS
        self._input_crs = f"EPSG:{settings.INPUT_CRS}"
        self._align_input_crs()

        self._locale_index: Optional[LocaleIndex] = None
        self._nces_boundaries = None
        self._nces_proj = None

        # Lazily projected copies (created on first classify call)
        self._ua_proj = None
        self._uc_proj = None
        self._pc_proj = None

    def _align_input_crs(self) -> None:
        """Reproject boundary layers to input CRS if mismatched."""
        if self._ua is not None and self._ua.crs is not None:
            if str(self._ua.crs) != self._input_crs:
                self._ua = self._ua.to_crs(self._input_crs)
        if self._uc is not None and self._uc.crs is not None:
            if str(self._uc.crs) != self._input_crs:
                self._uc = self._uc.to_crs(self._input_crs)
        if self._principal_cities is not None and self._principal_cities.crs is not None:
            if str(self._principal_cities.crs) != self._input_crs:
                self._principal_cities = self._principal_cities.to_crs(self._input_crs)

    def _ensure_projected(self) -> None:
        """Project UA/UC layers to the configured CRS for distance ops."""
        import geopandas as gpd  # noqa: F401 — validates availability

        crs_string = f"EPSG:{self._projection_crs}"
        if self._nces_proj is None and self._nces_boundaries is not None:
            self._nces_proj = self._nces_boundaries.to_crs(crs_string)
        if self._ua_proj is None and self._ua is not None:
            self._ua_proj = self._ua.to_crs(crs_string)
        if self._uc_proj is None and self._uc is not None:
            self._uc_proj = self._uc.to_crs(crs_string)
        if (
            self._pc_proj is None
            and self._principal_cities is not None
            and len(self._principal_cities) > 0
        ):
            self._pc_proj = self._principal_cities.to_crs(crs_string)

    # ------------------------------------------------------------------
    # GEOID lookup
    # ------------------------------------------------------------------

    @property
    def locale_index(self) -> Optional[LocaleIndex]:
        return self._locale_index

    @locale_index.setter
    def locale_index(self, index: LocaleIndex) -> None:
        self._locale_index = index

    def classify_geoid(self, geoid: str) -> Optional[LocaleCode]:
        """Fast-path locale lookup by Census GEOID.

        Returns the precomputed locale code if the GEOID is in the index,
        or ``None`` if no index is set or the GEOID is not found.
        Use ``classify_geoid_or_point()`` for automatic fallback to
        spatial classification.
        """
        if self._locale_index is None:
            return None
        return self._locale_index.get(geoid)

    def classify_geoid_or_point(
        self, geoid: str, lon: float, lat: float,
    ) -> LocaleCode:
        """Classify by GEOID if available, falling back to spatial."""
        result = self.classify_geoid(geoid)
        if result is not None:
            return result
        return self.classify_point(lon, lat)

    # ------------------------------------------------------------------
    # Point classification
    # ------------------------------------------------------------------

    def classify_point(self, lon: float, lat: float) -> LocaleCode:
        """Classify a single geographic point.

        For published NCES boundaries, returns the polygon's locale code.
        Shared edges and overlaps use the first matching row in download
        order. Points outside the published coverage raise ValueError.

        For caller-supplied Census inputs, implements the NCES decision tree:
        1. Spatial join against Urbanized Areas
        2. If in UA: check principal city → City or Suburb
        3. If not in UA: check Urban Cluster → Town (by distance to UA)
        4. If not in UA/UC → Rural (by distance to UA and UC)

        Args:
            lon: Longitude in the input CRS (default NAD83/WGS84).
            lat: Latitude in the input CRS (default NAD83/WGS84).

        Returns:
            A ``LocaleCode`` describing the point's NCES classification.
        """
        import geopandas as gpd
        from shapely.geometry import Point

        point = Point(lon, lat)
        if self._nces_boundaries is not None:
            # Include boundary points; spatial-index order is not stable, so
            # select the first matching row by its positional index.
            matches = self._nces_boundaries.sindex.query(point, predicate="intersects")
            if len(matches) == 0:
                raise ValueError("Point is outside published NCES locale coverage")
            code = self._nces_boundaries.iloc[min(matches)]["locale_code"]
            return locale_from_code(int(code))

        self._ensure_projected()

        input_crs = f"EPSG:{settings.INPUT_CRS}"
        proj_crs = f"EPSG:{self._projection_crs}"

        point_gdf = gpd.GeoDataFrame(
            {"id": [0]}, geometry=[point], crs=input_crs,
        )
        point_proj = point_gdf.to_crs(proj_crs)

        # Step 1: Is the point inside an Urbanized Area?
        if self._ua is not None and len(self._ua) > 0:
            ua_match = gpd.sjoin(
                point_gdf, self._ua, how="inner", predicate="within",
            )
            if len(ua_match) > 0:
                return self._classify_ua_point(point_gdf, ua_match)

        # Step 2: Is the point inside an Urban Cluster?
        if self._uc is not None and len(self._uc) > 0:
            uc_match = gpd.sjoin(
                point_gdf, self._uc, how="inner", predicate="within",
            )
            if len(uc_match) > 0:
                return self._classify_town(point_proj)

        # Step 3: Rural — classify by distances to UA and UC
        return self._classify_rural(point_proj)

    def _classify_ua_point(self, point_gdf: Any, ua_match: Any) -> LocaleCode:
        """Classify a point known to be inside a UA."""
        import geopandas as gpd

        # Check if point is inside a principal city
        pc_match = gpd.sjoin(
            point_gdf, self._principal_cities, how="inner", predicate="within",
        )

        if len(pc_match) > 0:
            # CITY — subtype by principal city population
            # Try to get population from place_populations dict
            pop = self._get_place_population(pc_match)
            if pop >= POPULATION_THRESHOLDS["large_city"]:
                return CITY_LARGE
            if pop >= POPULATION_THRESHOLDS["midsize_city"]:
                return CITY_MIDSIZE
            return CITY_SMALL
        else:
            # SUBURB — subtype by UA population
            ua_pop = self._get_ua_population(ua_match)
            if ua_pop >= POPULATION_THRESHOLDS["large_city"]:
                return SUBURB_LARGE
            if ua_pop >= POPULATION_THRESHOLDS["midsize_city"]:
                return SUBURB_MIDSIZE
            return SUBURB_SMALL

    def _classify_town(self, point_proj: Any) -> LocaleCode:
        """Classify a point inside a UC as Town subtype by distance to nearest UA."""
        d_ua = self._distance_to_nearest_ua(point_proj)
        if d_ua <= 10.0:
            return TOWN_FRINGE
        if d_ua <= 35.0:
            return TOWN_DISTANT
        return TOWN_REMOTE

    def _classify_rural(self, point_proj: Any) -> LocaleCode:
        """Classify a rural point by distance to nearest UA and UC."""
        d_ua = self._distance_to_nearest_ua(point_proj)
        d_uc = self._distance_to_nearest_uc(point_proj)

        if d_ua <= DISTANCE_THRESHOLDS["fringe_max"] or d_uc <= 2.5:
            return RURAL_FRINGE
        if d_ua <= DISTANCE_THRESHOLDS["distant_max"] or d_uc <= 10.0:
            return RURAL_DISTANT
        return RURAL_REMOTE

    def _distance_to_nearest_ua(self, point_proj: Any) -> float:
        """Euclidean distance from projected point to nearest UA, in miles."""
        if self._ua_proj is None or len(self._ua_proj) == 0:
            return float("inf")
        geom = point_proj.geometry.iloc[0]
        min_dist_m = self._ua_proj.geometry.distance(geom).min()
        return min_dist_m / _METERS_PER_MILE

    def _distance_to_nearest_uc(self, point_proj: Any) -> float:
        """Euclidean distance from projected point to nearest UC, in miles."""
        if self._uc_proj is None or len(self._uc_proj) == 0:
            return float("inf")
        geom = point_proj.geometry.iloc[0]
        min_dist_m = self._uc_proj.geometry.distance(geom).min()
        return min_dist_m / _METERS_PER_MILE

    def _get_place_population(self, pc_match: Any) -> int:
        """Extract population for a matched principal city; raise ValueError if unknown."""
        # PLACEFP alone is only unique within a state. Prefer a full GEOID,
        # or construct it from the state and place FIPS components.
        for suffix in ("", "20", "10"):
            for geoid_col in (f"GEOID{suffix}", f"geoid{suffix}"):
                if geoid_col in pc_match.columns:
                    geoid = str(pc_match[geoid_col].iloc[0]).zfill(7)
                    pop = self._place_populations.get(geoid)
                    if pop is not None:
                        return pop
            for state_col, place_col in (
                (f"STATEFP{suffix}", f"PLACEFP{suffix}"),
                (f"statefp{suffix}", f"placefp{suffix}"),
            ):
                if state_col in pc_match.columns and place_col in pc_match.columns:
                    geoid = (
                        str(pc_match[state_col].iloc[0]).zfill(2)
                        + str(pc_match[place_col].iloc[0]).zfill(5)
                    )
                    pop = self._place_populations.get(geoid)
                    if pop is not None:
                        return pop
        # Fallback: check for an inline population column
        for col in ("POP", "POPULATION", "pop", "population", "POP20", "POP10"):
            if col in pc_match.columns:
                try:
                    return int(pc_match[col].iloc[0])
                except (ValueError, TypeError, OverflowError) as exc:
                    raise ValueError("Invalid place population") from exc
        raise ValueError("Missing principal city population")

    def _get_ua_population(self, ua_match: Any) -> int:
        """Extract population for a matched UA; raise ValueError if unknown."""
        # Try ua_populations dict first
        for col in ("UACE20", "UACE10", "GEOID", "uace20", "uace10", "geoid"):
            if col in ua_match.columns:
                ua_id = str(ua_match[col].iloc[0])
                pop = self._ua_populations.get(ua_id)
                if pop is not None:
                    return pop
        # Fallback: inline population column
        for col in ("POP", "POPULATION", "POP20", "POP10", "pop"):
            if col in ua_match.columns:
                try:
                    return int(ua_match[col].iloc[0])
                except (ValueError, TypeError, OverflowError) as exc:
                    raise ValueError("Invalid ua population") from exc
        raise ValueError("Missing UA population")

    # ------------------------------------------------------------------
    # Bulk classification
    # ------------------------------------------------------------------

    def classify_points(self, gdf: Any, geometry_col: str = "geometry") -> Any:
        """Bulk classify a GeoDataFrame of points.

        Adds columns: ``locale_code`` (int), ``locale_category`` (str),
        ``locale_subcategory`` (str), ``locale_label`` (str).

        Args:
            gdf: GeoDataFrame with point geometries. Known CRSs are reprojected
                to ``settings.INPUT_CRS`` (EPSG:4269) for classification.
                Without a CRS, coordinates are assumed to be in that CRS.
            geometry_col: Name of the geometry column.

        Returns:
            A copy with locale columns added, retaining the input CRS and geometry.

        Raises:
            ValueError: If CRS is missing and longitude/latitude exceeds
                +/-180 or +/-90; the error names the function and value.
        """
        geometries = _geographic_geometries(
            gdf[geometry_col], f"EPSG:{settings.INPUT_CRS}", "classify_points",
        )
        results = []
        for geom in geometries:
            lc = self.classify_point(geom.x, geom.y)
            results.append(lc)

        gdf = gdf.copy()
        gdf["locale_code"] = [r.code for r in results]
        gdf["locale_category"] = [r.category for r in results]
        gdf["locale_subcategory"] = [r.subcategory for r in results]
        gdf["locale_label"] = [r.label for r in results]
        return gdf

    # ------------------------------------------------------------------
    # Polygon classification
    # ------------------------------------------------------------------

    def classify_polygon(
        self,
        polygon: Any,
        method: str = "area_weighted",
    ) -> dict:
        """Classify a polygon by locale distribution.

        Args:
            polygon: A Shapely polygon/multipolygon in ``settings.INPUT_CRS``
                (EPSG:4269), or a GeoDataFrame/GeoSeries whose polygons are
                reprojected to that CRS and combined. Inputs are not mutated.
            method: ``"area_weighted"``, ``"majority"``, or ``"distribution"``.

        Returns:
            If ``method="majority"``: ``{"locale_code": 21, "locale_label": "..."}``
            If ``method="distribution"`` or ``"area_weighted"``: dict of
            ``{code: fraction}`` pairs summing to ~1.0.

        Raises:
            ValueError: If *method* is invalid, or CRS is missing and coordinates
                exceed +/-180 longitude or +/-90 latitude.
        """
        if method not in _VALID_METHODS:
            raise ValueError(
                f"Invalid method {method!r}; must be one of {sorted(_VALID_METHODS)}"
            )
        import geopandas as gpd

        polygon = _geographic_polygon(
            polygon, f"EPSG:{settings.INPUT_CRS}", "classify_polygon",
        )
        self._ensure_projected()
        proj_crs = f"EPSG:{self._projection_crs}"

        poly_gdf = gpd.GeoDataFrame(
            {"id": [0]}, geometry=[polygon],
            crs=f"EPSG:{settings.INPUT_CRS}",
        ).to_crs(proj_crs)
        poly_proj = poly_gdf.geometry.iloc[0]
        total_area = poly_proj.area

        if total_area == 0:
            # A zero-area polygon has no locale territory to distribute.
            # Respect the contract by refusing rather than inventing a code
            # (previously it returned a majority-shaped dict for every method).
            raise ValueError(
                "Cannot classify a zero-area polygon: it has no locale "
                "territory to distribute (#1446)"
            )

        if self._nces_proj is not None:
            # Published NCES boundaries already carry locale codes; area-weight
            # them directly (dissolving overlaps so fractions do not exceed 1).
            code_areas = self._published_locale_areas(poly_proj, total_area)
        else:
            # Caller-supplied Census inputs: decompose the polygon into
            # fragments with the SAME decision tree as classify_point.
            code_areas = self._computed_locale_areas(poly_proj)

        # Normalize to fractions. Fragments are dissolved as they are assigned,
        # so the fractions sum to ~1.0.
        distribution = {
            code: area / total_area
            for code, area in code_areas.items()
            if area > 0
        }

        if method == "majority":
            majority_code = max(distribution, key=distribution.get)
            lc = locale_from_code(majority_code)
            return {"locale_code": majority_code, "locale_label": lc.label}

        # "distribution" or "area_weighted": both return the area-weighted
        # fraction of the polygon in each locale code.
        return distribution

    # ------------------------------------------------------------------
    # Polygon fragment helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _city_code(pop: int) -> int:
        """City subtype numeric code (11-13) by principal-city population."""
        if pop >= POPULATION_THRESHOLDS["large_city"]:
            return 11
        if pop >= POPULATION_THRESHOLDS["midsize_city"]:
            return 12
        return 13

    @staticmethod
    def _suburb_code(pop: int) -> int:
        """Suburb subtype numeric code (21-23) by Urbanized-Area population."""
        if pop >= POPULATION_THRESHOLDS["large_city"]:
            return 21
        if pop >= POPULATION_THRESHOLDS["midsize_city"]:
            return 22
        return 23

    @staticmethod
    def _layer_union(layer: Any) -> Any:
        """Dissolve a projected boundary layer to a single geometry, or None."""
        if layer is None or len(layer) == 0:
            return None
        from shapely.ops import unary_union

        union = unary_union(list(layer.geometry.values))
        return None if union.is_empty else union

    def _published_locale_areas(
        self, poly_proj: Any, total_area: float,
    ) -> Dict[int, float]:
        """Area per locale code from published NCES locale polygons."""
        code_areas: Dict[int, float] = {}
        matches = self._nces_proj.sindex.query(poly_proj, predicate="intersects")
        remaining = poly_proj
        for position in sorted(matches):
            row = self._nces_proj.iloc[position]
            intersection = remaining.intersection(row.geometry)
            if intersection.area > 0:
                code = int(row["locale_code"])
                code_areas[code] = code_areas.get(code, 0.0) + intersection.area
                # First row wins shared area, matching the point lookup.
                remaining = remaining.difference(row.geometry)
        rural_area = max(0.0, total_area - sum(code_areas.values()))
        if rural_area > 0:
            code_areas[43] = code_areas.get(43, 0.0) + rural_area
        return code_areas

    def _computed_locale_areas(self, poly_proj: Any) -> Dict[int, float]:
        """Decompose a projected polygon into NCES locale fragments.

        Mirrors ``classify_point``: Urbanized-Area territory is City (inside a
        principal city, sized by that city's population) or Suburb (sized by
        the UA population); Urban-Cluster territory outside a UA is Town by
        distance to the nearest UA (10/35 mi bands); the remainder is Rural by
        distance to the nearest UA (5/25 mi) or UC (2.5/10 mi). Each fragment
        is removed from the remaining area as it is assigned, so overlapping
        UA/UC layers never push the fractions above 1.
        """
        code_areas: Dict[int, float] = {}

        def add(code: int, geom: Any) -> None:
            if geom is None or geom.is_empty:
                return
            area = geom.area
            if area > 0:
                code_areas[code] = code_areas.get(code, 0.0) + area

        ua_union = self._layer_union(self._ua_proj)
        uc_union = self._layer_union(self._uc_proj)

        remaining = poly_proj

        # Step 1: Urbanized-Area territory -> City / Suburb (subtype per feature).
        if self._ua_proj is not None and len(self._ua_proj) > 0:
            for position in range(len(self._ua_proj)):
                ua_row = self._ua_proj.iloc[position]
                frag = remaining.intersection(ua_row.geometry)
                if frag.is_empty or frag.area <= 0:
                    continue

                # City fragments: parts of this UA inside a principal city,
                # sized by each principal city's own population.
                suburb_frag = frag
                if self._pc_proj is not None and len(self._pc_proj) > 0:
                    for pc_pos in range(len(self._pc_proj)):
                        pc_row = self._pc_proj.iloc[pc_pos]
                        city_frag = suburb_frag.intersection(pc_row.geometry)
                        if city_frag.is_empty or city_frag.area <= 0:
                            continue
                        pop = self._get_place_population(
                            self._pc_proj.iloc[[pc_pos]]
                        )
                        add(self._city_code(pop), city_frag)
                        suburb_frag = suburb_frag.difference(pc_row.geometry)

                # The rest of this UA fragment is Suburb, sized by UA population.
                if not suburb_frag.is_empty and suburb_frag.area > 0:
                    ua_pop = self._get_ua_population(self._ua_proj.iloc[[position]])
                    add(self._suburb_code(ua_pop), suburb_frag)

                remaining = remaining.difference(ua_row.geometry)
                if remaining.is_empty or remaining.area <= 0:
                    return code_areas

        # Step 2: Urban-Cluster territory outside any UA -> Town by UA distance.
        if uc_union is not None:
            town_area = remaining.intersection(uc_union)
            if not town_area.is_empty and town_area.area > 0:
                if ua_union is None:
                    add(33, town_area)  # no UA anywhere -> Town-Remote
                else:
                    # NCES Town bands: Fringe <=10 mi, Distant <=35 mi to a UA
                    # (the same 10.0/35.0 literals _classify_town uses).
                    b_fringe = ua_union.buffer(10.0 * _METERS_PER_MILE)
                    b_distant = ua_union.buffer(35.0 * _METERS_PER_MILE)
                    add(31, town_area.intersection(b_fringe))
                    add(32, town_area.intersection(b_distant).difference(b_fringe))
                    add(33, town_area.difference(b_distant))
                remaining = remaining.difference(uc_union)

        # Step 3: Everything left is Rural, by distance to nearest UA and UC.
        if not remaining.is_empty and remaining.area > 0:
            self._add_rural_bands(remaining, ua_union, uc_union, add)

        return code_areas

    @staticmethod
    def _add_rural_bands(geom: Any, ua_union: Any, uc_union: Any, add) -> None:
        """Split a rural geometry into Rural-Fringe/Distant/Remote (41/42/43).

        Fringe = within 5 mi of a UA or 2.5 mi of a UC; Distant = within 25 mi
        of a UA or 10 mi of a UC; Remote = beyond both. Matches
        ``_classify_rural``.
        """
        fringe = None
        distant = None
        if ua_union is not None:
            fringe = ua_union.buffer(
                DISTANCE_THRESHOLDS["fringe_max"] * _METERS_PER_MILE
            )
            distant = ua_union.buffer(
                DISTANCE_THRESHOLDS["distant_max"] * _METERS_PER_MILE
            )
        if uc_union is not None:
            # NCES rural-by-UC bands: Fringe <=2.5 mi, Distant <=10 mi to a UC
            # (the same 2.5/10.0 literals _classify_rural uses).
            uc_fringe = uc_union.buffer(2.5 * _METERS_PER_MILE)
            uc_distant = uc_union.buffer(10.0 * _METERS_PER_MILE)
            fringe = uc_fringe if fringe is None else fringe.union(uc_fringe)
            distant = uc_distant if distant is None else distant.union(uc_distant)

        if fringe is None:
            # No UA or UC anywhere within reach -> all Rural-Remote.
            add(43, geom)
            return

        add(41, geom.intersection(fringe))
        add(42, geom.intersection(distant).difference(fringe))
        add(43, geom.difference(distant))

    def classify_polygons(
        self,
        gdf: Any,
        method: str = "majority",
        geometry_col: str = "geometry",
    ) -> Any:
        """Bulk classify a GeoDataFrame of polygons.

        For ``method="majority"``, adds columns: ``locale_code`` (int),
        ``locale_label`` (str).

        For ``method="distribution"`` or ``"area_weighted"``, adds a
        ``locale_distribution`` column containing per-row dicts of
        ``{code: fraction}`` pairs.

        Args:
            gdf: GeoDataFrame with polygon geometries. Known CRSs are reprojected
                to ``settings.INPUT_CRS`` (EPSG:4269) for classification.
                Without a CRS, coordinates are assumed to be in that CRS.
            method: ``"majority"``, ``"distribution"``, or ``"area_weighted"``.
            geometry_col: Name of the geometry column.

        Returns:
            A copy with locale columns added, retaining the input CRS and geometry.

        Raises:
            ValueError: If *method* is invalid, or CRS is missing and coordinates
                exceed +/-180 longitude or +/-90 latitude.
        """
        if method not in _VALID_METHODS:
            raise ValueError(
                f"Invalid method {method!r}; must be one of {sorted(_VALID_METHODS)}"
            )
        geometries = _geographic_geometries(
            gdf[geometry_col], f"EPSG:{settings.INPUT_CRS}", "classify_polygons",
        )
        gdf = gdf.copy()

        if method == "majority":
            codes = []
            labels = []
            for geometry in geometries:
                result = self.classify_polygon(geometry, method="majority")
                codes.append(result["locale_code"])
                labels.append(result["locale_label"])
            gdf["locale_code"] = codes
            gdf["locale_label"] = labels
            gdf["locale_category"] = [
                locale_from_code(c).category for c in codes
            ]
            gdf["locale_subcategory"] = [
                locale_from_code(c).subcategory for c in codes
            ]
        else:
            distributions = []
            for geometry in geometries:
                dist = self.classify_polygon(geometry, method=method)
                distributions.append(dist)
            gdf["locale_distribution"] = distributions

        return gdf

    # ------------------------------------------------------------------
    # Factory methods
    # ------------------------------------------------------------------

    @classmethod
    def from_census_year(
        cls,
        year: int = 2020,
        cache_dir: Optional[str] = None,
        projection_crs: Optional[int] = None,
        *,
        state_fips: Optional[str] = None,
        principal_city_vintage: Optional[int] = None,
        census_api_key: Optional[str] = None,
    ) -> "NCESLocaleClassifier":
        """Build a classifier from live Census (TIGER + DHC) and OMB sources.

        Assembles the membership/population inputs the NCES decision tree needs
        by composing existing, tested providers — it does not substitute tract
        population or distance for the real inputs (issues #1443, #2186):

        1. **Urban-Area geometry** — TIGER ``uac20`` boundaries
           (:class:`siege_utilities.geo.spatial_data.CensusDataSource`), split
           into Urbanized Areas and Urban Clusters by the ``uatyp`` column (the
           2020 Census retains no Urban Clusters, so UC is typically empty).
        2. **Principal-city geometry** — TIGER ``place`` boundaries for the
           requested state, filtered to the OMB principal cities
           (:class:`siege_utilities.geo.providers.omb_delineation.OMBDelineationProvider`).
        3. **Populations** — ``dec/dhc`` population keyed by UACE (urban_area
           geography) and by 7-digit place GEOID (place geography), via
           :class:`siege_utilities.geo.census.api.CensusAPI`.

        This is the *live* path: reading TIGER shapefiles needs the GDAL stack
        (fiona/pyogrio), the Census API calls need a key, and Place boundaries
        are published per state — so a ``state_fips`` is required to bound the
        download. For pre-built or published data use
        :meth:`from_nces_boundaries`, or construct
        :class:`NCESLocaleClassifier` directly with in-memory layers (the path
        exercised by the offline/no-GDAL tests).

        Args:
            year: Census vintage year. Only ``2020`` is wired (DHC + 2020
                UACs); other years raise rather than guess a mapping.
            cache_dir: Cache directory for TIGER and OMB downloads.
            projection_crs: EPSG code for distance computations.
            state_fips: 2-digit state FIPS to scope the Place download
                (required — UA/Place assembly is state-scoped).
            principal_city_vintage: OMB delineation vintage for the
                principal-cities list (defaults to the provider default).
            census_api_key: Explicit Census API key; otherwise resolved from
                the environment / user profile by ``CensusAPI``.

        Returns:
            An initialized ``NCESLocaleClassifier``.

        Raises:
            ValueError: If *year* is unsupported, *state_fips* is missing, a
                required source returns no data, or no Census API key is
                available. Correct data or raise — never an approximate build.
        """
        if year != 2020:
            raise ValueError(
                f"from_census_year is wired only for the 2020 decennial vintage "
                f"(DHC population + 2020 Urban Areas); got {year}. Use "
                f"from_nces_boundaries() for a published NCES year, or construct "
                f"NCESLocaleClassifier directly with sourced layers."
            )
        if not state_fips:
            raise ValueError(
                "state_fips is required: TIGER Place boundaries are published "
                "per state, so the principal-city layer must be scoped to a "
                "state. Pass a 2-digit state FIPS (e.g. state_fips='06')."
            )

        # File I/O on TIGER shapefiles needs the GDAL/fiona stack; surface the
        # constraint explicitly rather than failing cryptically downstream.
        import geopandas as gpd  # noqa: F401

        from siege_utilities.geo.spatial_data import CensusDataSource
        from siege_utilities.geo.census.api import CensusAPI
        from siege_utilities.geo.providers.omb_delineation import OMBDelineationProvider

        state_fips = str(state_fips).zfill(2)
        log.info(
            "Assembling NCES classifier for %d, state=%s, from TIGER + DHC + OMB.",
            year, state_fips,
        )

        ds = CensusDataSource()

        # 1. Urban-Area geometry (national uac20), split into UA / UC.
        ua_result = ds.fetch_geographic_boundaries(geographic_level="uac20", year=year)
        if not ua_result.success or ua_result.geodataframe is None or len(ua_result.geodataframe) == 0:
            raise ValueError(
                f"Could not fetch TIGER uac20 urban-area boundaries for {year} "
                f"[{getattr(ua_result, 'error_stage', '?')}]: "
                f"{getattr(ua_result, 'message', 'no data')}."
            )
        ua_gdf = ua_result.geodataframe
        uatyp_col = next(
            (c for c in ("uatyp20", "uatyp", "uatyp10") if c in ua_gdf.columns), None,
        )
        if uatyp_col is not None:
            types = ua_gdf[uatyp_col].astype(str).str.upper().str[:1]
            urbanized = ua_gdf[types == "U"]
            clusters = ua_gdf[types == "C"]
            urbanized_areas = urbanized if len(urbanized) else ua_gdf
            urban_clusters = clusters if len(clusters) else None
        else:
            # 2020 UACs carry no UA/UC split; treat every row as a UA.
            urbanized_areas = ua_gdf
            urban_clusters = None

        # 2. Principal-city geometry: state's places filtered to OMB list.
        omb = OMBDelineationProvider(cache_dir=cache_dir)
        pc_geoids = omb.principal_city_geoids(
            principal_city_vintage or OMBDelineationProvider.DEFAULT_VINTAGE,
        )
        place_result = ds.fetch_geographic_boundaries(
            geographic_level="place", year=year, state_fips=state_fips,
        )
        if not place_result.success or place_result.geodataframe is None:
            raise ValueError(
                f"Could not fetch TIGER place boundaries for state {state_fips}, "
                f"{year} [{getattr(place_result, 'error_stage', '?')}]: "
                f"{getattr(place_result, 'message', 'no data')}."
            )
        place_gdf = place_result.geodataframe
        geoid_col = next((c for c in ("geoid", "geoid20", "GEOID", "GEOID20") if c in place_gdf.columns), None)
        if geoid_col is None:
            raise ValueError(
                f"TIGER place frame for state {state_fips} has no GEOID column; "
                f"columns were {list(place_gdf.columns)}."
            )
        principal_cities = place_gdf[place_gdf[geoid_col].astype(str).str.zfill(7).isin(pc_geoids)]

        # 3. Populations from dec/dhc (UA keyed by UACE, place by 7-digit GEOID).
        api = CensusAPI(api_key=census_api_key)
        ua_pop_df = api.fetch_data(
            "P1_001N", year=year, dataset="dhc", geography="urban_area",
            include_moe=False,
        )
        ua_populations = {
            str(g): int(p)
            for g, p in zip(ua_pop_df["GEOID"], ua_pop_df["P1_001N"])
            if p is not None and str(p) != "nan"
        }
        place_pop_df = api.fetch_data(
            "P1_001N", year=year, dataset="dhc", geography="place",
            state_fips=state_fips, include_moe=False,
        )
        place_populations = {
            str(g).zfill(7): int(p)
            for g, p in zip(place_pop_df["GEOID"], place_pop_df["P1_001N"])
            if p is not None and str(p) != "nan"
        }

        log.info(
            "Assembled classifier: %d UAs, %d UCs, %d principal cities "
            "(state %s), %d UA pops, %d place pops.",
            len(urbanized_areas), 0 if urban_clusters is None else len(urban_clusters),
            len(principal_cities), state_fips, len(ua_populations), len(place_populations),
        )

        return cls(
            urbanized_areas=urbanized_areas,
            urban_clusters=urban_clusters,
            principal_cities=principal_cities,
            place_populations=place_populations,
            ua_populations=ua_populations,
            projection_crs=projection_crs,
        )

    @classmethod
    def from_nces_boundaries(
        cls,
        year: int = 2023,
        cache_dir: Optional[str] = None,
        projection_crs: Optional[int] = None,
    ) -> "NCESLocaleClassifier":
        """Construct a classifier from NCES pre-computed locale boundary shapefiles.

        NCES publishes locale territory polygons that are already classified
        with locale codes (11-43). This is faster than computing from Census
        inputs but limited to years NCES has published.

        Points are looked up directly in the published ``locale_code``
        polygons, without synthetic populations or distance-based reclassification.
        Polygon edges are included. If multiple polygons match, the first row
        in download order wins; NCES territories normally partition space.
        Points outside coverage raise ValueError instead of inventing a locale.

        Args:
            year: NCES publication year.
            cache_dir: Local directory for caching downloaded shapefiles.
            projection_crs: EPSG code for distance computation.

        Returns:
            An initialized ``NCESLocaleClassifier``.
        """

        from .providers.nces_download import NCESDownloader

        downloader = NCESDownloader(cache_dir=cache_dir)
        boundaries = downloader.download_locale_boundaries(year)
        classifier = cls(
            urbanized_areas=None,
            urban_clusters=None,
            principal_cities=None,
            place_populations={},
            projection_crs=projection_crs,
        )
        classifier._nces_boundaries = boundaries[["locale_code", "geometry"]].to_crs(
            classifier._input_crs,
        )
        return classifier

    # ------------------------------------------------------------------
    # Static helpers
    # ------------------------------------------------------------------

    @staticmethod
    def locale_label(code: int) -> str:
        """Convert an integer locale code to a human-readable label.

        >>> NCESLocaleClassifier.locale_label(11)
        'City-Large'
        >>> NCESLocaleClassifier.locale_label(43)
        'Rural-Remote'
        """
        return locale_from_code(code).label
