"""Dependency-free pricing contract types (#2295).

``PricePoint`` and ``PricingCorridor`` are pure-Python result dataclasses a
caller inspects after a Van Westendorp analysis. They were trapped behind the
unconditional ``import numpy`` at the top of ``pricing`` (the analysis
functions need numpy at runtime). Moved here so the result types import on a
minimal install; ``pricing`` re-exports them unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["PricePoint", "PricingCorridor"]


@dataclass(frozen=True)
class PricePoint:
    """An intersection point on the price sensitivity curve."""

    label: str
    price: float
    description: str


@dataclass(frozen=True)
class PricingCorridor:
    """Van Westendorp pricing corridor result.

    Attributes
    ----------
    pmc : PricePoint
        Point of Marginal Cheapness (too cheap ∩ not cheap).
    pme : PricePoint
        Point of Marginal Expensiveness (too expensive ∩ not expensive).
    opp : PricePoint
        Optimal Price Point (too cheap ∩ too expensive).
    idp : PricePoint
        Indifference Price Point (cheap ∩ expensive).
    price_grid : list[float]
        Sorted price points used for cumulative distributions.
    sample_size : int
        Number of survey responses.
    """

    pmc: PricePoint | None
    pme: PricePoint | None
    opp: PricePoint | None
    idp: PricePoint | None
    price_grid: list[float]
    sample_size: int

    @property
    def acceptable_range(self) -> tuple[float, float] | None:
        """Return (PMC, PME) range or None if either endpoint is missing."""
        if self.pmc is not None and self.pme is not None:
            return (self.pmc.price, self.pme.price)
        return None
