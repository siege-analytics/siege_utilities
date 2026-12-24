"""S2 cell-grid utilities.

Sibling of :mod:`siege_utilities.geo.h3_utils`. Where H3 gives you uniform
hexagonal cells at a single resolution, S2 gives you square cells with
**integer IDs that sort by spatial proximity**. The same lat/lon-to-cell
operations are mirrored across both modules; the S2-specific functions
exposed here (cell-id ↔ uint64, bbox-to-cells, parent/children, region
cover with cell-count budget, range-bound generation for SQL) are the
reason to reach for S2 rather than H3.

Why both
--------

================================  ===========================  ===========================
Use case                          Reach for                    Why
================================  ===========================  ===========================
Density choropleth, hex-bins      H3                           Uniform cell area
K-nearest-neighbors via k-ring    H3                           Uniform neighbor distances
Spatial primary key in DB         S2                           Sortable uint64 IDs
Bbox / range queries in SQL       S2                           Cell-id ranges = bboxes
Hierarchical rollups              S2                           4 children per cell, clean
Apple Photos / iOS data           S2                           Native to that ecosystem
================================  ===========================  ===========================

Polygon coverage limitation
---------------------------
The pure-Python ``s2sphere`` package supports ``LatLngRect`` (bounding
boxes) but **not** the full ``Loop`` / ``Polygon`` types from C++ S2.
:func:`s2_index_polygon` covers the polygon's *bounding box* and
optionally post-filters cells against the actual geometry using shapely.
For a heavily concave polygon (e.g. Idaho), the bbox cover is loose; the
post-filter step (default on) trims cells whose centers fall outside.

Requires: s2sphere>=0.2.5.

Raw cell IDs are uint64 values. Faces 4 and 5 exceed signed ``BIGINT``.
Use :func:`s2_cell_id_to_int64` (or ``as_signed=True`` on indexing and
range helpers) for two's-complement storage, and
:func:`s2_cell_id_to_uint64` to recover the original ID. Integer-only
conversions do not require s2sphere.
"""

from __future__ import annotations

import logging
import math
import operator
from collections.abc import Iterable
from typing import TYPE_CHECKING, Optional, SupportsInt

from siege_utilities.geo._geographic_crs import (
    _geographic_geometries,
    _geographic_polygon,
)

if TYPE_CHECKING:  # pragma: no cover
    # pandas is only needed for the DataFrame-batch helpers (e.g.
    # s2_index_points, s2_spatial_join). Cell-level functions —
    # s2_cell_to_boundary, s2_kring, s2_parent / _children, the ID
    # converters — work without it. We don't want `pip install
    # siege-utilities[s2]` to require pandas just to import this module,
    # so the actual import lives inside the functions that need it.
    import pandas as pd

log = logging.getLogger(__name__)

try:
    import s2sphere as _s2
    S2_AVAILABLE = True
except ImportError:
    _s2 = None  # type: ignore[assignment]
    S2_AVAILABLE = False
    log.info("s2sphere not available — S2 grid functions will raise ImportError")


__all__ = [
    "ADMIN_LEVEL_AVG_AREA_KM2",
    "S2_AVAILABLE",
    "S2_LEVEL_AREA_KM2",
    "s2_bbox_to_cells",
    "s2_cell_id_to_int64",
    "s2_cell_id_to_token",
    "s2_cell_id_to_uint64",
    "s2_cell_to_boundary",
    "s2_cells_to_ranges",
    "s2_children",
    "s2_distance",
    "s2_index_points",
    "s2_index_polygon",
    "s2_kring",
    "s2_level_for_admin_level",
    "s2_level_for_area",
    "s2_parent",
    "s2_region_cover",
    "s2_spatial_join",
    "s2_token_to_cell_id",
    "s2_uint64_to_cell_id",
]


def _require_s2():
    if not S2_AVAILABLE:
        raise ImportError(
            "s2sphere is required for S2 grid operations. Install with: "
            "pip install 'siege-utilities[s2]' or pip install 's2sphere>=0.2.5'."
        )


# ---------------------------------------------------------------------------
# Reference tables
# ---------------------------------------------------------------------------

