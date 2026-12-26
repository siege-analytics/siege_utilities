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
from dataclasses import dataclass, field
from typing import Any, Optional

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


# 9.0 (#2594): join the SiegeError hierarchy so `except SiegeError` catches geo failures.
from siege_utilities.exceptions import SiegeGeoError  # noqa: E402


class PlaceHistoryError(SiegeGeoError, RuntimeError):
    """Lineage or overlay resolution failed during a place-history query and
    partial results were not opted into (#1708). Raised by
    :func:`place_history` when ``allow_partial`` is false and any error was
    recorded, so a caller cannot silently consume a partial history as
    complete.
    """


CENSUS_DECADE_YEARS = [1990, 2000, 2010, 2020, 2030]

# Connecticut's 2020->2022 planning-region recode is implemented by the shared
# transition in geo.crosswalk.ct_planning_region, used here and by
# longitudinal_data._normalize_boundaries_multi_year. The CT module is imported
# lazily (inside functions) so importing place_history stays lightweight and
# does not pull the crosswalk/pandas stack -- PEP 562 lazy-loading (#6).


def _raise_for_ct_2022_crossing(
    geoids, from_year: int, to_year: int, geography_level: Optional[str] = None,
) -> None:
    """Lightweight CT 2020->2022 pre-check (backward-compatible alias).

    Delegates to
    :func:`geo.crosswalk.ct_planning_region.raise_for_unsupported_ct_crossing`.
    Supported CT crossings are crosswalked by the caller; this only rejects an
    integer GEOID crossing 2022 without a known level up front. longitudinal
    normalization and this module both import this symbol.
    """
    from .crosswalk.ct_planning_region import raise_for_unsupported_ct_crossing

    raise_for_unsupported_ct_crossing(geoids, from_year, to_year, geography_level)


