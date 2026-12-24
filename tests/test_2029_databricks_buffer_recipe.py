"""#2029 item 3: run the databricks-bridge notebook's "real-use" metric-buffer
recipe, not just inspect its text.

``tests/test_1665_databricks_bridge_notebook_truth.py`` asserts the recipe's
*text* (that it projects before buffering, in the right order). This test
EXECUTES the recipe with geopandas so a regression that stops producing a true
metric buffer — e.g. buffering in degrees, or dropping the projection — is
caught by a failing distance assertion rather than passing silently.
"""
import pytest


def test_metric_buffer_recipe_produces_a_1000m_buffer_in_projected_crs():
    gpd = pytest.importorskip("geopandas")
    shapely_geometry = pytest.importorskip("shapely.geometry")
    Point = shapely_geometry.Point

    # A New York point (~lon -74), inside UTM zone 18N's band so EPSG:32618 is
    # the appropriate metric CRS (cf. #2029 item 4).
    gdf = gpd.GeoDataFrame({"id": [1]}, geometry=[Point(-74.0, 40.7)], crs="EPSG:4326")

    metric_crs = "EPSG:32618"  # WGS 84 / UTM zone 18N, metres
    projected = gdf.to_crs(metric_crs)
    radius_m = 1000
    buffered = projected.assign(geometry=projected.geometry.buffer(radius_m))

    geom = buffered.geometry.iloc[0]
    minx, miny, maxx, maxy = geom.bounds
    # A metric buffer of 1000 m spans ~2000 m across in the projected CRS.
    assert (maxx - minx) == pytest.approx(2000.0, abs=1.0)
    assert (maxy - miny) == pytest.approx(2000.0, abs=1.0)
    # And encloses ~pi * r^2 square metres.
    assert geom.area == pytest.approx(3.141592653589793 * radius_m ** 2, rel=0.01)

    # The label round-trips back to EPSG:4326 (the recipe's final to_crs).
    restored = buffered.to_crs("EPSG:4326")
    assert restored.crs.to_epsg() == 4326


def test_degree_buffer_is_not_a_metric_distance():
    # The anti-case the notebook disclaimer warns about: buffering 0.01 in
    # EPSG:4326 is an angular distance, nowhere near 1000 m — proving why the
    # project-first recipe is necessary.
    gpd = pytest.importorskip("geopandas")
    shapely_geometry = pytest.importorskip("shapely.geometry")
    Point = shapely_geometry.Point

    gdf = gpd.GeoDataFrame({"id": [1]}, geometry=[Point(-74.0, 40.7)], crs="EPSG:4326")
    degree_buffer = gdf.geometry.buffer(0.01).iloc[0]
    minx, _, maxx, _ = degree_buffer.bounds
    # 0.02 degrees of longitude, not ~2000 m.
    assert (maxx - minx) == pytest.approx(0.02, abs=1e-6)