# Average S2 cell area per level. The six S2 faces are each subdivided into
# 4**level cells that partition the sphere, so the *average* cell area at
# level L is exactly
#     4 * pi * R**2 / (6 * 4**L)   ==   S2_LEVEL_0_AREA_KM2 / 4**L
# with R = 6371.0088 km (the S2/H3 radius convention; 4*pi*R**2 ≈ 5.1006e8 km²).
# We derive the table from that identity rather than transcribing per-level
# literals: a hand-typed table previously overstated every level >= 2 by ~1.14x
# (so sum(count * area) exceeded Earth's surface by ~14%) — see #1487. The ratio
# of min to max cell area *within* a level is ~1.4×; the average is what we use
# for "what level approximately matches a target area" decisions, mirroring the
# H3 _H3_RESOLUTION_AREA_KM2 table in h3_utils.
# Source: https://s2geometry.io/resources/s2cell_statistics
_EARTH_RADIUS_KM = 6371.0088  # S2/H3 radius convention
S2_LEVEL_0_AREA_KM2 = 85_011_012.19  # one of the 6 face cells = (4*pi*R**2)/6
S2_LEVEL_AREA_KM2 = {level: S2_LEVEL_0_AREA_KM2 / 4 ** level for level in range(31)}

from ._admin_areas import ADMIN_LEVEL_AVG_AREA_KM2, ADMIN_LEVEL_ALIASES as _ADMIN_LEVEL_ALIASES


def s2_level_for_area(target_area_km2: float) -> int:
    """Suggest the S2 level whose average cell area matches *target_area_km2*.

    Comparison is in log-space, mirroring :func:`h3_resolution_for_area`.
    """
    _require_s2()
    if target_area_km2 <= 0:
        raise ValueError(f"target_area_km2 must be positive, got {target_area_km2}")
    log_target = math.log10(target_area_km2)
    best_level = 0
    best_diff = float("inf")
    for level, area in S2_LEVEL_AREA_KM2.items():
        diff = abs(math.log10(area) - log_target)
        if diff < best_diff:
            best_diff = diff
            best_level = level
    return best_level


def s2_level_for_admin_level(level: str) -> int:
    """Suggest an S2 level whose average cell area matches a US admin level.

    Same admin levels recognised by :func:`h3_resolution_for_admin_level`
    (state / county / zcta / tract / block_group / block, with the usual
    aliases). Returns the S2 level that's closest in log-space.
    """
    _require_s2()
    normalized = level.strip().lower()
    canonical = _ADMIN_LEVEL_ALIASES.get(normalized, normalized)
    if canonical not in ADMIN_LEVEL_AVG_AREA_KM2:
        valid = sorted(ADMIN_LEVEL_AVG_AREA_KM2)
        raise ValueError(
            f"Unknown admin level {level!r}. Recognised levels: {valid}."
        )
    return s2_level_for_area(ADMIN_LEVEL_AVG_AREA_KM2[canonical])


# ---------------------------------------------------------------------------
# Point indexing
# ---------------------------------------------------------------------------

def s2_index_points(
    df: "pd.DataFrame",
    lat_col: str,
    lon_col: str,
    level: int = 12,
    *,
    as_token: bool = True,
    as_signed: bool = False,
) -> "pd.Series":
    """Compute the S2 cell ID for each point.

    Args:
        df: DataFrame with latitude / longitude columns.
        lat_col: Name of the latitude column.
        lon_col: Name of the longitude column.
        level: S2 level (0–30). Default 12 (~5.07 km² per cell).
        as_token: If True (default), return the cell as a compact hex
            *token* string (compact, human-readable, JSON-safe). If
            False, return the uint64 cell ID. Raw IDs can exceed signed
            BIGINT. The Series dtype is int64 when every ID fits in it
            (faces 0-3) and uint64 otherwise. Both round-trip via the
            :func:`s2_cell_id_to_token` / :func:`s2_token_to_cell_id`
            helpers.
        as_signed: Return two's-complement int64 IDs for BIGINT storage.
            Requires ``as_token=False``. Use the same option on
            :func:`s2_cells_to_ranges` for queries against these IDs.

    Returns:
        ``pd.Series`` indexed like the input. Name: ``"s2_index"``.

    Raises:
        ImportError: If s2sphere is not installed.
        ValueError: If level is out of range, columns are missing, or
            both as_token and as_signed are True.
    """
    _require_s2()
    _validate_level(level)
    if as_token and as_signed:
        raise ValueError("as_signed=True requires as_token=False")
    for col in (lat_col, lon_col):
        if col not in df.columns:
            raise ValueError(f"Column '{col}' not found in DataFrame")

    from siege_utilities.geo._geographic_crs import _check_coordinate

    def _one(lat, lon) -> object:
        # Validate the coordinate range like the polygon/GeoSeries entry
        # points do; without this an out-of-range or transposed lat/lon is
        # accepted and silently mislocated into a valid-looking wrong cell
        # (#2407).
        _check_coordinate(lon, 180, "longitude", "s2_index_points")
        _check_coordinate(lat, 90, "latitude", "s2_index_points")
        ll = _s2.LatLng.from_degrees(lat, lon)
        cell = _s2.CellId.from_lat_lng(ll).parent(level)
        if as_token:
            return cell.to_token()
        return s2_cell_id_to_int64(cell.id()) if as_signed else cell.id()

    import pandas as pd  # local import; only batch helpers need pandas

    values = [_one(lat, lon) for lat, lon in zip(df[lat_col], df[lon_col])]
    # Construct the integer dtype directly; float inference loses leaf-ID bits.
    if as_token:
        dtype = "object"
    elif as_signed:
        dtype = "int64"
    else:
        # Keep the dtype pandas inferred before as_signed existed: int64
        # unless an ID needs bit 63 (faces 4-5), then uint64.
        fits_signed = bool(values) and all(v < (1 << 63) for v in values)
        dtype = "int64" if fits_signed else "uint64"
    return pd.Series(values, index=df.index, dtype=dtype, name="s2_index")


