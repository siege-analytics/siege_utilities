"""Regression tests for #1957: ``create_heatmap`` must render pandas nullable
dtypes (``Int64``/``Float64``) that contain ``pd.NA``.

Before the fix, pivoting an ``Int64``/``Float64`` value column produced a
``Float64`` frame holding ``pd.NA``, which seaborn/matplotlib cannot cast with
``float()`` -> ``RuntimeError: Heatmap Error: float() argument must be a string
or a real number, not 'NAType'``. The heatmap must instead leave the missing
cell blank (NaN) and take its colour scale from the non-missing values only.
Ordinary ``float64`` input with ``NaN`` is unaffected.
"""

import numpy as np
import pandas as pd
import pytest

matplotlib = pytest.importorskip("matplotlib")
pytest.importorskip("seaborn")
pytest.importorskip("reportlab")

from siege_utilities.reporting.chart_generator import ChartGenerator
from siege_utilities.reporting.engines import stats_engine


@pytest.fixture
def heatmap_spy(monkeypatch, tmp_path):
    """Run the real ``create_heatmap`` but capture the data handed to seaborn."""
    calls = []
    real_heatmap = stats_engine.sns.heatmap

    def spy(data, **kwargs):
        calls.append(np.asarray(data, dtype=float))
        return real_heatmap(data, **kwargs)

    monkeypatch.setattr(stats_engine.sns, "heatmap", spy)
    return ChartGenerator(output_dir=tmp_path), calls


def _long(dtype):
    # (a, r2) is omitted so the pivot cell (r2, a) is missing.
    return pd.DataFrame(
        {
            "x": ["a", "b", "b"],
            "y": ["r1", "r1", "r2"],
            "v": pd.array([10, 20, 40], dtype=dtype),
        }
    )


@pytest.mark.parametrize("dtype", ["Int64", "Float64", "float64"])
def test_create_heatmap_renders_nullable_pivot_with_missing_cell(heatmap_spy, dtype):
    generator, calls = heatmap_spy
    image = generator.create_heatmap(_long(dtype), x_column="x", y_column="y", value_column="v")

    # Rendered rather than raising RuntimeError("...not 'NAType'").
    assert image is not None
    assert len(calls) == 1
    grid = calls[0]
    # The one absent combination is blank (NaN), not zero or an error.
    assert np.isnan(grid).sum() == 1
    # The colour scale comes from the non-missing values only.
    assert np.nanmax(grid) == 40.0
    assert np.nanmin(grid) == 10.0


@pytest.mark.parametrize("dtype", ["Int64", "Float64"])
def test_create_heatmap_all_missing_pivot_does_not_raise(heatmap_spy, dtype):
    generator, calls = heatmap_spy
    df = pd.DataFrame(
        {"x": ["a", "b"], "y": ["r1", "r2"], "v": pd.array([pd.NA, pd.NA], dtype=dtype)}
    )
    image = generator.create_heatmap(df, x_column="x", y_column="y", value_column="v")
    assert image is not None
    assert np.isnan(calls[0]).all()


@pytest.mark.parametrize("dtype", ["Int64", "Float64"])
def test_create_heatmap_single_non_missing_value(heatmap_spy, dtype):
    generator, calls = heatmap_spy
    df = pd.DataFrame(
        {"x": ["a", "b"], "y": ["r1", "r2"], "v": pd.array([7, pd.NA], dtype=dtype)}
    )
    image = generator.create_heatmap(df, x_column="x", y_column="y", value_column="v")
    assert image is not None
    grid = calls[0]
    assert np.nanmax(grid) == np.nanmin(grid) == 7.0
    # One value in a 2x2 grid leaves the other three cells blank.
    assert np.isnan(grid).sum() == 3