def _ct_recode_lineage_records(cur_geoid: str, forward: bool) -> list["CrosswalkRecord"]:
    """CT recode records for one GEOID, in canonical earlier->later orientation.

    Returns an empty list for a non-Connecticut GEOID (so the lineage passes it
    through unchanged). Raises
    :class:`geo.crosswalk.ct_planning_region.CTCrosswalkUnavailable` for a CT
    GEOID the authoritative tables do not cover (water tract/descendant, unknown
    GEOID, or the gated county level pending the #1795 ruling) -- the caller
    lets that propagate.
    """
    from .crosswalk.ct_planning_region import (
        ct_map_geoid,
        infer_ct_level_from_geoid,
        is_ct_geoid_for_level,
    )

    level = infer_ct_level_from_geoid(cur_geoid)
    if level is None or not is_ct_geoid_for_level(cur_geoid, level):
        return []  # not a CT county-equivalent-descended GEOID: no recode.

    direction = "forward" if forward else "reverse"
    records = []
    for m in ct_map_geoid(cur_geoid, level, direction):
        if forward:
            records.append(CrosswalkRecord(
                source_geoid=m.source_geoid, target_geoid=m.target_geoid,
                weight=m.weight, reverse_weight=m.reverse_weight,
                relationship=m.relationship,
            ))
        else:
            # ct_map_geoid(reverse) yields source=new, target=old; re-orient to
            # canonical earlier(old)->later(new) so the lineage loop's
            # forward/reverse handling stays uniform.
            records.append(CrosswalkRecord(
                source_geoid=m.target_geoid, target_geoid=m.source_geoid,
                weight=m.reverse_weight, reverse_weight=m.weight,
                relationship=m.relationship,
            ))
    return records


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
        reverse_share: On a reverse step, the target's share of the ancestor
            when it is known — the provider's ``reverse_weight``, or 1.0 for a
            genuinely 1:1 IDENTICAL mapping. ``None`` on forward steps and on a
            reverse step that fell back to the ancestor's forward allocation
            (an unknown reverse share). This disambiguates the two meanings
            ``weight`` can carry in one reverse lineage (#2016 item 1): a step
            with ``reverse_share is not None`` reports a true reverse share,
            while ``reverse_share is None`` means ``weight`` is a forward
            allocation, not a share of the target.
        relationship: IDENTICAL, SPLIT, MERGED, PARTIAL, RENAMED.
    """

    source_geoid: str
    target_geoid: str
    source_year: int
    target_year: int
    weight: float = 1.0
    relationship: str = "IDENTICAL"
    reverse_share: Optional[float] = None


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

    # Compose the decennial chain with Connecticut's mid-decade 2020->2022
    # planning-region recode. The recode sits at the 2020<->2022 boundary:
    # forward, it applies after the decennial chain lands on 2020 vintage;
    # reverse, it applies first (2022->2020) before the decennial chain
    # continues back. A step is ("decennial", src, tgt) or ("ct", src, tgt).
    plan: list[tuple[str, int, int]] = [("decennial", s, t) for s, t in transitions]
    if min(from_year, to_year) < 2022 <= max(from_year, to_year):
        if forward:
            plan.append(("ct", 2020, 2022))
        else:
            plan.insert(0, ("ct", 2022, 2020))

    lineage = Lineage(
        origin_geoid=geoid,
        origin_year=from_year,
        direction="forward" if forward else "reverse",
    )

    current: list[tuple[str, Optional[float]]] = [(geoid, 1.0)]

    for kind, src_year, tgt_year in plan:
        next_geoids = []

        for cur_geoid, cum_weight in current:
            if kind == "ct":
                records = _ct_recode_lineage_records(cur_geoid, forward)
            elif forward:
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
                if (
                    not forward
                    and weight is None
                    and rec.relationship == "IDENTICAL"
                    and math.isclose(rec.weight, 1.0, rel_tol=1e-9, abs_tol=0.0)
                ):
                    # A genuinely 1:1 IDENTICAL mapping (forward weight 1.0, the
                    # whole source became the whole target) contributes 100% of
                    # the target, so the target's reverse share is trivially 1.0
                    # even with no explicit reverse_weight — publish it rather
                    # than leave terminal_weights empty (#2016 item 3). A
                    # fractional-weight record defaulted to IDENTICAL is NOT
                    # genuinely identical, so its missing reverse share stays
                    # unknown (preserving the missing-share-omits-totals
                    # contract).
                    weight = 1.0
                # The reverse share is known only on a reverse step whose weight
                # is the target's share (an explicit reverse_weight, or 1.0 from
                # the IDENTICAL 1:1 case above). On a forward step, or a reverse
                # step that falls back to the ancestor's forward allocation
                # (weight is None here), it is unknown (#2016 item 1).
                reverse_share = weight if (not forward and weight is not None) else None
                step_weight = rec.weight if weight is None else weight
                if step_weight <= 0 or not math.isfinite(step_weight):
                    # A degenerate provider row (nan/inf/zero/negative weight) is
                    # dropped, but no longer silently: name the record so a bad
                    # row leaves a trace (#2016 item 4).
                    log.warning(
                        "place_history: skipping crosswalk record %s->%s (%s->%s) "
                        "with non-finite or non-positive weight %r",
                        rec.source_geoid, rec.target_geoid, src_year, tgt_year,
                        step_weight,
                    )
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
                    reverse_share=reverse_share,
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
    min_weight: float = 0.01,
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
        min_weight: Minimum cumulative path weight to keep tracking a branch,
            forwarded to the lineage builder (#2016 item 2). It prunes in the
            traversal direction; reverse pruning only takes effect for ancestors
            that carry a reverse share (an unknown reverse share is kept, as
            documented on the builder).

    Returns:
        PlaceHistoryResult with lineage and overlay data.

    Raises:
        ValueError: A CT county-equivalent, county subdivision, tract, block
            group, or block query crosses the unsupported 2022 planning-region
            recode; or an integer GEOID is queried across 2022. This function
            takes no geography level, so it cannot restore an integer GEOID's
            lost leading zero; pass the GEOID as a zero-padded string.
    """
    from .crosswalk.ct_planning_region import CTCrosswalkUnavailable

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
            geoid, from_year, to_year, provider, state_fips, min_weight=min_weight
        )
    except CTCrosswalkUnavailable:
        # A Connecticut 2020->2022 crossing the authoritative crosswalk cannot
        # resolve (water tract, unknown GEOID, or the gated county level): the
        # caller must see this as a ValueError, not a collected partial-result
        # error wrapped in PlaceHistoryError (#1795, preserving the #1437 guard).
        raise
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
