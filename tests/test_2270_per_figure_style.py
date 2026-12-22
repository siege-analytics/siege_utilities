"""#2270 / #1615 (item 3): matplotlib styling is scoped per figure, not mutated
into the process-global ``plt.rcParams`` in ``BaseChartEngine.__init__``.

- Constructing a generator must not change the host's global rcParams.
- Two differently-branded generators must not bleed into each other: rendering
  with generator A must give the same output whether or not generator B has
  since been constructed.
"""

import pytest

matplotlib = pytest.importorskip("matplotlib")
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from siege_utilities.reporting.chart_generator import ChartGenerator  # noqa: E402

_BRAND_A = {"colors": {"primary": "#FF0000", "accent": "#00FF00", "success": "#0000FF"}}
_BRAND_B = {"colors": {"primary": "#111111", "accent": "#222222", "success": "#333333"}}
_LINE_DATA = {"x": [1, 2, 3, 4], "y1": [1, 2, 3, 4], "y2": [4, 3, 2, 1], "y3": [2, 2, 2, 2]}


@pytest.fixture(autouse=True)
def _reset_global_rcparams():
    """Isolate each test from global matplotlib state."""
    plt.close("all")
    plt.rcParams.update(plt.rcParamsDefault)
    yield
    plt.close("all")
    plt.rcParams.update(plt.rcParamsDefault)


def _line(engine):
    return engine.create_line_chart(
        data=_LINE_DATA, x_column="x", y_columns=["y1", "y2", "y3"],
        title="L", width=4.0, height=3.0,
    )


def test_construction_does_not_mutate_global_rcparams():
    """`BaseChartEngine.__init__` must not write into global rcParams.

    Pre-fix it set e.g. ``legend.shadow=True`` globally on construction.
    """
    watched = ["legend.shadow", "legend.fancybox", "font.size", "axes.titlesize"]
    before = {k: plt.rcParams[k] for k in watched}

    ChartGenerator(branding_config=_BRAND_A, image_output="png")

    after = {k: plt.rcParams[k] for k in watched}
    assert after == before, f"construction mutated global rcParams: {before} -> {after}"


def test_two_branded_generators_do_not_share_global_style():
    """Two differently-branded generators must not bleed through global state.

    The shared channel is ``plt.rcParams``: pre-fix, constructing either
    generator wrote styling (``legend.shadow``, seaborn palette, ...) into the
    process-global rcParams, so under batching the last-constructed generator's
    style governed everything. Assert that constructing both leaves the global
    rcParams untouched, and (secondary guard) that generator A renders
    identically whether or not B has since been constructed.
    """
    watched = ["legend.shadow", "legend.fancybox", "font.size", "axes.prop_cycle"]
    before = {k: plt.rcParams[k] for k in watched}

    gen_a = ChartGenerator(branding_config=_BRAND_A, image_output="png")
    out_a_first = _line(gen_a)
    gen_b = ChartGenerator(branding_config=_BRAND_B, image_output="png")
    out_b = _line(gen_b)
    out_a_second = _line(gen_a)

    after = {k: plt.rcParams[k] for k in watched}
    assert after == before, (
        f"constructing/rendering two generators mutated global rcParams: {before} -> {after}"
    )
    # The two brandings genuinely differ (guard is not vacuous), and A's output
    # is independent of B.
    assert out_a_first != out_b, "brandings A and B produced identical output"
    assert out_a_first == out_a_second, "generator B bled into generator A's output"


def test_chart_style_restores_global_rcparams_after_render():
    """A render leaves the global rcParams as it found them."""
    watched = ["legend.shadow", "axes.prop_cycle", "font.size"]
    before = {k: plt.rcParams[k] for k in watched}

    gen = ChartGenerator(branding_config=_BRAND_A, image_output="png")
    _line(gen)

    after = {k: plt.rcParams[k] for k in watched}
    assert after == before, f"render leaked style into global rcParams: {before} -> {after}"
