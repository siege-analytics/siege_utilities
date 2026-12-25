"""Seats overlay for place history.

Shows which congressional/state legislative districts contained a
geography over time, under which redistricting plans.

Key design constraint from the ST model: "Seat is identity, not
geography." The overlay returns Seat + Plan, not raw CD geometry.
"""

from __future__ import annotations

import abc
import logging
from dataclasses import dataclass, field
from typing import Optional

from siege_utilities.geo.overlay_registry import PlaceHistoryOverlay

log = logging.getLogger(__name__)

__all__ = [
    "DictSeatsProvider",
    "SeatAssignment",
    "SeatsDataProvider",
    "SeatsOverlay",
    "SeatsOverlayResult",
]


# ---------------------------------------------------------------------------
# Result types
# ---------------------------------------------------------------------------


@dataclass
class SeatAssignment:
    """A seat-to-geography assignment for a time period.

    Attributes:
        seat_label: Human-readable seat label (e.g., "US House CA-12").
        office: Office type (US_HOUSE, US_SENATE, STATE_UPPER, STATE_LOWER).
        district_label: District number/label.
        state_fips: State FIPS code.
        plan_name: Name of the redistricting plan.
        plan_year: Year the plan took effect.
        from_year: Start year of this assignment.
        to_year: End year of this assignment (None = ongoing).
        containment_pct: Fraction of the queried geography in this district.
    """

    seat_label: str = ""
    office: str = ""
    district_label: str = ""
    state_fips: str = ""
    plan_name: str = ""
    plan_year: Optional[int] = None
    from_year: Optional[int] = None
    to_year: Optional[int] = None
    containment_pct: float = 1.0


def _current_districts_at(
    assignments: list[SeatAssignment], reference_year: int,
    prefer_ongoing: bool = True,
) -> list[SeatAssignment]:
    """Choose a start-year group covering *reference_year*.

    With ``prefer_ongoing`` (the default, used by the inferred
    :attr:`SeatsOverlayResult.current_districts`), the newest start-year group
    that contains an ongoing row wins, falling back to the newest group. With
    ``prefer_ongoing=False`` (used by :meth:`SeatsOverlayResult.districts_as_of`
    for an explicit as-of year), the newest start-year group covering the year
    wins outright, so a stale open-ended seat does not override a
    newer-enacted plan that also covers the date.
    """
    candidates = [
        a for a in assignments
        if (a.from_year or 0) <= reference_year
        and (a.to_year is None or reference_year <= a.to_year)
    ]
    if not candidates:
        return []
    groups: dict[int, list[SeatAssignment]] = {}
    for assignment in candidates:
        groups.setdefault(assignment.from_year or 0, []).append(assignment)
    if not prefer_ongoing:
        return groups[max(groups)]
    ongoing_starts = [
        start for start, group in groups.items()
        if any(a.to_year is None for a in group)
    ]
    return groups[max(ongoing_starts or groups)]


@dataclass
class SeatsOverlayResult:
    """Result of the seats overlay query.

    Attributes:
        geoid: Queried GEOID.
        assignments: Seat assignments ordered by time.
        current_districts: All current district memberships in each office's latest period.
    """

    geoid: str = ""
    assignments: list[SeatAssignment] = field(default_factory=list)

    @property
    def current_districts(self) -> list[SeatAssignment]:
        """Select current districts per office at one shared reference year.

        The reference is the latest end year (or start year for an ongoing row)
        across all assignments and can be in the past. Within each office,
        group rows covering that year by start year, including finite rows at
        their end year. Choose the newest group containing an ongoing row, or
        the newest group if none contains an ongoing row. Keep every district
        in that group, finite or ongoing. Omit offices with no covering row,
        treating an unknown start as earlier than a known start.
        Preserve first-seen office order and row order within each office.
        An ongoing assignment is not displaced by a later-starting finite one; close stale ongoing records at the data source.
        """
        if not self.assignments:
            return []
        reference_year = max(
            a.to_year if a.to_year is not None else (a.from_year or 0)
            for a in self.assignments
        )
        assignments_by_office: dict[str, list[SeatAssignment]] = {}
        for assignment in self.assignments:
            assignments_by_office.setdefault(assignment.office, []).append(assignment)
        result = []
        for assignments in assignments_by_office.values():
            result.extend(_current_districts_at(assignments, reference_year))
        return result

    def districts_as_of(self, as_of_year: int) -> list[SeatAssignment]:
        """Current districts resolved against an explicit as-of year.

        Unlike :attr:`current_districts`, which infers a reference year from the
        data and can report a stale open-ended seat over a newer finite plan,
        this resolves against *as_of_year* and returns, per office, the
        newest-enacted start-year group whose rows cover that year -- a stale
        ongoing row does not win over a newer plan that also covers the date.
        Example: district A (2022 to open-ended) and district B (2026 to 2031),
        ``districts_as_of(2027)`` returns B.
        """
        if not self.assignments:
            return []
        assignments_by_office: dict[str, list[SeatAssignment]] = {}
        for assignment in self.assignments:
            assignments_by_office.setdefault(assignment.office, []).append(assignment)
        result = []
        for assignments in assignments_by_office.values():
            result.extend(
                _current_districts_at(assignments, as_of_year, prefer_ongoing=False)
            )
        return result

    @property
    def offices(self) -> list[str]:
        return sorted(set(a.office for a in self.assignments if a.office))

    def for_office(self, office: str) -> list[SeatAssignment]:
        return [a for a in self.assignments if a.office == office]


