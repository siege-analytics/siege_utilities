"""Dependency-free cross-tabulation contract types (#2295).

``ChiSquareResult`` and ``CrossTabSpec`` are pure-Python result/spec
dataclasses a caller inspects after a cross-tab operation. They were trapped
behind the unconditional ``import pandas`` at the top of ``cross_tabulation``
(the contingency/chi-square functions need pandas at runtime). Moved here so
the contract types import on a minimal install; ``cross_tabulation``
re-exports them unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:  # pragma: no cover - annotations only (PEP 563 strings at runtime)
    import pandas as pd

__all__ = ["ChiSquareResult", "CrossTabSpec"]


@dataclass
class ChiSquareResult:
    """Result of a chi-square test of independence.

    Attributes:
        statistic: Chi-square test statistic.
        p_value: p-value under the null hypothesis of independence.
        dof: Degrees of freedom.
        expected_freq: Expected frequency table under independence.
    """

    statistic: float
    p_value: float
    dof: int
    expected_freq: pd.DataFrame


@dataclass
class CrossTabSpec:
    """Specification for a cross-tabulation operation.

    Attributes:
        row_var: Column name for rows.
        col_var: Column name for columns.
        value_var: Column to aggregate (default ``None`` → counts).
        weight_var: Optional weight column.
        aggfunc: Aggregation function name (``'sum'``, ``'mean'``, ``'count'``).
        geography: Optional geography column for stratified cross-tabs.
    """

    row_var: str
    col_var: str
    value_var: Optional[str] = None
    weight_var: Optional[str] = None
    aggfunc: str = "sum"
    geography: Optional[str] = None
