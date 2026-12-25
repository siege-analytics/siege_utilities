"""Spatio-temporal place history query API.

Answers "what's the story of this place over time?" by composing
crosswalk chains and overlay data into a unified response.

Usage::

    result = place_history("17031010100", from_year=2000, to_year=2020)
    print(result.lineage)
    print(result.overlays)

The overlay system is extensible — see :mod:`overlay_registry` for
registering custom overlays.
"""

from __future__ import annotations

import abc
import logging
import math
import numbers
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

log = logging.getLogger(__name__)

__all__ = [
    "CENSUS_DECADE_YEARS",
    "CrosswalkProvider",
    "CrosswalkRecord",
    "DictCrosswalkProvider",
    "Lineage",
    "LineageStep",
    "PlaceHistoryError",
    "PlaceHistoryResult",
    "place_history",
]


class PlaceHistoryError(RuntimeError):
    """Lineage or overlay resolution failed during a place-history query and
    partial results were not opted into (#1708). Raised by
    :func:`place_history` when ``allow_partial`` is false and any error was
    recorded, so a caller cannot silently consume a partial history as
    complete.
    """


CENSUS_DECADE_YEARS = [1990, 2000, 2010, 2020, 2030]

_CT_COUNTY_EQUIVALENTS = frozenset({
    "09001", "09003", "09005", "09007", "09009", "09011", "09013", "09015",
    "09110", "09120", "09130", "09140", "09150", "09160", "09170", "09180",
    "09190",
})

# Canonical levels whose GEOIDs embed the recoded CT county code.
_CT_RECODED_LEVELS = frozenset({
    "county", "cousub", "tract", "block_group", "block", "tabblock20",
    "tabblock10",
})

# GEOID lengths of those levels: county 5, cousub 10, tract 11,
# block group 12, block 15.
_CT_RECODED_GEOID_LENGTHS = frozenset({5, 10, 11, 12, 15})


def _resolve_ct_recode_level(geography_level: Optional[str]) -> Optional[str]:
    """Canonical level name, or None for an absent or unrecognized level."""
    from siege_utilities.config.census_registry import (
        resolve_geographic_level,
        validate_geographic_level,
    )

    if not isinstance(geography_level, str):
        return None
    if not validate_geographic_level(geography_level):
        return None
    return resolve_geographic_level(geography_level)


def _integer_geoid_value(geoid: Any) -> Optional[int]:
    """The integer behind an integer-valued GEOID, or None for anything else.

    Integer columns (and integer columns with missing values, which pandas
    stores as floats) lose the GEOID's leading zero. Booleans, NaN, None and
    non-integral floats are not GEOIDs.
    """
    if isinstance(geoid, bool):
        return None
    if isinstance(geoid, numbers.Integral):
        return int(geoid)
    if isinstance(geoid, numbers.Real):
        value = float(geoid)
        if value.is_integer():  # False for NaN and infinities.
            return int(value)
    return None


def _is_ct_recoded_geoid(geoid: str) -> bool:
    return (
        len(geoid) in _CT_RECODED_GEOID_LENGTHS
        and geoid.isdigit()
        and geoid[:5] in _CT_COUNTY_EQUIVALENTS
    )


