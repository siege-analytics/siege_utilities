"""Django-backed default providers for place_history and the overlays.

This module supplies the five concrete providers that the default-provider
resolution in :mod:`siege_utilities.geo.place_history` and the overlay modules
(:mod:`siege_utilities.geo.overlays.events`, ``demographics``, ``seats``,
``urbanicity``) import by name:

- :class:`DjangoCrosswalkProvider` — ``CrosswalkProvider``
- :class:`DjangoEventsProvider` — ``EventsDataProvider``
- :class:`DjangoDemographicsProvider` — ``DemographicsDataProvider``
- :class:`DjangoSeatsProvider` — ``SeatsDataProvider``
- :class:`DjangoUrbanicityProvider` — ``UrbanicityDataProvider``

Each conforms to the existing provider protocol (an ``abc.ABC`` subclass) and
reads from the existing GeoDjango models under ``geo/django/models/`` over
PostGIS. This module only fills the previously-dangling default-resolution
import path; it does not change the explicit ``provider=`` contract anywhere.

Django and the ORM models are imported lazily inside methods so that importing
this module never requires Django to be installed or an app registry to be
loaded — the non-DB CI lanes import it cleanly. When Django is not configured,
the model import raises at call time, which the callers' ``_get_default_provider``
helpers degrade to "no default provider" (robustness tracked under #1457).
"""

from __future__ import annotations

import logging
from typing import Optional

from siege_utilities.geo.overlays.demographics import (
    DemographicPoint,
    DemographicsDataProvider,
)
from siege_utilities.geo.overlays.events import EventRecord, EventsDataProvider
from siege_utilities.geo.overlays.seats import SeatAssignment, SeatsDataProvider
from siege_utilities.geo.overlays.urbanicity import (
    UrbanicityDataProvider,
    UrbanicityPoint,
)
from siege_utilities.geo.place_history import CrosswalkProvider, CrosswalkRecord

log = logging.getLogger(__name__)

__all__ = [
    "DjangoCrosswalkProvider",
    "DjangoDemographicsProvider",
    "DjangoEventsProvider",
    "DjangoSeatsProvider",
    "DjangoUrbanicityProvider",
    "django_backend_available",
]


def django_backend_available() -> bool:
    """Return whether a Django database backend is actually reachable.

    This gates the *default* (no explicit ``provider=``) resolution path only.
    The Django-backed providers become the default exactly when a database
    backend is genuinely usable; when none is configured or reachable —
    including unit-test runs where database access is blocked — this returns
    ``False`` so the default resolvers degrade to "no provider" and the
    caller's existing no-provider error is preserved (the default-selection
    contract). Explicitly passing ``provider=DjangoCrosswalkProvider()`` does
    not go through this gate and is unaffected.

    A boolean availability probe, not a data function: ``False`` is the
    documented "no usable backend" answer, not a masked failure.
    """
    try:
        from django.db import DEFAULT_DB_ALIAS, connections

        connections[DEFAULT_DB_ALIAS].ensure_connection()
        return True
    except Exception:
        # Not importable / not configured / not reachable / DB access blocked.
        return False


# ---------------------------------------------------------------------------
# GEOID → boundary geometry resolution
# ---------------------------------------------------------------------------

# Census GEOID length → boundary model name (as exported by
# ``siege_utilities.geo.django.models``). Ordered most-specific first is not
# needed: the lookup is keyed by exact GEOID length.
_GEOID_LENGTH_TO_MODEL = {
    2: "State",
    5: "County",
    7: "Place",
    11: "Tract",
    12: "BlockGroup",
}


def _resolve_boundary(geoid: str, vintage_year: Optional[int] = None):
    """Return the boundary instance for *geoid*, or ``None`` if absent.

    Selects the model by GEOID length, then the requested vintage exactly
    when given, else the newest available vintage (highest PK as a
    deterministic tie-breaker). Returns ``None`` — not an empty geometry —
    when no boundary matches, so callers can distinguish "no such boundary"
    from a boundary that exists.
    """
    from siege_utilities.geo.django import models as geo_models

    model_name = _GEOID_LENGTH_TO_MODEL.get(len(geoid))
    if model_name is None:
        return None
    model = getattr(geo_models, model_name, None)
    if model is None:
        return None
    boundaries = model._default_manager.filter(geoid=geoid)
    if vintage_year is not None:
        exact = boundaries.filter(vintage_year=vintage_year).order_by("-pk").first()
        if exact is not None:
            return exact
    return boundaries.order_by("-vintage_year", "-pk").first()


