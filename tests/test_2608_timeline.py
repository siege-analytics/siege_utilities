"""#2608 — timeline / temporal-event chart parity (Theodolite PanelKind "timeline").

siege_utilities had wave/trend charts but no event timeline; this adds the
ordinary temporal-event timeline on the matplotlib engine (not the transit/
"tube" style, which stays #2590), PDF-embedded through the same reportlab path
as the sibling charts, plus a chart-registry entry under a new 'temporal'
category.

These tests assert the *actual temporal artifact* — a real date axis, one mark
per event, and marks placed in chronological order at the event times (input
given out of order, so a chart that skipped sorting or used a plain numeric
axis fails). `test_tamper_*` pins the ordering/temporal-axis requirement.
"""

import pytest

pytest.importorskip("matplotlib")
pytest.importorskip("pandas")
# reportlab ships in the reporting extra; the no-reporting CI leg lacks it, so
# skip this whole module there rather than erroring at collection.
pytest.importorskip("reportlab")

import matplotlib.dates as mdates  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.collections import PathCollection  # noqa: E402
from reportlab.platypus import Image  # noqa: E402

from siege_utilities.reporting.chart_types import ChartTypeRegistry  # noqa: E402

# Events given OUT of chronological order on purpose: the chart must sort them.
DATA = pd.DataFrame({
    "when": ["2021-03-01", "2020-01-01", "2020-06-01"],
    "event": ["third", "first", "second"],
})
SORTED_DATES = ["2020-01-01", "2020-06-01", "2021-03-01"]
EXPECTED_X = list(mdates.date2num(pd.to_datetime(SORTED_DATES).to_numpy()))


def _harness():
    from siege_utilities.reporting.engines.base_engine import BaseChartEngine
    from siege_utilities.reporting.engines.composite_engine import CompositeChartMixin

    class TimelineHarness(BaseChartEngine, CompositeChartMixin):
        def _matplotlib_to_reportlab_image(self, fig, width, height, **kwargs):
            return fig

        def _create_placeholder_chart(self, width, height, *a, **k):
            raise AssertionError("timeline fell back to a placeholder")

    return TimelineHarness()


def _marks(fig):
    """The scatter event marks (one PathCollection) on the axis."""
    ax = fig.axes[0]
    cols = [c for c in ax.collections if isinstance(c, PathCollection)]
    assert len(cols) == 1, "expected exactly one event-mark scatter layer"
    return ax, cols[0]


def _mark_x(fig):
    _, sc = _marks(fig)
    return [float(p[0]) for p in sc.get_offsets()]


# --------------------------------------------------------------- the artifact ---
def test_axis_is_a_real_date_axis():
    fig = _harness().create_timeline_chart(DATA, time_column="when", label_column="event")
    fmt = fig.axes[0].xaxis.get_major_formatter()
    assert isinstance(fmt, mdates.DateFormatter), "x-axis must be a date axis"


def test_one_mark_per_event():
    fig = _harness().create_timeline_chart(DATA, time_column="when", label_column="event")
    assert len(_mark_x(fig)) == len(DATA)


def test_marks_are_placed_in_chronological_order_at_event_times():
    """Input is out of order; marks must land at the sorted event datetimes."""
    xs = _mark_x(_harness().create_timeline_chart(
        DATA, time_column="when", label_column="event"))
    assert xs == sorted(xs), "event marks must be chronologically ordered"
    assert xs == pytest.approx(EXPECTED_X)


def test_category_rows_become_lanes():
    data = pd.DataFrame({
        "when": ["2020-01-01", "2020-02-01", "2020-03-01"],
        "event": ["a", "b", "c"],
        "track": ["x", "y", "x"],
    })
    fig = _harness().create_timeline_chart(
        data, time_column="when", label_column="event", category_column="track")
    ax, sc = _marks(fig)
    # Two lanes (x, y) → two y-ticks; every mark sits on an integer lane.
    assert [t.get_text() for t in ax.get_yticklabels()] == ["x", "y"]
    ys = sorted({round(float(p[1])) for p in sc.get_offsets()})
    assert ys == [0, 1]


# ------------------------------------------------------------------ contracts ---
def test_empty_data_is_rejected():
    with pytest.raises(RuntimeError):
        _harness().create_timeline_chart(
            pd.DataFrame({"when": []}), time_column="when")


def test_missing_column_is_rejected():
    with pytest.raises(RuntimeError):
        _harness().create_timeline_chart(DATA, time_column="nope")


def test_unparseable_time_is_rejected():
    with pytest.raises(RuntimeError):
        _harness().create_timeline_chart(
            pd.DataFrame({"when": ["not-a-date"]}), time_column="when")


def test_registry_timeline_returns_a_reportlab_image():
    img = ChartTypeRegistry().create_chart(
        "timeline_chart", data=DATA, time_column="when", label_column="event")
    assert isinstance(img, Image)


def test_timeline_is_registered_as_temporal():
    registry = ChartTypeRegistry()
    assert "timeline_chart" in registry.list_chart_types(category="temporal")


# ----------------------------------------------------------------- tamper proof ---
def test_tamper_unsorted_or_nontemporal_would_be_caught():
    """Plant-one-red: a timeline that skipped chronological sorting would place
    the first (out-of-order) input event first, so the mark x-values would not
    be ascending; and a plain numeric axis would fail the date-axis check. We
    confirm the real marks ARE ascending and distinct — the inequalities a
    broken draw violates."""
    xs = _mark_x(_harness().create_timeline_chart(
        DATA, time_column="when", label_column="event"))
    assert xs == sorted(xs) and len(set(xs)) == len(xs)
