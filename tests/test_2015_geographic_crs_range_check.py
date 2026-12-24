"""Geographic CRS range-check gaps (#2015, follow-up to #1451).

1. A frame that carries a CRS was reprojected but never range-checked, so a
   frame mislabelled EPSG:4326 (raw metres / lon > 180) slipped through to
   H3/S2 as bad coordinates.
2. GeoJSON Feature / FeatureCollection dicts skipped the range check (only a
   bare-geometry dict's top-level "coordinates" was walked).
3. The siblings s2_region_cover and grids.index_polygon(max_cells=...) did not
   apply the reproject/range handling the polygon-index functions got.
"""

import pytest

from siege_utilities.geo._geographic_crs import (
    _geographic_geometries,
    _validate_geographic,
)


# --- Gap 1: a CRS-labelled frame is range-checked after reprojection ---------

def test_crs_labelled_frame_out_of_range_raises():
    gpd = pytest.importorskip("geopandas")
    from shapely.geometry import Point

    # Declared EPSG:4326 but holds lon 181 (mislabelled CRS / raw metres).
    gdf = gpd.GeoDataFrame(geometry=[Point(181.0, 0.0)], crs="EPSG:4326")
    with pytest.raises(ValueError, match="declared CRS does not match"):
        _geographic_geometries(gdf.geometry, "EPSG:4326", "h3_index_points")


def test_crs_labelled_frame_in_range_passes():
    gpd = pytest.importorskip("geopandas")
    from shapely.geometry import Point

    gdf = gpd.GeoDataFrame(geometry=[Point(10.0, 20.0)], crs="EPSG:4326")
    # No exception; returns a geometry series.
    out = _geographic_geometries(gdf.geometry, "EPSG:4326", "h3_index_points")
    assert len(out) == 1


# --- Gap 2: GeoJSON Feature / FeatureCollection dicts are range-checked -------

def test_geojson_feature_out_of_range_raises():
    feature = {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [181.0, 0.0]},
        "properties": {},
    }
    with pytest.raises(ValueError, match="longitude 181.0 is outside"):
        _validate_geographic(feature, "s2_index_polygon")


def test_geojson_featurecollection_out_of_range_raises():
    fc = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature",
             "geometry": {"type": "Point", "coordinates": [10.0, 95.0]},
             "properties": {}},
        ],
    }
    with pytest.raises(ValueError, match="latitude 95.0 is outside"):
        _validate_geographic(fc, "s2_index_polygon")


def test_geojson_feature_in_range_passes():
    feature = {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [10.0, 20.0]},
        "properties": {},
    }
    _validate_geographic(feature, "s2_index_polygon")  # no raise


# --- Gap 3: s2_region_cover and grids.index_polygon(max_cells=) checked -------

_BAD_POLY = {
    "type": "Polygon",
    "coordinates": [[[181.0, 0.0], [182.0, 0.0], [182.0, 1.0], [181.0, 1.0], [181.0, 0.0]]],
}
_OK_POLY = {
    "type": "Polygon",
    "coordinates": [[[10.0, 20.0], [11.0, 20.0], [11.0, 21.0], [10.0, 21.0], [10.0, 20.0]]],
}


def test_s2_region_cover_out_of_range_raises():
    pytest.importorskip("s2sphere")
    from siege_utilities.geo.s2_utils import s2_region_cover
    with pytest.raises(ValueError, match="longitude 181.0 is outside"):
        s2_region_cover(_BAD_POLY, max_cells=10)


def test_s2_region_cover_in_range_still_works():
    pytest.importorskip("s2sphere")
    from siege_utilities.geo.s2_utils import s2_region_cover
    cells = s2_region_cover(_OK_POLY, max_cells=10)
    assert len(cells) >= 1


def test_grids_index_polygon_maxcells_out_of_range_raises():
    pytest.importorskip("s2sphere")
    from siege_utilities.geo.grids import index_polygon
    with pytest.raises(ValueError, match="longitude 181.0 is outside"):
        index_polygon(_BAD_POLY, grid="s2", max_cells=10)
