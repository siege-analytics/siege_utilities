"""Region / planogram choropleth geom (#3779, folds #3763).

The region choropleth is a non-geographic, value-shaded tile geom; the
planogram choropleth is its retail specialisation. These tests pair each
design law against the case that would violate it, so a regression in the
implementation flips a concrete assertion rather than silently degrading.

Design laws under test:
* sequential ramp resolution (explicit stops / branding / default);
* mandatory colour-bar legend, always present;
* absence ≠ zero (a missing metric is a hatched "no data" tile, excluded
  from the colour scale — distinct from a real zero);
* tile width proportional to the weight within a row;
* direct in-tile labels;
* a portfolio outline on the selected subset;
* no external tile host / CDN / web font (offline, first-party render).
"""

from __future__ import annotations

import pytest

matplotlib = pytest.importorskip("matplotlib")
matplotlib.use("Agg")

import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.colors import to_rgba

from siege_utilities.reporting.chart_generator import (
    ChartGenerator,
    create_planogram_choropleth,
    create_region_choropleth,
)
from siege_utilities.reporting.engines.planogram_engine import (
    _NO_DATA_FACE,
    _contrast_text_color,
)

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _close_figures():
    yield
    plt.close("all")


@pytest.fixture
def gen():
    return ChartGenerator()


@pytest.fixture
def planogram_df():
    return pd.DataFrame(
        {
            "product": ["Coke", "Diet Coke", "Sprite", "Fanta", "Tab"],
            "facings": [6, 4, 2, 2, 1],
            "shelf": ["top", "top", "top", "bottom", "bottom"],
            "share": [32.0, 18.0, 9.0, None, 4.0],  # Fanta has no datum
            "portfolio": [True, True, True, False, False],
        }
    )


def _build(gen, df, **kw):
    return gen._build_region_choropleth_figure(
        df["product"].tolist(),
        df["share"].tolist(),
        weights=df["facings"].tolist(),
        rows=df["shelf"].tolist(),
        outline_mask=df["portfolio"].tolist(),
        legend_label="share %",
        **kw,
    )


# --------------------------------------------------------------------------- #
# Tile layout + weighting
# --------------------------------------------------------------------------- #
class TestLayout:
    def test_one_tile_per_region(self, gen, planogram_df):
        _fig, _ax, pl = _build(gen, planogram_df)
        assert len(pl) == len(planogram_df)
        assert {p["label"] for p in pl} == set(planogram_df["product"])

    def test_tile_width_proportional_to_weight(self, gen, planogram_df):
        """Width ∝ facings within the row (tamper: equal widths would fail)."""
        _fig, _ax, pl = _build(gen, planogram_df)
        top = {p["label"]: p["width"] for p in pl if p["row"] == "top"}
        # facings 6:4:2 → widths in the same ratio.
        assert top["Coke"] == pytest.approx(3 * top["Sprite"], rel=1e-6)
        assert top["Diet Coke"] == pytest.approx(2 * top["Sprite"], rel=1e-6)

    def test_equal_width_when_no_weights(self, gen):
        labels = ["a", "b", "c"]
        _fig, _ax, pl = gen._build_region_choropleth_figure(
            labels, [1.0, 2.0, 3.0], weights=None, rows=None
        )
        widths = [p["width"] for p in pl]
        assert widths[0] == pytest.approx(widths[1]) == pytest.approx(widths[2])

    def test_rows_stack_top_first(self, gen, planogram_df):
        _fig, _ax, pl = _build(gen, planogram_df)
        top_y = next(p["y"] for p in pl if p["row"] == "top")
        bottom_y = next(p["y"] for p in pl if p["row"] == "bottom")
        assert top_y > bottom_y  # first-seen row drawn at the top


