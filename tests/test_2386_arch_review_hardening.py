"""#2386 arch-review crash & render hardening.

Covers three independent fixes surfaced by the fresh re-architecture review:
- survey.significance: 27+ break columns no longer raise IndexError.
- analytics.forecast: an all-zero actuals series degrades to insufficient-data
  instead of crashing analyze().
- reporting.wave_charts.heatmap: a category missing in a wave (NaN) is left
  blank instead of annotated with the literal "nan".
"""
import math

import pytest

from siege_utilities.survey.models import Chain, View
from siege_utilities.survey.significance import (
    _column_label,
    column_proportion_test,
)
from siege_utilities.reporting.pages.page_models import TableType


# --------------------------------------------------------------------------
# survey.significance — column labels beyond 26
# --------------------------------------------------------------------------

def test_column_label_matches_ascii_uppercase_for_first_26():
    import string
    assert [_column_label(i) for i in range(26)] == list(string.ascii_uppercase)


def test_column_label_continues_past_z():
    assert _column_label(26) == "AA"
    assert _column_label(27) == "AB"
    assert _column_label(51) == "AZ"
    assert _column_label(52) == "BA"


def test_column_proportion_test_handles_27_plus_columns():
    """27 break columns previously raised IndexError at label assignment."""
    views = {
        f"g=v{i:02d}": [
            View(metric="D", base=1000, count=500.0, pct=0.50,
                 effective_n=1000, respondent_count=500),
        ]
        for i in range(30)
    }
    chain = Chain(row_var="party", break_vars=["g"], views=views,
                  table_type=TableType.CROSS_TAB)
    # alpha=0.05 is in the fallback z-crit table, so this runs without scipy.
    result = column_proportion_test(chain, alpha=0.05)
    assert result is chain


# --------------------------------------------------------------------------
# analytics.forecast — all-zero actuals
# --------------------------------------------------------------------------

def test_analyze_all_zero_actuals_is_insufficient_data_not_crash():
    from siege_utilities.analytics.forecast import ForecastAnalyzer

    report = ForecastAnalyzer(actuals=[0.0, 0.0], forecasts=[5.0, 3.0]).analyze()
    assert report.overall.mape is None
    assert report.overall.bias is None
    assert report.overall.grade == "Insufficient data"
    assert report.overall.bias_direction == "insufficient-data"
    assert report.overall.n_observations == 2
    assert report.overall.n_excluded == 2


def test_analyze_mixed_zero_and_nonzero_still_grades():
    from siege_utilities.analytics.forecast import ForecastAnalyzer

    report = ForecastAnalyzer(actuals=[0.0, 100.0], forecasts=[5.0, 110.0]).analyze()
    assert report.overall.mape is not None  # the non-zero obs is graded


# --------------------------------------------------------------------------
# reporting.wave_charts.heatmap — NaN cell not annotated "nan"
# --------------------------------------------------------------------------

def _longitudinal_chain_with_missing_cell():
    # "X" appears only in W1; "Y" in both waves -> (X, W2) is NaN in the pivot.
    views = {
        "W1": [
            View(metric="X", base=100, count=40.0, pct=0.40),
            View(metric="Y", base=100, count=60.0, pct=0.60),
        ],
        "W2": [
            View(metric="Y", base=100, count=55.0, pct=0.55),
        ],
    }
    return Chain(row_var="cat", break_vars=["wave"], views=views,
                 table_type=TableType.LONGITUDINAL)


def test_heatmap_skips_nan_annotation():
    pytest.importorskip("matplotlib")
    import matplotlib
    matplotlib.use("Agg")
    from siege_utilities.reporting.wave_charts import heatmap

    chain = _longitudinal_chain_with_missing_cell()
    # Sanity: the pivot really does contain a NaN cell.
    df = chain.to_dataframe()
    assert df.isna().any().any()

    fig = heatmap(chain, annotate=True)
    texts = [t.get_text() for ax in fig.axes for t in ax.texts]
    assert "nan" not in [t.lower() for t in texts]
    # The finite cells are still annotated.
    assert any(t for t in texts if t and t[0].isdigit())