def _raise_for_ct_2022_crossing(
    geoids: Iterable[Any], from_year: int, to_year: int,
    geography_level: Optional[str] = None,
) -> None:
    """Reject unsupported CT county/cousub/tract/block-group/block crossings.

    A recognized ``geography_level`` outside those levels (for example
    ``sldu`` or ``sldl``) is never checked. CT SLDU/SLDL GEOIDs are five digits
    and collide with the county codes, so the level, not the GEOID shape,
    decides. Without a level, a bare 5-digit CT GEOID is read as a county.

    Integer-valued GEOIDs are zero-padded to the level's GEOID length and
    checked. Without a recognized level they cannot be padded, so they raise.
    """
    if not min(from_year, to_year) < 2022 <= max(from_year, to_year):
        return

    canonical = _resolve_ct_recode_level(geography_level)
    if canonical is not None and canonical not in _CT_RECODED_LEVELS:
        return

    pad_to: Optional[int] = None
    if canonical is not None:
        from siege_utilities.config.census_registry import (
            CANONICAL_GEOGRAPHIC_LEVELS,
        )

        pad_to = CANONICAL_GEOGRAPHIC_LEVELS[canonical]["geoid_length"]

    for geoid in geoids:
        if not isinstance(geoid, str):
            value = _integer_geoid_value(geoid)
            if value is None:
                continue
            if pad_to is None:
                raise ValueError(
                    "Integer GEOIDs cannot be checked against Connecticut's "
                    "2022 county-to-planning-region recode without a known "
                    f"geography level (got {geography_level!r}): the leading "
                    "zero is lost. Pass GEOIDs as zero-padded strings, or "
                    "pass a recognized geography level."
                )
            geoid = str(value).zfill(pad_to)
        if _is_ct_recoded_geoid(geoid):
            raise ValueError(
                "Connecticut's 2022 county-to-planning-region recode requires "
                "the CT 2020->2022 crosswalk, which is not yet supported."
            )


# ---------------------------------------------------------------------------
# Result types
# ---------------------------------------------------------------------------


@dataclass
class LineageStep:
    """A single step in the crosswalk chain.

    Attributes:
        source_geoid: GEOID before transition.
        target_geoid: GEOID after transition.
        source_year: Source vintage year.
        target_year: Target vintage year.
        weight: Allocation weight supplied by the provider (1.0 = identical).
            Reverse steps use the target's share from the ancestor when supplied.
            Otherwise, they retain the ancestor's forward allocation for
            compatibility, but no reverse terminal weights are published.
        relationship: IDENTICAL, SPLIT, MERGED, PARTIAL, RENAMED.
    """

    source_geoid: str
    target_geoid: str
    source_year: int
    target_year: int
    weight: float = 1.0
    relationship: str = "IDENTICAL"


@dataclass
class Lineage:
    """Complete crosswalk chain for a GEOID across time.

    Attributes:
        origin_geoid: Starting GEOID.
        origin_year: Year of the starting GEOID.
        steps: Ordered list of transitions.
        terminal_geoids: Final GEOID(s) at the end of the chain.
        direction: "forward" or "reverse".
        terminal_weights: Finite, positive cumulative path weights summed for
            each terminal GEOID. Reverse paths multiply reverse shares. The
            entire dictionary is empty if any retained terminal path lacks a
            reverse share, avoiding incomplete or forward-weight totals.
    """

    origin_geoid: str
    origin_year: int
    steps: list[LineageStep] = field(default_factory=list)
    terminal_geoids: list[str] = field(default_factory=list)
    direction: str = "forward"
    terminal_weights: dict[str, float] = field(default_factory=dict)

    @property
    def is_unchanged(self) -> bool:
        return (
            len(self.terminal_geoids) == 1
            and self.terminal_geoids[0] == self.origin_geoid
        )


@dataclass
class PlaceHistoryResult:
    """Unified response for a place history query.

    Attributes:
        geoid: The queried GEOID.
        from_year: Start of the query range.
        to_year: End of the query range.
        lineage: Crosswalk chain showing boundary evolution.
        overlays: Dict of overlay name to overlay data.
        errors: Any errors encountered during the query.
    """

    geoid: str
    from_year: int
    to_year: int
    lineage: Optional[Lineage] = None
    overlays: dict[str, Any] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    @property
    def has_lineage(self) -> bool:
        return self.lineage is not None and len(self.lineage.steps) > 0

    @property
    def direction(self) -> str:
        if self.from_year <= self.to_year:
            return "forward"
        return "reverse"


# ---------------------------------------------------------------------------
# Crosswalk data provider protocol
# ---------------------------------------------------------------------------


