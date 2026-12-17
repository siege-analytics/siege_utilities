"""Facet grid (shared-order small multiples) + per-channel ``RenderSpec`` (#3778).

``create_facet_grid`` is an honest facet — every panel shares ONE category
order and a panel with no plottable data is dropped (not blank-boxed) — as
distinct from ``create_dashboard``'s free composite. ``RenderSpec`` carries
per-channel DPI / canvas / byte cap and owns the degrade-DPI-once-then-drop
save so an oversized MMS is never shipped.

Both additions are additive and opt-in. Where a behaviour has a default, the
test pairs the opted-in path against the default/tamper so the coverage is
non-vacuous.
"""

import math

import pytest

matplotlib = pytest.importorskip("matplotlib")
matplotlib.use("Agg")
np = pytest.importorskip("numpy")

from matplotlib.figure import Figure  # noqa: E402

from siege_utilities.reporting.chart_generator import ChartGenerator  # noqa: E402
from siege_utilities.reporting.render_spec import RenderSpec  # noqa: E402


class FacetHarness(ChartGenerator):
    """Return the constructed matplotlib figure before the ReportLab boundary.

    Mirrors the design-language harness: reading tick labels / bar heights off
    the real figure keeps the tests independent of reportlab.
    """

    def _matplotlib_to_reportlab_image(self, fig, *args, **kwargs):
        return fig


@pytest.fixture
def charts():
    return FacetHarness()


def _single(labels, values, title="Panel"):
    return {"title": title,
            "data": {"labels": list(labels),
                     "datasets": [{"label": title, "data": list(values)}]}}


# ── shared category order across panels ──────────────────────────────────────

def test_worst_first_order_is_shared_across_panels(charts):
    # Aggregate of first dataset: A=30+5=35, B=10+1=11, C=20+3=23 → B, C, A.
    inside = _single(["A", "B", "C"], [30, 10, 20], "Inside $")
    fuel = _single(["A", "B", "C"], [5, 1, 3], "Fuel $")

    fig = charts.create_facet_grid([inside, fuel], order_by="worst_first")
    axes = [ax for ax in fig.axes if ax.get_visible()]
    assert len(axes) == 2
    orders = [[t.get_text() for t in ax.get_xticklabels()] for ax in axes]
    assert orders[0] == ["B", "C", "A"]        # worst-first
    assert orders[0] == orders[1]              # the SAME order in both panels

    # Tamper: the default (no order_by) keeps first-seen order, NOT worst-first.
    default = charts.create_facet_grid([inside, fuel])
    default_order = [t.get_text() for t in default.axes[0].get_xticklabels()]
    assert default_order == ["A", "B", "C"]


def test_best_first_inverts_the_order(charts):
    inside = _single(["A", "B", "C"], [30, 10, 20])
    fig = charts.create_facet_grid([inside], order_by="best_first")
    order = [t.get_text() for t in fig.axes[0].get_xticklabels()]
    assert order == ["A", "C", "B"]            # descending aggregate


def test_explicit_category_order_wins_over_order_by(charts):
    inside = _single(["A", "B", "C"], [30, 10, 20])
    fig = charts.create_facet_grid(
        [inside], order_by="worst_first", category_order=["C", "A", "B"])
    order = [t.get_text() for t in fig.axes[0].get_xticklabels()]
    assert order == ["C", "A", "B"]


def test_horizontal_worst_first_reads_top_to_bottom(charts):
    inside = _single(["A", "B", "C"], [30, 10, 20], "Inside $")
    fuel = _single(["A", "B", "C"], [5, 1, 3], "Fuel $")
    fig = charts.create_facet_grid(
        [inside, fuel], order_by="worst_first", orientation="horizontal")
    ax = fig.axes[0]
    # y-axis inverted → the first (worst) category sits at the top.
    bottom, top = ax.get_ylim()
    assert bottom > top
    assert [t.get_text() for t in ax.get_yticklabels()] == ["B", "C", "A"]


# ── absence ≠ zero (a missing/None category is a gap, never a 0 bar) ──────────

def test_missing_category_is_a_gap_not_a_zero(charts):
    # C exists in the shared order (via the second panel) but panel P is
    # missing it entirely; B is an explicit None. Both must be gaps.
    panel = {"title": "P",
             "data": {"labels": ["A", "B"],
                      "datasets": [{"label": "s", "data": [10, None]}]}}
    other = _single(["A", "B", "C"], [1, 2, 3], "other")
    fig = charts.create_facet_grid([panel, other], category_order=["A", "B", "C"])
    heights = [r.get_height() for r in fig.axes[0].patches]   # panel P
    assert heights[0] == 10.0
    assert math.isnan(heights[1])              # explicit None → gap
    assert math.isnan(heights[2])              # category absent from P → gap
    assert not any(h == 0.0 for h in heights)  # never silently zero-filled

    # Tamper: a real 0 IS drawn as a zero-height bar, distinct from a gap.
    with_zero = _single(["A", "B"], [10, 0])
    zfig = charts.create_facet_grid([with_zero], category_order=["A", "B"])
    zheights = [r.get_height() for r in zfig.axes[0].patches]
    assert zheights[1] == 0.0
    assert not math.isnan(zheights[1])


