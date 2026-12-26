"""Maps must not silently drop or misplace geographic units (#1540).

Covers:
1. hex_tile_layout(components="auto") orders components by geographic
   centroid, so a component west of the main block stays west.
2. An explicit components list that omits a code raises rather than
   silently dropping it.
3. hex_tile_map proportional sizing uses |value|, so negatives/zeros draw
   a visible (non-zero-area) hex.
4. create_advanced_choropleth draws unmatched polygons and warns.
"""

from __future__ import annotations

import logging

import pandas as pd
import pytest

gpd = pytest.importorskip("geopandas")
from shapely.geometry import box  # noqa: E402


# --- Item 1: component ordering -------------------------------------------

@pytest.fixture
def block_plus_west():
    """A 3x3 contiguous block far east, plus one lone polygon far west."""
    rows = []
    for i in range(3):
        for j in range(3):
            rows.append({"code": f"blk_{i}{j}", "geometry": box(10 + j, i, 11 + j, i + 1)})
    rows.append({"code": "WEST", "geometry": box(0, 0, 1, 1)})
    return gpd.GeoDataFrame(rows, geometry="geometry")


def test_west_component_stays_west(block_plus_west):
    from siege_utilities.reporting.hex_cartogram.layouts import hex_tile_layout

    layout = hex_tile_layout(block_plus_west, code_col="code", algorithm="greedy")
    q_by_code = {str(r["code"]): int(r["q"]) for _, r in layout.iterrows()}
    west_q = q_by_code["WEST"]
    block_q_min = min(q for code, q in q_by_code.items() if code != "WEST")
    assert west_q < block_q_min, (
        f"WEST component at q={west_q} should be left of the block "
        f"(min q={block_q_min})"
    )


# --- Item 2: explicit components must cover every code --------------------

def test_explicit_components_omitting_a_code_raises(block_plus_west):
    from siege_utilities.reporting.hex_cartogram.layouts import hex_tile_layout

    all_codes = [str(r["code"]) for _, r in block_plus_west.iterrows()]
    partial = [[c for c in all_codes if c != "WEST"]]  # drop WEST
    with pytest.raises(ValueError, match="omits codes"):
        hex_tile_layout(
            block_plus_west, code_col="code", algorithm="greedy",
            components=partial,
        )


def test_explicit_components_covering_all_codes_ok(block_plus_west):
    from siege_utilities.reporting.hex_cartogram.layouts import hex_tile_layout

    all_codes = [str(r["code"]) for _, r in block_plus_west.iterrows()]
    groups = [[c for c in all_codes if c != "WEST"], ["WEST"]]
    layout = hex_tile_layout(
        block_plus_west, code_col="code", algorithm="greedy", components=groups,
    )
    assert len(layout) == len(all_codes)
    assert "WEST" in set(str(r["code"]) for _, r in layout.iterrows())


# --- Item 3: negative / zero values stay visible --------------------------

def test_value_scale_negative_is_nonzero():
    from siege_utilities.reporting.hex_cartogram.renderer import _value_scale, Sizing

    # A margin of -5 with max magnitude 5 should render full-size, not vanish.
    assert _value_scale(-5.0, 5.0, Sizing.VALUE_PROPORTIONAL) == pytest.approx(1.0)
    assert _value_scale(-1.0, 5.0, Sizing.VALUE_PROPORTIONAL) > 0.0
    assert _value_scale(-1.0, 5.0, Sizing.VALUE_SQRT) > 0.0


def test_value_scale_zero_keeps_visible_outline():
    from siege_utilities.reporting.hex_cartogram.renderer import (
        _value_scale, Sizing, _MIN_VISIBLE_SCALE,
    )
    assert _value_scale(0.0, 5.0, Sizing.VALUE_PROPORTIONAL) >= _MIN_VISIBLE_SCALE
    assert _value_scale(0.0, 5.0, Sizing.VALUE_PROPORTIONAL) > 0.0


def test_hex_tile_map_renders_all_negative_series():
    pytest.importorskip("matplotlib")
    from siege_utilities.reporting.hex_cartogram.layouts import hex_tile_layout
    from siege_utilities.reporting.hex_cartogram.renderer import hex_tile_map

    gdf = gpd.GeoDataFrame(
        [{"code": "A", "geometry": box(0, 0, 1, 1)},
         {"code": "B", "geometry": box(1, 0, 2, 1)}],
        geometry="geometry",
    )
    layout = hex_tile_layout(gdf, code_col="code", algorithm="greedy")
    values = pd.Series({"A": -10.0, "B": -2.0})
    fig = hex_tile_map(values, layout, sizing="value_proportional")
    # Proportional sizing uses |value| (#1540/#2538): the -10 hex must be
    # LARGER than the -2 hex, area ratio |−10|/|−2| = 5 — not merely a non-None
    # figure that could ignore the magnitudes/signs.
    import numpy as np

    areas = []
    for patch in fig.axes[0].patches:
        xy = patch.get_xy()
        x, y = xy[:, 0], xy[:, 1]
        areas.append(0.5 * abs(np.dot(x, np.roll(y, 1)) - np.dot(y, np.roll(x, 1))))
    assert len(areas) == 2
    assert abs(max(areas) / min(areas) - 5.0) < 0.05


# --- Item 4: advanced choropleth draws unmatched polygons -----------------

def test_advanced_choropleth_draws_unmatched_and_warns(caplog):
    pytest.importorskip("matplotlib")
    # create_advanced_choropleth returns a ReportLab Image, so the no-reportlab
    # ("geo without GDAL") CI job must skip this rather than error (#1540).
    pytest.importorskip("reportlab")
    from siege_utilities.reporting.chart_generator import ChartGenerator

    geo = gpd.GeoDataFrame(
        [{"region": "A", "geometry": box(0, 0, 1, 1)},
         {"region": "B", "geometry": box(1, 0, 2, 1)},
         {"region": "C", "geometry": box(2, 0, 3, 1)},
         {"region": "D", "geometry": box(3, 0, 4, 1)}],
        geometry="geometry",
    )
    # D has no data row.
    data = pd.DataFrame({"region": ["A", "B", "C"], "val": [1.0, 5.0, 9.0]})

    engine = ChartGenerator()

    # Capture the rendered figure so we can confirm the unmatched polygon is
    # actually drawn (not merely that a warning fired).
    captured = {}
    real = engine._matplotlib_to_reportlab_image

    def _capture(fig, width, height):
        captured["fig"] = fig
        return real(fig, width, height)

    engine._matplotlib_to_reportlab_image = _capture

    with caplog.at_level(logging.WARNING):
        img = engine.create_advanced_choropleth(
            data, geo, location_column="region", value_column="val",
            classification="equal_interval", bins=3,
        )
    assert img is not None
    assert any("no matching data" in rec.message for rec in caplog.records)

    # All four polygons (including unmatched D) must be drawn: three in the
    # data layer plus one in the "no data" layer.
    ax = captured["fig"].axes[0]
    total_paths = sum(len(c.get_paths()) for c in ax.collections)
    assert total_paths == 4, f"expected all 4 polygons drawn, got {total_paths}"
