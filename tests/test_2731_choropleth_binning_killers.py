"""Mutation-kill coverage for choropleth binning/classification/label logic (#2731).

choropleth.py is mostly matplotlib rendering (killable only with a pixel oracle —
see triage, needs-heavy-lane). These tests target the *pure data* logic whose
mutants are user-visible WRONG results: legend breakpoint formatting, bivariate
class assignment, palette index sampling, and color-count validation.
"""
from __future__ import annotations

import geopandas as gpd
import pytest
from shapely.geometry import Point

from siege_utilities.geo.choropleth import (
    _bivariate_color_grid,
    _compute_bivariate_classes,
    _format_breakpoint,
    _resolve_color_scheme,
    verify_bivariate_classification,
)


@pytest.mark.parametrize("value,expected", [
    (0, "0"),
    (0.034, "0.034"),
    (-0.5, "-0.5"),
    (1, "1"),
    (-1, "-1"),
    (2, "2"),
    (-2, "-2"),
    (1.25, "1.2"),
    (5.0, "5"),
    (500.0, "500"),
    (123, "123"),
    (123.5, "123.5"),
    (999, "999"),
    (1_000, "1.0K"),
    (1_500, "1.5K"),
    (50_000, "50.0K"),
    (999_999, "1000.0K"),
    (1_000_000, "1.0M"),
    (1_500_000, "1.5M"),
    (-1_500_000, "-1.5M"),
])
def test_format_breakpoint_exact(value, expected) -> None:
    assert _format_breakpoint(value) == expected


def _bivar_gdf(n=12):
    # distinct, increasing values in both variables so qcut yields 3 full classes
    return gpd.GeoDataFrame(
        {
            "a": list(range(n)),
            "b": [i * 2 for i in range(n)],
            "geometry": [Point(i, i) for i in range(n)],
        },
        crs="EPSG:4326",
    )


def test_compute_bivariate_classes_default_is_three() -> None:
    # Default n_classes=3 -> each break array has n_classes+1 edges (4) and
    # classes indexed 0..2. Mutated default (2 or 4) changes both.
    gdf, var1_breaks, var2_breaks = _compute_bivariate_classes(_bivar_gdf(), "a", "b")
    assert len(var1_breaks) - 1 == 3
    assert len(var2_breaks) - 1 == 3
    assert int(gdf["_var1_class"].max()) == 2


def test_bivariate_color_grid_samples_both_ends_row_major() -> None:
    # 3x3 palette, one class per distinct value -> the grid is exactly the
    # reshaped palette. Mutating the linspace start (0 -> -1) wraps to the wrong
    # column/row; mutating `n_classes - 1` changes the sampled endpoints.
    colors = [f"c{i}" for i in range(9)]
    grid = _bivariate_color_grid(colors, n_classes=3, var1_count=3, var2_count=3)
    assert grid.tolist() == [
        ["c0", "c1", "c2"],
        ["c3", "c4", "c5"],
        ["c6", "c7", "c8"],
    ]


def test_bivariate_color_grid_two_classes_indices_in_range() -> None:
    # n_classes=2 -> `n_classes - 1` == 1; the `^ 1` mutant makes it 3 and indexes
    # out of the 2x2 grid (IndexError). The subtraction mutant to -1 wraps.
    colors = [f"c{i}" for i in range(4)]
    grid = _bivariate_color_grid(colors, n_classes=2, var1_count=2, var2_count=2)
    assert grid.tolist() == [["c0", "c1"], ["c2", "c3"]]


def test_resolve_color_scheme_rejects_wrong_count() -> None:
    # 5 colors for a 2x2 (=4) scheme must raise; the `!=`->`<` mutant would accept
    # an over-long list.
    with pytest.raises(ValueError):
        _resolve_color_scheme(["#000", "#111", "#222", "#333", "#444"], n_classes=2)


def test_verify_bivariate_n_classes_is_keyword_only() -> None:
    # The `*` marker makes n_classes keyword-only; mutated to `/` it becomes
    # positional and this call would stop raising.
    gdf = _bivar_gdf()
    with pytest.raises(TypeError):
        verify_bivariate_classification(gdf, "a", "b", 3)  # positional n_classes


def test_verify_bivariate_reports_valid_for_clean_classification() -> None:
    result = verify_bivariate_classification(_bivar_gdf(), "a", "b", n_classes=3)
    assert result["valid"] is True
    assert result["errors"] == []
    assert result["classified_units"] == result["total_units"]
