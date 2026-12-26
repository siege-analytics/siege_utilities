"""Schematic (frame-based) choropleth geom (#3779, folds #3763).

A schematic choropleth shades any user-defined set of named regions (a
*frame*) by a quantity. The cooler/planogram is just the first frame; a frame
can also be a grid or arbitrary custom polygons. These tests cover the
matplotlib-free frame layer (`schematic_frames`) and the rendering geom, and
pair each design law against the case that violates it so a regression flips a
concrete assertion.

Design laws under test:
* sequential ramp resolution (explicit stops / branding / default);
* mandatory colour-bar legend, always present;
* absence is neither zero nor an omitted gap (a missing value → a hatched
  "no data" region, excluded from the colour scale);
* frame geometry: weight-proportional cells, grid/custom builders, centroids;
* a typo guard (values naming a region not in the frame is an error);
* direct in-region labels;
* an outline on the selected subset;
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
    create_schematic_choropleth,
)
from siege_utilities.reporting.engines.schematic_engine import (
    _NO_DATA_FACE,
    _contrast_text_color,
)
from siege_utilities.reporting.schematic_frames import (
    FrameSpec,
    Region,
    grid_frame,
    planogram_frame,
    polygon_frame,
    shelf_frame,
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
def cooler():
    # Two shelves; Fanta is deliberately left without a value downstream.
    return planogram_frame([
        [("Coke", 6), ("Diet Coke", 4), ("Sprite", 2)],
        [("Fanta", 2), ("Tab", 1)],
    ])


# --------------------------------------------------------------------------- #
# Frame layer (matplotlib-free)
# --------------------------------------------------------------------------- #
class TestFrameSpec:
    def test_region_centroid_default_anchor(self):
        r = Region("unit", [(0, 0), (2, 0), (2, 2), (0, 2)])
        assert r.anchor == (1.0, 1.0)

    def test_region_explicit_anchor_wins(self):
        r = Region("x", [(0, 0), (1, 0), (1, 1), (0, 1)], label_anchor=(0.1, 0.9))
        assert r.anchor == (0.1, 0.9)

    def test_region_requires_three_vertices(self):
        with pytest.raises(ValueError):
            Region("bad", [(0, 0), (1, 1)])

    def test_frame_rejects_duplicate_names(self):
        with pytest.raises(ValueError):
            FrameSpec("f", (
                Region("a", [(0, 0), (1, 0), (1, 1)]),
                Region("a", [(1, 0), (2, 0), (2, 1)]),
            ))

    def test_shelf_frame_weight_proportional_widths(self):
        """Cell width ∝ weight within a row. Tamper: equal widths would fail."""
        f = shelf_frame([[("a", 6), ("b", 2)]], gap=0.0)
        widths = {}
        for r in f.regions:
            xs = [x for x, _ in r.vertices]
            widths[r.name] = max(xs) - min(xs)
        assert widths["a"] == pytest.approx(3 * widths["b"], rel=1e-9)

    def test_shelf_frame_rows_stack_top_first(self):
        f = shelf_frame([["top"], ["bottom"]], gap=0.0)
        y = {r.name: min(y for _, y in r.vertices) for r in f.regions}
        assert y["top"] > y["bottom"]

    def test_grid_frame_names_and_shape(self):
        f = grid_frame(2, 2, row_labels=["A", "B"], col_labels=["1", "2"])
        assert set(f.region_names()) == {"A/1", "A/2", "B/1", "B/2"}

    def test_planogram_frame_accepts_mappings(self):
        f = planogram_frame([[{"product": "P", "facings": 3}, {"name": "Q", "facings": 1}]])
        assert set(f.region_names()) == {"P", "Q"}

    def test_polygon_frame_custom_regions(self):
        f = polygon_frame({"ring": [(0, 0), (2, 0), (1, 2)]}, name="boxing")
        assert f.name == "boxing"
        assert f.region_names() == ("ring",)

    def test_frame_bounds(self):
        f = polygon_frame({"z": [(1, 1), (3, 1), (3, 4)]})
        assert f.bounds() == (1.0, 1.0, 3.0, 4.0)


# --------------------------------------------------------------------------- #
# Absence ≠ zero ≠ gap
# --------------------------------------------------------------------------- #
class TestAbsenceNotZeroNotGap:
    def test_missing_value_is_no_data_region(self, gen, cooler):
        _f, _ax, pl = gen._build_schematic_figure(
            cooler, {"Coke": 32, "Diet Coke": 18, "Sprite": 9, "Tab": 4}
        )
        fanta = next(p for p in pl if p["name"] == "Fanta")
        assert fanta["is_na"] is True and fanta["value"] is None
        # Drawn as the neutral no-data fill, NOT the ramp minimum, NOT omitted.
        assert to_rgba(fanta["facecolor"]) == to_rgba(_NO_DATA_FACE)
        # Every frame region is rendered — no gaps.
        assert len(pl) == len(cooler.regions)

    def test_zero_differs_from_missing(self, gen):
        f = polygon_frame({
            "zero": [(0, 0), (1, 0), (1, 1), (0, 1)],
            "absent": [(1, 0), (2, 0), (2, 1), (1, 1)],
            "high": [(2, 0), (3, 0), (3, 1), (2, 1)],
        })
        _f, _ax, pl = gen._build_schematic_figure(f, {"zero": 0.0, "high": 10.0})
        by = {p["name"]: p for p in pl}
        assert by["absent"]["is_na"] is True
        assert by["zero"]["is_na"] is False
        assert to_rgba(by["zero"]["facecolor"]) != to_rgba(by["absent"]["facecolor"])

    def test_missing_excluded_from_scale(self, gen):
        """The scale uses finite data only; folding an absent region in as 0
        would drop vmin and recolour the min tile."""
        f2 = polygon_frame({
            "a": [(0, 0), (1, 0), (1, 1), (0, 1)],
            "b": [(1, 0), (2, 0), (2, 1), (1, 1)],
        })
        f3 = polygon_frame({
            "a": [(0, 0), (1, 0), (1, 1), (0, 1)],
            "b": [(1, 0), (2, 0), (2, 1), (1, 1)],
            "absent": [(2, 0), (3, 0), (3, 1), (2, 1)],
        })
        _f1, _a1, pl2 = gen._build_schematic_figure(f2, {"a": 10.0, "b": 20.0})
        _f2, _a2, pl3 = gen._build_schematic_figure(f3, {"a": 10.0, "b": 20.0})
        ca2 = next(p["facecolor"] for p in pl2 if p["name"] == "a")
        ca3 = next(p["facecolor"] for p in pl3 if p["name"] == "a")
        assert to_rgba(ca2) == to_rgba(ca3)


# --------------------------------------------------------------------------- #
# Mandatory legend
# --------------------------------------------------------------------------- #
class TestLegend:
    def test_colorbar_always_present(self, gen, cooler):
        fig, _ax, _pl = gen._build_schematic_figure(cooler, {"Coke": 1})
        assert len(fig.axes) >= 2

    def test_colorbar_present_even_when_all_values_equal(self, gen):
        f = grid_frame(1, 3)
        fig, _ax, _pl = gen._build_schematic_figure(
            f, {"r0c0": 5.0, "r0c1": 5.0, "r0c2": 5.0}
        )
        assert len(fig.axes) >= 2

    def test_no_data_key_only_when_absent_present(self, gen):
        f = grid_frame(1, 2)
        _fig, ax_na, _ = gen._build_schematic_figure(f, {"r0c0": 1.0})
        assert ax_na.get_legend() is not None
        _fig2, ax_ok, _ = gen._build_schematic_figure(f, {"r0c0": 1.0, "r0c1": 2.0})
        assert ax_ok.get_legend() is None


# --------------------------------------------------------------------------- #
# Sequential ramp resolution
# --------------------------------------------------------------------------- #
class TestSequentialRamp:
    def test_explicit_stops_used(self, gen):
        cmap = gen._resolve_sequential_cmap(sequential_colors=["#000000", "#ff0000"])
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
        cmap = gen._resolve_sequential_cmap()
        assert cmap.name == "YlOrRd"

    def test_explicit_stops_override_branding(self):
        g = ChartGenerator(branding_config={"chart_sequential": ["#001122", "#aabbcc"]})
        cmap = g._resolve_sequential_cmap(sequential_colors=["#000000", "#ffffff"])
        assert to_rgba(cmap(1.0)) == pytest.approx(to_rgba("#ffffff"), abs=1e-6)


# --------------------------------------------------------------------------- #
# Labels, outline, typo guard
# --------------------------------------------------------------------------- #
class TestLabelsOutlineGuard:
    def test_direct_labels_drawn(self, gen, cooler):
        _f, ax, _pl = gen._build_schematic_figure(cooler, {"Coke": 32})
        texts = {t.get_text() for t in ax.texts}
        assert any("Coke" in t for t in texts)
        assert any("32" in t for t in texts)

    def test_labels_suppressed_when_disabled(self, gen, cooler):
        _f, ax, _pl = gen._build_schematic_figure(cooler, {"Coke": 32}, show_values=False)
        assert not ax.texts

    def test_outline_marks_selected_subset(self, gen, cooler):
        _f, _ax, pl = gen._build_schematic_figure(
            cooler, {"Coke": 1, "Diet Coke": 2}, outline_names=["Coke", "Diet Coke"]
        )
        assert {p["name"] for p in pl if p["outlined"]} == {"Coke", "Diet Coke"}

    def test_values_typo_guard(self, gen, cooler):
        with pytest.raises(ValueError):
            gen._build_schematic_figure(cooler, {"Pepsi": 1})

    def test_outline_typo_guard(self, gen, cooler):
        with pytest.raises(ValueError):
            gen._build_schematic_figure(cooler, {"Coke": 1}, outline_names=["Pepsi"])

    def test_contrast_text_color(self):
        assert _contrast_text_color("#ffffff") == "#111111"
        assert _contrast_text_color("#000000") == "#ffffff"


# --------------------------------------------------------------------------- #
# Public API + DataFrame wrappers
# --------------------------------------------------------------------------- #
class TestPublicApi:
    def test_schematic_returns_image(self, gen):
        pytest.importorskip("reportlab")
        f = polygon_frame({"a": [(0, 0), (1, 0), (1, 1)]})
        img = gen.create_schematic_choropleth(f, {"a": 1.0})
        # A drawable ReportLab Image with positive width (#2538), not just non-None.
        assert hasattr(img, "drawOn") and img.drawWidth > 0

    def test_module_wrapper_schematic(self):
        pytest.importorskip("reportlab")
        f = grid_frame(1, 2)
        img = create_schematic_choropleth(f, {"r0c0": 1, "r0c1": 2})
        assert hasattr(img, "drawOn") and img.drawWidth > 0

    def test_region_choropleth_from_dataframe(self):
        pytest.importorskip("reportlab")
        df = pd.DataFrame({"r": ["a", "b"], "v": [1.0, 2.0], "w": [3, 1]})
        img = create_region_choropleth(
            df, region_column="r", value_column="v", weight_column="w"
        )
        assert hasattr(img, "drawOn") and img.drawWidth > 0

    def test_planogram_choropleth_from_dataframe(self):
        pytest.importorskip("reportlab")
        df = pd.DataFrame({
            "product": ["Coke", "Sprite", "Fanta"],
            "facings": [6, 3, 2],
            "shelf": ["top", "top", "bottom"],
            "share": [32.0, 9.0, None],
            "portfolio": [True, True, False],
        })
        img = create_planogram_choropleth(
            df, product_column="product", metric_column="share",
            facings_column="facings", shelf_column="shelf",
            portfolio_column="portfolio",
        )
        assert hasattr(img, "drawOn") and img.drawWidth > 0

    def test_region_requires_columns(self, gen):
        df = pd.DataFrame({"r": ["a"], "v": [1.0]})
        with pytest.raises(RuntimeError):
            gen.create_region_choropleth(df, region_column=None, value_column="v")

    def test_planogram_delegates_to_schematic_frame(self):
        """The planogram wrapper builds a frame whose regions are the products
        and whose widths come from facings — proving it funnels into the
        general geom rather than a bespoke path."""
        df = pd.DataFrame({
            "product": ["Coke", "Sprite"],
            "facings": [6, 2],
            "shelf": ["top", "top"],
            "share": [30.0, 10.0],
        })
        from siege_utilities.reporting.engines.schematic_engine import (
            _frame_and_values_from_dataframe,
        )
        frame, values, _outline = _frame_and_values_from_dataframe(
            df, "product", "share", weight_column="facings",
            row_column="shelf", outline_column=None, frame_name="planogram",
        )
        assert set(frame.region_names()) == {"Coke", "Sprite"}
        w = {}
        for r in frame.regions:
            xs = [x for x, _ in r.vertices]
            w[r.name] = max(xs) - min(xs)
        assert w["Coke"] == pytest.approx(3 * w["Sprite"], rel=1e-6)
        assert values == {"Coke": 30.0, "Sprite": 10.0}


# --------------------------------------------------------------------------- #
# Offline / first-party only (no external tile host, CDN, or web font)
# --------------------------------------------------------------------------- #
class TestOfflineRender:
    def test_engine_has_no_tile_or_network_dependency(self):
        import inspect

        import siege_utilities.reporting.engines.schematic_engine as mod
        import siege_utilities.reporting.schematic_frames as frames

        for module in (mod, frames):
            lowered = inspect.getsource(module).lower()
            for needle in (
                "http://", "https://", "folium", "openstreetmap", "cartodb",
                "mapbox", "xyzservices", ".tile.", "tile_provider", "basemap",
            ):
                assert needle not in lowered, f"unexpected external ref {needle!r} in {module.__name__}"

    def test_renders_without_folium(self, gen, cooler, monkeypatch):
        pytest.importorskip("reportlab")
        import sys

        monkeypatch.setitem(sys.modules, "folium", None)
        img = gen.create_schematic_choropleth(cooler, {"Coke": 32, "Sprite": 9})
        # Degraded render (no folium) still yields a drawable Image (#2538).
        assert hasattr(img, "drawOn") and img.drawWidth > 0
