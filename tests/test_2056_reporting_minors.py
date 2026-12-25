"""Regression tests for the #2056 reporting-engine minor findings.

- ``_place_pie_title`` reserves vertical space: a very tall title can no longer
  push the pie's top margin negative (which produced invalid layout geometry).
- The GeoJSON join selector ``key_on`` is forwarded through both chart
  dispatchers (``generate_chart_from_dataframe`` and ``create_custom_chart``)
  to ``create_choropleth_map``, while an absent ``key_on`` keeps that method's
  own default.
- A footer band too small for even one line drops the (optional) right footer
  element rather than drawing it over the page number or the body frame.
"""

import pytest


# --- item 5: pie title reserves space / never a negative top margin ----------

def test_place_pie_title_never_returns_negative_top_margin():
    figure_module = pytest.importorskip("matplotlib.figure")
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    from siege_utilities.reporting.engines import bar_engine

    class Harness(bar_engine.BarChartMixin):
        default_dpi = 72
        default_colors = {"primary": "#0077cc"}
        color_palette = ["#0077cc"]

    harness = Harness()

    # A short figure plus a large multi-line title makes the measured title
    # height a large fraction of the canvas, so the *unclamped* result
    # (1 - 2*margin - height) would be negative. The clamp must floor it at the
    # pie's minimum axes share so downstream geometry stays valid.
    fig = figure_module.Figure(figsize=(4.0, 0.3), dpi=72)
    FigureCanvasAgg(fig)
    ax = fig.add_subplot(1, 1, 1)
    ax.set_title("A very tall pie chart title\nthat wraps across\nseveral lines",
                 fontsize=24)
    fig.canvas.draw()

    top = harness._place_pie_title(fig, ax, margin=0.02)

    assert top >= harness._PIE_MIN_AXES_SHARE
    assert top > 0.0


# --- item 6: key_on forwarded through both dispatchers -----------------------

def _capture_choropleth(monkeypatch):
    from siege_utilities.reporting.chart_generator import ChartGenerator

    generator = ChartGenerator()
    captured = {}

    def fake_choropleth(*args, **kwargs):
        captured.clear()
        captured.update(kwargs)
        return {"kind": "choropleth"}

    monkeypatch.setattr(generator, "create_choropleth_map", fake_choropleth)
    return generator, captured


def test_generate_chart_from_dataframe_forwards_key_on(monkeypatch):
    generator, captured = _capture_choropleth(monkeypatch)
    generator.generate_chart_from_dataframe(
        {"region": [], "value": []}, chart_type="choropleth",
        x_column="region", y_columns=["value"],
        geo_data={"type": "FeatureCollection"},
        key_on="feature.properties.myid",
    )
    assert captured.get("key_on") == "feature.properties.myid"


def test_generate_chart_from_dataframe_omits_key_on_by_default(monkeypatch):
    generator, captured = _capture_choropleth(monkeypatch)
    generator.generate_chart_from_dataframe(
        {"region": [], "value": []}, chart_type="choropleth",
        x_column="region", y_columns=["value"],
        geo_data={"type": "FeatureCollection"},
    )
    # Absent key_on must NOT be forwarded, so create_choropleth_map keeps its
    # own default ("feature.properties.geoid").
    assert "key_on" not in captured


def test_create_custom_chart_forwards_key_on(monkeypatch):
    generator, captured = _capture_choropleth(monkeypatch)
    generator.create_custom_chart({
        "type": "choropleth", "data": {"region": [], "value": []},
        "geo_data": {"type": "FeatureCollection"},
        "location_column": "region", "value_column": "value",
        "key_on": "feature.properties.myid",
    })
    assert captured.get("key_on") == "feature.properties.myid"


def test_create_custom_chart_omits_key_on_by_default(monkeypatch):
    generator, captured = _capture_choropleth(monkeypatch)
    generator.create_custom_chart({
        "type": "choropleth", "data": {"region": [], "value": []},
        "geo_data": {"type": "FeatureCollection"},
        "location_column": "region", "value_column": "value",
    })
    assert "key_on" not in captured


# --- item 8: footer band too small for one line ------------------------------

def test_right_aligned_drops_text_when_band_too_small_for_one_line():
    pytest.importorskip("reportlab")
    import io

    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.pdfgen.canvas import Canvas

    from siege_utilities.reporting.templates.base_template import BaseReportTemplate

    style = getSampleStyleSheet()["Normal"]
    canvas = Canvas(io.BytesIO())

    # A 2-point band cannot hold a ~12-point line: the optional footer element
    # is dropped (zero height, pinned at the band's bottom) rather than drawn
    # across the page number or the body frame by the positioning clamps.
    y, height = BaseReportTemplate._draw_right_aligned(
        canvas, "Generated daily", style, right_edge=500, box_width=200,
        center_y=11, max_height=18, bottom_limit=10, top_limit=12)
    assert height == 0.0
    assert y == 10

    # Control: a generous band draws one line (non-zero height).
    _, height_ok = BaseReportTemplate._draw_right_aligned(
        canvas, "Generated daily", style, right_edge=500, box_width=200,
        center_y=100, max_height=200, bottom_limit=10, top_limit=200)
    assert height_ok > 0.0
