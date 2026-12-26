"""#2607 — sankey / flow diagram parity (Theodolite PanelKind "sankey").

siege_utilities had only a geographic Folium flow *map*; this adds the
non-geographic data sankey on the matplotlib engine, PDF-embedded through the
same reportlab path as the sibling charts, plus a chart-registry entry.

These tests assert the *actual flow structure* drawn on the axes — one node
rectangle per node, one link band per flow, longest-path layering (x grows per
layer), node heights equal to throughput, and link band thicknesses equal to
the flow values (the geometry encodes the data, not a legend). Forcing the
drawn thing wrong — constant link widths, wrong node/link counts — turns them
red; `test_tamper_*` pins that.
"""

import numpy as np
import pytest

pytest.importorskip("matplotlib")
pytest.importorskip("pandas")
# reportlab ships in the reporting extra; the no-reporting CI leg lacks it, so
# skip this whole module there rather than erroring at collection.
pytest.importorskip("reportlab")

import matplotlib.patches as mpatches  # noqa: E402
import pandas as pd  # noqa: E402
from reportlab.platypus import Image  # noqa: E402

from siege_utilities.reporting.chart_types import ChartTypeRegistry  # noqa: E402

# A->B(3), A->C(2), B->C(1): a 3-layer DAG (A=0, B=1, C=2).
EDGES = pd.DataFrame({"s": ["A", "A", "B"], "t": ["B", "C", "C"], "v": [3.0, 2.0, 1.0]})
# Expected per-node throughput = max(inflow, outflow): A=5, B=3, C=3.
NODE_H = {"A": 5.0, "B": 3.0, "C": 3.0}


def _harness():
    from siege_utilities.reporting.engines.base_engine import BaseChartEngine
    from siege_utilities.reporting.engines.composite_engine import CompositeChartMixin

    class SankeyHarness(BaseChartEngine, CompositeChartMixin):
        def _matplotlib_to_reportlab_image(self, fig, width, height, **kwargs):
            return fig

        def _create_placeholder_chart(self, width, height, *a, **k):
            raise AssertionError("sankey fell back to a placeholder")

    return SankeyHarness()


def _fig():
    return _harness().create_sankey_diagram(
        EDGES, source_column="s", target_column="t", value_column="v")


def _nodes_links(fig):
    ax = fig.axes[0]
    rects = [p for p in ax.patches if isinstance(p, mpatches.Rectangle)]
    links = [p for p in ax.patches if isinstance(p, mpatches.Polygon)]
    return ax, rects, links


def _source_thickness(poly):
    """Band thickness at the source (left) edge: y[src_top] - y[src_bottom].

    The engine fixes the vertex order (src_bottom, tgt_bottom, tgt_top,
    src_top), and closed=True appends the first vertex, so xy has 5 rows.
    """
    xy = poly.get_xy()
    return xy[3][1] - xy[0][1]


# ------------------------------------------------------------- the structure ---
def test_one_rectangle_per_node():
    _, rects, _ = _nodes_links(_fig())
    assert len(rects) == 3  # A, B, C


def test_one_link_band_per_flow():
    _, _, links = _nodes_links(_fig())
    assert len(links) == len(EDGES)


def test_nodes_are_laid_out_in_longest_path_layers():
    """A (layer 0) is left of B (layer 1), which is left of C (layer 2)."""
    _, rects, _ = _nodes_links(_fig())
    # Rectangles are added in node order A, B, C.
    xs = [r.get_x() for r in rects]
    assert xs[0] < xs[1] < xs[2]


def test_node_heights_equal_throughput():
    _, rects, _ = _nodes_links(_fig())
    heights = [r.get_height() for r in rects]  # A, B, C order
    assert heights == pytest.approx([NODE_H["A"], NODE_H["B"], NODE_H["C"]])


def test_link_thickness_equals_flow_value():
    """Each band's source-edge thickness equals its flow value (3, 2, 1)."""
    _, _, links = _nodes_links(_fig())
    thicknesses = [_source_thickness(p) for p in links]
    assert thicknesses == pytest.approx(list(EDGES["v"]))


def test_link_widths_track_the_data_not_a_constant():
    """The three flows differ (3, 2, 1), so the bands must differ too."""
    _, _, links = _nodes_links(_fig())
    thicknesses = [_source_thickness(p) for p in links]
    assert len(set(round(t, 6) for t in thicknesses)) == 3


# ------------------------------------------------------------------ contracts ---
def test_negative_flow_is_rejected():
    with pytest.raises(RuntimeError):
        _harness().create_sankey_diagram(
            pd.DataFrame({"s": ["A"], "t": ["B"], "v": [-1.0]}),
            source_column="s", target_column="t", value_column="v")


def test_cycle_is_rejected():
    with pytest.raises(RuntimeError):
        _harness().create_sankey_diagram(
            pd.DataFrame({"s": ["A", "B"], "t": ["B", "A"], "v": [1.0, 1.0]}),
            source_column="s", target_column="t", value_column="v")


def test_missing_column_is_rejected():
    with pytest.raises(RuntimeError):
        _harness().create_sankey_diagram(
            EDGES, source_column="s", target_column="t", value_column="nope")


def test_registry_sankey_returns_a_reportlab_image():
    img = ChartTypeRegistry().create_chart(
        "sankey_diagram", data=EDGES,
        source_column="s", target_column="t", value_column="v")
    assert isinstance(img, Image)


def test_sankey_is_registered_as_statistical():
    registry = ChartTypeRegistry()
    assert "sankey_diagram" in registry.list_chart_types(category="statistical")


# ----------------------------------------------------------------- tamper proof ---
def test_tamper_constant_width_would_be_caught():
    """Plant-one-red: a sankey that drew every band the same width would fail
    test_link_thickness_equals_flow_value. We confirm the real bands are NOT
    all equal — the same inequality a constant-width bug would violate."""
    _, _, links = _nodes_links(_fig())
    thicknesses = [_source_thickness(p) for p in links]
    assert thicknesses != pytest.approx([thicknesses[0]] * len(thicknesses)), (
        "link bands must encode per-flow values, not a constant width"
    )
