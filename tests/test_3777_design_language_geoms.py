"""Tests for the design-language geoms added in #3777 (sub-issue of epic #3775).

Covers the six geoms Siege lacked entirely — ``create_sparkline``,
``create_dot_plot``, the ``chart_type="stacked"`` mode of ``create_bar_chart``,
``create_histogram``, ``create_status_panel`` and ``create_status_strip``.

Two things are checked for every geom:

1. **Renders a real chart** — the returned ReportLab Image embeds a PNG whose
   pixel dimensions are greater than 1x1 and whose byte size clears a floor
   (an empty/degenerate image would fail both).
2. **Absence is not zero** — a ``None``/``NaN`` input is a gap (not instrumented,
   no data), never a plotted or counted zero. Each assertion is paired against
   the non-gap case so it cannot pass vacuously: break the gap handling in the
   implementation (treat ``None`` as ``0``) and the paired assertion goes red.
"""

import base64
import struct
import warnings

import pytest

pytest.importorskip("matplotlib")
import pandas as pd

from siege_utilities import (
    ChartGenerator,
    create_dot_plot,
    create_histogram,
    create_sparkline,
    create_status_panel,
    create_status_strip,
)
from siege_utilities.reporting.chart_types import ChartParameterError
from siege_utilities.reporting.engines.design_geoms_engine import (
    OKABE_ITO,
    STATUS_STRIP_LEGEND,
)

BYTE_FLOOR = 1000  # a real chart PNG clears this; a blank/degenerate one does not


def _png_bytes(image):
    """Decode the PNG bytes embedded in a ReportLab Image's data-URI filename."""
    uri = image.filename
    assert uri.startswith("data:image/png;base64,"), f"not a PNG data URI: {uri[:32]!r}"
    return base64.b64decode(uri.split(",", 1)[1])


