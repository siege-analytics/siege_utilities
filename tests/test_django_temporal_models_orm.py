"""ORM-level tests for temporal political models (Phase A/B/C).

These tests exercise the actual Django models against a PostGIS database,
verifying CRUD operations, FK relationships, constraints, and model methods.

Requires: PostGIS database (see scripts/setup_test_db.sh)
    export SIEGE_TEST_DB_PASSWORD=postgres
    pytest tests/test_django_temporal_models_orm.py -v
"""

from datetime import date, datetime, timezone

import pytest

try:
    from django.core.exceptions import ImproperlyConfigured
except ImportError:  # Django absent; the gis import below raises ImportError
    ImproperlyConfigured = ImportError
try:
    from django.contrib.gis.geos import (
        GeometryCollection,
        MultiPolygon,
        Point,
        Polygon,
    )
    from django.db import IntegrityError, transaction

    HAS_GDAL = True
except (ImportError, RuntimeError, ImproperlyConfigured, OSError):
    # GeoDjango without system libgdal raises ImproperlyConfigured (or
    # OSError for an unloadable GDAL_LIBRARY_PATH); django(.contrib.gis)
    # absent raises ImportError. Narrowed so an UNRELATED error fails
    # loudly instead of silently skipping these tests (writing-code:7).
    HAS_GDAL = False

pytestmark = [
    pytest.mark.postgis,
    pytest.mark.django_db,
    pytest.mark.requires_gdal,
    pytest.mark.skipif(not HAS_GDAL, reason="GDAL/PostGIS not available"),
]


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _make_polygon():
    """Simple test polygon."""
    return MultiPolygon(Polygon(((0, 0), (1, 0), (1, 1), (0, 1), (0, 0))))


def test_postgis_rejects_invalid_vtd_geoid(db):
    """Require a real PostgreSQL CHECK rejection after a spatial round trip."""
    from django.db import connection, transaction

    from siege_utilities.geo.django.models import VTD

    assert connection.settings_dict["ENGINE"] == "django.contrib.gis.db.backends.postgis"
    fields = {
        "name": "Test VTD",
        "vintage_year": 2020,
        "state_fips": "06",
        "county_fips": "037",
        "geometry": _make_polygon(),
    }
    valid = VTD.objects.create(geoid="0603700000A", vtd_code="00000A", **fields)
    valid.refresh_from_db()
    assert valid.geometry.equals(_make_polygon())
    assert valid.geometry.srid == 4326

    with pytest.raises(IntegrityError) as rejected:
        with transaction.atomic():
            VTD.objects.create(geoid="0603700000_", vtd_code="00000_", **fields)

    assert rejected.value.__cause__.diag.constraint_name == "vtd_geoid_format"
    assert not VTD.objects.filter(geoid="0603700000_").exists()


@pytest.fixture
def state(db):
    from siege_utilities.geo.django.models import State

    return State.objects.create(
        geoid="06",
        name="California",
        vintage_year=2020,
        geometry=_make_polygon(),
        state_fips="06",
    )


@pytest.fixture
def state_tx(db):
    from siege_utilities.geo.django.models import State

    return State.objects.create(
        geoid="48",
        name="Texas",
        vintage_year=2020,
        geometry=_make_polygon(),
        state_fips="48",
    )


@pytest.fixture
def term(db):
    from siege_utilities.geo.django.models import CongressionalTerm

    return CongressionalTerm.objects.create(
        congress_number=119,
        start_date=date(2025, 1, 3),
        end_date=date(2027, 1, 3),
        election_year=2024,
        is_presidential=True,
        senate_classes_up=[2],
    )


@pytest.fixture
def seat(db, state):
    from siege_utilities.geo.django.models import Seat

    return Seat.objects.create(
        office="US_HOUSE",
        state=state,
        district_label="12",
    )


@pytest.fixture
def race(db, seat, term):
    from siege_utilities.geo.django.models import Race

    return Race.objects.create(
        seat=seat,
        congressional_term=term,
    )


# ---------------------------------------------------------------------------
# CongressionalTerm
# ---------------------------------------------------------------------------

