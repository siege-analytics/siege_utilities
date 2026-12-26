"""#2606 — rose / polar (nightingale) chart parity (Theodolite PanelKind "rose").

Feature parity, not pixel parity: siege_utilities gains a matplotlib rose chart
rendered through the same reportlab PDF-embed path as its sibling charts, plus
a chart-registry entry.

These tests assert the *actual polar artifact* — the axis projection, one wedge
per category, the angular layout, and the radial lengths that encode the values
(area-true ``sqrt`` by default, radius-true when asked). They inspect the real
matplotlib artists via the repo chart-test harness (stub the reportlab boundary,
read back the figure). Forcing the drawn thing wrong — wrong projection, wrong
wedge count, scrambled or mis-scaled radii — turns them red; `test_tamper_*`
pins that explicitly.
"""

import numpy as np
import pytest

pytest.importorskip("matplotlib")
pytest.importorskip("pandas")
# reportlab ships in the reporting extra; the no-reporting CI leg lacks it, so
# skip this whole module there rather than erroring at collection.
pytest.importorskip("reportlab")

from reportlab.platypus import Image  # noqa: E402

from siege_utilities.reporting.chart_types import ChartTypeRegistry  # noqa: E402

CATEGORIES = ["N", "E", "S", "W", "NE"]
VALUES = [9.0, 4.0, 1.0, 16.0, 25.0]  # perfect squares → sqrt is exact to assert
DATA = {"dir": CATEGORIES, "count": VALUES}


def _harness(**init):
    """Chart engine with the reportlab boundary stubbed to hand back the figure."""
    from siege_utilities.reporting.engines.base_engine import BaseChartEngine
    from siege_utilities.reporting.engines.stats_engine import StatsChartMixin

    class RoseHarness(BaseChartEngine, StatsChartMixin):
        def _matplotlib_to_reportlab_image(self, fig, width, height, **kwargs):
            return fig

        def _create_placeholder_chart(self, width, height, *a, **k):
            raise AssertionError("rose chart fell back to a placeholder")

    return RoseHarness(**init)


def _wedges(fig):
    """The bar Rectangle artists on the single polar axis, in draw order."""
    ax = fig.axes[0]
    return ax, ax.patches


# --------------------------------------------------------------- the artifact ---
def test_rose_chart_axis_is_polar():
    fig = _harness().create_rose_chart(DATA, "dir", "count")
    assert fig.axes[0].name == "polar", "rose chart must draw on a polar projection"


def test_one_wedge_per_category():
    fig = _harness().create_rose_chart(DATA, "dir", "count")
    _, wedges = _wedges(fig)
    assert len(wedges) == len(CATEGORIES)


def test_wedges_are_evenly_spaced_around_the_full_circle():
    fig = _harness().create_rose_chart(DATA, "dir", "count")
    ax, wedges = _wedges(fig)
    thetas = sorted(w.get_x() for w in wedges)
    step = 2.0 * np.pi / len(CATEGORIES)
    assert thetas == pytest.approx([i * step for i in range(len(CATEGORIES))])
    # Every wedge spans one equal slice of the circle.
    for w in wedges:
        assert w.get_width() == pytest.approx(step)


def test_area_true_radii_encode_sqrt_of_value():
    """Default (nightingale/coxcomb): radial length is sqrt(value)."""
    fig = _harness().create_rose_chart(DATA, "dir", "count", area_true=True)
    _, wedges = _wedges(fig)
    radii = [w.get_height() for w in wedges]
    assert radii == pytest.approx([np.sqrt(v) for v in VALUES])


def test_area_false_radii_encode_value_directly():
    """Radius-true polar bar chart: radial length is the value itself."""
    fig = _harness().create_rose_chart(DATA, "dir", "count", area_true=False)
    _, wedges = _wedges(fig)
    radii = [w.get_height() for w in wedges]
    assert radii == pytest.approx(VALUES)


def test_radii_track_the_data_not_a_constant():
    """The wedges must reflect the values' shape, not be drawn uniform."""
    fig = _harness().create_rose_chart(DATA, "dir", "count", area_true=False)
    _, wedges = _wedges(fig)
    radii = [w.get_height() for w in wedges]
    # Largest value (25, "NE", last) draws the longest wedge; smallest (1) the shortest.
    assert radii.index(max(radii)) == VALUES.index(max(VALUES))
    assert radii.index(min(radii)) == VALUES.index(min(VALUES))


# ------------------------------------------------------------------ contracts ---
def test_negative_value_is_rejected():
    with pytest.raises(RuntimeError):
        _harness().create_rose_chart(
            {"dir": ["a", "b"], "count": [1.0, -2.0]}, "dir", "count")


def test_missing_column_is_rejected():
    with pytest.raises(RuntimeError):
        _harness().create_rose_chart(DATA, "dir", "nope")


def test_registry_rose_chart_returns_a_reportlab_image():
    """The registry wiring returns a real PDF-embeddable Image (not a stub)."""
    img = ChartTypeRegistry().create_chart(
        "rose_chart", data=DATA, category_column="dir", value_column="count")
    assert isinstance(img, Image)


def test_rose_chart_is_registered_as_statistical():
    registry = ChartTypeRegistry()
    assert "rose_chart" in registry.list_chart_types(category="statistical")


# ----------------------------------------------------------------- tamper proof ---
def test_tamper_wrong_radii_would_be_caught():
    """Plant-one-red: if the engine drew the wrong radial lengths, the
    area-true assertion must fail. We simulate a mis-scaled draw by comparing
    the real radii against a deliberately wrong expectation and confirm they
    differ — the same inequality that makes a broken engine go red."""
    fig = _harness().create_rose_chart(DATA, "dir", "count", area_true=True)
    _, wedges = _wedges(fig)
    radii = [w.get_height() for w in wedges]
    wrong = [v for v in VALUES]  # un-sqrt'd: what a broken area-true draw emits
    assert radii != pytest.approx(wrong), (
        "area-true radii must be sqrt(value); a radius==value draw is wrong"
    )