# --------------------------------------------------------------------------- #
# Absence ≠ zero
# --------------------------------------------------------------------------- #
class TestAbsenceNotZero:
    def test_missing_metric_is_no_data_not_min(self, gen, planogram_df):
        _fig, _ax, pl = _build(gen, planogram_df)
        fanta = next(p for p in pl if p["label"] == "Fanta")
        assert fanta["is_na"] is True
        assert fanta["value"] is None
        # The no-data fill is the neutral grey, NOT the ramp minimum colour.
        assert to_rgba(fanta["facecolor"]) == to_rgba(_NO_DATA_FACE)

    def test_zero_differs_from_missing(self, gen):
        """A real 0 is shaded on the ramp; None is the no-data fill. Tamper:
        treating None as 0 would make these two colours identical."""
        labels = ["zero", "absent", "high"]
        _fig, _ax, pl = gen._build_region_choropleth_figure(
            labels, [0.0, None, 10.0]
        )
        by = {p["label"]: p for p in pl}
        assert by["absent"]["is_na"] is True
        assert by["zero"]["is_na"] is False
        assert to_rgba(by["zero"]["facecolor"]) != to_rgba(by["absent"]["facecolor"])

    def test_missing_excluded_from_scale(self, gen):
        """The scale bounds come from finite data only; a NaN tile must not
        enter the range. Tamper: folding the absent value in as 0 would drop
        vmin from 10 to 0 and recolour the 'a' tile."""
        labels = ["a", "b", "absent"]
        _f1, _a1, pl_finite = gen._build_region_choropleth_figure(
            ["a", "b"], [10.0, 20.0]
        )
        _f2, _a2, pl_withna = gen._build_region_choropleth_figure(
            labels, [10.0, 20.0, None]
        )
        # 'a' is the scale minimum in both; its colour is unchanged by adding
        # a NaN tile (it would change if the NaN were scaled in as a 0).
        ca_finite = next(p["facecolor"] for p in pl_finite if p["label"] == "a")
        ca_withna = next(p["facecolor"] for p in pl_withna if p["label"] == "a")
        assert to_rgba(ca_finite) == to_rgba(ca_withna)


# --------------------------------------------------------------------------- #
# Mandatory legend
# --------------------------------------------------------------------------- #
class TestLegend:
    def test_colorbar_always_present(self, gen, planogram_df):
        fig, _ax, _pl = _build(gen, planogram_df)
        # The primary axes plus at least the colour-bar axes.
        assert len(fig.axes) >= 2

    def test_colorbar_present_even_when_all_values_equal(self, gen):
        fig, _ax, _pl = gen._build_region_choropleth_figure(
            ["a", "b", "c"], [5.0, 5.0, 5.0]
        )
        assert len(fig.axes) >= 2

    def test_no_data_key_only_when_absent_present(self, gen):
        fig_na, ax_na, _ = gen._build_region_choropleth_figure(
            ["a", "b"], [1.0, None], na_label="no data"
        )
        assert ax_na.get_legend() is not None
        fig_ok, ax_ok, _ = gen._build_region_choropleth_figure(
            ["a", "b"], [1.0, 2.0]
        )
        assert ax_ok.get_legend() is None


# --------------------------------------------------------------------------- #
# Sequential ramp resolution
# --------------------------------------------------------------------------- #
class TestSequentialRamp:
    def test_explicit_stops_used(self, gen):
        cmap = gen._resolve_sequential_cmap(
            sequential_colors=["#000000", "#ff0000"]
        )
        assert to_rgba(cmap(0.0)) == pytest.approx(to_rgba("#000000"), abs=1e-6)
        assert to_rgba(cmap(1.0)) == pytest.approx(to_rgba("#ff0000"), abs=1e-6)

    def test_single_stop_rejected(self, gen):
        with pytest.raises(ValueError):
            gen._resolve_sequential_cmap(sequential_colors=["#000000"])

    def test_branding_chart_sequential_used(self):
        g = ChartGenerator(branding_config={"chart_sequential": ["#001122", "#aabbcc"]})
        cmap = g._resolve_sequential_cmap()
        assert to_rgba(cmap(1.0)) == pytest.approx(to_rgba("#aabbcc"), abs=1e-6)

    def test_default_ramp_is_sequential(self, gen):
        """With no branding ramp, the default must be a known sequential map,
        not a diverging one."""
        cmap = gen._resolve_sequential_cmap()
        assert cmap.name == "YlOrRd"

    def test_explicit_stops_override_branding(self):
        g = ChartGenerator(branding_config={"chart_sequential": ["#001122", "#aabbcc"]})
        cmap = g._resolve_sequential_cmap(sequential_colors=["#000000", "#ffffff"])
        assert to_rgba(cmap(1.0)) == pytest.approx(to_rgba("#ffffff"), abs=1e-6)