# ── per-panel drop when empty ────────────────────────────────────────────────

def test_empty_panel_is_dropped_not_blank_boxed(charts):
    good = _single(["A", "B"], [1, 2], "good")
    empty = {"title": "empty",
             "data": {"labels": ["A", "B"],
                      "datasets": [{"label": "s", "data": [None, None]}]}}
    fig = charts.create_facet_grid([good, empty])
    visibility = [ax.get_visible() for ax in fig.axes]
    assert visibility == [True, False]         # empty panel hidden

    # Tamper: when it DOES have data the same panel is visible.
    both = charts.create_facet_grid([good, _single(["A", "B"], [3, 4], "two")])
    assert [ax.get_visible() for ax in both.axes] == [True, True]


def test_all_empty_returns_placeholder_on_image_path():
    # The placeholder is a ReportLab Image, so this assertion needs reportlab
    # (the geo-without-GDAL lane installs matplotlib but not the reporting
    # extra); the save-path drop behaviour is covered reportlab-free below.
    pytest.importorskip("reportlab")
    empty = {"title": "empty",
             "data": {"labels": ["A"], "datasets": [{"label": "s", "data": [None]}]}}
    gen = ChartGenerator()
    result = gen.create_facet_grid([empty])
    # Image path never returns None — it returns a visible placeholder.
    assert result is not None
    assert type(result).__name__ == "Image"


def test_no_panels_raises(charts):
    with pytest.raises(RuntimeError):
        charts.create_facet_grid([])


def test_layout_overflow_raises(charts):
    panels = [_single(["A"], [1], f"p{i}") for i in range(3)]
    with pytest.raises(RuntimeError):
        charts.create_facet_grid(panels, layout="1x1")


# ── RenderSpec: per-channel profiles ─────────────────────────────────────────

def test_for_channel_profiles():
    mms = RenderSpec.for_channel("mms")
    assert mms.channel == "mms" and mms.byte_cap == 500_000 and mms.dpi == 100

    email = RenderSpec.for_channel("email")
    assert email.channel == "email" and email.byte_cap is None and email.dpi == 200

    # Unknown / empty fail safe to the capped MMS profile, not an uncapped one.
    for unknown in ("", "carrier-pigeon", "web"):
        spec = RenderSpec.for_channel(unknown)
        assert spec.channel == "mms"
        assert spec.byte_cap == 500_000


# ── RenderSpec.save_figure: degrade-DPI-once-then-drop ───────────────────────

def _fat_figure():
    fig = Figure(figsize=(6, 4), dpi=200)
    ax = fig.subplots()
    # Lots of random scatter → a large, hard-to-shrink PNG.
    rng = np.random.default_rng(0)
    ax.scatter(rng.random(4000), rng.random(4000), c=rng.random(4000))
    return fig


def test_save_figure_under_cap_returns_path(tmp_path):
    fig = Figure(figsize=(2, 2), dpi=80)
    fig.subplots().plot([0, 1], [0, 1])
    out = tmp_path / "ok.png"
    spec = RenderSpec.for_channel("mms")
    saved = spec.save_figure(fig, out)
    assert saved == str(out)
    assert out.exists()


def test_save_figure_over_cap_degrades_once_then_drops(tmp_path):
    fig = _fat_figure()
    out = tmp_path / "big.png"
    tiny = RenderSpec("mms", dpi=200, figsize=(6, 4), byte_cap=2_000, fmt="png")
    saved = tiny.save_figure(fig, out)
    assert saved is None                       # never ships an over-cap image
    assert not out.exists()                    # and the oversized file is removed

    # Tamper: with NO byte cap the very same figure is saved and kept.
    fig2 = _fat_figure()
    out2 = tmp_path / "uncapped.png"
    uncapped = RenderSpec("email", dpi=200, figsize=(6, 4), byte_cap=None)
    assert uncapped.save_figure(fig2, out2) == str(out2)
    assert out2.exists()


def test_facet_grid_save_mode_over_cap_returns_none(tmp_path):
    inside = _single(["A", "B", "C"], [30, 10, 20], "Inside $")
    fuel = _single(["A", "B", "C"], [5, 1, 3], "Fuel $")
    out = tmp_path / "digest.png"
    tiny = RenderSpec("mms", dpi=200, figsize=(6, 3.2), byte_cap=500, fmt="png")
    gen = ChartGenerator()
    result = gen.create_facet_grid(
        [inside, fuel], order_by="worst_first", orientation="horizontal",
        render_spec=tiny, output_path=str(out))
    assert result is None
    assert not out.exists()


def test_facet_grid_save_mode_under_cap_returns_path(tmp_path):
    inside = _single(["A", "B", "C"], [30, 10, 20], "Inside $")
    fuel = _single(["A", "B", "C"], [5, 1, 3], "Fuel $")
    out = tmp_path / "digest.png"
    gen = ChartGenerator()
    result = gen.create_facet_grid(
        [inside, fuel], order_by="worst_first", orientation="horizontal",
        render_spec=RenderSpec.for_channel("email"), output_path=str(out))
    assert result == str(out)
    assert out.exists()
