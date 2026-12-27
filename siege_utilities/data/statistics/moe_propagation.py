"""ACS Margin of Error propagation through derived estimates.

Implements the Census Bureau's recommended methods for propagating
margins of error through arithmetic operations on ACS estimates:

- **Sum/difference**: root-sum-of-squares of component MOEs
- **Proportion**: delta method with bounded output
- **Ratio**: delta method for ratios of non-nested estimates
- **CV threshold**: flag unreliable estimates by coefficient of variation

Reference:
    U.S. Census Bureau, "Understanding and Using ACS Data",
    Appendix A — Calculating Margins of Error.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import Sequence

log = logging.getLogger(__name__)

__all__ = [
    "Z_90",
    "Estimate",
    "flag_unreliable",
    "moe_difference",
    "moe_product",
    "moe_proportion",
    "moe_ratio",
    "moe_sum",
]


Z_90 = 1.645  # z-score for 90% confidence (ACS default)


@dataclass
class Estimate:
    """An ACS estimate with its margin of error at 90% confidence."""

    value: float
    moe: float

    def __post_init__(self) -> None:
        # A margin of error is never negative. ACS annotation/jam sentinels
        # (-555555555, -666666666, ...) are negative and must not be accepted
        # as a margin: squaring one into a 555-million MOE, or deriving a CV
        # from a negative standard error, produces silently wrong results.
        # Callers reading ACS data must translate sentinels to a real value
        # (or drop the row) before constructing an Estimate.
        try:
            moe = float(self.moe)
        except (TypeError, ValueError):
            raise ValueError(f"Estimate moe must be a number, got {self.moe!r}")
        if math.isnan(moe):
            raise ValueError("Estimate moe must not be NaN")
        if moe < 0:
            raise ValueError(
                f"Estimate moe must be non-negative, got {self.moe!r} "
                "(ACS sentinels such as -555555555 are not valid margins of error)"
            )

    @property
    def se(self) -> float:
        """Standard error (MOE / 1.645)."""
        return self.moe / Z_90

    @property
    def cv(self) -> float:
        """Coefficient of variation (SE / abs(estimate)), as a proportion."""
        if self.value == 0:
            return float("inf")
        return abs(self.se / self.value)

    @property
    def cv_pct(self) -> float:
        """Coefficient of variation as a percentage."""
        return self.cv * 100

    def is_reliable(self, cv_threshold: float = 0.40) -> bool:
        """Return ``True`` if CV is below *cv_threshold* (default 40%)."""
        return self.cv < cv_threshold

    def confidence_interval(self, confidence: float = 0.90) -> tuple[float, float]:
        """Return (lower, upper) bounds at the given confidence level.

        Parameters
        ----------
        confidence : float
            Confidence level.  Only 0.90 (default, uses stored MOE directly)
            and 0.95 are supported.
        """
        if confidence == 0.90:
            half = self.moe
        elif confidence == 0.95:
            half = self.se * 1.96
        else:
            raise ValueError(f"Unsupported confidence level: {confidence}")
        return (self.value - half, self.value + half)


# ---------------------------------------------------------------------------
# Propagation functions
# ---------------------------------------------------------------------------

def moe_sum(estimates: Sequence[Estimate]) -> Estimate:
    """Propagate MOE through a sum of independent ACS estimates.

    The Census Bureau's rule ("Understanding and Using ACS Data", MOE appendix)
    is root-sum-of-squares, with one correction for **zero estimates**: when
    several of the addends are zero-valued estimates, only the single largest of
    their MOEs is carried into the combination; the rest are dropped. Summing
    four zero estimates each with MOE 19 therefore gives 19, not 38 -- otherwise
    the zero cells inflate the combined margin.

    MOE_sum = sqrt( sum(MOE_i^2 over non-zero estimates) + max(MOE_j over zero
    estimates)^2 )

    Parameters
    ----------
    estimates : sequence of Estimate
        The addends.

    Returns
    -------
    Estimate
        Combined estimate with propagated MOE.
    """
    total = sum(e.value for e in estimates)

    nonzero_moes = [e.moe for e in estimates if e.value != 0]
    zero_moes = [e.moe for e in estimates if e.value == 0]

    squares = [m ** 2 for m in nonzero_moes]
    if zero_moes:
        # Only the largest zero-estimate MOE contributes, exactly once.
        squares.append(max(zero_moes) ** 2)

    moe = math.sqrt(sum(squares))
    return Estimate(value=total, moe=moe)


def moe_difference(a: Estimate, b: Estimate) -> Estimate:
    """Propagate MOE through the difference *a - b*.

    Uses the same root-sum-of-squares formula as :func:`moe_sum`.
    """
    return Estimate(
        value=a.value - b.value,
        moe=math.sqrt(a.moe ** 2 + b.moe ** 2),
    )


def moe_proportion(
    numerator: Estimate,
    denominator: Estimate,
) -> Estimate:
    """Propagate MOE for a proportion (numerator / denominator).

    Uses the Census Bureau's recommended formula for proportions where the
    numerator is a subset of the denominator:

        SE_p = sqrt(SE_num^2 - p^2 * SE_den^2) / denominator

    If the radicand is negative (which can happen with small samples), falls
    back to the conservative approximation:

        SE_p = sqrt(SE_num^2 + p^2 * SE_den^2) / denominator

    Parameters
    ----------
    numerator : Estimate
        Must be a subset of *denominator*.
    denominator : Estimate
        The total.

    Returns
    -------
    Estimate
        Proportion with propagated MOE, bounded to [0, 1].

    Raises
    ------
    ZeroDivisionError
        If the denominator estimate is zero.
    """
    if denominator.value == 0:
        raise ZeroDivisionError(
            "Cannot compute proportion: denominator estimate is zero"
        )

    if numerator.value > denominator.value:
        log.warning(
            "moe_proportion called with numerator (%.2f) > denominator (%.2f). "
            "The proportion formula assumes the numerator is a subset of the "
            "denominator. Use moe_ratio() for non-nested estimates.",
            numerator.value,
            denominator.value,
        )

    p = numerator.value / denominator.value

    se_num = numerator.se
    se_den = denominator.se

    radicand = se_num ** 2 - p ** 2 * se_den ** 2
    if radicand >= 0:
        se_p = math.sqrt(radicand) / denominator.value
    else:
        # Conservative fallback
        se_p = math.sqrt(se_num ** 2 + p ** 2 * se_den ** 2) / denominator.value

    moe_p = se_p * Z_90
    # Bound proportion to [0, 1]
    p_bounded = max(0.0, min(1.0, p))
    return Estimate(value=p_bounded, moe=moe_p)


def moe_ratio(
    numerator: Estimate,
    denominator: Estimate,
) -> Estimate:
    """Propagate MOE for a ratio of non-nested estimates.

    Uses the delta method:

        SE_r = sqrt(SE_num^2 + r^2 * SE_den^2) / denominator

    Parameters
    ----------
    numerator, denominator : Estimate
        Independent (non-nested) estimates.

    Returns
    -------
    Estimate

    Raises
    ------
    ZeroDivisionError
        If the denominator estimate is zero.
    """
    if denominator.value == 0:
        raise ZeroDivisionError(
            "Cannot compute ratio: denominator estimate is zero"
        )

    r = numerator.value / denominator.value
    se_num = numerator.se
    se_den = denominator.se

    se_r = math.sqrt(se_num ** 2 + r ** 2 * se_den ** 2) / abs(denominator.value)
    return Estimate(value=r, moe=se_r * Z_90)


def moe_product(a: Estimate, b: Estimate) -> Estimate:
    """Propagate MOE through a product *a * b* (independent estimates).

    Uses the delta-method approximation:

        SE_ab = sqrt(a^2 * SE_b^2 + b^2 * SE_a^2)
    """
    se = math.sqrt(a.value ** 2 * b.se ** 2 + b.value ** 2 * a.se ** 2)
    return Estimate(value=a.value * b.value, moe=se * Z_90)


# ---------------------------------------------------------------------------
# Convenience helpers
# ---------------------------------------------------------------------------

def flag_unreliable(
    estimates: Sequence[Estimate],
    cv_threshold: float = 0.40,
) -> list[tuple[int, Estimate]]:
    """Return indices and Estimates that exceed *cv_threshold*.

    Parameters
    ----------
    estimates : sequence of Estimate
    cv_threshold : float
        Maximum acceptable CV (default 0.40 = 40%).

    Returns
    -------
    list of (index, Estimate)
    """
    return [(i, e) for i, e in enumerate(estimates) if not e.is_reliable(cv_threshold)]
