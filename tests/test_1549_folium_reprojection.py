"""Folium map paths must reproject projected GeoDataFrames to WGS84 (#1549)."""

import pytest

gpd = pytest.importorskip('geopandas')
pytest.importorskip('pyproj')
from shapely.geometry import box  # noqa: E402

from siege_utilities.reporting.engines.map_engine import MapChartMixin  # noqa: E402


@pytest.fixture
def engine():
    return MapChartMixin()


def _projected_gdf():
    """A 1x1 degree box near Texas, projected to Albers EPSG:5070 (metres)."""
    return gpd.GeoDataFrame(
        {"geoid": ["48"]},
        geometry=[box(-100, 30, -99, 31)],
        crs="EPSG:4326",
    ).to_crs("EPSG:5070")


def _coords(geojson):
    ring = geojson["features"][0]["geometry"]["coordinates"][0]
    return ring


def test_resolve_geo_data_reprojects_projected_crs(engine):
    """A projected (EPSG:5070) GeoDataFrame must come back as WGS84 degrees."""
    gj = engine._resolve_geo_data(_projected_gdf())
    for lon, lat in _coords(gj):
        assert -180 <= lon <= 180, f"longitude {lon} out of WGS84 range"
        assert -90 <= lat <= 90, f"latitude {lat} out of WGS84 range"


def test_resolve_geo_data_reprojects_epsg3857(engine):
    """A Web-Mercator (EPSG:3857) GeoDataFrame is serialized as WGS84 degrees,
    not raw metres (#1549). 3857 easily exceeds the WGS84 degree range, so an
    un-reprojected serialization would be caught here."""
    gdf = gpd.GeoDataFrame(
        {"geoid": ["48"]}, geometry=[box(-100, 30, -99, 31)], crs="EPSG:4326",
    ).to_crs("EPSG:3857")
    # Sanity: in 3857 these coordinates are metres in the millions.
    raw = gdf.geometry.iloc[0].bounds
    assert abs(raw[0]) > 1000, "fixture is not actually projected to metres"

    gj = engine._resolve_geo_data(gdf)
    lons = [lon for lon, _ in _coords(gj)]
    lats = [lat for _, lat in _coords(gj)]
    # Serialized output is degrees back at the original extent, not metres.
    for lon, lat in zip(lons, lats):
        assert -180 <= lon <= 180 and -90 <= lat <= 90, f"({lon},{lat}) not WGS84"
    assert min(lons) == pytest.approx(-100, abs=0.5)
    assert max(lats) == pytest.approx(31, abs=0.5)


def test_resolve_geo_data_matches_wgs84_source(engine):
    """Reprojected coordinates match the original WGS84 geometry within tolerance."""
    gj = engine._resolve_geo_data(_projected_gdf())
    lons = [lon for lon, _ in _coords(gj)]
    lats = [lat for _, lat in _coords(gj)]
    # Original box was -100..-99 lon, 30..31 lat.
    assert min(lons) == pytest.approx(-100, abs=0.5)
    assert max(lons) == pytest.approx(-99, abs=0.5)
    assert min(lats) == pytest.approx(30, abs=0.5)
    assert max(lats) == pytest.approx(31, abs=0.5)


def test_resolve_geo_data_passes_through_wgs84(engine):
    """An already-WGS84 GeoDataFrame is unchanged (coords stay in degrees)."""
    gdf = gpd.GeoDataFrame(
        {"geoid": ["48"]}, geometry=[box(-100, 30, -99, 31)], crs="EPSG:4326",
    )
    gj = engine._resolve_geo_data(gdf)
    for lon, lat in _coords(gj):
        assert -101 <= lon <= -98
        assert 29 <= lat <= 32


def test_no_crs_warns_but_does_not_crash(engine, caplog):
    """A GeoDataFrame with no CRS is assumed to be degrees already, with a warning."""
    gdf = gpd.GeoDataFrame(
        {"geoid": ["48"]}, geometry=[box(-100, 30, -99, 31)], crs=None,
    )
    import logging
    with caplog.at_level(logging.WARNING):
        gj = engine._resolve_geo_data(gdf)
    assert gj["features"][0]["geometry"]["coordinates"]
    assert any("CRS" in rec.message for rec in caplog.records)


# --- create_bivariate_choropleth (Folium) must also reproject (#1549) -------

def _projected_grid_gdf():
    """9 polygons spanning a US-ish extent, in Albers EPSG:5070 (metres)."""
    rows = []
    for i in range(3):
        for j in range(3):
            x0 = -100 + j  # degrees
            y0 = 30 + i
            rows.append({
                "geoid": f"{i}{j}",
                "v1": i * 3 + j,          # 0..8, enough variety for qcut
                "v2": (j * 3 + i) * 1.5,  # distinct second variable
                "geometry": box(x0, y0, x0 + 0.9, y0 + 0.9),
            })
    return gpd.GeoDataFrame(rows, geometry="geometry", crs="EPSG:4326").to_crs("EPSG:5070")


def test_bivariate_choropleth_reprojects_projected_crs(tmp_path, monkeypatch):
    """The Folium create_bivariate_choropleth must reproject a projected CRS to
    WGS84 before computing the view centre and serializing, else Leaflet gets
    metre coordinates read as degrees (#1549)."""
    pytest.importorskip("folium")
    pytest.importorskip("reportlab")
    from unittest import mock
    import siege_utilities.reporting.engines.map_engine as me
    from siege_utilities.reporting.chart_generator import ChartGenerator

    captured = {}
    real_map = me.folium.Map

    def map_spy(location=None, **kw):
        captured["center"] = location
        return real_map(location=location, **kw)

    def geojson_spy(data=None, *args, **kw):
        captured["geojson"] = data
        return mock.MagicMock()

    monkeypatch.setattr(me.folium, "Map", map_spy)
    monkeypatch.setattr(me.folium, "GeoJson", geojson_spy)
    monkeypatch.setattr(me.folium, "LayerControl", lambda *a, **k: mock.MagicMock())

    engine = ChartGenerator(output_dir=tmp_path)
    engine.create_bivariate_choropleth(
        _projected_grid_gdf(), geo_data=None,
        value_column1="v1", value_column2="v2",
    )

    # View centre is WGS84 degrees, not metre bounds read as lat/lon.
    center_lat, center_lon = captured["center"]
    assert -90 <= center_lat <= 90, f"centre latitude {center_lat} not in degrees"
    assert -180 <= center_lon <= 180, f"centre longitude {center_lon} not in degrees"
    # The original extent was ~30-40N, ~-100W; the reprojected centre lands there.
    assert 29 <= center_lat <= 41
    assert -101 <= center_lon <= -89

    # The serialized geometry handed to Leaflet is in degrees too.
    ring = captured["geojson"]["features"][0]["geometry"]["coordinates"][0]
    for lon, lat in ring:
        assert -180 <= lon <= 180 and -90 <= lat <= 90
