"""#2604 C1 — multi-layer vector-overlay map parity (Theodolite PanelKind "layers").

siege_utilities' nine map methods are each single-geometry (choropleth=polygon,
marker/cluster/heatmap=point, flow=lines, ...); none overlays point + line +
polygon on one map. This adds that overlay on the matplotlib + geopandas engine,
PDF-embedded through the same reportlab path as the sibling maps, plus a
chart-registry entry.

These tests assert each of the three geometry layers is *actually drawn* — the
engine tags every layer's artist with a ``gid`` (``su-layer:polygon|line|point``),
so the test reads the gids straight off the axes. Dropping a layer removes its
gid → the all-three assertion goes red; `test_tamper_*` and the omit-a-layer
test pin that per-layer detection.
"""

import pytest

pytest.importorskip("matplotlib")
pytest.importorskip("geopandas")
shp = pytest.importorskip("shapely.geometry")
# reportlab ships in the reporting extra; the no-reporting CI leg lacks it, so
# skip this whole module there rather than erroring at collection.
pytest.importorskip("reportlab")

import geopandas as gpd  # noqa: E402
from reportlab.platypus import Image  # noqa: E402

from siege_utilities.reporting.chart_types import ChartTypeRegistry  # noqa: E402

POLYGONS = gpd.GeoDataFrame(geometry=[shp.box(0, 0, 2, 2), shp.box(3, 3, 4, 4)])
LINES = gpd.GeoDataFrame(geometry=[shp.LineString([(0, 0), (2, 2)]),
                                   shp.LineString([(1, 0), (3, 2)])])
POINTS = gpd.GeoDataFrame(geometry=[shp.Point(1, 1), shp.Point(2, 2), shp.Point(0.5, 1.5)])


def _harness():
    from siege_utilities.reporting.engines.base_engine import BaseChartEngine
    from siege_utilities.reporting.engines.map_engine import MapChartMixin

    class MapHarness(BaseChartEngine, MapChartMixin):
        def _matplotlib_to_reportlab_image(self, fig, width, height, **kwargs):
            return fig

        def _create_placeholder_chart(self, width, height, *a, **k):
            raise AssertionError("layered vector map fell back to a placeholder")

    return MapHarness()


def _layer_gids(fig):
    ax = fig.axes[0]
    return {c.get_gid() for c in ax.collections}


# --------------------------------------------------------------- the artifact ---
def test_all_three_geometry_layers_are_drawn():
    fig = _harness().create_layered_vector_map(
        polygons=POLYGONS, lines=LINES, points=POINTS)
    assert _layer_gids(fig) >= {"su-layer:polygon", "su-layer:line", "su-layer:point"}


def test_omitting_a_layer_drops_exactly_that_layer():
    """Per-layer detection: no points layer → no point gid, others intact."""
    fig = _harness().create_layered_vector_map(polygons=POLYGONS, lines=LINES)
    gids = _layer_gids(fig)
    assert "su-layer:polygon" in gids and "su-layer:line" in gids
    assert "su-layer:point" not in gids


def test_each_single_layer_draws_on_its_own():
    for kind, kwargs in (
        ("polygon", dict(polygons=POLYGONS)),
        ("line", dict(lines=LINES)),
        ("point", dict(points=POINTS)),
    ):
        fig = _harness().create_layered_vector_map(**kwargs)
        assert f"su-layer:{kind}" in _layer_gids(fig)


# ------------------------------------------------------------------ contracts ---
def test_no_layers_is_rejected():
    with pytest.raises(RuntimeError):
        _harness().create_layered_vector_map()


def test_geometry_type_mismatch_is_rejected():
    """Passing a point layer in the polygons slot must raise, not mis-draw."""
    with pytest.raises(RuntimeError):
        _harness().create_layered_vector_map(polygons=POINTS)


def test_registry_layered_vector_map_returns_a_reportlab_image():
    img = ChartTypeRegistry().create_chart(
        "layered_vector_map", polygons=POLYGONS, lines=LINES, points=POINTS)
    assert isinstance(img, Image)


def test_layered_vector_map_is_registered_as_geographic():
    registry = ChartTypeRegistry()
    assert "layered_vector_map" in registry.list_chart_types(category="geographic")


# ----------------------------------------------------------------- tamper proof ---
def test_tamper_dropping_a_layer_would_be_caught():
    """Plant-one-red: if the engine failed to draw one geometry kind, its gid
    would be absent and test_all_three_geometry_layers_are_drawn would fail. We
    confirm all three gids are present when all three layers are supplied — the
    exact membership a dropped-layer bug violates."""
    fig = _harness().create_layered_vector_map(
        polygons=POLYGONS, lines=LINES, points=POINTS)
    gids = _layer_gids(fig)
    for kind in ("polygon", "line", "point"):
        assert f"su-layer:{kind}" in gids, f"{kind} layer was not drawn"