def _png_dimensions(data):
    """Return ``(width, height)`` in pixels from a PNG's IHDR chunk."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG"
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def _assert_real_png(data):
    """The acceptance bar: a real chart (>1px each side, byte-floor cleared)."""
    width, height = _png_dimensions(data)
    assert width > 1 and height > 1, f"degenerate {width}x{height} image"
    assert len(data) > BYTE_FLOOR, f"{len(data)} bytes is below the real-chart floor"


def _render_png(method, *args, **kwargs):
    """Render a geom but capture the matplotlib figure and return the PNG bytes
    the production path (``_matplotlib_to_reportlab_image``) embeds verbatim.

    This keeps the real-chart acceptance reportlab-free, so it runs in every env
    that has matplotlib — reportlab is absent from the core / geo-without-GDAL
    CI envs, and the production conversion embeds exactly these ``fig.savefig``
    PNG bytes."""
    import io
    cg = ChartGenerator()
    captured = {}

    def fake(fig, width, height, **_):
        buf = io.BytesIO()
        fig.savefig(buf, format="png", dpi=cg.default_dpi, facecolor="white")
        captured["png"] = buf.getvalue()
        return "IMG"

    cg._matplotlib_to_reportlab_image = fake
    out = getattr(cg, method)(*args, **kwargs)
    assert out == "IMG"
    return captured["png"]


def _capture_axes(method, *args, **kwargs):
    """Call a ChartGenerator method, intercepting the figure so its axes can be
    inspected (the house pattern from test_1992_grouped_bar)."""
    cg = ChartGenerator()
    captured = {}

    def fake(fig, width, height, **options):
        captured["fig"] = fig
        captured["save_bbox"] = options.get("bbox_inches")
        return "IMG"

    cg._matplotlib_to_reportlab_image = fake
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        out = getattr(cg, method)(*args, **kwargs)
    assert out == "IMG"
    captured["warnings"] = [str(w.message) for w in caught]
    return captured["fig"].axes[0], captured


# ── create_sparkline ─────────────────────────────────────────────────────

@pytest.mark.parametrize("method, args, kwargs", [
    ("create_sparkline", ({"v": [1, 2]},), {"value_column": "v"}),
    ("create_dot_plot", ({"name": ["A", "B"], "v": [1, 2]},),
     {"label_column": "name", "value_column": "v"}),
    ("create_histogram", ({"v": [1, 2]},), {"value_column": "v"}),
    ("create_status_panel", ("A", "unavailable"), {}),
    ("create_status_strip", ([{"name": "A", "slots": "U"}],), {}),
    ("create_bar_chart", (pd.DataFrame({
        "cat": ["A"], "grp": ["x"], "v": [1],
    }),), {
        "x_column": "cat", "y_column": "v", "group_by": "grp",
        "chart_type": "stacked",
    }),
])
@pytest.mark.parametrize("failure", [ImportError, RuntimeError])
def test_conversion_failure_closes_figure_and_preserves_original_error(
        monkeypatch, method, args, kwargs, failure):
    import matplotlib.pyplot as plt

    def fail_conversion(self, fig, width, height, **options):
        raise failure("conversion failed")

    monkeypatch.setattr(
        ChartGenerator, "_matplotlib_to_reportlab_image", fail_conversion)
    before = set(plt.get_fignums())
    with pytest.raises(failure, match="conversion failed"):
        getattr(ChartGenerator(), method)(*args, **kwargs)
    assert set(plt.get_fignums()) == before


def test_sparkline_renders_real_chart():
    _assert_real_png(_render_png("create_sparkline", {"v": [3, 5, 4, 8, 7]},
                                 value_column="v"))


def _assert_artist_fits_png(artist, capture):
    fig = capture["fig"]
    fig.draw_without_rendering()
    extent = artist.get_window_extent().transformed(fig.dpi_scale_trans.inverted())
    saved = capture["save_bbox"] or fig.bbox_inches
    assert saved.x0 <= extent.x0 < extent.x1 <= saved.x1
    assert saved.y0 <= extent.y0 < extent.y1 <= saved.y1


def test_sparkline_long_value_label_fits_saved_png():
    ax, capture = _capture_axes(
        "create_sparkline", {"v": [123000, 123456.78]}, value_column="v",
        value_format=",.2f",
    )
    assert ax.texts[0].get_text().strip() == "123,456.78"
    _assert_artist_fits_png(ax.texts[0], capture)


@pytest.mark.parametrize("show_last_label", [False, True])
def test_sparkline_title_and_optional_label_fit_saved_png(show_last_label):
    title = "Weekly sales across all participating locations and time periods"
    ax, capture = _capture_axes(
        "create_sparkline", {"v": [123000, 123456.78]}, value_column="v",
        value_format=",.2f", title=title, show_last_label=show_last_label,
    )
    assert ax.get_title() == title
    _assert_artist_fits_png(ax.title, capture)
    if show_last_label:
        _assert_artist_fits_png(ax.texts[0], capture)


def test_sparkline_png_expands_only_when_label_needs_space():
    pytest.importorskip("reportlab")
    chart = ChartGenerator()
    data = {"v": [123000, 123456.78]}
    labeled = chart.create_sparkline(data, value_column="v", value_format=",.2f")
    plain = chart.create_sparkline(data, value_column="v", show_last_label=False)
    labeled_width, labeled_height = _png_dimensions(_png_bytes(labeled))
    plain_width, plain_height = _png_dimensions(_png_bytes(plain))
    assert (plain_width, plain_height) == (4 * chart.default_dpi, chart.default_dpi)
    assert labeled_width > plain_width
    assert labeled_height > plain_height
    assert labeled.drawWidth == pytest.approx(plain.drawWidth)
    assert labeled.drawHeight == pytest.approx(plain.drawHeight)
    assert labeled.drawWidth / labeled.drawHeight == pytest.approx(
        labeled_width / labeled_height, abs=4 / labeled_height)


def test_sparkline_none_is_a_line_gap_not_a_zero():
    """A None in the series breaks the line (NaN), it is never drawn as a 0 dip.
    Paired: the same positions without the gap carry finite values there."""
    import numpy as np

    gap_ax, _ = _capture_axes("create_sparkline", {"v": [3, 5, None, 8, 7]},
                              value_column="v")
    gap_y = gap_ax.lines[0].get_ydata()
    assert np.isnan(gap_y[2]), "the None position must be a NaN gap, not a value"
    assert gap_y[2] != 0, "absence must not render as a zero"

    full_ax, _ = _capture_axes("create_sparkline", {"v": [3, 5, 6, 8, 7]},
                               value_column="v")
    full_y = full_ax.lines[0].get_ydata()
    assert not np.isnan(full_y[2]) and full_y[2] == 6, "a real value must plot"


def test_sparkline_last_marker_sits_on_the_last_real_point():
    """The accent end-marker tracks the last REAL point; a trailing gap does not
    move it to a phantom zero at the end."""
    ax, _ = _capture_axes("create_sparkline", {"v": [3, 5, 9, None]},
                          value_column="v")
    marker = ax.lines[1]  # the single end-point marker
    assert list(marker.get_xdata()) == [2]
    assert list(marker.get_ydata()) == [9]


# ── create_dot_plot ──────────────────────────────────────────────────────

def test_dot_plot_renders_real_chart():
    _assert_real_png(_render_png(
        "create_dot_plot", {"store": ["A", "B", "C"], "sales": [10, 25, 18]},
        label_column="store", value_column="sales"))


def test_dot_plot_drops_none_category_instead_of_plotting_a_zero():
    """A None value is a gap: that category is dropped (no dot, no y tick),
    never shown as a zero-length row. Paired against the all-present case."""
    gap_ax, _ = _capture_axes(
        "create_dot_plot", {"store": ["A", "B", "C"], "sales": [10, None, 30]},
        label_column="store", value_column="sales", sort=False)
    offsets = gap_ax.collections[0].get_offsets()
    assert len(offsets) == 2, "the None category must not produce a dot"
    assert "B" not in [t.get_text() for t in gap_ax.get_yticklabels()]
    assert 0.0 not in [pt[0] for pt in offsets], "absence must not become a 0 dot"

    full_ax, _ = _capture_axes(
        "create_dot_plot", {"store": ["A", "B", "C"], "sales": [10, 20, 30]},
        label_column="store", value_column="sales", sort=False)
    assert len(full_ax.collections[0].get_offsets()) == 3


def test_dot_plot_sorts_largest_value_to_the_top():
    ax, _ = _capture_axes(
        "create_dot_plot", {"store": ["A", "B", "C"], "sales": [30, 10, 20]},
        label_column="store", value_column="sales", sort=True)
    assert [t.get_text() for t in ax.get_yticklabels()] == ["A", "C", "B"]


def test_dot_plot_preserves_input_order_when_sort_is_disabled():
    ax, _ = _capture_axes(
        "create_dot_plot", {"store": ["C", "A", "B"], "sales": [20, 30, 10]},
        label_column="store", value_column="sales", sort=False)
    assert [t.get_text() for t in ax.get_yticklabels()] == ["C", "A", "B"]


# ── create_histogram ─────────────────────────────────────────────────────

def test_histogram_renders_real_chart():
    _assert_real_png(_render_png(
        "create_histogram", {"o": [1, 2, 2, 3, 3, 3, 4, 4, 5]}, value_column="o"))


def test_histogram_excludes_none_rather_than_counting_it_as_zero():
    """A None observation is excluded from the distribution; it is never binned
    as a 0. The total bar count equals the number of REAL observations."""
    gap_ax, _ = _capture_axes("create_histogram",
                              {"o": [1, 2, 2, 3, 3, 3, 4, 4, 5, None]},
                              value_column="o")
    gap_count = sum(p.get_height() for p in gap_ax.patches)
    assert gap_count == 9, "the None observation must not be counted"

    full_ax, _ = _capture_axes("create_histogram",
                               {"o": [1, 2, 2, 3, 3, 3, 4, 4, 5, 0]},
                               value_column="o")
    full_count = sum(p.get_height() for p in full_ax.patches)
    assert full_count == 10, "a real 0 observation IS counted (0 != absent)"


def test_histogram_draws_p50_and_p90_markers_by_default():
    ax, _ = _capture_axes("create_histogram",
                          {"o": list(range(1, 101))}, value_column="o")
    verticals = [ln for ln in ax.lines if ln.get_linestyle() == "--"]
    assert len(verticals) == 2, "default percentiles p50 and p90 each draw a marker"


def test_histogram_p50_uses_linear_quantile_for_even_sized_input():
    ax, _ = _capture_axes("create_histogram", {"o": [1, 2]},
                          value_column="o", percentiles=(50,))
    marker = next(ln for ln in ax.lines if ln.get_linestyle() == "--")
    assert list(marker.get_xdata()) == [1.5, 1.5]


def test_histogram_percentiles_can_be_disabled():
    ax, _ = _capture_axes("create_histogram", {"o": list(range(1, 101))},
                          value_column="o", percentiles=())
    assert not [ln for ln in ax.lines if ln.get_linestyle() == "--"]


# ── create_bar_chart(chart_type="stacked") ───────────────────────────────

def _stacked_frame():
    return pd.DataFrame({
        "cat": ["x", "x", "y", "y"],
        "grp": ["a", "b", "a", "b"],
        "val": [1.0, 2.0, 3.0, 4.0],
    })


def test_stacked_renders_real_chart():
    _assert_real_png(_render_png(
        "create_bar_chart", _stacked_frame(), x_column="cat", y_column="val",
        group_by="grp", chart_type="stacked", title="Composition"))


def test_stacked_missing_segment_is_a_gap_not_a_zero_and_total_excludes_it():
    """A None series value contributes nothing to its stack (a gap), and the
    category total is the sum of the PRESENT segments only."""
    frame = pd.DataFrame({
        "cat": ["x", "x", "y", "y"],
        "grp": ["a", "b", "a", "b"],
        "val": [1.0, 2.0, 3.0, None],  # y/b is a gap
    })
    ax, _ = _capture_axes("create_bar_chart", frame, x_column="cat",
                          y_column="val", group_by="grp", chart_type="stacked")
    # Two series stacks => two bar containers, one per group.
    heights = {c.get_label(): [p.get_height() for p in c] for c in ax.containers}
    # category order is [x, y]; group b's y value is a gap -> 0 height segment.
    assert heights["b"][1] == 0.0, "a missing segment must add no height"
    totals = sorted(round(float(t.get_text().replace(",", "")), 2) for t in ax.texts)
    # x total = 1+2 = 3; y total = 3 (present) only, NOT 3+0-as-data.
    assert totals == [3.0, 3.0]


def test_stacked_series_use_okabe_ito_colours():
    ax, _ = _capture_axes("create_bar_chart", _stacked_frame(), x_column="cat",
                          y_column="val", group_by="grp", chart_type="stacked")
    import matplotlib.colors as mcolors
    seen = []
    for container in ax.containers:
        faces = {tuple(p.get_facecolor()) for p in container}
        assert len(faces) == 1, "a stacked series must be one colour"
        seen.append(faces.pop())
    expected = [mcolors.to_rgba(OKABE_ITO[i]) for i in range(len(seen))]
    assert seen == expected


def test_stacked_missing_category_has_no_total_but_real_zero_is_labeled():
    frame = pd.DataFrame({
        "cat": ["missing", "zero"],
        "grp": ["a", "a"],
        "val": [None, 0.0],
    })
    ax, _ = _capture_axes("create_bar_chart", frame, x_column="cat",
                          y_column="val", group_by="grp", chart_type="stacked")
    labels = [tick.get_text() for tick in ax.get_xticklabels()]
    totals = [(text.get_position()[0], text.get_text()) for text in ax.texts]
    assert labels == ["missing", "zero"]
    assert totals == [(1, "0")]


def test_stacked_mixed_sign_segments_use_separate_baselines():
    frame = pd.DataFrame({
        "cat": ["x", "x", "x", "x"],
        "grp": ["a", "b", "c", "d"],
        "val": [2.0, -3.0, 4.0, -1.0],
    })
    ax, _ = _capture_axes("create_bar_chart", frame, x_column="cat",
                          y_column="val", group_by="grp", chart_type="stacked")
    patches = [container.patches[0] for container in ax.containers]
    assert [patch.get_height() for patch in patches] == [2.0, -3.0, 4.0, -1.0]
    assert [patch.get_y() for patch in patches] == [0.0, 0.0, 2.0, -3.0]


def test_stacked_nullable_series_key_is_preserved():
    frame = pd.DataFrame({
        "cat": ["A", "B"],
        "grp": pd.Series(["a", pd.NA], dtype="string"),
        "val": [1.0, 2.0],
    })
    ax, _ = _capture_axes("create_bar_chart", frame, x_column="cat",
                          y_column="val", group_by="grp", chart_type="stacked")
    assert len(ax.containers) == 2
    assert [[patch.get_height() for patch in container.patches]
            for container in ax.containers] == [[1.0, 0.0], [0.0, 2.0]]


@pytest.mark.parametrize("key", ["cat", "grp"])
@pytest.mark.parametrize("dtype", [object, pd.CategoricalDtype(["first", "last", "unused"])])
def test_stacked_normalizes_mixed_missing_keys_before_deduplication(key, dtype):
    labels = ["first", None, float("nan"), pd.NA, "last"]
    frame = pd.DataFrame({"cat": ["item"] * 5, "grp": ["series"] * 5,
                          "val": [1.0, 2.0, 3.0, 4.0, 5.0]})
    frame[key] = pd.Series(labels, dtype=dtype)
    ax, _ = _capture_axes("create_bar_chart", frame, x_column="cat",
                          y_column="val", group_by="grp", chart_type="stacked")
    if key == "cat":
        assert [tick.get_text() for tick in ax.get_xticklabels()] == ["first", "nan", "last"]
        assert [patch.get_height() for patch in ax.containers[0].patches] == [1, 9, 5]
    else:
        assert [container.get_label() for container in ax.containers] == ["first", "nan", "last"]
        assert [container.patches[0].get_height() for container in ax.containers] == [1, 9, 5]


@pytest.mark.parametrize("gap", [float("nan"), float("inf"), -float("inf")])
def test_stacked_sums_finite_observations_only(gap):
    frame = pd.DataFrame({"cat": ["mixed", "mixed", "missing"],
                          "grp": ["series"] * 3, "val": [1.0, gap, gap]})
    ax, _ = _capture_axes("create_bar_chart", frame, x_column="cat",
                          y_column="val", group_by="grp", chart_type="stacked")
    assert [patch.get_height() for patch in ax.containers[0].patches] == [1, 0]
    assert [(text.get_position()[0], text.get_text()) for text in ax.texts] == [(0, "1")]


def test_stacked_rejects_nonnumeric_measures_instead_of_showing_partial_total():
    frame = pd.DataFrame({"cat": ["A", "A"], "grp": ["series", "series"],
                          "val": [1, "not measured"]})
    with pytest.raises(RuntimeError, match="Chart generation failed") as exc:
        ChartGenerator().create_bar_chart(frame, x_column="cat", y_column="val",
                                          group_by="grp", chart_type="stacked")
    assert isinstance(exc.value.__cause__, ValueError)
    assert "not measured" in str(exc.value.__cause__)


@pytest.mark.parametrize("legend_position", ["bottom", "outside"])
@pytest.mark.parametrize("groups", [
    ["series one", "series two"],
    ["Maintenance and scheduled downtime", "Unavailable due to upstream service delay",
     "In progress with additional dependencies"],
])
def test_stacked_external_legend_fits_inside_saved_figure(legend_position, groups):
    frame = pd.DataFrame({"cat": ["A"] * len(groups), "grp": groups,
                          "val": [1.0] * len(groups)})
    ax, capture = _capture_axes("create_bar_chart", frame, x_column="cat",
                                y_column="val", group_by="grp", chart_type="stacked",
                                legend_position=legend_position)
    legend = ax.figure.legends[0]
    assert [text.get_text() for text in legend.get_texts()] == groups
    _assert_artist_fits_png(legend, capture)


@pytest.mark.parametrize("position", ["best", "bottom", "outside"])
def test_stacked_legend_displays_literal_currency(position):
    ax, _ = _capture_axes(
        "create_bar_chart", {"cat": ["A"], "grp": ["$10-$20"], "val": [1]},
        x_column="cat", y_column="val", group_by="grp", chart_type="stacked",
        legend_position=position,
    )
    legend = ax.get_legend() if position == "best" else ax.figure.legends[0]
    assert legend.get_texts()[0].get_text() == r"\$10-\$20"


def test_stacked_requires_group_by():
    cg = ChartGenerator()
    with pytest.raises(RuntimeError, match="Chart generation failed") as exc:
        cg.create_bar_chart(_stacked_frame(), x_column="cat", y_column="val",
                            chart_type="stacked")
    assert isinstance(exc.value.__cause__, ValueError)


def test_stacked_unknown_group_by_is_refused_by_name():
    cg = ChartGenerator()
    with pytest.raises(RuntimeError, match="Chart generation failed") as exc:
        cg.create_bar_chart(_stacked_frame(), x_column="cat", y_column="val",
                            group_by="nope", chart_type="stacked")
    assert isinstance(exc.value.__cause__, ChartParameterError)
    assert "nope" in str(exc.value.__cause__)


def test_default_bar_chart_is_unchanged_by_the_stacked_addition():
    """The additive stacked branch must not alter the ordinary bar path."""
    ax, caught = _capture_axes("create_bar_chart",
                               pd.DataFrame({"m": ["A", "B"], "v": [1.0, 2.0]}),
                               x_column="m", y_column="v")
    assert [round(p.get_height(), 2) for p in ax.patches] == [1.0, 2.0]
    assert not [w for w in caught["warnings"] if "put in legend" in w]


# ── create_status_panel ──────────────────────────────────────────────────

def test_status_panel_always_renders_a_real_chart():
    """The absence-is-not-zero placeholder always renders, so the reason there
    is no chart stays visible rather than showing an empty/zero chart."""
    _assert_real_png(_render_png(
        "create_status_panel", "Foot traffic", "Not instrumented at this store"))


def test_status_panel_shows_title_and_message():
    ax, _ = _capture_axes("create_status_panel", "Foot traffic",
                          "Not instrumented")
    texts = {t.get_text() for t in ax.texts}
    assert "Foot traffic" in texts
    assert "Not instrumented" in texts


# ── create_status_strip ──────────────────────────────────────────────────

def test_status_strip_renders_real_chart():
    _assert_real_png(_render_png(
        "create_status_strip",
        [{"name": "box1", "slots": "UUUDD", "note": "ok"},
         {"name": "box2", "slots": "UU?UU"}],
        ticks=[(0, "00:00"), (3, "03:00")], title="Availability"))


def test_status_strip_unknown_cell_is_neither_up_nor_down():
    """The '?' (unknown) state has its own pale colour, never the up or down
    colour — an un-instrumented slot must not read as a good or bad state."""
    legend = dict((code, colour) for code, _label, colour in STATUS_STRIP_LEGEND)
    assert "?" in legend
    assert legend["?"] != legend["U"], "unknown must not be the up colour"
    assert legend["?"] != legend["D"], "unknown must not be the down colour"


def test_status_strip_unknown_code_maps_to_the_unknown_colour_cell():
    import matplotlib.colors as mcolors
    ax, _ = _capture_axes("create_status_strip",
                          [{"name": "b", "slots": "UD?"}])
    image = ax.images[0]
    cmap = image.get_cmap()
    # cell values are code indices into STATUS_STRIP_LEGEND: U=0, D=1, ?=3.
    grid = image.get_array()
    assert list(grid[0]) == [0, 1, 3]
    unknown_rgba = cmap(3 / (len(STATUS_STRIP_LEGEND) - 1))
    assert unknown_rgba == mcolors.to_rgba(dict(
        (c, col) for c, _l, col in STATUS_STRIP_LEGEND)["?"])


def test_status_strip_pads_short_rows_with_unknown_not_a_state():
    """A short lane is padded with '?' (unknown), never filled with a U/D state."""
    ax, _ = _capture_axes("create_status_strip",
                          [{"name": "long", "slots": "UUUU"},
                           {"name": "short", "slots": "UU"}])
    grid = ax.images[0].get_array()
    unknown_index = [c for c, _, _ in STATUS_STRIP_LEGEND].index("?")
    assert list(grid[1]) == [0, 0, unknown_index, unknown_index]


def test_status_strip_one_lane_legend_fits_inside_figure_canvas():
    ax, _ = _capture_axes("create_status_strip", [{"name": "A", "slots": "U"}])
    legend = ax.get_legend()
    assert legend is not None
    fig = ax.figure
    # Some supported Matplotlib configurations expose FigureCanvasBase here,
    # which has no renderer. Use Agg explicitly because this assertion measures
    # rendered geometry and does not depend on the active GUI backend.
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    canvas = FigureCanvasAgg(fig)
    canvas.draw()
    bounds = legend.get_window_extent(canvas.get_renderer()).transformed(fig.transFigure.inverted())
    assert bounds.x0 >= 0 and bounds.x1 <= 1
    assert bounds.y0 >= 0 and bounds.y1 <= 1


def test_status_strip_ticks_are_centered_on_image_cells():
    ax, _ = _capture_axes("create_status_strip",
                          [{"name": "box", "slots": "UUUD"}],
                          ticks=[(0, "00:00"), (3, "03:00")])
    assert list(ax.get_xticks()) == [0, 3]
    assert tuple(ax.images[0].get_extent()) == (-0.5, 3.5, 0.5, -0.5)


def test_status_strip_custom_legend_displays_literal_currency():
    ax, _ = _capture_axes(
        "create_status_strip", [{"name": "A", "slots": "P?"}],
        legend=[("P", "$10-$20", "green"), ("?", "Unknown", "gray")],
    )
    assert ax.get_legend().get_texts()[0].get_text() == r"\$10-\$20"


def test_status_strip_custom_legend_must_include_unknown():
    cg = ChartGenerator()
    with pytest.raises(RuntimeError, match="Chart generation failed") as exc:
        cg.create_status_strip([{"name": "b", "slots": "UU"}],
                               legend=[("U", "up", "#38A169"), ("D", "down", "#E53E3E")])
    assert isinstance(exc.value.__cause__, ValueError)


@pytest.mark.parametrize("rows", [[], [{"name": "empty", "slots": ""}]])
def test_status_strip_without_any_slot_width_returns_placeholder(rows):
    # The no-width branch returns a ReportLab placeholder image, so this path
    # genuinely needs reportlab (absent from the core / geo-no-GDAL envs).
    pytest.importorskip("reportlab")
    img = create_status_strip(rows)
    _png_bytes(img)  # still a valid image (placeholder), not an exception


def test_status_strip_keeps_empty_lane_as_unknown_when_other_lane_has_width():
    ax, _ = _capture_axes("create_status_strip", [
        {"name": "A", "slots": "UU"},
        {"name": "B", "slots": ""},
    ])
    assert [tick.get_text() for tick in ax.get_yticklabels()] == ["A", "B"]
    grid = ax.images[0].get_array()
    unknown_index = [code for code, _, _ in STATUS_STRIP_LEGEND].index("?")
    assert list(grid[1]) == [unknown_index, unknown_index]


# ── public top-level wrappers ─────────────────────────────────────────────

def test_top_level_wrappers_are_exposed_and_callable():
    """The new geoms are exported as top-level `create_*` wrappers (the public
    additive surface), each delegating to the matching ChartGenerator method."""
    for fn, name in (
        (create_sparkline, "create_sparkline"),
        (create_dot_plot, "create_dot_plot"),
        (create_histogram, "create_histogram"),
        (create_status_panel, "create_status_panel"),
        (create_status_strip, "create_status_strip"),
    ):
        assert callable(fn), f"{name} is not callable"
        assert fn.__name__ == name
        assert hasattr(ChartGenerator, name), f"ChartGenerator lacks {name}"