class TestCongressionalTermORM:

    def test_create_and_read(self, term):
        from siege_utilities.geo.django.models import CongressionalTerm

        obj = CongressionalTerm.objects.get(congress_number=119)
        assert obj.election_year == 2024
        assert obj.is_presidential is True
        assert obj.senate_classes_up == [2]

    def test_str_ordinal(self, term):
        assert "119th" in str(term)
        assert "2024" in str(term)

    def test_ordinal_edge_cases(self):
        from siege_utilities.geo.django.models import CongressionalTerm

        assert CongressionalTerm._ordinal(1) == "1st"
        assert CongressionalTerm._ordinal(2) == "2nd"
        assert CongressionalTerm._ordinal(3) == "3rd"
        assert CongressionalTerm._ordinal(11) == "11th"
        assert CongressionalTerm._ordinal(12) == "12th"
        assert CongressionalTerm._ordinal(13) == "13th"
        assert CongressionalTerm._ordinal(21) == "21st"
        assert CongressionalTerm._ordinal(22) == "22nd"
        assert CongressionalTerm._ordinal(23) == "23rd"
        assert CongressionalTerm._ordinal(111) == "111th"

    def test_unique_congress_number(self, term):
        from siege_utilities.geo.django.models import CongressionalTerm

        with pytest.raises(IntegrityError):
            CongressionalTerm.objects.create(
                congress_number=119,
                start_date=date(2025, 1, 3),
                end_date=date(2027, 1, 3),
                election_year=2024,
            )

    def test_ordering(self, db):
        from siege_utilities.geo.django.models import CongressionalTerm

        CongressionalTerm.objects.create(
            congress_number=118, start_date=date(2023, 1, 3),
            end_date=date(2025, 1, 3), election_year=2022,
        )
        CongressionalTerm.objects.create(
            congress_number=120, start_date=date(2027, 1, 3),
            end_date=date(2029, 1, 3), election_year=2026,
        )
        CongressionalTerm.objects.create(
            congress_number=119, start_date=date(2025, 1, 3),
            end_date=date(2027, 1, 3), election_year=2024,
        )
        nums = list(
            CongressionalTerm.objects.values_list("congress_number", flat=True)
        )
        assert nums == [118, 119, 120]


# ---------------------------------------------------------------------------
# Seat
# ---------------------------------------------------------------------------

class TestSeatORM:

    def test_create_house_seat(self, seat):
        assert seat.office == "US_HOUSE"
        assert seat.state.geoid == "06"
        assert seat.district_label == "12"
        assert seat.is_active is True

    def test_create_senate_seat(self, db, state):
        from siege_utilities.geo.django.models import Seat

        s = Seat.objects.create(
            office="US_SENATE", state=state, senate_class=2,
        )
        assert s.senate_class == 2
        assert s.district_label == ""

    def test_senate_classes_coexist(self, state_tx):
        from siege_utilities.geo.django.models import Seat

        first = Seat.objects.create(
            office="US_SENATE", state=state_tx, senate_class=1,
        )
        second = Seat.objects.create(
            office="US_SENATE", state=state_tx, senate_class=2,
        )

        assert first.pk != second.pk
        assert list(
            Seat.objects.filter(office="US_SENATE", state=state_tx)
            .order_by("senate_class")
            .values_list("district_label", "senate_class")
        ) == [("", 1), ("", 2)]

    def test_create_president_no_state(self, db):
        from siege_utilities.geo.django.models import Seat

        s = Seat.objects.create(office="PRESIDENT")
        assert s.state is None

    def test_president_is_unique(self, db):
        from siege_utilities.geo.django.models import Seat

        Seat.objects.create(office="PRESIDENT")
        with pytest.raises(IntegrityError):
            with transaction.atomic():
                Seat.objects.create(office="PRESIDENT")

        assert Seat.objects.filter(office="PRESIDENT").count() == 1

    def test_president_unique_regardless_of_other_fields(self, state_tx):
        from siege_utilities.geo.django.models import Seat

        Seat.objects.create(office="PRESIDENT")
        with pytest.raises(IntegrityError):
            with transaction.atomic():
                # PRESIDENT carries no senate_class (that would violate
                # seat_senate_class_matches_office); the singleton must reject
                # the second row on office alone, whatever its other fields.
                Seat.objects.create(
                    office="PRESIDENT", state=state_tx,
                    district_label="national",
                )

        assert Seat.objects.filter(office="PRESIDENT").count() == 1

    def test_senate_seat_requires_a_class(self, state):
        """#1910 item (a): a US_SENATE seat cannot be classless."""
        from siege_utilities.geo.django.models import Seat

        with pytest.raises(IntegrityError):
            with transaction.atomic():
                Seat.objects.create(office="US_SENATE", state=state, senate_class=None)

    def test_senate_class_bounded_to_one_through_three(self, state):
        """#1910: the office/class check also bounds the class to 1..3."""
        from siege_utilities.geo.django.models import Seat

        with pytest.raises(IntegrityError):
            with transaction.atomic():
                Seat.objects.create(office="US_SENATE", state=state, senate_class=4)

    def test_non_senate_office_rejects_a_class(self, state):
        """#1910 item (a): only US_SENATE seats carry a senate_class."""
        from siege_utilities.geo.django.models import Seat

        with pytest.raises(IntegrityError):
            with transaction.atomic():
                Seat.objects.create(
                    office="US_HOUSE", state=state,
                    district_label="12", senate_class=1,
                )

    def test_str_output(self, seat):
        s = str(seat)
        assert "U.S. House" in s

    @pytest.mark.parametrize(
        "office,district_label,senate_class",
        [
            ("US_SENATE", "", 1),
            # ("US_SENATE", "", None) is no longer a valid seat shape under
            # seat_senate_class_matches_office (#1910): a classless US_SENATE
            # row cannot exist. The classless (senate_class IS NULL) branch of
            # seat_identity_without_senate_class stays covered by the
            # non-Senate offices below.
            ("US_HOUSE", "12", None),
            ("GOVERNOR", "", None),
            ("STATE_SENATE", "1", None),
            ("STATE_HOUSE", "1", None),
        ],
    )
    def test_duplicate_seat_identity(self, state, office, district_label, senate_class):
        from siege_utilities.geo.django.models import Seat

        fields = {
            "office": office,
            "state": state,
            "district_label": district_label,
            "senate_class": senate_class,
        }
        Seat.objects.create(**fields)
        with pytest.raises(IntegrityError):
            with transaction.atomic():
                Seat.objects.create(**fields)

        assert Seat.objects.filter(**fields).count() == 1