@dataclass
class CrosswalkRecord:
    """A single crosswalk mapping between two GEOIDs.

    ``weight`` is the fraction of the source allocated to the target.
    ``reverse_weight`` is the fraction of the target supplied by the source
    (overlap divided by target size), or None when unavailable.
    """

    source_geoid: str
    target_geoid: str
    weight: float = 1.0
    relationship: str = "IDENTICAL"
    reverse_weight: Optional[float] = None


class CrosswalkProvider(abc.ABC):
    """Protocol for fetching crosswalk data.

    Implementations provide crosswalk records for a given GEOID
    and vintage transition. The Django-backed provider queries
    TemporalCrosswalk; test providers use in-memory data.
    """

    @abc.abstractmethod
    def get_forward_mappings(
        self,
        geoid: str,
        source_year: int,
        target_year: int,
        state_fips: Optional[str] = None,
    ) -> list[CrosswalkRecord]:
        """Get target GEOIDs for a source GEOID transitioning between vintages."""

    @abc.abstractmethod
    def get_reverse_mappings(
        self,
        geoid: str,
        source_year: int,
        target_year: int,
        state_fips: Optional[str] = None,
    ) -> list[CrosswalkRecord]:
        """Get source GEOIDs that map to a target GEOID.

        Records retain their earlier-source/later-target orientation. Providers
        should populate ``reverse_weight`` with the overlap divided by target
        size when available. Missing shares preserve structural ancestry but
        prevent publication of reverse terminal weights.
        """


class DictCrosswalkProvider(CrosswalkProvider):
    """In-memory crosswalk provider for testing.

    Data is keyed by (source_year, target_year) → dict of
    source_geoid → list[CrosswalkRecord].
    """

    def __init__(self, data: Optional[dict] = None):
        self._data: dict[tuple[int, int], dict[str, list[CrosswalkRecord]]] = data or {}

    def add(
        self,
        source_year: int,
        target_year: int,
        source_geoid: str,
        target_geoid: str,
        weight: float = 1.0,
        relationship: str = "IDENTICAL",
        reverse_weight: Optional[float] = None,
    ):
        key = (source_year, target_year)
        if key not in self._data:
            self._data[key] = {}
        if source_geoid not in self._data[key]:
            self._data[key][source_geoid] = []
        self._data[key][source_geoid].append(
            CrosswalkRecord(
                source_geoid=source_geoid,
                target_geoid=target_geoid,
                weight=weight,
                relationship=relationship,
                reverse_weight=reverse_weight,
            )
        )

    def get_forward_mappings(
        self,
        geoid: str,
        source_year: int,
        target_year: int,
        state_fips: Optional[str] = None,
    ) -> list[CrosswalkRecord]:
        key = (source_year, target_year)
        return self._data.get(key, {}).get(geoid, [])

    def get_reverse_mappings(
        self,
        geoid: str,
        source_year: int,
        target_year: int,
        state_fips: Optional[str] = None,
    ) -> list[CrosswalkRecord]:
        key = (source_year, target_year)
        records = []
        for src_geoid, mappings in self._data.get(key, {}).items():
            for rec in mappings:
                if rec.target_geoid == geoid:
                    records.append(rec)
        return records


# ---------------------------------------------------------------------------
# Crosswalk chaining
# ---------------------------------------------------------------------------


def _decade_transitions(from_year: int, to_year: int) -> list[tuple[int, int]]:
    """Determine the decade transitions needed between two years.

    Returns pairs of (source_decade, target_decade) in chronological order.
    For forward queries (from_year < to_year), chains forward.
    For reverse queries (from_year > to_year), chains backward.
    """
    if from_year == to_year:
        return []

    forward = from_year < to_year

    if forward:
        start_decade = max(d for d in CENSUS_DECADE_YEARS if d <= from_year)
        end_decade = max(d for d in CENSUS_DECADE_YEARS if d <= to_year)
    else:
        start_decade = max(d for d in CENSUS_DECADE_YEARS if d <= from_year)
        end_decade = max(d for d in CENSUS_DECADE_YEARS if d <= to_year)

    if start_decade == end_decade:
        return []

    transitions = []
    if forward:
        decades = sorted(d for d in CENSUS_DECADE_YEARS if start_decade <= d <= end_decade)
        for i in range(len(decades) - 1):
            transitions.append((decades[i], decades[i + 1]))
    else:
        decades = sorted(
            (d for d in CENSUS_DECADE_YEARS if end_decade <= d <= start_decade),
            reverse=True,
        )
        for i in range(len(decades) - 1):
            transitions.append((decades[i], decades[i + 1]))

    return transitions