def s2_index_polygon(
    geometry,
    level: int = 12,
    *,
    refine: bool = True,
    as_signed: bool = False,
) -> set:
    """Return the set of S2 cells at *level* covering *geometry*.

    Single-level coverage — symmetric with :func:`h3_index_polygon`. For
    variable-resolution coverage with a cell-count budget, see
    :func:`s2_region_cover`.

    Because the pure-Python ``s2sphere`` lacks polygon support, this
    function covers the polygon's *bounding box* and (by default) post-
    filters the result to cells whose centers fall inside the actual
    geometry, using shapely. Set ``refine=False`` to skip the filter
    when the input is a near-rectangle (e.g. a county) and you want the
    bbox cover unchanged.

    Args:
        geometry: A shapely Polygon / MultiPolygon, a GeoJSON-like dict, or
            a GeoDataFrame/GeoSeries. Frame/series polygons are reprojected to
            EPSG:4326 and combined without mutating the input. Bare geometries
            and inputs with no CRS are assumed to use longitude/latitude degrees.
        level: S2 level (0–30). All returned cells are at this level.
        refine: Filter cells by checking whether the cell center lies
            inside the polygon (default True).
        as_signed: Return two's-complement int64 IDs for signed BIGINT
            storage instead of raw uint64 IDs.

    Returns:
        ``set`` of uint64 cell IDs by default; raw IDs can exceed BIGINT.
        With ``as_signed=True``, returns signed int64 IDs instead.

    Raises:
        ImportError: If s2sphere (or shapely, when refine=True) is missing.
        ValueError: If level is out of range, or CRS is missing and coordinates
            exceed +/-180 longitude or +/-90 latitude.
        TypeError: If geometry can't be converted to a shapely shape.
    """
    _require_s2()
    _validate_level(level)
    geometry = _geographic_polygon(geometry, "EPSG:4326", "s2_index_polygon")
    poly = _coerce_polygon(geometry)

    coverer = _s2.RegionCoverer()
    coverer.min_level = level
    coverer.max_level = level
    coverer.max_cells = 1_000_000  # effectively unlimited at fixed level
    cells = set()
    # Cover each part's own bbox and union, so an antimeridian-split
    # MultiPolygon (bounds -180..180) does not cover the whole latitude
    # band (#1481).
    for part in _iter_polygon_parts(poly):
        estimate = _bbox_level_cell_estimate(part.bounds, level)
        if estimate > _MAX_FIXED_LEVEL_CELLS:
            raise ValueError(
                f"s2_index_polygon would enumerate ~{estimate:,.0f} level-{level} "
                f"cells for a bbox of {part.bounds}, exceeding the "
                f"{_MAX_FIXED_LEVEL_CELLS:,} cap. Use a coarser level, a smaller "
                f"region, or s2_region_cover(max_cells=...) for a budgeted cover."
            )
        minx, miny, maxx, maxy = part.bounds
        rect = _s2.LatLngRect(
            _s2.LatLng.from_degrees(miny, minx),
            _s2.LatLng.from_degrees(maxy, maxx),
        )
        for cell_id in coverer.get_covering(rect):
            if cell_id.level() != level:
                # RegionCoverer occasionally returns coarser cells when a
                # single coarse cell exactly covers the bbox at min_level;
                # expand them to the requested level.
                for child in _expand_to_level(cell_id, level):
                    cells.add(child)
            else:
                cells.add(cell_id.id())

    if not refine:
        return {s2_cell_id_to_int64(cid) for cid in cells} if as_signed else cells

    # shapely-based refine: keep only cells whose centers are inside.
    from shapely.geometry import Point
    refined = set()
    for cid in cells:
        center_ll = _s2.CellId(cid).to_lat_lng()
        pt = Point(center_ll.lng().degrees, center_ll.lat().degrees)
        if poly.contains(pt) or poly.touches(pt):
            refined.add(cid)
    return {s2_cell_id_to_int64(cid) for cid in refined} if as_signed else refined