# ---------------------------------------------------------------------------
# Data provider protocol
# ---------------------------------------------------------------------------


class SeatsDataProvider(abc.ABC):
    """Protocol for fetching seat assignment data.

    Implementations query PlanDistrictAssignment + BoundaryIntersection
    to find which districts contained a GEOID over time.
    """

    @abc.abstractmethod
    def get_assignments(
        self,
        geoid: str,
        from_year: int,
        to_year: int,
        state_fips: Optional[str] = None,
    ) -> list[SeatAssignment]:
        """Get seat assignments for a GEOID and time range."""


class DictSeatsProvider(SeatsDataProvider):
    """In-memory seats provider for testing."""

    def __init__(self):
        self._assignments: list[SeatAssignment] = []

    def add(self, assignment: SeatAssignment):
        self._assignments.append(assignment)

    def get_assignments(
        self,
        geoid: str,
        from_year: int,
        to_year: int,
        state_fips: Optional[str] = None,
    ) -> list[SeatAssignment]:
        lo = min(from_year, to_year)
        hi = max(from_year, to_year)
        results = []
        for a in self._assignments:
            a_from = a.from_year or 0
            a_to = a.to_year or 9999
            if a_to >= lo and a_from <= hi:
                if state_fips and a.state_fips and a.state_fips != state_fips:
                    continue
                results.append(a)
        return sorted(results, key=lambda x: x.from_year or 0)


# ---------------------------------------------------------------------------
# Overlay implementation
# ---------------------------------------------------------------------------


class SeatsOverlay(PlaceHistoryOverlay):
    """Place history overlay showing district/seat assignments over time.

    Args:
        provider: SeatsDataProvider for fetching assignment data.
            If None, attempts to use the Django-backed provider.
    """

    def __init__(self, provider: Optional[SeatsDataProvider] = None):
        self._provider = provider

    @property
    def name(self) -> str:
        return "seats"

    def fetch(
        self,
        geoid: str,
        from_year: int,
        to_year: int,
        state_fips: Optional[str] = None,
    ) -> SeatsOverlayResult:
        provider = self._provider or self._get_default_provider()
        if provider is None:
            raise RuntimeError("No seats data provider available")

        assignments = provider.get_assignments(
            geoid, from_year, to_year, state_fips
        )
        return SeatsOverlayResult(
            geoid=geoid,
            assignments=assignments,
        )

    def _get_default_provider(self) -> Optional[SeatsDataProvider]:
        try:
            from siege_utilities.geo.django.providers import (
                DjangoSeatsProvider,
                django_backend_available,
            )
            # Default to the Django provider only when a backend is actually
            # reachable; otherwise preserve the no-provider contract (#2312).
            if not django_backend_available():
                return None
            return DjangoSeatsProvider()
        except ImportError:
            log.debug("Django seats provider not available (Django not installed or not configured)")
            return None
        except Exception as exc:
            # Best-effort default: resolving a provider must NEVER crash the
            # caller. Besides ImportError, importing the Django provider chain
            # can raise ImproperlyConfigured (apps not loaded) or a provider-init
            # error; degrade to "no default provider", which callers handle (#1457).
            log.warning("Failed to initialise Django seats provider: %s", exc)
            return None