def _build_lineage(
    geoid: str,
    from_year: int,
    to_year: int,
    provider: CrosswalkProvider,
    state_fips: Optional[str] = None,
    min_weight: float = 0.01,
) -> Lineage:
    """Build a crosswalk chain for a GEOID across decades.

    ``min_weight`` prunes cumulative weights in the traversal direction.
    Reverse paths use ``reverse_weight``; missing shares leave cumulative weights
    unknown and preserve ancestors with positive finite forward allocations.
    After a missing share, known reverse shares are pruned individually because
    the cumulative share cannot be computed. If any retained terminal path has
    an unknown weight, ``terminal_weights`` is empty for the entire lineage.
    """
    forward = from_year <= to_year
    transitions = _decade_transitions(from_year, to_year)

    lineage = Lineage(
        origin_geoid=geoid,
        origin_year=from_year,
        direction="forward" if forward else "reverse",
    )

    current: list[tuple[str, Optional[float]]] = [(geoid, 1.0)]

    for src_year, tgt_year in transitions:
        next_geoids = []

        for cur_geoid, cum_weight in current:
            if forward:
                records = provider.get_forward_mappings(
                    cur_geoid, src_year, tgt_year, state_fips
                )
            else:
                records = provider.get_reverse_mappings(
                    cur_geoid, tgt_year, src_year, state_fips
                )

            if not records:
                next_geoids.append((cur_geoid, cum_weight))
                continue

            for rec in records:
                weight = rec.weight if forward else rec.reverse_weight
                step_weight = rec.weight if weight is None else weight
                if step_weight <= 0 or not math.isfinite(step_weight):
                    continue

                if weight is None:
                    new_weight = None
                elif cum_weight is None:
                    if weight < min_weight:
                        continue
                    new_weight = None
                else:
                    new_weight = cum_weight * weight
                    if (
                        new_weight <= 0
                        or not math.isfinite(new_weight)
                        or new_weight < min_weight
                    ):
                        continue

                step = LineageStep(
                    source_geoid=rec.source_geoid if forward else rec.target_geoid,
                    target_geoid=rec.target_geoid if forward else rec.source_geoid,
                    source_year=src_year,
                    target_year=tgt_year,
                    weight=step_weight,
                    relationship=rec.relationship,
                )
                lineage.steps.append(step)

                target = rec.target_geoid if forward else rec.source_geoid
                next_geoids.append((target, new_weight))

        current = next_geoids

    lineage.terminal_geoids = [g for g, _ in current]
    for terminal_geoid, weight in current:
        if weight is None:
            lineage.terminal_weights.clear()
            return lineage
        lineage.terminal_weights[terminal_geoid] = (
            lineage.terminal_weights.get(terminal_geoid, 0.0) + weight
        )
    lineage.terminal_weights = {
        geoid: weight
        for geoid, weight in lineage.terminal_weights.items()
        if math.isfinite(weight) and weight > 0
    }
    return lineage


# ---------------------------------------------------------------------------
# Main query function
# ---------------------------------------------------------------------------