def s2_region_cover(
    geometry,
    *,
    min_level: int = 0,
    max_level: int = 30,
    max_cells: int = 100,
    as_signed: bool = False,
) -> list[int]:
    """Cover *geometry*'s bounding box with at most *max_cells* S2 cells.

    The S2-specific operation: returns a *mixed-resolution* set of cells
    that together cover the bounding box, preferring coarse cells in the
    interior and fine cells along boundaries. The output is what you
    want for a database-side spatial-index lookup.

    Use :func:`s2_cells_to_ranges` to turn the result into ``(min, max)``
    uint64 ranges suitable for a SQL ``BETWEEN`` clause on unsigned IDs.
    For signed BIGINT storage, use ``as_signed=True`` for both IDs and ranges.

    Args:
        geometry: shapely shape or GeoJSON dict.
        min_level: Minimum S2 level the coverer may use.
        max_level: Maximum S2 level the coverer may use.
        max_cells: Cell-count budget. The coverer returns at most this
            many cells (often fewer).
        as_signed: Return two's-complement int64 IDs for BIGINT storage.

    Returns:
        A list of uint64 cell IDs at varying levels (signed int64 when
        as_signed=True), in the order produced by the coverer.
    """
    _require_s2()
    _validate_level(min_level)
    _validate_level(max_level)
    if min_level > max_level:
        raise ValueError(
            f"min_level ({min_level}) must be <= max_level ({max_level})"
        )
    if max_cells < 1:
        raise ValueError(f"max_cells must be >= 1, got {max_cells}")

    # Reproject a CRS-labelled frame to geographic and range-check, exactly as
    # s2_index_polygon does -- s2_region_cover (and grids.index_polygon with a
    # max_cells budget, which delegates here) previously skipped it (#2015).
    geometry = _geographic_polygon(geometry, "EPSG:4326", "s2_region_cover")
    poly = _coerce_polygon(geometry)
    coverer = _s2.RegionCoverer()
    coverer.min_level = min_level
    coverer.max_level = max_level
    coverer.max_cells = max_cells
    # Cover each part's own bbox and union the result, so an antimeridian-split
    # MultiPolygon does not produce ranges spanning the whole latitude band
    # (Russia/Canada/Scandinavia) — #1481. ``max_cells`` is applied per part;
    # a multi-part geometry can therefore return more than ``max_cells`` cells
    # in total.
    seen: dict[int, None] = {}
    ordered: list[int] = []
    for part in _iter_polygon_parts(poly):
        minx, miny, maxx, maxy = part.bounds
        rect = _s2.LatLngRect(
            _s2.LatLng.from_degrees(miny, minx),
            _s2.LatLng.from_degrees(maxy, maxx),
        )
        for c in coverer.get_covering(rect):
            cid = c.id()
            if cid not in seen:
                seen[cid] = None
                ordered.append(cid)
    return [s2_cell_id_to_int64(cid) if as_signed else cid for cid in ordered]


