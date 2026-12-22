"""Dependency-free trend-classification contract types (#2295).

``TrendCategory`` and ``TrendThresholds`` are a pure-Python enum and config
dataclass a caller names when classifying longitudinal trends. They lived in
``trend_classifier``, which imports pandas and numpy at module top (the
classification functions need them), so they could not be imported on a minimal
install. Defined here (stdlib-only) and re-exported from ``trend_classifier``
unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Dict

__all__ = ["TrendCategory", "TrendThresholds"]


class TrendCategory(Enum):
    """Standard trend categories for classification."""

    RAPID_GROWTH = "rapid_growth"
    MODERATE_GROWTH = "moderate_growth"
    STABLE = "stable"
    MODERATE_DECLINE = "moderate_decline"
    RAPID_DECLINE = "rapid_decline"


@dataclass
class TrendThresholds:
    """
    Threshold configuration for trend classification.

    Attributes:
        rapid_growth: Threshold for rapid growth (values >= this)
        moderate_growth: Threshold for moderate growth
        stable_lower: Lower bound for stable category
        moderate_decline: Threshold for moderate decline
        rapid_decline: Values below this (or moderate_decline if None)
    """

    rapid_growth: float = 20.0
    moderate_growth: float = 5.0
    stable_lower: float = -5.0
    moderate_decline: float = -20.0

    def to_dict(self) -> Dict[str, float]:
        """Convert to dictionary for display."""
        return {
            'rapid_growth': f'>= {self.rapid_growth}%',
            'moderate_growth': f'{self.moderate_growth}% to {self.rapid_growth}%',
            'stable': f'{self.stable_lower}% to {self.moderate_growth}%',
            'moderate_decline': f'{self.moderate_decline}% to {self.stable_lower}%',
            'rapid_decline': f'< {self.moderate_decline}%',
        }
