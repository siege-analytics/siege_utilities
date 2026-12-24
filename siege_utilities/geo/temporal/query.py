"""
Pure-Python temporal and spatial query helpers.

Uses geopandas.sjoin for spatial queries (no PostGIS required).
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from siege_utilities.geo.crs import reproject_if_needed

if TYPE_CHECKING:
    import geopandas as gpd

__all__ = [
    'point_in_boundary',
    'spatial_query',
    'temporal_filter',
]


def temporal_filter(
    gdf: "gpd.GeoDataFrame",
    query_date: date,
    valid_from_col: str = "valid_from",
    valid_to_col: str = "valid_to",
    vintage_year_col: str | None = "vintage_year",
    allow_future_vintage: bool = False,
) -> "gpd.GeoDataFrame":
    """Filter a GeoDataFrame to rows valid at ``query_date``.

    Semantics are "valid at date D", not "nearest available":

    * If ``valid_from``/``valid_to`` columns are present (and not all-null),
      they are authoritative — the result is exactly the rows whose validity
      range covers ``query_date``, which may be **empty**. The vintage fallback
      is NOT used in this case (an explicitly-dated row that is invalid on the
      date is not resurrected by a vintage guess).
    * Otherwise the ``vintage_year`` fallback selects the most recent vintage
      **at or before** ``query_date.year``. If no such vintage exists, the
      result is empty — unless ``allow_future_vintage=True``, in which case the
      earliest available vintage is returned (opt-in; it post-dates the query).
    * With no temporal columns at all, the frame is returned unchanged (there
      is nothing to filter on).

    Args:
        gdf: GeoDataFrame with temporal columns
        query_date: Date to query for
        valid_from_col: Column name for validity start date
        valid_to_col: Column name for validity end date
        vintage_year_col: Fallback column for nearest-year matching
        allow_future_vintage: Opt in to returning a vintage later than the
            query year when no earlier vintage exists (default False)

    Returns:
        Filtered GeoDataFrame (possibly empty)
    """
    import pandas as pd

    has_valid_from = valid_from_col in gdf.columns and gdf[valid_from_col].notna().any()
    has_valid_to = valid_to_col in gdf.columns and gdf[valid_to_col].notna().any()

    if has_valid_from or has_valid_to:
        # Date columns are authoritative — return exactly the valid rows,
        # even if that is none. Do not fall through to the vintage guess.
        mask = pd.Series(True, index=gdf.index)

        if has_valid_from:
            from_dates = pd.to_datetime(gdf[valid_from_col]).dt.date
            mask = mask & (from_dates.isna() | (from_dates <= query_date))

        if has_valid_to:
            to_dates = pd.to_datetime(gdf[valid_to_col]).dt.date
            mask = mask & (to_dates.isna() | (to_dates >= query_date))

        return gdf[mask].copy()

    # Fallback: nearest vintage_year at or before the query year.
    if vintage_year_col and vintage_year_col in gdf.columns:
        years = gdf[vintage_year_col].dropna().unique()
        if len(years) > 0:
            candidates = [y for y in years if y <= query_date.year]
            if candidates:
                best = max(candidates)
            elif allow_future_vintage:
                best = min(years)
            else:
                # No vintage existed at or before the query date → nothing valid.
                return gdf.iloc[0:0].copy()
            return gdf[gdf[vintage_year_col] == best].copy()

    return gdf.copy()


def spatial_query(
    boundaries: "gpd.GeoDataFrame",
    points: "gpd.GeoDataFrame",
    predicate: str = "intersects",
    *,
    crs: str | None = None,
) -> "gpd.GeoDataFrame":
    """Spatial join between boundaries and points using geopandas.sjoin.

    Aligns CRS before joining if both GeoDataFrames have a CRS set.

    Args:
        boundaries: GeoDataFrame of boundary polygons (left)
        points: GeoDataFrame of query geometries (right)
        predicate: Spatial predicate (intersects, within, contains, etc.)
        crs: Output CRS. Defaults to :func:`~siege_utilities.geo.crs.get_default_crs`.

    Returns:
        Joined GeoDataFrame with columns from both inputs, in *crs*.
    """
    import geopandas as _gpd

    # Align CRS
    if boundaries.crs and points.crs and boundaries.crs != points.crs:
        points = points.to_crs(boundaries.crs)

    result = _gpd.sjoin(boundaries, points, how="inner", predicate=predicate)
    return reproject_if_needed(result, crs)


def point_in_boundary(
    boundaries: "gpd.GeoDataFrame",
    lon: float,
    lat: float,
    predicate: str = "intersects",
    *,
    crs: str | None = None,
) -> "gpd.GeoDataFrame":
    """Find which boundaries contain a single point.

    Convenience wrapper that creates a Point GeoDataFrame and calls
    spatial_query.

    Args:
        boundaries: GeoDataFrame of boundary polygons
        lon: Longitude
        lat: Latitude
        predicate: Spatial predicate
        crs: Output CRS. Defaults to :func:`~siege_utilities.geo.crs.get_default_crs`.

    Returns:
        GeoDataFrame of matching boundaries in *crs*.
    """
    import geopandas as _gpd
    from shapely.geometry import Point

    input_crs = boundaries.crs or "EPSG:4326"
    pt_gdf = _gpd.GeoDataFrame(
        {"query_lon": [lon], "query_lat": [lat]},
        geometry=[Point(lon, lat)],
        crs=input_crs,
    )
    result = spatial_query(boundaries, pt_gdf, predicate=predicate, crs=crs)

    # Drop the sjoin index column
    if "index_right" in result.columns:
        result = result.drop(columns=["index_right"])

    return result