def s2_cells_to_ranges(
    cell_ids: Iterable[int], *, as_signed: bool = False,
) -> list[tuple[int, int]]:
    """Convert cell IDs to ``(range_min, range_max)`` pairs for SQL.

    Each S2 cell, regardless of level, has a contiguous range of leaf
    cell IDs that lie within it: ``[cell.range_min, cell.range_max]``.
    Pre-computing those ranges lets a SQL query test "is point's cell
    inside this region" with a simple ``WHERE leaf_cell_id BETWEEN min
    AND max`` (one comparison per cell in the cover, no spatial library
    needed at query time).

    Args:
        cell_ids: Cell IDs in either raw uint64 or signed int64 form.
        as_signed: Return two's-complement int64 bounds for signed BIGINT
            columns. The stored leaf IDs must use the same signed form.

    Returns:
        Inclusive uint64 bounds by default; these can exceed signed BIGINT.
        With as_signed=True, both bounds fit int64 and remain ordered.
        Each valid S2 cell belongs to one face, so its range cannot cross
        the sign boundary between faces 3 and 4. Across cells, signed
        ordering differs from unsigned ordering; do not mix the two forms.

    Raises:
        ImportError: If s2sphere is not installed.
        TypeError: If an input is a float or another non-integer type. A
            float cannot hold most cell IDs exactly.
        ValueError: If an input is not a valid S2 cell ID.
    """
    _require_s2()
    out = []
    for cid in cell_ids:
        if not isinstance(cid, str):
            try:
                operator.index(cid)
            except TypeError as exc:
                raise TypeError(
                    f"Expected an integer cell ID or token, got {type(cid).__name__}"
                ) from exc
        cell = _s2.CellId(s2_cell_id_to_uint64(cid))
        if not cell.is_valid():
            raise ValueError(f"Invalid S2 cell ID: {cid!r}")
        lo, hi = cell.range_min().id(), cell.range_max().id()
        if as_signed:
            lo, hi = s2_cell_id_to_int64(lo), s2_cell_id_to_int64(hi)
        out.append((lo, hi))
    return out


# ---------------------------------------------------------------------------
# Spatial join (lite point-in-polygon via S2 cell matching)
# ---------------------------------------------------------------------------

def s2_spatial_join(
    points_df: "pd.DataFrame",
    polygons_gdf,
    lat_col: str,
    lon_col: str,
    level: int = 12,
    polygon_id_col: Optional[str] = None,
) -> "pd.DataFrame":
    """Join points to polygons via S2 cell matching (approximate PiP).

    Same shape as :func:`h3_spatial_join`. Points and polygons sharing
    a cell are joined; polygons are decomposed into S2 cells via
    :func:`s2_index_polygon`. First-polygon-wins on overlap.

    Polygon GeoDataFrames with a known CRS are reprojected to EPSG:4326
    without changing the caller's frame. With no CRS, coordinates are assumed
    to be longitude/latitude degrees. Point latitude/longitude columns must
    already contain degrees.

    Raises:
        ValueError: If polygon CRS is missing and coordinates exceed +/-180
            longitude or +/-90 latitude; names this function and the value.
    """
    _require_s2()
    _validate_level(level)
    geometries = _geographic_geometries(
        polygons_gdf["geometry"], "EPSG:4326", "s2_spatial_join",
    )
    import pandas as pd  # local import; see TYPE_CHECKING note at top
    point_cells = s2_index_points(points_df, lat_col, lon_col, level, as_token=False)
    indexed = points_df.copy()
    indexed["_s2_index"] = point_cells

    cell_to_polygon: dict = {}
    polygon_attrs: dict = {}
    for (idx, row), geometry in zip(polygons_gdf.iterrows(), geometries):
        poly_id = row[polygon_id_col] if polygon_id_col else idx
        cells = s2_index_polygon(geometry, level)
        polygon_attrs[poly_id] = {
            col: row[col] for col in polygons_gdf.columns if col != "geometry"
        }
        for cid in cells:
            cell_to_polygon.setdefault(cid, poly_id)

    indexed["_poly_id"] = indexed["_s2_index"].map(cell_to_polygon)
    matched = indexed.dropna(subset=["_poly_id"]).copy()
    if matched.empty:
        for col in (c for c in polygons_gdf.columns if c != "geometry"):
            matched[col] = pd.Series(dtype="object")
        matched.drop(columns=["_s2_index", "_poly_id"], inplace=True)
        return matched

    poly_attr_df = pd.DataFrame.from_dict(polygon_attrs, orient="index")
    poly_attr_df.index.name = "_poly_id"
    poly_attr_df = poly_attr_df.reset_index()
    matched = matched.merge(poly_attr_df, on="_poly_id", how="left")
    matched.drop(columns=["_s2_index", "_poly_id"], inplace=True)
    return matched.reset_index(drop=True)