# ---------------------------------------------------------------------------
# StateElectionCalendar
# ---------------------------------------------------------------------------

class TestStateElectionCalendarORM:

    def test_create_calendar(self, db, state, term):
        from siege_utilities.geo.django.models import StateElectionCalendar

        cal = StateElectionCalendar.objects.create(
            state=state,
            congressional_term=term,
            primary_date=date(2024, 3, 5),
            primary_type="top_two",
            general_date=date(2024, 11, 5),
        )
        assert cal.primary_type == "top_two"
        assert cal.general_date == date(2024, 11, 5)

    def test_str_output(self, db, state, term):
        from siege_utilities.geo.django.models import StateElectionCalendar

        cal = StateElectionCalendar.objects.create(
            state=state, congressional_term=term,
        )
        s = str(cal)
        assert "California" in s or "06" in s

    def test_unique_together(self, db, state, term):
        from siege_utilities.geo.django.models import StateElectionCalendar

        StateElectionCalendar.objects.create(
            state=state, congressional_term=term,
        )
        with pytest.raises(IntegrityError):
            StateElectionCalendar.objects.create(
                state=state, congressional_term=term,
            )


# ---------------------------------------------------------------------------
# Race
# ---------------------------------------------------------------------------

class TestRaceORM:

    def test_create_regular_race(self, race):
        assert race.is_special is False
        assert race.cause_of_special == ""

    def test_create_special_election(self, db, seat, term):
        from siege_utilities.geo.django.models import Race

        r = Race.objects.create(
            seat=seat, congressional_term=term,
            is_special=True, cause_of_special="resignation",
        )
        assert r.is_special is True
        assert r.cause_of_special == "resignation"

    def test_fk_relationships(self, race):
        assert race.seat.office == "US_HOUSE"
        assert race.congressional_term.congress_number == 119

    def test_str_output(self, race):
        s = str(race)
        assert "119th" in s


# ---------------------------------------------------------------------------
# SpatioTemporalEvent
# ---------------------------------------------------------------------------

