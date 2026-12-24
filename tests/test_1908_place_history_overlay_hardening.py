"""Regression tests for #1908 (follow-up to #1466).

Three weak spots in the place-history overlays:

AC1. ``SeatsOverlayResult.current_districts`` infers a reference year and prefers
     an ongoing row, so a stale open-ended seat can be reported as current over
     a newer-enacted plan. The new ``districts_as_of(year)`` resolves against an
     explicit date and returns the newest plan covering it.
AC2. The election-result and redistricting state filters mapped only the QUERY
     through ``FIPS_TO_STATE`` (upper-casing the fallback) and never normalized
     the row, so ``"48"``/``"TX"``/``"Texas"`` disagreed and an unrecognized
     identifier returned ``[]`` instead of raising.
AC3. The redistricting error paths (fetch raising on an in-state inverted row
     with a state filter, and ``place_history`` recording that failure) were
     untested.
"""

from datetime import date

import pytest

from siege_utilities.geo.overlay_registry import OverlayRegistry
from siege_utilities.geo.overlays.election_results import (
    DictElectionDataProvider,
    ElectionResultsOverlay,
    ElectionReturn,
)
from siege_utilities.geo.overlays.redistricting import (
    DictRedistrictingDataProvider,
    DistrictAssignment,
    RedistrictingOverlay,
)
from siege_utilities.geo.overlays.seats import SeatAssignment, SeatsOverlayResult
from siege_utilities.geo.place_history import DictCrosswalkProvider, place_history


# --- AC1: as-of resolution ------------------------------------------------

def _ab_assignments():
    a = SeatAssignment(office="US_HOUSE", district_label="A", from_year=2022, to_year=None)
    b = SeatAssignment(office="US_HOUSE", district_label="B", from_year=2026, to_year=2031)
    return a, b


def test_districts_as_of_prefers_newer_plan_over_stale_ongoing():
    a, b = _ab_assignments()
    result = SeatsOverlayResult("48201", [a, b])
    # As-of 2027 falls inside B's period -> B, not the stale open-ended A.
    assert result.districts_as_of(2027) == [b]
    # The inferred property keeps its disclosed behaviour (stale A wins); this
    # documents the distinction the new method exists to resolve.
    assert result.current_districts == [a]


def test_districts_as_of_before_newer_plan_returns_older():
    a, b = _ab_assignments()
    # 2024 is before B starts (2026); only A covers it.
    assert SeatsOverlayResult("48201", [a, b]).districts_as_of(2024) == [a]


def test_districts_as_of_after_finite_returns_still_ongoing():
    a, b = _ab_assignments()
    # 2032 is after B ends (2031); only the open-ended A covers it.
    assert SeatsOverlayResult("48201", [a, b]).districts_as_of(2032) == [a]


def test_districts_as_of_empty():
    assert SeatsOverlayResult("48201", []).districts_as_of(2027) == []


# --- AC2: both-sided state normalization ----------------------------------

@pytest.mark.parametrize("query", ["48", "TX", "Texas", "texas", " tx "])
def test_redistricting_state_filter_accepts_equivalent_identifiers(query):
    provider = DictRedistrictingDataProvider()
    provider.add(DistrictAssignment(
        plan_id="C2193", district_id="TX-18", state="TX",
        from_date=date(2023, 1, 3), to_date=None,
    ))
    out = provider.get_district_assignments("48201", 2023, 2024, state_fips=query)
    assert [a.plan_id for a in out] == ["C2193"]


@pytest.mark.parametrize("row_state", ["48", "Texas", "texas", "tx"])
def test_redistricting_state_filter_normalizes_the_row_not_just_the_query(row_state):
    # The ROW is written in a form that only matches a FIPS query after
    # normalization; raw upper-casing (the old behaviour) would miss "Texas".
    provider = DictRedistrictingDataProvider()
    provider.add(DistrictAssignment(
        plan_id="C2193", district_id="TX-18", state=row_state,
        from_date=date(2023, 1, 3), to_date=None,
    ))
    out = provider.get_district_assignments("48201", 2023, 2024, state_fips="48")
    assert [a.plan_id for a in out] == ["C2193"]


def test_redistricting_unrecognized_state_raises():
    provider = DictRedistrictingDataProvider()
    provider.add(DistrictAssignment(
        plan_id="C2193", district_id="TX-18", state="TX",
        from_date=date(2023, 1, 3), to_date=None,
    ))
    with pytest.raises(ValueError, match="[Uu]nrecognized"):
        provider.get_district_assignments("48201", 2023, 2024, state_fips="Narnia")


@pytest.mark.parametrize("query", ["48", "TX", "Texas"])
def test_election_state_filter_accepts_equivalent_identifiers(query):
    provider = DictElectionDataProvider()
    provider.add(ElectionReturn(precinct_id="48201", election_year=2020, state="TX"))
    out = provider.get_election_returns("48201", 2018, 2022, state_fips=query)
    assert len(out) == 1


def test_election_unrecognized_state_raises():
    provider = DictElectionDataProvider()
    provider.add(ElectionReturn(precinct_id="48201", election_year=2020, state="TX"))
    with pytest.raises(ValueError, match="[Uu]nrecognized"):
        provider.get_election_returns("48201", 2018, 2022, state_fips="Narnia")


# --- AC3: redistricting error paths ---------------------------------------

def _inverted_in_state_provider():
    provider = DictRedistrictingDataProvider()
    provider.add(DistrictAssignment(
        plan_id="inverted", district_id="TX-18", state="TX",
        from_date=date(2023, 6, 2), to_date=date(2023, 6, 1),
    ))
    return provider


def test_redistricting_fetch_raises_on_in_state_inverted_row():
    overlay = RedistrictingOverlay(_inverted_in_state_provider())
    with pytest.raises(ValueError, match="from_date.*to_date"):
        overlay.fetch("48201", 2023, 2023, state_fips="48")


def test_out_of_state_inverted_row_is_filtered_not_raised():
    # Same inverted span but in CA; a TX query filters it out before validation.
    provider = DictRedistrictingDataProvider()
    provider.add(DistrictAssignment(
        plan_id="inverted", district_id="CA-1", state="CA",
        from_date=date(2023, 6, 2), to_date=date(2023, 6, 1),
    ))
    out = provider.get_district_assignments("48201", 2023, 2023, state_fips="48")
    assert out == []


def test_place_history_records_redistricting_failure_and_omits_overlay():
    elections = DictElectionDataProvider()
    elections.add(ElectionReturn(precinct_id="48201", election_year=2023, state="TX"))
    registry = OverlayRegistry()
    registry.register_instance("election_results", ElectionResultsOverlay(elections))
    registry.register_instance("redistricting", RedistrictingOverlay(_inverted_in_state_provider()))

    result = place_history(
        "48201", 2023, 2023, state_fips="48",
        overlays=["election_results", "redistricting"], overlay_registry=registry,
        provider=DictCrosswalkProvider(),
        allow_partial=True,  # #1708: inspect the collected overlay error
    )

    assert any("redistricting" in e and "failed" in e for e in result.errors), result.errors
    assert "redistricting" not in result.overlays
    # The healthy election overlay is unaffected by the redistricting failure.
    assert "election_results" in result.overlays
