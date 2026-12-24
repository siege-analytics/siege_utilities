"""Live-PostGIS tests for the Django-backed default providers (#2312).

Exercises ``siege_utilities.geo.django.providers`` — the five providers the
default-resolution path imports by name — against real GeoDjango models over
PostGIS. Each provider is checked both directly and through the public
default path (``place_history`` / overlay ``fetch`` with no explicit
``provider=``), which is the behaviour #2312 exists to make work: before this
module existed, that import dangled and the default path always degraded to
"no provider available".

Runs in the dedicated live-PostGIS lane only (``-m postgis``); it never mocks
or skips in that lane. The import gates below skip cleanly in the no-GDAL /
no-database lanes so full-tree collection stays green there.
"""

import datetime as dt

import pytest

pytest.importorskip("django", reason="Install siege-utilities[geodjango] to run PostGIS tests.")
from django.core.exceptions import ImproperlyConfigured

try:
    from django.contrib.gis.geos import MultiPolygon, Point, Polygon
except (ImportError, ImproperlyConfigured, OSError):
    pytest.skip(
        "Install GDAL/GEOS and configure GDAL_LIBRARY_PATH/GEOS_LIBRARY_PATH; "
        "then follow docs/testing/postgis.md to run PostGIS tests.",
        allow_module_level=True,
    )

from django.contrib.contenttypes.models import ContentType

from siege_utilities.geo.django.providers import (
    DjangoCrosswalkProvider,
    DjangoDemographicsProvider,
    DjangoEventsProvider,
    DjangoSeatsProvider,
    DjangoUrbanicityProvider,
)
from siege_utilities.geo.overlays.demographics import DemographicsOverlay
from siege_utilities.geo.overlays.events import EventsOverlay
from siege_utilities.geo.overlays.seats import SeatsOverlay
from siege_utilities.geo.overlays.urbanicity import UrbanicityOverlay

pytestmark = pytest.mark.postgis

TRACT_GEOID = "06037100100"

# A small square and a larger square that fully contains it. The tract sits
# inside both the district and the event polygon, so point-in-polygon holds.
_TRACT_BOX = Polygon.from_bbox((-118.30, 34.00, -118.20, 34.10))
_BIG_BOX = Polygon.from_bbox((-119.00, 33.00, -118.00, 35.00))


@pytest.fixture
def tract(db):
    """A 2020 Census tract with a stored NCES locale code."""
    from siege_utilities.geo.django.models import Tract

    return Tract.objects.create(
        geoid=TRACT_GEOID,
        state_fips="06",
        county_fips="037",
        tract_code="100100",
        vintage_year=2020,
        geometry=MultiPolygon(_TRACT_BOX, srid=4326),
        urbanicity_code=11,  # city_large
    )


# ---------------------------------------------------------------------------
# Crosswalk
# ---------------------------------------------------------------------------


@pytest.fixture
def crosswalk_row(db):
    from siege_utilities.geo.django.models import TemporalCrosswalk

    return TemporalCrosswalk.objects.create(
        source_boundary_id="06037100100",
        source_vintage_year=2010,
        source_type="tract",
        target_boundary_id="06037100101",
        target_vintage_year=2020,
        target_type="tract",
        relationship="SPLIT",
        weight="0.60000000",
        weight_type="population",
        state_fips="06",
        allocated_population=600,
        target_population=1000,
    )


def test_crosswalk_forward_and_reverse(crosswalk_row):
    provider = DjangoCrosswalkProvider()

    forward = provider.get_forward_mappings("06037100100", 2010, 2020)
    assert len(forward) == 1
    rec = forward[0]
    assert rec.source_geoid == "06037100100"
    assert rec.target_geoid == "06037100101"
    assert rec.weight == pytest.approx(0.6)
    assert rec.relationship == "SPLIT"
    # reverse_weight = allocated / target = 600 / 1000.
    assert rec.reverse_weight == pytest.approx(0.6)

    reverse = provider.get_reverse_mappings("06037100101", 2010, 2020)
    assert len(reverse) == 1
    # Records keep earlier-source / later-target orientation in both directions.
    assert reverse[0].source_geoid == "06037100100"
    assert reverse[0].target_geoid == "06037100101"


