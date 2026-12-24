"""
Areal interpolation using PySAL's Tobler library.

Provides functions to transfer attribute data between non-coincident
geographic boundaries using area-weighted methods.

Two types of variables are handled:
- **Extensive** (e.g., population, housing units): totals that should be
  split proportionally when a source polygon overlaps multiple targets.
- **Intensive** (e.g., median income, poverty rate): rates/densities that
  should be area-weighted averaged across overlapping sources.

Backend dispatch (in priority order):
1. **tobler** — PySAL's area_interpolate (requires geopandas + tobler)
2. **duckdb** — DuckDB spatial extension (ST_Intersection / ST_Area)
3. **shapely** — Pure Shapely STRtree + intersection (always available)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Optional

import numpy as np

try:
    import geopandas as gpd
    _GEOPANDAS_AVAILABLE = True
except ImportError:
    gpd = None
    _GEOPANDAS_AVAILABLE = False

try:
    from shapely import STRtree
    _SHAPELY_AVAILABLE = True
except ImportError:
    _SHAPELY_AVAILABLE = False

try:
    import duckdb as _duckdb
    _DUCKDB_AVAILABLE = True
except ImportError:
    _DUCKDB_AVAILABLE = False

try:
    from tobler.area_weighted import area_interpolate as _tobler_area_interpolate
    _TOBLER_AVAILABLE = True
except ImportError:
    _TOBLER_AVAILABLE = False

from siege_utilities.geo.crs import reproject_if_needed
from siege_utilities.core._http import redact_secrets

__all__ = [
    'ArealInterpolationResult',
    'compute_area_weights',
    'interpolate_areal',
    'interpolate_extensive',
    'interpolate_intensive',
]

log = logging.getLogger(__name__)

# Default equal-area CRS for measuring source and overlap areas (World Mollweide).
_DEFAULT_AREA_CRS = "ESRI:54009"

# Densification resolution policy (#2188, #1952 item 1)
# ------------------------------------------------------
# Max edge length (degrees of arc) for densifying polygon boundaries in
# EPSG:4326 before reprojecting to the equal-area CRS (see ``_to_area_crs``).
#
# Policy: the default is a FIXED, adequately-converged resolution, not a tuning
# knob. 0.05 deg bounds the projection chord error well under the areal tests'
# tolerance with margin -- 0.1 deg already conserves an extensive total to
# 1.0000 on PROJ 9.8, and 0.05 vs 0.01 are indistinguishable to ~1e-4 relative
# on the allocation and ~1e-5 on an intensive average -- while keeping the added
# vertex count modest. Extensive totals conserve exactly at every resolution;
# refining the resolution only sharpens how an extensive total is split and how
# an intensive average is weighted, and both converge (see
# tests/test_1952_densification_convergence.py). Zero-area pair support is
# decided in the working CRS (``_supported_pairs``), so it is independent of
# this resolution: a touch-only pair contributes nothing at any value.
# Callers may override ``densify_degrees`` per call; ``<= 0`` disables it.
_DEFAULT_DENSIFY_DEGREES = 0.05


def _to_area_crs(
    gdf: gpd.GeoDataFrame,
    area_crs: str,
    *,
    densify_degrees: float = _DEFAULT_DENSIFY_DEGREES,
) -> gpd.GeoDataFrame:
    """Reproject *gdf* to ``area_crs`` after densifying its edges in lon/lat.

    A polygon with long straight lon/lat edges (e.g. a multi-degree Census
    boundary) loses area when reprojected to an equal-area CRS: each straight
    edge is a chord of the curved meridian/parallel the projection maps it to,
    and the chord-vs-curve error grows with edge length and latitude. Two
    frames whose edges are subdivided differently -- a tall source band and the
    shorter target bands that exactly tile it -- then fail to nest after
    reprojection, so their intersection drops area and an extensive total
    under-conserves. The effect is latent on the pinned stack and severe on
    PROJ >= 9.8, where a tiling split leaked ~40% of its mass (#2188).

    Densifying every edge to at most ``densify_degrees`` of arc in EPSG:4326
    before the projection makes each sub-segment's chord hug the curve, so area
    and overlap are conserved regardless of the PROJ version. The densified
    vertices are added only for the area/overlap math; the caller keeps its own
    output geometry. ``densify_degrees <= 0`` disables densification.
    """
    if densify_degrees and densify_degrees > 0:
        geographic = gdf.to_crs("EPSG:4326")
        densified = geographic.copy()
        densified["geometry"] = geographic.geometry.segmentize(densify_degrees)
        return densified.to_crs(area_crs)
    return gdf.to_crs(area_crs)


def _validate_area_crs(area_crs: Any) -> str:
    """Return ``area_crs`` as an authority string, rejecting non-projected CRSs.

    Geographic CRSs would measure areas in degrees, and geocentric or other
    non-projected CRSs have no planar coordinates to measure at all. Projected
    CRSs that are not equal-area are accepted (the property is not checked).
    """
    from pyproj import CRS
    from pyproj.exceptions import CRSError

    try:
        parsed = CRS.from_user_input(area_crs)
    except CRSError as exc:
        raise ValueError(f"area_crs {area_crs!r} is not a valid CRS: {redact_secrets(str(exc))}") from exc
    if parsed.is_geographic:
        raise ValueError(
            f"area_crs must be a projected equal-area CRS; {area_crs!r} is geographic "
            "and would measure areas in degrees."
        )
    if not parsed.is_projected:
        kind = "geocentric" if parsed.is_geocentric else parsed.type_name
        raise ValueError(
            f"area_crs must be a projected equal-area CRS; {area_crs!r} is not projected "
            f"({kind}) and has no planar coordinates to measure areas in."
        )
    return parsed.to_string()


@dataclass
class ArealInterpolationResult:
    """Result of an areal interpolation operation.

    Attributes:
        data: GeoDataFrame with interpolated values in target geometries.
        extensive_variables: List of extensive variables interpolated.
        intensive_variables: List of intensive variables interpolated.
        source_crs: CRS of the source data.
        target_crs: CRS of the target data.
        n_source: Number of source polygons.
        n_target: Number of target polygons.
        warnings: Any warnings generated during interpolation.
        backend: Selected backend (not invoked when there is no overlap).
        area_crs: CRS in which source and overlap areas were measured.
    """

    data: gpd.GeoDataFrame
    extensive_variables: list[str] = field(default_factory=list)
    intensive_variables: list[str] = field(default_factory=list)
    source_crs: Optional[str] = None
    target_crs: Optional[str] = None
    n_source: int = 0
    n_target: int = 0
    warnings: list[str] = field(default_factory=list)
    backend: str = ""
    area_crs: Optional[str] = None


def _ensure_common_crs(
    source: gpd.GeoDataFrame,
    target: gpd.GeoDataFrame,
) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame, list[str]]:
    """Ensure both GeoDataFrames share the same CRS, reprojecting if needed."""
    warnings = []

    if source.crs is None:
        raise ValueError(
            "source GeoDataFrame has no CRS. Set one with .set_crs() before interpolation."
        )
    if target.crs is None:
        raise ValueError(
            "target GeoDataFrame has no CRS. Set one with .set_crs() before interpolation."
        )

    if source.crs != target.crs:
        warnings.append(
            f"CRS mismatch: source={source.crs}, target={target.crs}. "
            f"Reprojecting source to target CRS."
        )
        source = source.to_crs(target.crs)

    return source, target, warnings


# ---------------------------------------------------------------------------
# Backend: tobler (geopandas + PySAL)
# ---------------------------------------------------------------------------

def _interpolate_tobler(
    source: gpd.GeoDataFrame,
    target: gpd.GeoDataFrame,
    extensive_variables: list[str],
    intensive_variables: list[str],
    allocate_total: bool,
    n_jobs: int,
    area_crs: str = _DEFAULT_AREA_CRS,
    densify_degrees: float = _DEFAULT_DENSIFY_DEGREES,
) -> gpd.GeoDataFrame:
    from scipy.sparse import coo_matrix

    # Tobler measures areas in the frames' own CRS; give it equal-area frames.
    # Rows keep their order, and values are assigned back to the target by
    # position, so the output geometry and CRS are unaffected. Densify edges
    # before the projection so area/overlap conserve on any PROJ (#2188).
    source_ea = _to_area_crs(source, area_crs, densify_degrees=densify_degrees)
    target_ea = _to_area_crs(target, area_crs, densify_degrees=densify_degrees)
    # Tobler's own table would hold every pair that intersects in area_crs,
    # including the sliver of a pair that only touches in the working CRS, and
    # allocate_total divides each source by its row sum, so even a tiny sliver
    # can receive the whole source. Pass the same source-by-target table tobler
    # builds (float32 areas of the projected intersections), restricted to the
    # pairs that overlap in the working CRS. With a precomputed table tobler
    # does not build one, so n_jobs has no effect here.
    src_pos, tgt_pos = _supported_pairs(source, target)
    areas = source_ea.geometry.values[src_pos].intersection(
        target_ea.geometry.values[tgt_pos]
    ).area
    table = coo_matrix(
        (areas, (src_pos, tgt_pos)),
        shape=(len(source_ea), len(target_ea)),
        dtype=np.float32,
    ).tocsr()
    result_gdf = _tobler_area_interpolate(
        source_df=source_ea,
        target_df=target_ea,
        extensive_variables=extensive_variables or None,
        intensive_variables=intensive_variables or None,
        table=table,
        allocate_total=allocate_total,
        n_jobs=n_jobs,
    )
    return result_gdf


# ---------------------------------------------------------------------------
# Backend: DuckDB spatial
# ---------------------------------------------------------------------------

def _interpolate_duckdb(
    source: gpd.GeoDataFrame,
    target: gpd.GeoDataFrame,
    extensive_variables: list[str],
    intensive_variables: list[str],
    area_crs: str = _DEFAULT_AREA_CRS,
    densify_degrees: float = _DEFAULT_DENSIFY_DEGREES,
) -> gpd.GeoDataFrame:
    """Area-weighted interpolation via DuckDB spatial SQL in an equal-area CRS."""
    import pandas as pd

    # Project only the geometries used for area math; retain target geometry
    # and attributes in the returned frame, as in compute_area_weights. Densify
    # edges before the projection so area/overlap conserve on any PROJ (#2188).
    source_ea = _to_area_crs(source, area_crs, densify_degrees=densify_degrees)
    target_ea = _to_area_crs(target, area_crs, densify_degrees=densify_degrees)

    con = _duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial;")

    src_df = pd.DataFrame(source.drop(columns="geometry"))
    src_df["_geom_wkb"] = source_ea.geometry.apply(lambda g: g.wkb_hex)
    src_df["_src_idx"] = range(len(src_df))

    tgt_df = pd.DataFrame(target.drop(columns="geometry"))
    tgt_df["_geom_wkb"] = target_ea.geometry.apply(lambda g: g.wkb_hex)
    tgt_df["_tgt_idx"] = range(len(tgt_df))

    # Only pairs that overlap in the working CRS are measured (see
    # _supported_pairs); a projected sliver of a touching pair is ignored.
    src_pos, tgt_pos = _supported_pairs(source, target)
    pair_df = pd.DataFrame({"_src_idx": src_pos.astype(np.int64), "_tgt_idx": tgt_pos.astype(np.int64)})

    con.register("source_tbl", src_df)
    con.register("target_tbl", tgt_df)
    con.register("pair_tbl", pair_df)

    overlap_sql = """
        SELECT
            s._src_idx,
            t._tgt_idx,
            ST_Area(ST_Intersection(
                ST_GeomFromWKB(UNHEX(s._geom_wkb)),
                ST_GeomFromWKB(UNHEX(t._geom_wkb))
            )) AS overlap_area,
            ST_Area(ST_GeomFromWKB(UNHEX(s._geom_wkb))) AS src_area,
            ST_Area(ST_GeomFromWKB(UNHEX(t._geom_wkb))) AS tgt_area
        FROM pair_tbl p
        JOIN source_tbl s ON s._src_idx = p._src_idx
        JOIN target_tbl t ON t._tgt_idx = p._tgt_idx
        WHERE ST_Area(ST_Intersection(
            ST_GeomFromWKB(UNHEX(s._geom_wkb)),
            ST_GeomFromWKB(UNHEX(t._geom_wkb))
        )) > 0
    """
    overlaps = con.execute(overlap_sql).fetchdf()
    con.close()

    if overlaps.empty:
        log.warning("No intersections found between source and target (DuckDB).")
        result_df = target.copy()
        for v in extensive_variables + intensive_variables:
            result_df[v] = 0.0
        return result_df

    overlaps["src_fraction"] = overlaps["overlap_area"] / overlaps["src_area"]
    overlaps["tgt_fraction"] = overlaps["overlap_area"] / overlaps["tgt_area"]

    result_df = target.copy()

    for var in extensive_variables:
        src_vals = source[var].values
        weighted = overlaps.copy()
        weighted["contribution"] = src_vals[weighted["_src_idx"].values] * weighted["src_fraction"]
        result_df[var] = weighted.groupby("_tgt_idx")["contribution"].sum().reindex(
            range(len(target)), fill_value=0.0
        ).values

    for var in intensive_variables:
        src_vals = source[var].values
        weighted = overlaps.copy()
        weighted["weighted_val"] = src_vals[weighted["_src_idx"].values] * weighted["overlap_area"]
        tgt_total_overlap = weighted.groupby("_tgt_idx")["overlap_area"].sum()
        tgt_weighted_sum = weighted.groupby("_tgt_idx")["weighted_val"].sum()
        with np.errstate(divide="ignore", invalid="ignore"):
            avg = (tgt_weighted_sum / tgt_total_overlap).fillna(0.0)
        result_df[var] = avg.reindex(range(len(target)), fill_value=0.0).values

    return result_df


# ---------------------------------------------------------------------------
# Backend: pure Shapely (STRtree)
# ---------------------------------------------------------------------------

def _interpolate_shapely(
    source: gpd.GeoDataFrame,
    target: gpd.GeoDataFrame,
    extensive_variables: list[str],
    intensive_variables: list[str],
    area_crs: str = _DEFAULT_AREA_CRS,
    densify_degrees: float = _DEFAULT_DENSIFY_DEGREES,
) -> gpd.GeoDataFrame:
    """Area-weighted interpolation via Shapely STRtree (no GDAL, no DuckDB)."""
    # Which pairs overlap is decided in the working CRS; how much they overlap
    # is measured in area_crs, the same equal-area measure as the source areas,
    # regardless of the common working CRS or the requested output CRS. Edges
    # are densified before the projection so area/overlap conserve on any PROJ
    # (#2188).
    src_pos, tgt_pos = _supported_pairs(source, target)
    src_geoms = _to_area_crs(source, area_crs, densify_degrees=densify_degrees).geometry.values
    tgt_geoms = _to_area_crs(target, area_crs, densify_degrees=densify_degrees).geometry.values

    src_areas = np.array([g.area for g in src_geoms])
    n_tgt = len(tgt_geoms)

    ext_results = {v: np.zeros(n_tgt) for v in extensive_variables}
    int_weighted_sums = {v: np.zeros(n_tgt) for v in intensive_variables}
    int_total_overlaps = np.zeros(n_tgt)

    for src_i, tgt_i in zip(src_pos, tgt_pos):
        ov_area = tgt_geoms[tgt_i].intersection(src_geoms[src_i]).area
        if ov_area <= 0:
            continue

        src_frac = ov_area / src_areas[src_i] if src_areas[src_i] > 0 else 0.0

        for var in extensive_variables:
            ext_results[var][tgt_i] += source[var].iat[src_i] * src_frac

        for var in intensive_variables:
            int_weighted_sums[var][tgt_i] += source[var].iat[src_i] * ov_area
        int_total_overlaps[tgt_i] += ov_area

    result_df = target.copy()
    for var in extensive_variables:
        result_df[var] = ext_results[var]
    for var in intensive_variables:
        with np.errstate(divide="ignore", invalid="ignore"):
            result_df[var] = np.where(
                int_total_overlaps > 0,
                int_weighted_sums[var] / int_total_overlaps,
                0.0,
            )

    return result_df


# ---------------------------------------------------------------------------
# Pair and per-target overlap support
# ---------------------------------------------------------------------------

def _supported_pairs(
    sources: gpd.GeoDataFrame,
    target: gpd.GeoDataFrame,
) -> tuple[np.ndarray, np.ndarray]:
    """Positions ``(source, target)`` of every pair with positive-area overlap.

    Decided in the frames' common working CRS, where an edge shared by a source
    and a target coincides exactly, so a pair that only touches is never
    supported. Areas are measured later in ``area_crs``, but only for these
    pairs: projecting vertices alone can turn a shared edge into a thin sliver,
    and a sliver must not contribute mass, a rate weight, or (for tobler's
    ``allocate_total``) a share of a source's denominator. Pairs are listed
    target by target, in spatial-index candidate order.

    Performance (#1952 item 3). Building this support table adds working-CRS
    intersections per call, profiled at ~8% of a DuckDB interpolation and ~19%
    of a pure-Shapely one on a representative 400-source x 400-target workload
    (1521 supported pairs, best of 3 runs) -- a non-dominant share on a non-hot
    path. Two tempting optimisations were therefore profiled and deliberately
    NOT adopted, recorded here so they are not re-litigated: (1) reusing the
    pair list across calls -- the common repeated pattern (``multi_assign``)
    uses a different target per layer, so a cross-call cache rarely hits, and a
    geometry-keyed cache carries identity/mutation invalidation risk for a
    situational gain; (2) parallel support-table construction -- unjustified by
    a non-dominant share (and with a precomputed table tobler's ``n_jobs`` has
    no effect, see ``_interpolate_tobler``). If a concrete
    repeated-identical-call hotspot later surfaces with real evidence, add a
    narrowly-scoped opt-in cache for that path then, not speculatively here.
    """
    src_pos: list[int] = []
    tgt_pos: list[int] = []
    src_geoms = sources.geometry.to_numpy()
    tgt_geoms = target.geometry.to_numpy()
    tree = STRtree(src_geoms) if _SHAPELY_AVAILABLE and len(src_geoms) else None

    for ti, tgeom in enumerate(tgt_geoms):
        if tgeom is None or tgeom.is_empty:
            continue
        # Without an STRtree, test every source (geopandas guarantees shapely,
        # so this fallback is defensive rather than expected).
        candidates = tree.query(tgeom) if tree is not None else range(len(src_geoms))
        for si in candidates:
            sgeom = src_geoms[si]
            if sgeom is None or sgeom.is_empty:
                continue
            if tgeom.intersects(sgeom) and tgeom.intersection(sgeom).area > 0:
                src_pos.append(int(si))
                tgt_pos.append(ti)
    return np.asarray(src_pos, dtype=np.intp), np.asarray(tgt_pos, dtype=np.intp)


def _targets_with_valid_overlap(
    sources: gpd.GeoDataFrame,
    target: gpd.GeoDataFrame,
) -> np.ndarray:
    """Boolean array, one entry per target row, True where the target shares a
    positive-area intersection with at least one of *sources*.

    Used to distinguish "a valid source actually contributes to this target"
    (keep the interpolated value) from "no valid source overlaps this target"
    (the value is undefined -> NaN, not the backend's fabricated 0.0). Boundary
    touches (zero-area intersection) do not count as a contribution. Uses the
    same pair test as the backends (``_supported_pairs``).
    """
    mask = np.zeros(len(target), dtype=bool)
    _, tgt_pos = _supported_pairs(sources, target)
    mask[tgt_pos] = True
    return mask


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def _select_backend(
    extensive_variables: list[str],
    intensive_variables: list[str],
) -> str:
    """Select the best available backend."""
    if _TOBLER_AVAILABLE and _GEOPANDAS_AVAILABLE:
        return "tobler"
    if _DUCKDB_AVAILABLE and _GEOPANDAS_AVAILABLE:
        return "duckdb"
    if _SHAPELY_AVAILABLE and _GEOPANDAS_AVAILABLE:
        return "shapely"
    raise ImportError(
        "Areal interpolation requires at least shapely + geopandas. "
        "Install with: pip install geopandas shapely"
    )


def interpolate_areal(
    source_gdf: gpd.GeoDataFrame,
    target_gdf: gpd.GeoDataFrame,
    extensive_variables: Optional[list[str]] = None,
    intensive_variables: Optional[list[str]] = None,
    allocate_total: bool = True,
    n_jobs: int = 1,
    *,
    crs: str | None = None,
    area_crs: str = _DEFAULT_AREA_CRS,
    densify_degrees: float = _DEFAULT_DENSIFY_DEGREES,
) -> ArealInterpolationResult:
    """Transfer attribute data between non-coincident geographies.

    Uses area-weighted interpolation to redistribute values from source
    polygons to target polygons based on the area of intersection.
    Every backend (tobler, DuckDB, Shapely) measures source and overlap areas
    in ``area_crs`` (default World Mollweide, ``ESRI:54009``), independently of
    the input and output CRSs; the CRS used is recorded in
    ``ArealInterpolationResult.area_crs``.

    Backend dispatch (in priority order):
    1. tobler (PySAL) — when tobler + geopandas are installed
    2. DuckDB spatial — when duckdb is installed (no GDAL needed)
    3. pure Shapely — STRtree + intersection (always available with geopandas)

    Args:
        source_gdf: Source GeoDataFrame with attribute columns.
        target_gdf: Target GeoDataFrame defining output geometries.
        extensive_variables: Columns containing totals (population, etc.).
            These are split proportionally by area overlap. A missing source
            value propagates NaN to every target sharing positive overlap area.
            Targets without positive overlap receive zero allocation.
        intensive_variables: Columns containing rates/densities.
            These are area-weighted averaged over non-missing sources. Targets
            with no positive overlap area from valid sources receive NaN.
        allocate_total: If True, allocate 100% of each source across the
            targets it overlaps (only applies to tobler backend). Only pairs
            with positive-area overlap in the working CRS count, so a target
            that merely touches a source never receives a share of it.
        n_jobs: Accepted for compatibility; no longer has an effect. It used to
            parallelize tobler's area-table construction, but the table is
            now built here, restricted to pairs that overlap in the working
            CRS, and passed to tobler.
        crs: Output CRS for the result GeoDataFrame (default: source CRS).
        area_crs: Projected equal-area CRS in which areas are measured
            (default ``"ESRI:54009"``, World Mollweide). A CRS that is not
            projected (geographic, or geocentric such as ``EPSG:4978``) is
            rejected; a projected CRS is not otherwise checked for the
            equal-area property, so choose an equal-area projection.
        densify_degrees: Max edge length (degrees of arc) for densifying
            boundaries in EPSG:4326 before reprojecting to ``area_crs``
            (default ``0.05``). This makes overlap areas conserve independently
            of the PROJ version: without it, long straight lon/lat edges become
            coarse chords of curved meridians/parallels and a tiling split can
            under-conserve its total on PROJ >= 9.8 (#2188). Set ``0`` to
            disable (e.g. for already-fine or non-geographic inputs where the
            extra vertices are pure overhead).

    Returns:
        ArealInterpolationResult with interpolated GeoDataFrame in *crs*,
        or the original source CRS when *crs* is omitted.
        Target columns and row order are preserved; requested variables are
        floats that replace same-named target columns or are appended in
        extensive/intensive order.
        Positive-area overlap is decided per source-target pair in the common
        working CRS, before areas are measured in ``area_crs``, and only those
        pairs contribute on every backend. A pair that only touches along an
        edge contributes nothing, even if projecting it to ``area_crs`` leaves a
        thin sliver. A target with no overlapping pair is not sent to the
        backend and gets zero extensive and NaN intensive values, whatever the
        other targets in the call; an empty source or no overlap at all skips
        backend execution.

    Raises:
        ImportError: If no suitable backend is available.
        ValueError: If no variables are specified, columns are missing, the
            target GeoDataFrame is empty, or ``area_crs`` is invalid or not a
            projected CRS.
    """
    area_crs = _validate_area_crs(area_crs)
    extensive_variables = extensive_variables or []
    intensive_variables = intensive_variables or []

    if not extensive_variables and not intensive_variables:
        raise ValueError(
            "At least one extensive or intensive variable must be specified."
        )

    missing = [
        v for v in extensive_variables + intensive_variables
        if v not in source_gdf.columns
    ]
    if missing:
        raise ValueError(f"Variables not found in source: {missing}")

    if target_gdf.empty:
        raise ValueError("target GeoDataFrame is empty; provide at least one target polygon")

    source, target, warnings = _ensure_common_crs(source_gdf, target_gdf)

    backend = _select_backend(extensive_variables, intensive_variables)
    log.info(
        "Interpolating %d extensive + %d intensive variables "
        "from %d source to %d target polygons (backend=%s)",
        len(extensive_variables), len(intensive_variables),
        len(source), len(target), backend,
    )

    def _dispatch(src, tgt, ext_vars, int_vars):
        if backend == "tobler":
            return _interpolate_tobler(
                src, tgt, ext_vars, int_vars, allocate_total, n_jobs, area_crs,
                densify_degrees=densify_degrees,
            )
        if backend == "duckdb":
            return _interpolate_duckdb(
                src, tgt, ext_vars, int_vars, area_crs,
                densify_degrees=densify_degrees,
            )
        return _interpolate_shapely(
            src, tgt, ext_vars, int_vars, area_crs,
            densify_degrees=densify_degrees,
        )

    def _run_backend(src, tgt, ext_vars, int_vars):
        # Overlap is decided per pair in the working CRS, where shared edges
        # coincide exactly (_supported_pairs); every backend measures only those
        # pairs. Targets with no overlapping pair (including boundary-only
        # touches) get zero mass and an undefined rate without dispatch, so the
        # result does not depend on which other targets share the call. Empty
        # frames are also kept away from DuckDB, which cannot register them
        # after conversion to WKB.
        has_overlap = _targets_with_valid_overlap(src, tgt)
        result = tgt.copy()
        ext_values = {v: np.zeros(len(tgt)) for v in ext_vars}
        int_values = {v: np.full(len(tgt), np.nan) for v in int_vars}
        if has_overlap.any():
            # Backends return one row per target, in target order.
            dispatched = _dispatch(src, tgt[has_overlap], ext_vars, int_vars)
            for v in ext_vars:
                ext_values[v][has_overlap] = dispatched[v].to_numpy(dtype=float)
            for v in int_vars:
                int_values[v][has_overlap] = dispatched[v].to_numpy(dtype=float)
        for v, vals in {**ext_values, **int_values}.items():
            result[v] = vals
        return result

    # An intensive variable whose source values contain NaN must be computed on
    # the valid-source subset so the NaN source's area is excluded from BOTH
    # numerator and denominator. Otherwise the backend (tobler 0.13 in
    # particular) substitutes 0 for the missing value while KEEPING its area in
    # the denominator, diluting the rate ([0.2, NaN] -> 0.1 instead of 0.2).
    # This mirrors the crosswalk path's per-variable valid-area denominator so
    # align() yields 0.2 for [0.2, NaN] through either path.
    nan_intensive = [v for v in intensive_variables if source[v].isna().any()]
    clean_intensive = [v for v in intensive_variables if v not in nan_intensive]

    if extensive_variables or clean_intensive:
        result_gdf = _run_backend(
            source, target, extensive_variables, clean_intensive,
        )
    else:
        # Only NaN-bearing intensive variables requested; seed from the target
        # geometries and fill each variable from its valid-source subset below.
        result_gdf = target.copy()

    # Extensive values represent mass: a missing contributor makes the target
    # total unknown. Tobler replaces NaN with zero and DuckDB's pandas sum
    # skips NaN, so restore missingness per variable using actual overlap area.
    for v in extensive_variables:
        missing_sources = source[source[v].isna()]
        if not missing_sources.empty:
            has_missing = _targets_with_valid_overlap(missing_sources, target)
            vals = result_gdf[v].to_numpy(dtype=float, copy=True)
            vals[has_missing] = np.nan
            result_gdf[v] = vals

    # A real zero rate remains zero. Only absence of positive-area coverage
    # makes a clean intensive result undefined (including boundary touches).
    if clean_intensive:
        has_overlap = _targets_with_valid_overlap(source, target)
        for v in clean_intensive:
            vals = result_gdf[v].to_numpy(dtype=float, copy=True)
            vals[~has_overlap] = np.nan
            result_gdf[v] = vals

    for v in nan_intensive:
        valid = source[source[v].notna()]
        if valid.empty:
            # No source carries a value for this variable -> undefined rate.
            result_gdf[v] = np.nan
            continue
        sub = _run_backend(
            valid.reset_index(drop=True), target, [], [v],
        )
        # Both frames are one row per target in target order; assign by position.
        vals = sub[v].to_numpy(dtype=float, copy=True)
        # A target whose only overlapping source has a NaN value for this
        # variable has ZERO valid contributors -- the backend fabricates 0.0
        # for it (tobler fills, duckdb/shapely default to 0). That 0 is wrong:
        # the rate is UNDEFINED, not zero. Mask per target so a disjoint source
        # carrying a real value cannot leak a 0 into an unrelated target.
        has_valid = _targets_with_valid_overlap(valid, target)
        vals[~has_valid] = np.nan
        result_gdf[v] = vals

    # Tobler returns only variables + geometry; the other backends preserve
    # target attributes. Keep the public schema stable across backends, empty
    # sources, and per-variable NaN subsets, assigning values by target position.
    output = target.copy()
    for v in extensive_variables + intensive_variables:
        output[v] = result_gdf[v].to_numpy(dtype=float, copy=True)
    result_gdf = reproject_if_needed(output, crs if crs is not None else source_gdf.crs)

    return ArealInterpolationResult(
        data=result_gdf,
        extensive_variables=extensive_variables,
        intensive_variables=intensive_variables,
        source_crs=str(source_gdf.crs),
        target_crs=str(target.crs),
        n_source=len(source),
        n_target=len(target),
        warnings=warnings,
        backend=backend,
        area_crs=area_crs,
    )


def interpolate_extensive(
    source_gdf: gpd.GeoDataFrame,
    target_gdf: gpd.GeoDataFrame,
    variables: list[str],
    allocate_total: bool = True,
    n_jobs: int = 1,
    *,
    crs: str | None = None,
    area_crs: str = _DEFAULT_AREA_CRS,
    densify_degrees: float = _DEFAULT_DENSIFY_DEGREES,
) -> ArealInterpolationResult:
    """Interpolate extensive (total/count) variables between geographies."""
    return interpolate_areal(
        source_gdf=source_gdf,
        target_gdf=target_gdf,
        extensive_variables=variables,
        allocate_total=allocate_total,
        n_jobs=n_jobs,
        crs=crs,
        area_crs=area_crs,
        densify_degrees=densify_degrees,
    )


def interpolate_intensive(
    source_gdf: gpd.GeoDataFrame,
    target_gdf: gpd.GeoDataFrame,
    variables: list[str],
    allocate_total: bool = True,
    n_jobs: int = 1,
    *,
    crs: str | None = None,
    area_crs: str = _DEFAULT_AREA_CRS,
    densify_degrees: float = _DEFAULT_DENSIFY_DEGREES,
) -> ArealInterpolationResult:
    """Interpolate intensive (rate/density) variables between geographies."""
    return interpolate_areal(
        source_gdf=source_gdf,
        target_gdf=target_gdf,
        intensive_variables=variables,
        allocate_total=allocate_total,
        n_jobs=n_jobs,
        crs=crs,
        area_crs=area_crs,
        densify_degrees=densify_degrees,
    )


def compute_area_weights(
    source_gdf: gpd.GeoDataFrame,
    target_gdf: gpd.GeoDataFrame,
    *,
    crs: str | None = None,
    densify_degrees: float = _DEFAULT_DENSIFY_DEGREES,
) -> gpd.GeoDataFrame:
    """Compute the area overlap matrix between source and target polygons.

    Returns a GeoDataFrame with columns:
    - source_idx: Index of the source polygon.
    - target_idx: Index of the target polygon.
    - overlap_area: Area of intersection.
    - source_fraction: Fraction of source polygon covered.
    - target_fraction: Fraction of target polygon covered.

    Args:
        source_gdf: Source polygons.
        target_gdf: Target polygons.
        crs: Output CRS (default: source CRS).
        densify_degrees: Max edge length (degrees) for densifying boundaries
            before the equal-area reprojection, so overlap areas conserve on
            any PROJ version (see ``_to_area_crs``).

    Returns:
        GeoDataFrame with overlap weights in *crs*.
    """
    source, target, _ = _ensure_common_crs(source_gdf, target_gdf)

    # Decide support in the working CRS, exactly as the interpolation backends
    # do (_supported_pairs, #1767). A pair whose polygons share only an edge --
    # or have no common footprint at all -- has zero working-CRS overlap and
    # must not receive weight. Overlap measured only in the equal-area
    # projection lets a reprojected/densified sliver of such a pair earn a
    # spurious positive source_fraction (#1951), so the projected overlay is
    # filtered down to working-CRS-supported pairs before any area is recorded.
    src_pos, tgt_pos = _supported_pairs(source, target)
    supported_pairs = set(zip(src_pos.tolist(), tgt_pos.tolist()))

    source_ea = _to_area_crs(source, "ESRI:54009", densify_degrees=densify_degrees)
    target_ea = _to_area_crs(target, "ESRI:54009", densify_degrees=densify_degrees)

    source_areas = source_ea.geometry.area
    target_areas = target_ea.geometry.area

    source_ea = source_ea.copy()
    target_ea = target_ea.copy()
    source_ea["_src_idx"] = range(len(source_ea))
    target_ea["_tgt_idx"] = range(len(target_ea))

    overlay = gpd.overlay(source_ea, target_ea, how="intersection", keep_geom_type=False)

    if overlay.empty:
        log.warning("No intersections found between source and target polygons.")
        return gpd.GeoDataFrame(
            columns=["source_idx", "target_idx", "overlap_area",
                      "source_fraction", "target_fraction"],
        )

    overlap_areas = overlay.geometry.area

    records = []
    for i, row in overlay.iterrows():
        src_i = int(row["_src_idx"])
        tgt_i = int(row["_tgt_idx"])
        # Drop projected slivers of pairs that do not overlap in the working
        # CRS (#1951): only working-CRS-supported pairs earn a weight.
        if (src_i, tgt_i) not in supported_pairs:
            continue
        ov_area = overlap_areas[i]
        records.append({
            "source_idx": src_i,
            "target_idx": tgt_i,
            "overlap_area": ov_area,
            "source_fraction": ov_area / source_areas.iloc[src_i] if source_areas.iloc[src_i] > 0 else 0.0,
            "target_fraction": ov_area / target_areas.iloc[tgt_i] if target_areas.iloc[tgt_i] > 0 else 0.0,
            "geometry": row.geometry,
        })

    if not records:
        # Every projected intersection was a working-CRS sliver (#1951).
        log.warning("No intersections found between source and target polygons.")
        return gpd.GeoDataFrame(
            columns=["source_idx", "target_idx", "overlap_area",
                      "source_fraction", "target_fraction"],
        )

    result = gpd.GeoDataFrame(records, crs="ESRI:54009")
    return reproject_if_needed(result, crs)