# ---------------------------------------------------------------------------
# Crosswalk provider
# ---------------------------------------------------------------------------


class DjangoCrosswalkProvider(CrosswalkProvider):
    """Crosswalk provider backed by :class:`TemporalCrosswalk`.

    Forward mappings resolve the targets a source GEOID maps to across a
    vintage transition; reverse mappings resolve the sources that map to a
    target GEOID. Records keep their earlier-source / later-target orientation
    in both directions. ``reverse_weight`` is populated from the stored
    allocated/target populations when both are present (overlap divided by
    target size); when they are absent it is left ``None`` so downstream
    reverse terminal weights are suppressed rather than fabricated.
    """

    def _to_record(self, row) -> CrosswalkRecord:
        reverse_weight: Optional[float] = None
        if row.allocated_population is not None and row.target_population:
            reverse_weight = row.allocated_population / row.target_population
        return CrosswalkRecord(
            source_geoid=row.source_boundary_id,
            target_geoid=row.target_boundary_id,
            weight=float(row.weight),
            relationship=row.relationship,
            reverse_weight=reverse_weight,
        )

    def get_forward_mappings(
        self,
        geoid: str,
        source_year: int,
        target_year: int,
        state_fips: Optional[str] = None,
    ) -> list[CrosswalkRecord]:
        from siege_utilities.geo.django.models import TemporalCrosswalk

        rows = TemporalCrosswalk.objects.filter(
            source_boundary_id=geoid,
            source_vintage_year=source_year,
            target_vintage_year=target_year,
        )
        if state_fips:
            rows = rows.filter(state_fips=state_fips)
        return [self._to_record(row) for row in rows.order_by("target_boundary_id")]

    def get_reverse_mappings(
        self,
        geoid: str,
        source_year: int,
        target_year: int,
        state_fips: Optional[str] = None,
    ) -> list[CrosswalkRecord]:
        from siege_utilities.geo.django.models import TemporalCrosswalk

        rows = TemporalCrosswalk.objects.filter(
            target_boundary_id=geoid,
            source_vintage_year=source_year,
            target_vintage_year=target_year,
        )
        if state_fips:
            rows = rows.filter(state_fips=state_fips)
        return [self._to_record(row) for row in rows.order_by("source_boundary_id")]


# ---------------------------------------------------------------------------
# Events provider
# ---------------------------------------------------------------------------


class DjangoEventsProvider(EventsDataProvider):
    """Events provider backed by :class:`SpatioTemporalEvent`.

    Returns the spatio-temporal events whose geometry intersects the queried
    GEOID's boundary and whose start year falls within the (inclusive) range.
    """

    def get_events(
        self,
        geoid: str,
        from_year: int,
        to_year: int,
        event_types: Optional[list[str]] = None,
    ) -> list[EventRecord]:
        from siege_utilities.geo.django.models import SpatioTemporalEvent

        lo, hi = min(from_year, to_year), max(from_year, to_year)
        boundary = _resolve_boundary(geoid)
        if boundary is None or boundary.geometry is None:
            return []

        rows = SpatioTemporalEvent.objects.filter(
            geometry__intersects=boundary.geometry,
            event_start__year__gte=lo,
            event_start__year__lte=hi,
        )
        if event_types:
            rows = rows.filter(event_category__in=event_types)

        return [
            EventRecord(
                event_id=str(row.feature_id),
                event_type=row.event_category,
                title=row.name,
                description=row.description,
                date=row.event_start.date() if row.event_start else None,
                end_date=row.event_end.date() if row.event_end else None,
                geoids_affected=[geoid],
                source=row.source,
                metadata={},
            )
            for row in rows.order_by("event_start")
        ]


# ---------------------------------------------------------------------------
# Demographics provider
# ---------------------------------------------------------------------------


class DjangoDemographicsProvider(DemographicsDataProvider):
    """Demographics provider backed by :class:`DemographicSnapshot`."""

    def get_snapshots(
        self,
        geoid: str,
        from_year: int,
        to_year: int,
        dataset: Optional[str] = None,
    ) -> list[DemographicPoint]:
        from siege_utilities.geo.django.models.demographics import DemographicSnapshot

        lo, hi = min(from_year, to_year), max(from_year, to_year)
        rows = DemographicSnapshot.objects.filter(
            object_id=geoid,
            year__gte=lo,
            year__lte=hi,
        )
        if dataset:
            rows = rows.filter(dataset=dataset)

        return [
            DemographicPoint(
                year=row.year,
                geoid=row.object_id,
                dataset=row.dataset,
                total_population=row.total_population,
                median_household_income=(
                    float(row.median_household_income)
                    if row.median_household_income is not None
                    else None
                ),
                median_age=(
                    float(row.median_age) if row.median_age is not None else None
                ),
                values=row.values or {},
            )
            for row in rows.order_by("year")
        ]


