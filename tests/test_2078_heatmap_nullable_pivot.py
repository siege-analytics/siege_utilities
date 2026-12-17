"""Regression tests for #2078: the plain-matplotlib heatmap fallback must draw a
nullable ``Float64``/``Int64`` pivot that has a missing cell the same way it draws
a plain ``float64`` pivot with ``NaN`` - blank, unannotated, no exception.

Before the fix, ``matplotlib_heatmap`` converted values with ``raw.astype(float)``,
which raised ``TypeError: float() argument must be a string or a real number, not
'NAType'`` on a nullable pivot whose missing cell holds ``pd.NA``.
"""

from __future__ import annotations

import pytest

pytest.importorskip("matplotlib")
pytest.importorskip("pandas")
pytest.importorskip("numpy")

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from siege_utilities.reporting._heatmap import matplotlib_heatmap


def _annotation_texts(ax):
    # Only the per-cell annotations carry a single short token; axis/tick labels
    # are excluded by position (annotations sit at x=col+0.5, y=row+0.5).
    return [t.get_text() for t in ax.texts]


def test_nullable_float64_pivot_with_missing_cell_draws_blank_not_raises():
    frame = pd.DataFrame(
        {"a": [1.0, 2.0], "b": [3.0, None]},
        index=["r0", "r1"],
    ).astype("Float64")
    assert frame.isna().to_numpy().any()  # the (r1, b) cell is pd.NA

    fig, ax = plt.subplots()
    try:
        matplotlib_heatmap(ax, frame, annot=True)
        # Missing cell is blank: 3 real cells annotated, the pd.NA cell is not.
        assert len(_annotation_texts(ax)) == 3
    finally:
        plt.close(fig)


def test_nullable_int64_pivot_with_missing_cell_draws_blank_not_raises():
    frame = pd.DataFrame(
        {"a": [1, 2], "b": [3, None]},
        index=["r0", "r1"],
    ).astype("Int64")
    assert frame.isna().to_numpy().any()

    fig, ax = plt.subplots()
    try:
        matplotlib_heatmap(ax, frame, annot=True, fmt="d")
        assert len(_annotation_texts(ax)) == 3
    finally:
        plt.close(fig)


def test_plain_float64_pivot_with_nan_still_draws():
    frame = pd.DataFrame(
        {"a": [1.0, 2.0], "b": [3.0, np.nan]},
        index=["r0", "r1"],
    )
    assert str(frame["b"].dtype) == "float64"

    fig, ax = plt.subplots()
    try:
        matplotlib_heatmap(ax, frame, annot=True)
        assert len(_annotation_texts(ax)) == 3
    finally:
        plt.close(fig)