def test_crosswalk_state_filter_and_misses(crosswalk_row):
    provider = DjangoCrosswalkProvider()
    assert provider.get_forward_mappings("06037100100", 2010, 2020, state_fips="48") == []
    assert provider.get_forward_mappings("06037100100", 2000, 2010) == []


def test_crosswalk_default_provider_wires_to_django(crosswalk_row):
    """place_history's default resolver now yields a working Django provider."""
    from siege_utilities.geo.place_history import _get_default_provider

    provider = _get_default_provider()
    assert isinstance(provider, DjangoCrosswalkProvider)
    assert len(provider.get_forward_mappings("06037100100", 2010, 2020)) == 1


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------


@pytest.fixture
def event_row(tract):
    from siege_utilities.geo.django.models import SpatioTemporalEvent

    return SpatioTemporalEvent.objects.create(
        feature_id="evt-ruling-2015",
        name="Example Court Ruling",
        vintage_year=2015,
        geometry=_BIG_BOX,
        event_start=dt.datetime(2015, 6, 1, 12, 0, tzinfo=dt.timezone.utc),
        event_category="court_ruling",
        description="A court ruling affecting the area.",
        source="example",
    )


def test_events_direct(event_row):
    provider = DjangoEventsProvider()
    events = provider.get_events(TRACT_GEOID, 2010, 2020)
    assert len(events) == 1
    assert events[0].event_type == "court_ruling"
    assert events[0].title == "Example Court Ruling"
    assert events[0].date == dt.date(2015, 6, 1)
    assert TRACT_GEOID in events[0].geoids_affected

    # Out-of-range year and non-matching type both exclude the event.
    assert provider.get_events(TRACT_GEOID, 2000, 2009) == []
    assert provider.get_events(TRACT_GEOID, 2010, 2020, event_types=["election"]) == []


def test_events_default_path(event_row):
    """EventsOverlay with no provider resolves the Django default and returns data."""
    result = EventsOverlay().fetch(TRACT_GEOID, 2010, 2020)
    assert result.has_events
    assert result.count == 1
    assert "court_ruling" in result.event_types


# ---------------------------------------------------------------------------
# Demographics
# ---------------------------------------------------------------------------


@pytest.fixture
def demographic_rows(tract):
    from siege_utilities.geo.django.models.demographics import DemographicSnapshot

    ct = ContentType.objects.get_for_model(tract)
    for year, pop in ((2018, 4000), (2022, 4200)):
        DemographicSnapshot.objects.create(
            content_type=ct,
            object_id=TRACT_GEOID,
            dataset="acs5",
            year=year,
            total_population=pop,
            median_household_income=65000,
            median_age="38.5",
            values={"B01001_001E": pop},
        )


def test_demographics_direct(demographic_rows):
    provider = DjangoDemographicsProvider()
    points = provider.get_snapshots(TRACT_GEOID, 2015, 2020)
    assert len(points) == 1
    assert points[0].year == 2018
    assert points[0].total_population == 4000
    assert points[0].median_age == pytest.approx(38.5)
    assert points[0].values == {"B01001_001E": 4000}

    both = provider.get_snapshots(TRACT_GEOID, 2015, 2025)
    assert [p.year for p in both] == [2018, 2022]
    assert provider.get_snapshots(TRACT_GEOID, 2015, 2025, dataset="dec") == []


def test_demographics_default_path(demographic_rows):
    result = DemographicsOverlay().fetch(TRACT_GEOID, 2015, 2025)
    assert result.has_data
    assert result.years == [2018, 2022]


# ---------------------------------------------------------------------------
# Seats
# ---------------------------------------------------------------------------