def place_history(
    geoid: str,
    from_year: int,
    to_year: int,
    overlays: Optional[list[str]] = None,
    state_fips: Optional[str] = None,
    provider: Optional[CrosswalkProvider] = None,
    overlay_registry: Optional[Any] = None,
    *,
    allow_partial: bool = False,
) -> PlaceHistoryResult:
    """Query the history of a geographic place over time.

    Composes crosswalk chains and optional overlays into a unified
    response showing how a place has evolved.

    Partial-result contract (#1708): a missing provider, a lineage-build
    failure, or an overlay failure is collected into
    ``PlaceHistoryResult.errors``. By default (``allow_partial=False``) any
    such error makes this function raise :class:`PlaceHistoryError` rather than
    return a partial history a caller might treat as complete. Pass
    ``allow_partial=True`` to opt into the degraded result (errors are returned
    on the result for inspection).

    Args:
        geoid: Census GEOID to query (tract, block group, county, etc.).
        from_year: Start year of the query range.
        to_year: End year of the query range.
        overlays: List of overlay names to include (e.g., ["seats", "demographics"]).
        state_fips: Optional state FIPS code for filtering crosswalks.
        provider: CrosswalkProvider for fetching crosswalk data.
            If None, attempts to use the Django-backed provider.
        overlay_registry: Registry for resolving overlay names to implementations.
            If None, overlays are skipped.

    Returns:
        PlaceHistoryResult with lineage and overlay data.

    Raises:
        ValueError: A CT county-equivalent, county subdivision, tract, block
            group, or block query crosses the unsupported 2022 planning-region
            recode; or an integer GEOID is queried across 2022. This function
            takes no geography level, so it cannot restore an integer GEOID's
            lost leading zero; pass the GEOID as a zero-padded string.
    """
    # Keep this outside the lineage error collector: callers must see the failure.
    _raise_for_ct_2022_crossing([geoid], from_year, to_year)

    result = PlaceHistoryResult(
        geoid=geoid,
        from_year=from_year,
        to_year=to_year,
    )

    if provider is None:
        provider = _get_default_provider()

    if provider is None:
        result.errors.append(
            "No crosswalk provider available (Django not configured?)"
        )
        if not allow_partial:
            raise PlaceHistoryError(result.errors[-1])
        return result

    try:
        result.lineage = _build_lineage(
            geoid, from_year, to_year, provider, state_fips
        )
    except (ValueError, TypeError, KeyError, AttributeError, OSError) as exc:
        result.errors.append(f"Lineage build failed: {exc}")
        log.error("Failed to build lineage for %s: %s", geoid, exc)

    if overlays and overlay_registry is not None:
        for name in overlays:
            try:
                overlay_impl = overlay_registry.get(name)
                if overlay_impl is None:
                    result.errors.append(f"Unknown overlay: {name}")
                    continue
                result.overlays[name] = overlay_impl.fetch(
                    geoid, from_year, to_year, state_fips
                )
            except Exception as exc:
                result.errors.append(f"Overlay '{name}' failed: {exc}")
                log.warning("Overlay %s failed for %s: %s", name, geoid, exc)

    # #1708: fail closed on any collected error unless partial results were
    # opted into. The broad overlay catch above is unchanged (it still records
    # each failure); this only refuses to return a partial history as complete.
    if result.errors and not allow_partial:
        raise PlaceHistoryError(
            "place_history had errors and allow_partial=False: "
            + "; ".join(result.errors)
        )

    return result


def _get_default_provider() -> Optional[CrosswalkProvider]:
    """Attempt to create a Django-backed crosswalk provider."""
    try:
        from siege_utilities.geo.django.providers import (
            DjangoCrosswalkProvider,
            django_backend_available,
        )
        # Default to the Django provider only when a backend is actually
        # reachable; otherwise preserve the no-provider contract (#2312).
        if not django_backend_available():
            return None
        return DjangoCrosswalkProvider()
    except ImportError:
        log.debug("Django crosswalk provider not available (Django not installed or not configured)")
        return None
    except Exception as exc:
        # Best-effort default: resolving a provider must NEVER crash the
        # caller. Besides ImportError, importing the Django provider chain can
        # raise django.core.exceptions.ImproperlyConfigured (installed but apps
        # not loaded) or a provider-init error; any of these must degrade to
        # "no default provider", which callers already handle (#1457).
        log.warning("Failed to initialise Django crosswalk provider: %s", exc)
        return None