class TestSpatioTemporalEventORM:

    def test_create_with_geometry(self, db):
        from siege_utilities.geo.django.models import SpatioTemporalEvent

        gc = GeometryCollection(Point(0, 0))
        evt = SpatioTemporalEvent.objects.create(
            feature_id="hurricane-helene-2024",
            name="Hurricane Helene",
            vintage_year=2024,
            event_start=datetime(2024, 9, 24, tzinfo=timezone.utc),
            event_end=datetime(2024, 9, 28, tzinfo=timezone.utc),
            event_category="NATURAL_DISASTER",
            geometry=gc,
        )
        assert evt.event_category == "NATURAL_DISASTER"
        assert evt.geometry is not None

    def test_create_with_bare_polygon(self, db):
        # #1626: the field is now a generic GeometryField, so a bare Polygon
        # (the documented "polygon for affected area") inserts directly. Under
        # the old GeometryCollectionField, PostGIS typmod rejected this with
        # DataError unless the caller wrapped it in a GeometryCollection.
        from siege_utilities.geo.django.models import SpatioTemporalEvent

        poly = Polygon(((0, 0), (1, 0), (1, 1), (0, 1), (0, 0)))
        evt = SpatioTemporalEvent.objects.create(
            feature_id="hurricane-ian-2022",
            name="Hurricane Ian",
            vintage_year=2022,
            event_start=datetime(2022, 9, 28, tzinfo=timezone.utc),
            event_category="NATURAL_DISASTER",
            geometry=poly,
        )
        evt.refresh_from_db()
        assert evt.geometry.srid == 4326
        assert evt.geometry.equals(poly)

    def test_create_with_bare_point(self, db):
        # #1626: a bare Point (the documented "point for location") inserts
        # directly, no GeometryCollection wrapper.
        from siege_utilities.geo.django.models import SpatioTemporalEvent

        pt = Point(-97.0, 30.0)
        evt = SpatioTemporalEvent.objects.create(
            feature_id="courthouse-ruling-2019",
            name="Rucho v. Common Cause",
            vintage_year=2019,
            event_start=datetime(2019, 6, 27, tzinfo=timezone.utc),
            event_category="COURT_RULING",
            geometry=pt,
        )
        evt.refresh_from_db()
        assert evt.geometry.srid == 4326
        assert evt.geometry.equals(pt)

    def test_create_without_geometry(self, db):
        from siege_utilities.geo.django.models import SpatioTemporalEvent

        evt = SpatioTemporalEvent.objects.create(
            feature_id="court-ruling-2019",
            name="Rucho v. Common Cause",
            vintage_year=2019,
            event_start=datetime(2019, 6, 27, tzinfo=timezone.utc),
            event_category="COURT_RULING",
        )
        assert evt.geometry is None

    def test_m2m_affected_boundaries(self, db, state, state_tx):
        from siege_utilities.geo.django.models import SpatioTemporalEvent

        evt = SpatioTemporalEvent.objects.create(
            feature_id="multi-state-event",
            name="Multi-State Event",
            vintage_year=2024,
            event_start=datetime(2024, 1, 1, tzinfo=timezone.utc),
            event_category="OTHER",
        )
        evt.affected_boundaries.add(state, state_tx)
        assert evt.affected_boundaries.count() == 2

    def test_is_current_property(self, db):
        from siege_utilities.geo.django.models import SpatioTemporalEvent

        evt = SpatioTemporalEvent.objects.create(
            feature_id="current-event",
            name="Current Event",
            vintage_year=2024,
            event_start=datetime(2024, 1, 1, tzinfo=timezone.utc),
            event_category="OTHER",
        )
        assert evt.is_current is True  # valid_to is None


# ---------------------------------------------------------------------------
# RaceEvent
# ---------------------------------------------------------------------------