# ---------------------------------------------------------------------------
# Cell metadata
# ---------------------------------------------------------------------------

def s2_cell_to_boundary(cell_id) -> list[tuple[float, float]]:
    """Return the 4 vertex coordinates of a cell as ``(lat, lng)`` tuples.

    Accepts a uint64 cell ID, its signed int64 form, or a hex token string.
    """
    _require_s2()
    cid = _coerce_cell_id(cell_id)
    cell = _s2.Cell(cid)
    out = []
    for i in range(4):
        ll = _s2.LatLng.from_point(cell.get_vertex(i))
        out.append((ll.lat().degrees, ll.lng().degrees))
    return out


def s2_kring(cell_id, k: int = 1) -> list[int]:
    """Return cell IDs within k steps of *cell_id* on the same level.

    The k-ring is approximate for S2 (squares don't tile uniformly); we
    walk neighbors recursively. For an exact k-ring on a uniform grid use
    H3's ``grid_disk`` / ``k_ring`` directly.
    """
    _require_s2()
    if k < 0:
        raise ValueError(f"k must be >= 0, got {k}")
    cid = _coerce_cell_id(cell_id)
    seen = {cid.id()}
    frontier = {cid}
    for _ in range(k):
        next_frontier = set()
        for c in frontier:
            for n in c.get_all_neighbors(c.level()):
                if n.id() not in seen:
                    seen.add(n.id())
                    next_frontier.add(n)
        frontier = next_frontier
    return sorted(seen)


def s2_distance(a, b) -> int:
    """Edge-step distance between two S2 cells at the same level.

    Counts cell-boundary crossings via repeated neighbor expansion until
    *b* is reached. ``O(distance)``; use only for small radii. For large
    distances, switch to great-circle distance on the cell centers.
    """
    _require_s2()
    a_id = _coerce_cell_id(a)
    b_id = _coerce_cell_id(b)
    if a_id.level() != b_id.level():
        raise ValueError(
            f"s2_distance: a is at level {a_id.level()}, b is at level "
            f"{b_id.level()}; level must match."
        )
    if a_id == b_id:
        return 0
    target = b_id.id()
    seen = {a_id.id()}
    frontier = {a_id}
    for d in range(1, 1_000_000):  # generous upper bound
        next_frontier = set()
        for c in frontier:
            for n in c.get_all_neighbors(c.level()):
                if n.id() == target:
                    return d
                if n.id() not in seen:
                    seen.add(n.id())
                    next_frontier.add(n)
        frontier = next_frontier
        if not frontier:
            raise ValueError("s2_distance: cells appear disconnected")
    raise ValueError("s2_distance: exceeded search budget")


def s2_parent(cell_id, level: int) -> int:
    """Return the ancestor cell at *level* (must be ≤ current level)."""
    _require_s2()
    cid = _coerce_cell_id(cell_id)
    if level > cid.level():
        raise ValueError(
            f"s2_parent: target level {level} > current level {cid.level()}; "
            "use s2_children for refinement."
        )
    return cid.parent(level).id()


def s2_children(cell_id) -> list[int]:
    """Return the four immediate children of a cell.

    Raises if called on a leaf cell (level 30).
    """
    _require_s2()
    cid = _coerce_cell_id(cell_id)
    if cid.level() >= 30:
        raise ValueError("s2_children: cell is at leaf level (30); no children.")
    return [c.id() for c in cid.children()]


# ---------------------------------------------------------------------------
# ID format conversions
# ---------------------------------------------------------------------------