@pytest.fixture
def seat_assignment(tract):
    from siege_utilities.geo.django.models import (
        CongressionalDistrict,
        PlanDistrictAssignment,
        RedistrictingPlan,
        Seat,
        State,
    )

    state = State.objects.create(
        geoid="06", state_fips="06", abbreviation="CA",
        vintage_year=2020, geometry=MultiPolygon(_BIG_BOX, srid=4326),
    )
    district = CongressionalDistrict.objects.create(
        geoid="0612", state=state, state_fips="06", district_number="12",
        congress_number=117, vintage_year=2020,
        geometry=MultiPolygon(_BIG_BOX, srid=4326),
    )
    plan = RedistrictingPlan.objects.create(
        state=state, state_fips="06", chamber="congressional",
        plan_name="CA 2021 Congressional", cycle_year=2020, num_districts=1,
        effective_from=dt.date(2022, 1, 1), effective_to=dt.date(2032, 1, 1),
    )
    seat = Seat.objects.create(state=state, office="US_HOUSE", district_label="12")
    return PlanDistrictAssignment.objects.create(plan=plan, seat=seat, boundary=district)


def test_seats_direct(seat_assignment):
    provider = DjangoSeatsProvider()
    assignments = provider.get_assignments(TRACT_GEOID, 2022, 2030)
    assert len(assignments) == 1
    a = assignments[0]
    assert a.office == "US_HOUSE"
    assert a.district_label == "12"
    assert a.state_fips == "06"
    assert a.plan_name == "CA 2021 Congressional"
    assert a.from_year == 2022
    assert a.to_year == 2032

    # A year range before the plan took effect yields nothing.
    assert provider.get_assignments(TRACT_GEOID, 2000, 2010) == []
    # Containment is spatial: a GEOID outside the district is not assigned.
    assert provider.get_assignments("48201000100", 2022, 2030) == []


def test_seats_default_path(seat_assignment):
    result = SeatsOverlay().fetch(TRACT_GEOID, 2022, 2030)
    assert len(result.assignments) == 1
    assert "US_HOUSE" in result.offices


def test_seats_ongoing_plan_has_no_end(tract):
    """An open-ended plan (effective_to NULL) overlaps the range and reports to_year=None."""
    from siege_utilities.geo.django.models import (
        CongressionalDistrict,
        PlanDistrictAssignment,
        RedistrictingPlan,
        Seat,
        State,
    )

    state = State.objects.create(
        geoid="06", state_fips="06", abbreviation="CA",
        vintage_year=2020, geometry=MultiPolygon(_BIG_BOX, srid=4326),
    )
    district = CongressionalDistrict.objects.create(
        geoid="0612", state=state, state_fips="06", district_number="12",
        congress_number=117, vintage_year=2020,
        geometry=MultiPolygon(_BIG_BOX, srid=4326),
    )
    plan = RedistrictingPlan.objects.create(
        state=state, state_fips="06", chamber="congressional",
        plan_name="CA Ongoing", cycle_year=2020, num_districts=1,
        effective_from=dt.date(2022, 1, 1), effective_to=None,
    )
    seat = Seat.objects.create(state=state, office="US_HOUSE", district_label="12")
    PlanDistrictAssignment.objects.create(plan=plan, seat=seat, boundary=district)

    assignments = DjangoSeatsProvider().get_assignments(TRACT_GEOID, 2022, 2030)
    assert len(assignments) == 1
    assert assignments[0].to_year is None


# ---------------------------------------------------------------------------
# Urbanicity
# ---------------------------------------------------------------------------


def test_urbanicity_direct(tract):
    provider = DjangoUrbanicityProvider()
    point = provider.classify(TRACT_GEOID, 2020)
    assert point is not None
    assert point.locale_code == "11"
    assert point.category == "city"
    assert point.size == "city_large"
    assert point.year == 2020

    # A GEOID with no stored classification is "not classified", not an error.
    assert provider.classify("06037999999", 2020) is None


def test_urbanicity_default_path(tract):
    result = UrbanicityOverlay(vintage_years=[2020]).fetch(TRACT_GEOID, 2015, 2025)
    assert result.has_data
    assert result.for_year(2020).category == "city"
