"""
Significance testing for survey chains.

column_proportion_test: two-proportion z-test across all column pairs.
chi_square_flag: wraps data.cross_tabulation.chi_square_test.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from siege_utilities.core.logging import log_error, log_warning

try:
    import pandas as pd
    _PANDAS_AVAILABLE = True
except ImportError:
    pd = None  # type: ignore[assignment]
    _PANDAS_AVAILABLE = False

try:
    from scipy.stats import norm as _scipy_norm
    _SCIPY_AVAILABLE = True
except ImportError:
    _scipy_norm = None
    _SCIPY_AVAILABLE = False

if TYPE_CHECKING:
    from .models import Chain


__all__ = ["SignificanceError", "chi_square_flag", "column_proportion_test"]

from siege_utilities.survey._errors import SignificanceError  # noqa: F401  (re-export)


# Critical z-values for the scipy-less fallback. Only exact matches are honored;
# any other alpha raises rather than silently using 1.96.
_FALLBACK_Z_CRIT = {0.05: 1.96, 0.01: 2.576, 0.10: 1.645}


def _column_label(index: int) -> str:
    """Spreadsheet-style column label for a 0-based index: A..Z, AA, AB, ....

    Identical to ``string.ascii_uppercase[index]`` for the first 26 columns;
    beyond that it continues with two-letter labels instead of raising
    ``IndexError`` (a banner with 27+ break columns previously crashed the
    whole significance pass).
    """
    label = ""
    index += 1
    while index > 0:
        index, rem = divmod(index - 1, 26)
        label = chr(ord("A") + rem) + label
    return label


def column_proportion_test(chain: "Chain", alpha: float = 0.05) -> "Chain":
    """Add significance markers (letters A/B/C…) to Chain Views.

    Tests each column proportion against every other column using a
    two-proportion z-test. When column j is significantly higher than
    column i (at *alpha*), appends column i's letter to column j's
    sig_flag for that row category.

    Uses View.effective_n (raw n or Kish n), never the weighted display
    base. Manually constructed views must supply this metadata. Synthetic
    delta columns are excluded from both testing and letter assignment.

    Mutates *chain* in place and returns it.
    """
    keys = [key for key in chain.views if key != chain.delta_column]
    n_cols = len(keys)
    if n_cols < 2:
        return chain

    col_labels = {key: _column_label(i) for i, key in enumerate(keys)}

    # Collect per-column proportions and effective sample sizes.
    col_data: dict[str, dict] = {}
    for key in keys:
        views = chain.views[key]
        if any(v.effective_n is None for v in views):
            raise SignificanceError(
                "column_proportion_test requires effective_n; weighted display "
                "bases and metric sums are not sample sizes"
            )
        col_data[key] = {
            "effective_n": views[0].effective_n if views else 0,
            "pcts": {v.metric: (v.pct if v.pct is not None else 0.0) for v in views},
        }

    # For each row category, run all pairwise tests
    all_metrics = {v.metric for key in keys for v in chain.views[key]}
    for metric in all_metrics:
        for i, key_i in enumerate(keys):
            for j, key_j in enumerate(keys):
                if i >= j:
                    continue
                p1 = col_data[key_i]["pcts"].get(metric, 0.0)
                p2 = col_data[key_j]["pcts"].get(metric, 0.0)
                n1 = col_data[key_i]["effective_n"]
                n2 = col_data[key_j]["effective_n"]
                if n1 <= 0 or n2 <= 0:
                    continue
                p_pool = (p1 * n1 + p2 * n2) / (n1 + n2)
                # se can underflow to a tiny non-zero float for
                # degenerate p_pool (0 or 1), which then produces
                # inf/NaN z-scores. Use <= 0 plus a numerical-noise
                # threshold instead of an exact-zero check.
                se = np.sqrt(p_pool * (1 - p_pool) * (1 / n1 + 1 / n2))
                if not np.isfinite(se) or se <= 1e-12:
                    log_warning(
                        "SE underflow in column proportion test: "
                        f"p_pool={p_pool:.4f}, se={se}, "
                        f"columns=({key_i!r}, {key_j!r}), metric={metric!r}. "
                        "Test skipped for this pair."
                    )
                    continue
                z = abs(p1 - p2) / se
                if _SCIPY_AVAILABLE:
                    z_crit = _scipy_norm.ppf(1 - alpha / 2)
                elif alpha in _FALLBACK_Z_CRIT:
                    z_crit = _FALLBACK_Z_CRIT[alpha]
                else:
                    # Without scipy, only exact matches are honored -- silently
                    # coercing to 1.96 would run tests at the wrong alpha and
                    # corrupt the output.
                    raise SignificanceError(
                        f"alpha={alpha!r} requires scipy; install scipy or use "
                        f"one of {sorted(_FALLBACK_Z_CRIT)}"
                    )
                if z > z_crit:
                    # Mark the higher column with the lower column's letter
                    higher_key = key_i if p1 > p2 else key_j
                    lower_label = col_labels[key_j if p1 > p2 else key_i]
                    for v in chain.views[higher_key]:
                        if v.metric == metric:
                            v.sig_flag = (v.sig_flag or "") + lower_label
                            break

    return chain


def chi_square_flag(chain: "Chain", alpha: float = 0.05) -> "Chain":
    """Add an overall chi-square flag to *chain*.

    Delegates to siege_utilities.data.statistics.cross_tabulation.chi_square_test.
    Sets chain.chi_square_significant = True/False and chain.chi_square_p.

    Tests unweighted respondent frequencies, even when displayed counts
    are weighted. Requires View.respondent_count; metric-sum or aggregate
    tables without this metadata raise SignificanceError. This tests the
    unweighted sample association, not a design-corrected population test.

    Mutates *chain* in place and returns it.
    """
    from ..data.statistics.cross_tabulation import chi_square_test
    if not _PANDAS_AVAILABLE:
        raise ImportError(
            "chi_square_flag requires pandas. "
            "Install via: pip install pandas"
        )

    # Weighted/metric sums cannot substitute for respondent frequencies.
    records: dict = {}
    for col_key, views in chain.views.items():
        if col_key == chain.delta_column:
            continue
        for v in views:
            if v.respondent_count is None:
                raise SignificanceError(
                    "chi_square_flag requires unweighted respondent counts; "
                    "metric sums and weighted aggregates alone cannot be tested"
                )
            if v.metric not in records:
                records[v.metric] = {}
            records[v.metric][col_key] = v.respondent_count

    df = pd.DataFrame.from_dict(records, orient="index").fillna(0)
    df.index.name = chain.row_var

    if "Total" in df.columns:
        df = df.drop(columns=["Total"])
    if "Total" in df.index:
        df = df.drop(index=["Total"])

    if df.empty or df.shape[0] < 2 or df.shape[1] < 2:
        chain.chi_square_significant = None
        chain.chi_square_p = None
        return chain

    try:
        result = chi_square_test(df)
    except (ValueError, TypeError, ZeroDivisionError) as e:
        # A degenerate contingency table (zeros, singleton dimensions) is
        # distinguishable from "test was run and wasn't significant" -- tag
        # the result as failed rather than collapsing both cases to False.
        log_error(
            f"chi_square_test failed on chain row_var={chain.row_var!r}, "
            f"shape={df.shape}: {e}"
        )
        raise SignificanceError(
            f"chi-square test failed for chain row_var={chain.row_var!r}"
        ) from e

    chain.chi_square_significant = bool(result.p_value < alpha)
    chain.chi_square_p = float(result.p_value)
    return chain