# --------------------------------------------------------------------------- #
# Direct labels + outline
# --------------------------------------------------------------------------- #
class TestLabelsAndOutline:
    def test_direct_labels_drawn(self, gen, planogram_df):
        _fig, ax, _pl = _build(gen, planogram_df)
        texts = {t.get_text() for t in ax.texts}
        assert any("Coke" in t for t in texts)
        # The value is shown directly in the tile, not only in the legend.
        assert any("32" in t for t in texts)

    def test_labels_suppressed_when_disabled(self, gen, planogram_df):
        _fig, ax, _pl = _build(gen, planogram_df, show_values=False)
        assert not ax.texts

    def test_outline_marks_selected_subset(self, gen, planogram_df):
        _fig, _ax, pl = _build(gen, planogram_df)
        outlined = {p["label"] for p in pl if p["outlined"]}
        assert outlined == {"Coke", "Diet Coke", "Sprite"}

    def test_contrast_text_color(self):
        assert _contrast_text_color("#ffffff") == "#111111"
        assert _contrast_text_color("#000000") == "#ffffff"


# --------------------------------------------------------------------------- #
# Public API + planogram delegation
# --------------------------------------------------------------------------- #
class TestPublicApi:
    def test_region_choropleth_returns_image(self, gen):
        pytest.importorskip("reportlab")
        df = pd.DataFrame({"r": ["a", "b"], "v": [1.0, 2.0]})
        img = gen.create_region_choropleth(df, region_column="r", value_column="v")
        assert img is not None

    def test_planogram_delegates_facings_to_width(self, gen, planogram_df):
        """The module-level planogram wrapper maps facings→width, shelf→rows,
        portfolio→outline via the region renderer."""
        pytest.importorskip("reportlab")
        img = create_planogram_choropleth(
            planogram_df,
            product_column="product",
            metric_column="share",
            facings_column="facings",
            shelf_column="shelf",
            portfolio_column="portfolio",
        )
        assert img is not None

    def test_region_requires_columns(self, gen):
        df = pd.DataFrame({"r": ["a"], "v": [1.0]})
        with pytest.raises(RuntimeError):
            gen.create_region_choropleth(df, region_column=None, value_column="v")

    def test_module_wrapper_region(self):
        pytest.importorskip("reportlab")
        df = pd.DataFrame({"r": ["a", "b"], "v": [1.0, 2.0]})
        assert create_region_choropleth(df, region_column="r", value_column="v") is not None


# --------------------------------------------------------------------------- #
# Offline / first-party only (no external tile host, CDN, or web font)
# --------------------------------------------------------------------------- #
class TestOfflineRender:
    def test_engine_has_no_tile_or_network_dependency(self):
        """The geom must render without any external tile/CDN/font host: its
        engine source references no tile provider, folium, or http(s) URL."""
        import inspect

        import siege_utilities.reporting.engines.planogram_engine as mod

        src = inspect.getsource(mod)
        lowered = src.lower()
        for needle in (
            "http://", "https://", "folium", "openstreetmap", "cartodb",
            "mapbox", "xyzservices", ".tile.", "tile_provider", "basemap",
        ):
            assert needle not in lowered, f"unexpected external reference: {needle!r}"

    def test_renders_without_folium(self, gen, planogram_df, monkeypatch):
        """Rendering must not depend on folium being importable."""
        pytest.importorskip("reportlab")
        import sys

        monkeypatch.setitem(sys.modules, "folium", None)
        img = gen.create_planogram_choropleth(
            planogram_df, product_column="product", metric_column="share",
            facings_column="facings", shelf_column="shelf",
        )
        assert img is not None