class TestRaceEventORM:

    def test_create_general_election(self, db, race):
        from siege_utilities.geo.django.models import RaceEvent

        evt = RaceEvent.objects.create(
            race=race,
            event_type="GENERAL",
            event_date=date(2024, 11, 5),
        )
        assert evt.event_type == "GENERAL"
        assert evt.external_event is None

    def test_with_external_event(self, db, race):
        from siege_utilities.geo.django.models import RaceEvent, SpatioTemporalEvent

        ext = SpatioTemporalEvent.objects.create(
            feature_id="court-order",
            name="Map Invalidation",
            vintage_year=2024,
            event_start=datetime(2024, 9, 1, tzinfo=timezone.utc),
            event_category="COURT_RULING",
        )
        evt = RaceEvent.objects.create(
            race=race,
            event_type="COURT_RULING",
            event_date=date(2024, 9, 1),
            external_event=ext,
        )
        assert evt.external_event.name == "Map Invalidation"

    def test_ordering(self, db, race):
        from siege_utilities.geo.django.models import RaceEvent

        RaceEvent.objects.create(
            race=race, event_type="GENERAL", event_date=date(2024, 11, 5),
        )
        RaceEvent.objects.create(
            race=race, event_type="PRIMARY", event_date=date(2024, 3, 5),
        )
        dates = list(
            RaceEvent.objects.values_list("event_date", flat=True)
        )
        assert dates == [date(2024, 3, 5), date(2024, 11, 5)]


# ---------------------------------------------------------------------------
# ReturnSnapshot
# ---------------------------------------------------------------------------

class TestReturnSnapshotORM:

    def test_progressive_reporting(self, db, race):
        from siege_utilities.geo.django.models import ReturnSnapshot

        snap = ReturnSnapshot.objects.create(
            race=race,
            timestamp=datetime(2024, 11, 5, 22, 30, tzinfo=timezone.utc),
            source="ap",
            pct_reporting=50.0,
            results={
                "candidate_a": {"votes": 80000, "pct": 53.3, "party": "DEM"},
            },
        )
        assert snap.is_final is False
        assert snap.results["candidate_a"]["votes"] == 80000

    def test_final_result(self, db, race):
        from siege_utilities.geo.django.models import ReturnSnapshot

        snap = ReturnSnapshot.objects.create(
            race=race,
            timestamp=datetime(2024, 12, 10, 12, 0, tzinfo=timezone.utc),
            source="state_sos",
            pct_reporting=100.0,
            is_final=True,
            results={"winner": {"votes": 160000}},
        )
        assert snap.is_final is True

    def test_str_final_vs_partial(self, db, race):
        from siege_utilities.geo.django.models import ReturnSnapshot

        partial = ReturnSnapshot.objects.create(
            race=race,
            timestamp=datetime(2024, 11, 5, 22, 0, tzinfo=timezone.utc),
            source="ap",
            pct_reporting=50.0,
        )
        final = ReturnSnapshot.objects.create(
            race=race,
            timestamp=datetime(2024, 12, 10, tzinfo=timezone.utc),
            source="state_sos",
            is_final=True,
        )
        assert "FINAL" in str(final)
        assert "50.0%" in str(partial)


# ---------------------------------------------------------------------------
# PlanDistrictAssignment (Phase C — GenericFK)
# ---------------------------------------------------------------------------

class TestPlanDistrictAssignmentORM:

    def test_create_with_generic_fk(self, db, state, seat):
        from django.contrib.contenttypes.models import ContentType

        from siege_utilities.geo.django.models import (
            CongressionalDistrict,
            PlanDistrictAssignment,
            RedistrictingPlan,
        )

        plan = RedistrictingPlan.objects.create(
            state=state, state_fips="06", chamber="congress",
            cycle_year=2020, plan_name="CA_2020_enacted", num_districts=52,
        )
        cd = CongressionalDistrict.objects.create(
            geoid="0612", name="CA-12", vintage_year=2020,
            geometry=_make_polygon(), state_fips="06",
        )
        ct = ContentType.objects.get_for_model(CongressionalDistrict)

        assignment = PlanDistrictAssignment.objects.create(
            plan=plan,
            seat=seat,
            boundary_content_type=ct,
            boundary_object_id=cd.pk,
        )
        assert assignment.boundary == cd
        assert str(assignment) == f"{plan} → {seat}"

    def test_unique_together_plan_seat(self, db, state, seat):
        from siege_utilities.geo.django.models import (
            PlanDistrictAssignment,
            RedistrictingPlan,
        )

        plan = RedistrictingPlan.objects.create(
            state=state, state_fips="06", chamber="congress",
            cycle_year=2020, plan_name="CA_2020_v2", num_districts=52,
        )
        PlanDistrictAssignment.objects.create(
            plan=plan, seat=seat,
            boundary_content_type_id=1, boundary_object_id=1,
        )
        with pytest.raises(IntegrityError):
            PlanDistrictAssignment.objects.create(
                plan=plan, seat=seat,
                boundary_content_type_id=1, boundary_object_id=2,
            )


