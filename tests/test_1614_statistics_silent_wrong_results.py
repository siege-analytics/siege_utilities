"""Regression tests for #1614.

`data.statistics` produced wrong numbers without any signal. Each test below
pins the CORRECT behaviour for one of the reported probes; the expected values
are computed by hand (or from the textbook rule), not read back from the code.

1. Real "Total" categories were dropped by rate_table/chi_square_test even when
   the table was built with margins=False.
2. A misspelled weight_var was silently ignored (unweighted table, no error).
3. Empty cells under aggfunc="mean" were filled with 0 (an invented mean).
4. chi_square_test p-values were rounded to 6 decimals, so p < 5e-7 read as 0.0.
5. moe_cross_tab filled missing cells with MOE 0.
6. Estimate accepted negative / ACS-sentinel MOEs.
7. moe_sum lacked the Census zero-estimate rule (use the largest zero-estimate
   MOE once).
"""

import math

import pandas as pd
import pytest

from siege_utilities.data.statistics.cross_tabulation import (
    chi_square_test,
    contingency_table,
    moe_cross_tab,
    rate_table,
)
from siege_utilities.data.statistics.moe_propagation import Estimate, moe_sum


# --- 1 + 2 + 3: contingency_table / rate_table ---------------------------

def test_real_total_category_survives_rate_table():
    # "Total" here is a real line label, not a margin (margins=False).
    df = pd.DataFrame(
        {
            "line": ["Total", "Total", "Male", "Female"],
            "county": ["A", "B", "A", "B"],
            "n": [100, 120, 40, 60],
        }
    )
    ct = contingency_table(df, "line", "county", "n", margins=False)
    assert "Total" in ct.index  # kept in the table
    rates = rate_table(ct, normalize="all")
    assert "Total" in rates.index  # and not stripped as a margin


def test_margin_total_is_still_stripped_when_present():
    # With margins=True the "Total" row/col IS a margin and must be stripped.
    df = pd.DataFrame(
        {
            "line": ["Male", "Female", "Male", "Female"],
            "county": ["A", "B", "B", "A"],
            "n": [40, 60, 30, 20],
        }
    )
    ct = contingency_table(df, "line", "county", "n", margins=True)
    rates = rate_table(ct, normalize="all")
    assert "Total" not in rates.index
    assert "Total" not in rates.columns


def test_misspelled_weight_var_raises():
    df = pd.DataFrame(
        {"r": ["A", "B"], "c": ["X", "Y"], "v": [1, 1], "wt": [10, 10]}
    )
    with pytest.raises(KeyError):
        contingency_table(df, "r", "c", "v", weight_var="weight", margins=False)


def test_correct_weight_var_still_weights():
    df = pd.DataFrame(
        {"r": ["A", "B"], "c": ["X", "Y"], "v": [1, 1], "wt": [10, 5]}
    )
    ct = contingency_table(df, "r", "c", "v", weight_var="wt", margins=False)
    assert ct.loc["A", "X"] == 10
    assert ct.loc["B", "Y"] == 5


def test_empty_mean_cell_is_nan_not_zero():
    df = pd.DataFrame({"r": ["A", "B"], "c": ["X", "Y"], "v": [5.0, 7.0]})
    ct = contingency_table(df, "r", "c", "v", aggfunc="mean", margins=False)
    assert ct.loc["A", "X"] == 5.0
    assert ct.loc["B", "Y"] == 7.0
    assert math.isnan(ct.loc["A", "Y"])  # empty cell: no data, not a mean of 0
    assert math.isnan(ct.loc["B", "X"])


def test_sum_empty_cell_is_still_zero():
    # Sums/counts keep the true-zero fill.
    df = pd.DataFrame({"r": ["A", "B"], "c": ["X", "Y"], "v": [5.0, 7.0]})
    ct = contingency_table(df, "r", "c", "v", aggfunc="sum", margins=False)
    assert ct.loc["A", "Y"] == 0
    assert ct.loc["B", "X"] == 0


# --- 4: p-value not rounded to zero --------------------------------------

def test_chi_square_pvalue_not_rounded_to_zero():
    # Strong association at a scale where the true p is far below 1e-6; the old
    # round(p, 6) reported it as exactly 0.0.
    ct = pd.DataFrame({"X": [150, 75], "Y": [75, 150]}, index=["g1", "g2"])
    result = chi_square_test(ct)
    assert 0.0 < result.p_value < 1e-6


def test_chi_square_keeps_real_total_category():
    # A real "Total" line (margins=False) must stay in the test: with three
    # real row categories (Total/Male/Female) over two columns, dof = 2.
    # If "Total" were dropped as a margin, dof would collapse to 1.
    df = pd.DataFrame(
        {
            "line": ["Total", "Total", "Male", "Female", "Male", "Female"],
            "county": ["A", "B", "A", "B", "B", "A"],
            "n": [100, 120, 40, 60, 30, 20],
        }
    )
    ct = contingency_table(df, "line", "county", "n", margins=False)
    result = chi_square_test(ct)
    assert result.dof == 2


# --- 5: moe_cross_tab missing cell is NaN --------------------------------

def test_moe_cross_tab_missing_cell_is_nan():
    estimates = pd.DataFrame(
        {"r": ["A", "B"], "c": ["X", "Y"], "est": [100.0, 200.0]}
    )
    moes = pd.DataFrame({"moe": [15.0, 20.0]})
    table = moe_cross_tab(estimates, moes, "r", "c", "est", "moe")
    assert table.loc["A", "X"] == pytest.approx(15.0)
    assert table.loc["B", "Y"] == pytest.approx(20.0)
    # No (A, Y) or (B, X) observation exists -> absent, not a zero-MOE estimate.
    assert math.isnan(table.loc["A", "Y"])
    assert math.isnan(table.loc["B", "X"])


# --- 6: Estimate rejects invalid MOE -------------------------------------

@pytest.mark.parametrize("bad_moe", [-30, -555555555, -666666666])
def test_estimate_rejects_negative_or_sentinel_moe(bad_moe):
    with pytest.raises(ValueError):
        Estimate(value=100, moe=bad_moe)


def test_estimate_rejects_nan_moe():
    with pytest.raises(ValueError):
        Estimate(value=100, moe=float("nan"))


# --- 7: moe_sum zero-estimate rule ---------------------------------------

def test_moe_sum_zero_estimate_rule_uses_largest_once():
    # Four zero estimates with MOE 19 -> 19, not sqrt(4)*19 = 38.
    result = moe_sum([Estimate(0, 19) for _ in range(4)])
    assert result.value == 0
    assert result.moe == pytest.approx(19.0)


def test_moe_sum_mixes_nonzero_rss_with_largest_zero_moe():
    # Non-zero RSS over {15}, plus the single largest zero-estimate MOE (19):
    # sqrt(15^2 + 19^2) = sqrt(586).
    result = moe_sum([Estimate(120, 15), Estimate(0, 19), Estimate(0, 10)])
    assert result.value == 120
    assert result.moe == pytest.approx(math.sqrt(15 ** 2 + 19 ** 2))


def test_moe_sum_all_nonzero_is_plain_rss():
    result = moe_sum([Estimate(100, 10), Estimate(200, 20)])
    assert result.value == 300
    assert result.moe == pytest.approx(math.sqrt(10 ** 2 + 20 ** 2))