def s2_cell_id_to_uint64(cell_or_token: SupportsInt | str) -> int:
    """Return the raw uint64 form of a token, unsigned ID, or signed ID.

    Raw IDs can exceed signed BIGINT. This is the inverse of
    :func:`s2_cell_id_to_int64`: negative int64 values recover the exact
    original uint64 ID. Accepts integer-like types (Python int,
    numpy.int64, numpy.uint64); only token parsing requires s2sphere.

    Raises:
        TypeError: If the input is not an integer-like type or hex token
            string. Floats are rejected rather than truncated (#2019).
        ValueError: If the integer is outside the signed/unsigned 64-bit range.
        ImportError: If parsing a token without s2sphere installed.
    """
    if isinstance(cell_or_token, str):
        _require_s2()
        return _s2.CellId.from_token(cell_or_token).id()
    try:
        # operator.index() accepts integer-like types (int, numpy.int64,
        # numpy.uint64) but rejects float/str/Decimal, unlike int() which would
        # silently truncate a float. A float64 cannot represent most 64-bit cell
        # IDs exactly, so truncation returns a result for the wrong cell (#2019).
        value = operator.index(cell_or_token)
    except TypeError as exc:
        raise TypeError(
            f"Expected uint64/signed int64 cell id or hex token string, got "
            f"{type(cell_or_token).__name__}"
        ) from exc
    if not -(1 << 63) <= value < (1 << 64):
        raise ValueError(f"Cell ID is outside the signed/unsigned 64-bit range: {value}")
    return value + (1 << 64) if value < 0 else value


def s2_cell_id_to_int64(cell_or_token: SupportsInt | str) -> int:
    """Return a cell ID's signed two's-complement form for BIGINT storage.

    Accepts a raw uint64 ID, a signed int64 ID, or a hex token. Values
    at or above 2**63 map to negative integers by subtracting 2**64.
    Recover the exact original ID with :func:`s2_cell_id_to_uint64`.
    Integer inputs do not require s2sphere. Input errors are the same as
    for :func:`s2_cell_id_to_uint64`.

    Use ``s2_cells_to_ranges(..., as_signed=True)`` when querying signed
    IDs with SQL BETWEEN; unsigned bounds do not match negative IDs.
    """
    value = s2_cell_id_to_uint64(cell_or_token)
    return value - (1 << 64) if value >= (1 << 63) else value


def s2_uint64_to_cell_id(n: int):
    """Return an :class:`s2sphere.CellId` from a raw uint64 value.

    Raises:
        TypeError: If *n* is not an integer-like value. Floats are rejected
            rather than truncated (#2019), since a float64 cannot represent
            most 64-bit cell IDs exactly.
    """
    _require_s2()
    try:
        value = operator.index(n)
    except TypeError as exc:
        raise TypeError(
            f"s2_uint64_to_cell_id expected an integer cell id, got "
            f"{type(n).__name__}"
        ) from exc
    return _s2.CellId(value)


def s2_cell_id_to_token(cell_id) -> str:
    """Return the compact hex token form of a cell.

    Tokens are stable, JSON-safe, and 16 characters or fewer.
    """
    _require_s2()
    return _coerce_cell_id(cell_id).to_token()


def s2_token_to_cell_id(token: str) -> int:
    """Parse a hex token back to its raw uint64 cell ID."""
    _require_s2()
    return _s2.CellId.from_token(token).id()


# ---------------------------------------------------------------------------
# Bbox helpers
# ---------------------------------------------------------------------------

def s2_bbox_to_cells(
    min_lat: float, min_lon: float, max_lat: float, max_lon: float,
    *,
    max_level: int = 18,
    max_cells: int = 64,
) -> list[int]:
    """Cover an axis-aligned bounding box with at most *max_cells* cells.

    Convenience wrapper around :func:`s2_region_cover` for the common
    case of a map-viewport query. Returns uint64 cell IDs at varying
    levels.
    """
    _require_s2()
    _validate_level(max_level)
    if max_cells < 1:
        raise ValueError(f"max_cells must be >= 1, got {max_cells}")
    coverer = _s2.RegionCoverer()
    coverer.min_level = 0
    coverer.max_level = max_level
    coverer.max_cells = max_cells
    rect = _s2.LatLngRect(
        _s2.LatLng.from_degrees(min_lat, min_lon),
        _s2.LatLng.from_degrees(max_lat, max_lon),
    )
    return [c.id() for c in coverer.get_covering(rect)]


# ---------------------------------------------------------------------------
# Helpers (private)
# ---------------------------------------------------------------------------

def _validate_level(level: int) -> None:
    if not 0 <= level <= 30:
        raise ValueError(f"S2 level must be 0-30, got {level}")