# ---------------------------------------------------------------------------
# Cascade delete and null FK tests
# ---------------------------------------------------------------------------

class TestCascadeDeleteORM:
    """Verify FK cascade behavior — deleting parent objects cascades correctly."""

    def test_delete_state_cascades_to_seats(self, db, state):
        from siege_utilities.geo.django.models import Seat

        Seat.objects.create(office="US_HOUSE", state=state, district_label="1")
        Seat.objects.create(office="US_HOUSE", state=state, district_label="2")
        assert Seat.objects.filter(state=state).count() == 2

        state.delete()
        assert Seat.objects.count() == 0

    def test_delete_term_cascades_to_calendars(self, db, state, term):
        from siege_utilities.geo.django.models import StateElectionCalendar

        StateElectionCalendar.objects.create(state=state, congressional_term=term)
        assert StateElectionCalendar.objects.count() == 1

        term.delete()
        assert StateElectionCalendar.objects.count() == 0

    def test_delete_seat_cascades_to_races(self, db, seat, term):
        from siege_utilities.geo.django.models import Race

        Race.objects.create(seat=seat, congressional_term=term)
        assert Race.objects.count() == 1

        seat.delete()
        assert Race.objects.count() == 0

    def test_delete_race_cascades_to_events_and_snapshots(self, db, race):
        from siege_utilities.geo.django.models import RaceEvent, ReturnSnapshot

        RaceEvent.objects.create(
            race=race, event_type="GENERAL", event_date=date(2024, 11, 5),
        )
        ReturnSnapshot.objects.create(
            race=race,
            timestamp=datetime(2024, 11, 5, 22, 0, tzinfo=timezone.utc),
            source="ap",
        )
        assert RaceEvent.objects.count() == 1
        assert ReturnSnapshot.objects.count() == 1

        race.delete()
        assert RaceEvent.objects.count() == 0
        assert ReturnSnapshot.objects.count() == 0

    def test_delete_external_event_nulls_race_event_fk(self, db, race):
        """Deleting a SpatioTemporalEvent should NULL the RaceEvent FK, not cascade."""
        from siege_utilities.geo.django.models import RaceEvent, SpatioTemporalEvent

        ext = SpatioTemporalEvent.objects.create(
            feature_id="court-order",
            name="Court Order",
            vintage_year=2024,
            event_start=datetime(2024, 9, 1, tzinfo=timezone.utc),
            event_category="COURT_RULING",
        )
        evt = RaceEvent.objects.create(
            race=race, event_type="COURT_RULING",
            event_date=date(2024, 9, 1), external_event=ext,
        )
        assert evt.external_event is not None

        ext.delete()
        evt.refresh_from_db()
        assert evt.external_event is None  # SET_NULL, not CASCADE
        assert RaceEvent.objects.count() == 1  # RaceEvent survives


class TestNullFKBehaviorORM:
    """Verify nullable FK fields work correctly."""

    def test_seat_with_null_state(self, db):
        """PRESIDENT seat has no state — should create cleanly."""
        from siege_utilities.geo.django.models import Seat

        s = Seat.objects.create(office="PRESIDENT")
        assert s.state is None
        s_db = Seat.objects.get(pk=s.pk)
        assert s_db.state is None

    def test_calendar_all_dates_null(self, db, state, term):
        """All date fields nullable — empty calendar should save."""
        from siege_utilities.geo.django.models import StateElectionCalendar

        cal = StateElectionCalendar.objects.create(
            state=state, congressional_term=term,
        )
        assert cal.primary_date is None
        assert cal.general_date is None
        assert cal.certification_deadline is None

    def test_return_snapshot_optional_fields(self, db, race):
        """ReturnSnapshot with only required fields."""
        from siege_utilities.geo.django.models import ReturnSnapshot

        snap = ReturnSnapshot.objects.create(
            race=race,
            timestamp=datetime(2024, 11, 5, tzinfo=timezone.utc),
            source="ap",
        )
        assert snap.precincts_reporting is None
        assert snap.total_precincts is None
        assert snap.pct_reporting is None
        assert snap.total_ballots_counted is None
        assert snap.ballots_outstanding is None
