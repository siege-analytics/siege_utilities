"""Regression tests for #1518.

In ``geo/timeseries/trend_classifier``:
  1. ``classify_by_zscore`` labelled a NaN change as ``'average'`` (NaN z-score
     fell through to ``np.select(default='average')``).
  2. ``identify_outliers`` reported NaN as ``is_outlier=False`` /
     ``outlier_type='normal'``.
  3. ``classify_by_quantiles`` crashed ("Bin labels must be one fewer than the
     number of bin edges") whenever ties collapsed quantile edges.

``classify_trends`` already maps NaN to ``'unknown'``; these align the rest.
"""

import numpy as np
import pandas as pd
import pytest

from siege_utilities.geo.timeseries.trend_classifier import (
    classify_by_quantiles,
    classify_by_zscore,
    identify_outliers,
)


def test_zscore_labels_nan_as_unknown_not_average():
    df = pd.DataFrame(
        {"GEOID": list("abcdef"), "pct": [1.0, 2.0, 3.0, 50.0, np.nan, np.nan]}
    )
    out = classify_by_zscore(df, "pct")["trend_zscore_category"].tolist()
    # The two NaN rows (e, f) must be 'unknown', not 'average'.
    assert out[4] == "unknown"
    assert out[5] == "unknown"
    # Real data still classified (not swallowed into 'unknown').
    assert out[3] != "unknown"
    assert "unknown" not in out[:4]


def test_identify_outliers_labels_nan_as_unknown():
    df = pd.DataFrame(
        {"GEOID": list("abcdef"), "pct": [1.0, 2.0, 3.0, 50.0, np.nan, np.nan]}
    )
    res = identify_outliers(df, "pct", method="zscore", threshold=1.0)
    types = res["outlier_type"].tolist()
    assert types[4] == "unknown"
    assert types[5] == "unknown"
    # NaN rows are not asserted to be normal outliers.
    assert res["is_outlier"].iloc[4] is pd.NA or pd.isna(res["is_outlier"].iloc[4])
    assert res["is_outlier"].iloc[5] is pd.NA or pd.isna(res["is_outlier"].iloc[5])


def test_identify_outliers_iqr_labels_nan_as_unknown():
    df = pd.DataFrame(
        {"GEOID": list("abcdef"), "pct": [1.0, 2.0, 3.0, 50.0, np.nan, np.nan]}
    )
    res = identify_outliers(df, "pct", method="iqr", threshold=1.5)
    assert res["outlier_type"].tolist()[4:] == ["unknown", "unknown"]


def test_quantiles_do_not_crash_on_collapsed_ties():
    df = pd.DataFrame(
        {"GEOID": list("abcdefghij"), "pct": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3.0]}
    )
    # Must not raise "Bin labels must be one fewer than the number of bin edges".
    out = classify_by_quantiles(df, "pct")
    col = out["trend_quantile"]
    # A label is assigned to every non-NaN row, with no more distinct labels
    # than surviving bins.
    assert col.notna().all()
    assert col.nunique() <= 5
    assert col.nunique() >= 2


def test_quantiles_reject_a_label_count_that_does_not_match_bins():
    df = pd.DataFrame({"pct": [1.0, 2.0, 3.0, 4.0, 5.0]})
    with pytest.raises(ValueError, match="Number of labels"):
        classify_by_quantiles(df, "pct", n_quantiles=5, labels=["too", "few"])