def _coerce_cell_id(value):
    """Accept int, str token, or :class:`CellId`; return CellId.

    Accepts any integer-like type (int, numpy.int64, numpy.uint64, etc.)
    via the ``__int__`` protocol — pandas-derived cell IDs come back as
    numpy types which would otherwise fail an ``isinstance(value, int)``
    check.
    """
    if isinstance(value, _s2.CellId):
        return value
    if isinstance(value, str):
        return _s2.CellId.from_token(value)
    # Try integer-like (covers Python int, numpy.int64, numpy.uint64). An
    # out-of-range integer keeps its ValueError from s2_cell_id_to_uint64.
    try:
        return _s2.CellId(s2_cell_id_to_uint64(value))
    except TypeError as exc:
        raise TypeError(
            f"Expected CellId, uint64/signed int64, or token string, got "
            f"{type(value).__name__}"
        ) from exc


_POLYGON_TYPES = ("Polygon", "MultiPolygon")


def _coerce_polygon(geometry):
    """Convert input to a shapely Polygon / MultiPolygon.

    Rejects Point / LineString / GeometryCollection — they have ``.bounds``
    and ``.contains`` so a duck-typed check would let them through, but
    a Point's bbox is degenerate and ``s2_index_polygon`` would silently
    return the wrong cells.
    """
    try:
        from shapely.geometry import shape, mapping  # noqa: F401
    except ImportError as exc:
        raise ImportError(
            "shapely is required for S2 polygon coverage. Install with: "
            "pip install 'siege-utilities[geo]' or pip install 'shapely>=2.0'."
        ) from exc

    # Convert to a shapely object first.
    if isinstance(geometry, dict):
        from shapely.geometry import shape
        candidate = shape(geometry)
    elif hasattr(geometry, "__geo_interface__"):
        from shapely.geometry import shape
        candidate = shape(geometry.__geo_interface__)
    elif hasattr(geometry, "geom_type") and hasattr(geometry, "bounds"):
        candidate = geometry  # already a shapely shape
    else:
        raise TypeError(
            f"Cannot coerce {type(geometry).__name__} to a polygon. "
            "Provide a shapely shape or a GeoJSON dict."
        )

    # Now enforce the polygon type — duck typing is too permissive here.
    geom_type = getattr(candidate, "geom_type", None)
    if geom_type not in _POLYGON_TYPES:
        raise TypeError(
            f"S2 polygon coverage requires a Polygon or MultiPolygon, got "
            f"{geom_type!r}. Convert points/lines via .buffer(...) first if "
            "you want a non-zero-area region."
        )
    return candidate


# A fixed-level cover is enumerated cell-by-cell; refuse a bbox that would
# need more than this many cells rather than running for minutes / OOMing on
# an antimeridian-spanning bbox (#1481).
_MAX_FIXED_LEVEL_CELLS = 1_000_000


def _iter_polygon_parts(poly):
    """Yield each constituent Polygon of a Polygon / MultiPolygon.

    Covering each part's own bounding box (rather than one bbox over the whole
    geometry) is what keeps an antimeridian-split MultiPolygon — e.g. TIGER
    Alaska, whose Aleutian parts sit on both sides of 180 deg — from covering
    the entire -180..180 latitude band (#1481).
    """
    if getattr(poly, "geom_type", None) == "MultiPolygon":
        yield from poly.geoms
    else:
        yield poly


def _bbox_level_cell_estimate(bounds, level: int) -> float:
    """Approximate the number of level-*level* S2 cells spanning *bounds*.

    Uses the spherical-rectangle area (``R^2 * |sin(lat2)-sin(lat1)| *
    |lng2-lng1|``) over the average level cell area. Only an estimate — used
    to reject unbounded fixed-level enumeration, not to size the cover.
    """
    minx, miny, maxx, maxy = bounds
    lat1, lat2 = math.radians(miny), math.radians(maxy)
    dlng = math.radians(abs(maxx - minx))
    area_km2 = (_EARTH_RADIUS_KM ** 2) * abs(math.sin(lat2) - math.sin(lat1)) * dlng
    cell_area = S2_LEVEL_AREA_KM2.get(level) or S2_LEVEL_AREA_KM2[30]
    return area_km2 / cell_area


def _expand_to_level(cell_id, target_level: int) -> Iterable[int]:
    """Walk children until reaching *target_level*; yields uint64 IDs."""
    if cell_id.level() == target_level:
        yield cell_id.id()
        return
    if cell_id.level() > target_level:
        # Caller asked for a coarser cell than the input; just yield
        # the parent at target_level.
        yield cell_id.parent(target_level).id()
        return
    stack = [cell_id]
    while stack:
        c = stack.pop()
        if c.level() == target_level:
            yield c.id()
        else:
            stack.extend(c.children())
