"""Dependency-free crosswalk-analytics result types (#2295).

These are pure-Python result dataclasses a caller inspects after a boundary
crosswalk analysis. They lived in ``crosswalk_analytics``, which imports pandas
at module top (the analysis functions need it), so they could not be imported
on a minimal install. Defined here (stdlib-only) and re-exported from
``crosswalk_analytics`` unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass, field

__all__ = [
    "AllocationEfficiencyMetrics",
    "BoundaryStabilityMetrics",
    "ChainLink",
    "ReallocationChain",
]


@dataclass
class BoundaryStabilityMetrics:
    """Stability metrics for a set of boundaries between two vintages.

    Attributes:
        source_year: Earlier Census vintage.
        target_year: Later Census vintage.
        geography_type: Geography level (tract, county, etc.).
        total_source: Number of source boundaries.
        total_target: Number of target boundaries.
        unchanged: Boundaries with weight >= threshold (effectively identical).
        split: Source boundaries that map to multiple targets.
        merged: Target boundaries that receive from multiple sources.
        net_change: target_count - source_count.
        pct_unchanged: Fraction of source boundaries unchanged.
        churn_rate: 1 - pct_unchanged.
    """

    source_year: int
    target_year: int
    geography_type: str
    total_source: int = 0
    total_target: int = 0
    unchanged: int = 0
    split: int = 0
    merged: int = 0
    net_change: int = 0
    pct_unchanged: float = 0.0
    churn_rate: float = 0.0


@dataclass
class AllocationEfficiencyMetrics:
    """Metrics describing how cleanly crosswalk weights allocate values.

    Attributes:
        mean_weight: Average crosswalk weight across all relationships.
        median_weight: Median weight.
        std_weight: Standard deviation of weights.
        pct_above_90: Fraction of relationships with weight > 0.9.
        pct_above_50: Fraction of relationships with weight > 0.5.
        pct_below_10: Fraction of relationships with weight < 0.1.
        n_relationships: Total number of crosswalk relationships.
    """

    mean_weight: float = 0.0
    median_weight: float = 0.0
    std_weight: float = 0.0
    pct_above_90: float = 0.0
    pct_above_50: float = 0.0
    pct_below_10: float = 0.0
    n_relationships: int = 0


@dataclass
class ChainLink:
    """A single step in a reallocation chain.

    Attributes:
        source_geoid: Source boundary GEOID.
        target_geoid: Target boundary GEOID.
        source_year: Source vintage year.
        target_year: Target vintage year.
        weight: Allocation weight for this link.
        relationship: IDENTICAL, SPLIT, MERGED, PARTIAL, RENAMED.
    """

    source_geoid: str
    target_geoid: str
    source_year: int
    target_year: int
    weight: float
    relationship: str


@dataclass
class ReallocationChain:
    """A complete chain tracking one GEOID through multiple vintages.

    Attributes:
        origin_geoid: Starting GEOID.
        origin_year: Starting vintage year.
        links: Ordered list of chain links.
        terminal_geoids: Final GEOIDs at the end of the chain.
        cumulative_weight: Product of weights along the chain (data quality).
    """

    origin_geoid: str
    origin_year: int
    links: list[ChainLink] = field(default_factory=list)
    terminal_geoids: list[str] = field(default_factory=list)
    cumulative_weight: float = 1.0
