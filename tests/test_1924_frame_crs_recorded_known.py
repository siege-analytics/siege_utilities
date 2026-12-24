"""A recorded geometry CRS counts as known for the spatial_join check (#1924).

`_frame_crs` read only a frame's `.crs` attribute, so two shapes that carry a
real, recorded CRS without a frame-level `.crs` -- a plain `pd.DataFrame`
holding a typed GeometryArray column (e.g. `pd.DataFrame(gdf)`), and a DuckDB
raw-WKB result whose CRS is in `attrs['siege_geometry_crs']` -- counted as
unknown. A mismatched join then slipped through with only the geopandas CRS
notice instead of raising. These tests pin that both shapes are now known.
"""

import pytest

pytest.importorskip("geopandas")

import geopandas as gpd  # noqa: E402
import pandas as pd  # noqa: E402
from shapely.geometry import Point  # noqa: E402

from siege_utilities.engines.dataframe_engine import (  # noqa: E402
    _GEOMETRY_CRS_ATTR,
    _frame_crs,
    _validate_spatial_join_crs,
)


def _plain_df_with_geometryarray(crs):
    """A plain pd.DataFrame whose geometry column is a typed GeometryArray."""
    gdf = gpd.GeoDataFrame({"a": [1]}, geometry=[Point(0, 0)], crs=crs)
    plain = pd.DataFrame(gdf)  # drops GeoDataFrame-ness; column stays geometry-typed
    assert not isinstance(plain, gpd.GeoDataFrame)
    return plain


def _df_with_attrs_crs(crs):
    """A plain frame recording its geometry CRS only in the attrs map."""
    df = pd.DataFrame({"a": [1], "geometry": ["POINT (0 0)"]})
    df.attrs[_GEOMETRY_CRS_ATTR] = {"geometry": crs}
    return df


def test_geometryarray_column_crs_is_known():
    plain = _plain_df_with_geometryarray("EPSG:4326")
    assert _frame_crs(plain) is not None
    # And it is the column's actual CRS.
    assert "4326" in str(_frame_crs(plain))


def test_attrs_recorded_crs_is_known():
    df = _df_with_attrs_crs("EPSG:3857")
    assert _frame_crs(df, "geometry") == "EPSG:3857"


def test_mismatch_raises_when_right_crs_is_only_on_geometryarray():
    left = gpd.GeoDataFrame({"b": [1]}, geometry=[Point(0, 0)], crs="EPSG:4326")
    right = _plain_df_with_geometryarray("EPSG:3857")
    with pytest.raises(ValueError, match="CRS mismatch"):
        _validate_spatial_join_crs(left, right)


def test_mismatch_raises_when_right_crs_is_only_in_attrs():
    left = gpd.GeoDataFrame({"b": [1]}, geometry=[Point(0, 0)], crs="EPSG:4326")
    right = _df_with_attrs_crs("EPSG:3857")
    with pytest.raises(ValueError, match="CRS mismatch"):
        _validate_spatial_join_crs(left, right, "geometry", "geometry")


def test_matching_recorded_crs_does_not_raise():
    left = gpd.GeoDataFrame({"b": [1]}, geometry=[Point(0, 0)], crs="EPSG:3857")
    right = _plain_df_with_geometryarray("EPSG:3857")
    # No exception: same CRS recorded on the GeometryArray.
    _validate_spatial_join_crs(left, right)


def test_geodataframe_unknown_crs_stays_authoritative_none():
    """A real GeoDataFrame with crs=None must stay 'unknown', not guess."""
    gdf = gpd.GeoDataFrame({"a": [1]}, geometry=[Point(0, 0)])  # crs=None
    assert _frame_crs(gdf) is None