# ---------------------------------------------------------------------------
# Seats provider
# ---------------------------------------------------------------------------


class DjangoSeatsProvider(SeatsDataProvider):
    """Seats provider backed by :class:`PlanDistrictAssignment`.

    Finds the district boundaries that contain the queried GEOID and returns
    the Seat + Plan each belongs to, over the plans whose effective date range
    overlaps the queried year range. Containment is a point-in-polygon test of
    the GEOID boundary's representative point against each candidate district
    geometry (the assignment's boundary is a generic relation, so containment
    is resolved per candidate rather than as a single spatial join).
    """

    def get_assignments(
        self,
        geoid: str,
        from_year: int,
        to_year: int,
        state_fips: Optional[str] = None,
    ) -> list[SeatAssignment]:
        from django.db.models import Q

        from siege_utilities.geo.django.models import PlanDistrictAssignment

        lo, hi = min(from_year, to_year), max(from_year, to_year)
        boundary = _resolve_boundary(geoid)
        if boundary is None or boundary.geometry is None:
            return []
        point = boundary.geometry.point_on_surface

        # Overlap test against [lo, hi]. A NULL effective_to is an open-ended
        # (ongoing) plan, which overlaps any range starting at/after its start.
        candidates = (
            PlanDistrictAssignment.objects.select_related(
                "plan", "seat", "seat__state"
            )
            .filter(plan__effective_from__year__lte=hi)
            .filter(Q(plan__effective_to__isnull=True) | Q(plan__effective_to__year__gte=lo))
        )
        if state_fips:
            candidates = candidates.filter(plan__state_fips=state_fips)

        assignments: list[SeatAssignment] = []
        for assignment in candidates:
            district = assignment.boundary
            geometry = getattr(district, "geometry", None)
            if geometry is None or not geometry.contains(point):
                continue
            plan = assignment.plan
            seat = assignment.seat
            assignments.append(
                SeatAssignment(
                    seat_label=str(seat),
                    office=seat.office,
                    district_label=seat.district_label,
                    state_fips=plan.state_fips,
                    plan_name=plan.plan_name,
                    plan_year=plan.effective_from.year if plan.effective_from else None,
                    from_year=plan.effective_from.year if plan.effective_from else None,
                    to_year=plan.effective_to.year if plan.effective_to else None,
                    containment_pct=1.0,
                )
            )
        assignments.sort(key=lambda a: a.from_year or 0)
        return assignments


# ---------------------------------------------------------------------------
# Urbanicity provider
# ---------------------------------------------------------------------------


class DjangoUrbanicityProvider(UrbanicityDataProvider):
    """Urbanicity provider reading persisted NCES locale codes.

    Reads the ``urbanicity_code`` already stored on the tract boundary for the
    newest vintage at or before the requested year and maps it to an
    :class:`UrbanicityPoint`. This is a read of a persisted classification — it
    never derives a locale code, because deriving NCES locale codes from tract
    population and distance-to-urban-area produces wrong codes (the populate
    path, :class:`UrbanicityClassificationService.classify`, raises
    ``NotImplementedError`` for that reason, #1443). Returns ``None`` when the
    boundary has no stored code — a documented "not classified", not a failure.
    """

    def classify(
        self,
        geoid: str,
        year: int,
    ) -> Optional[UrbanicityPoint]:
        from siege_utilities.config.nces_constants import (
            get_locale_category,
            get_locale_subcategory,
        )

        boundary = _resolve_boundary(geoid, vintage_year=year)
        if boundary is None:
            boundary = _resolve_boundary(geoid)
        code = getattr(boundary, "urbanicity_code", None) if boundary else None
        if code is None:
            return None

        subcategory = get_locale_subcategory(code)
        return UrbanicityPoint(
            year=year,
            geoid=geoid,
            locale_code=str(code),
            locale_label=subcategory.replace("_", " ").title(),
            category=get_locale_category(code),
            size=subcategory,
        )
