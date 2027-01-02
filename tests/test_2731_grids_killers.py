"""Mutation-kill coverage for grids.py default resolutions + region-cover routing (#2731).

`index_points` / `index_polygon` pick a DEFAULT H3 resolution / S2 level when the
caller omits it, and route S2 polygons to single-level vs region-cover coverage.
A mutated default (e.g. S2 level 12 -> 11/13) silently indexes at the WRONG
resolution — a correctness defect. These tests pin the defaults by capturing the
argument forwarded to the (patched) underlying h3/s2 function, which drives the
REAL grids dispatch/default-selection code.
"""
from __future__ import annotations

import pandas as pd
import pytest
from shapely.geometry import box

from siege_utilities.geo import grids
import siege_utilities.geo.h3_utils as h3u
import siege_utilities.geo.s2_utils as s2u


@pytest.fixture
def df():
    return pd.DataFrame({"lat": [40.0], "lon": [-86.0]})


def test_index_points_default_s2_level_is_12(df, monkeypatch) -> None:
    captured = {}
    monkeypatch.setattr(s2u, "s2_index_points",
                        lambda d, la, lo, level, **k: captured.setdefault("level", level) or pd.Series(["x"]))
    grids.index_points(df, "lat", "lon", grid="s2")
    assert captured["level"] == 12


def test_index_points_default_h3_resolution_is_8(df, monkeypatch) -> None:
    captured = {}
    monkeypatch.setattr(h3u, "h3_index_points",
                        lambda d, la, lo, resolution: captured.setdefault("res", resolution) or pd.Series(["x"]))
    grids.index_points(df, "lat", "lon", grid="h3")
    assert captured["res"] == 8


def test_index_polygon_default_h3_resolution_is_8(monkeypatch) -> None:
    captured = {}
    monkeypatch.setattr(h3u, "h3_index_polygon",
                        lambda g, resolution: captured.setdefault("res", resolution) or {"x"})
    grids.index_polygon(box(0, 0, 1, 1), grid="h3")
    assert captured["res"] == 8


def test_index_polygon_default_s2_level_and_refine(monkeypatch) -> None:
    captured = {}
    monkeypatch.setattr(s2u, "s2_index_polygon",
                        lambda g, level, refine, as_signed: captured.update(level=level, refine=refine) or {1})
    grids.index_polygon(box(0, 0, 1, 1), grid="s2")
    assert captured["level"] == 12
    assert captured["refine"] is True  # default refine must stay True


def test_index_points_grid_is_keyword_only(df) -> None:
    # The `*` marker makes grid/resolution/level keyword-only; mutated to `/`
    # this positional call would stop raising.
    with pytest.raises(TypeError):
        grids.index_points(df, "lat", "lon", "s2")  # positional grid


def test_index_polygon_grid_is_keyword_only() -> None:
    with pytest.raises(TypeError):
        grids.index_polygon(box(0, 0, 1, 1), "s2")  # positional grid


def test_index_polygon_region_cover_defaults(monkeypatch) -> None:
    captured = {}
    monkeypatch.setattr(s2u, "s2_region_cover",
                        lambda g, min_level, max_level, max_cells, as_signed: captured.update(
                            min_level=min_level, max_level=max_level, max_cells=max_cells) or [1])
    # Trigger region-cover by passing ONLY max_cells -> the other two take defaults.
    grids.index_polygon(box(0, 0, 1, 1), grid="s2", max_cells=50)
    assert captured["min_level"] == 0
    assert captured["max_level"] == 30
    # Trigger via min_level only -> max_cells takes its default 100.
    captured.clear()
    monkeypatch.setattr(s2u, "s2_region_cover",
                        lambda g, min_level, max_level, max_cells, as_signed: captured.update(
                            max_cells=max_cells) or [1])
    grids.index_polygon(box(0, 0, 1, 1), grid="s2", min_level=5)
    assert captured["max_cells"] == 100


def test_index_polygon_min_level_alone_selects_region_cover(monkeypatch) -> None:
    # `max_cells is not None or min_level is not None or max_level is not None`
    # mutated to `... or (min_level is not None and max_level is not None)` would
    # NOT route a min_level-only call to region cover.
    calls = {"region": 0, "single": 0}
    monkeypatch.setattr(s2u, "s2_region_cover",
                        lambda g, min_level, max_level, max_cells, as_signed: calls.update(region=calls["region"] + 1) or [1])
    monkeypatch.setattr(s2u, "s2_index_polygon",
                        lambda g, level, refine, as_signed: calls.update(single=calls["single"] + 1) or {1})
    grids.index_polygon(box(0, 0, 1, 1), grid="s2", min_level=5)
    assert calls == {"region": 1, "single": 0}
