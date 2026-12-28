"""Regression tests for #2235 (bounded first pass).

Enforces the redistricting ``*_CHOICES`` sets (CHAMBER / PLAN_TYPE /
PLAN_SOURCE / DATASET / OFFICE) and the 2-digit ``state_fips`` FIPS format on
their pydantic-schema fields. The current choice sets are authoritative: a
value outside a set is a data error to fix at the source, not a reason to
widen the set.

Scope note: this is the redistricting.py slice only. The base-class GEOID
per-summary-level validator and the temporal_events / temporal_political /
demographics choice sets are the enumerated #2235 follow-ups and are not
enforced here yet.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from siege_utilities.geo.schemas.redistricting import (
    CHAMBER_CHOICES,
    DATASET_CHOICES,
    OFFICE_CHOICES,
    PLAN_SOURCE_CHOICES,
    PLAN_TYPE_CHOICES,
    DistrictDemographicsSchema,
    PrecinctElectionResultSchema,
    RedistrictingPlanSchema,
)


def _plan(**overrides):
    kwargs = dict(
        state_fips="06", chamber="congress", cycle_year=2020,
        plan_name="CA 2020 congressional", num_districts=52,
    )
    kwargs.update(overrides)
    return RedistrictingPlanSchema(**kwargs)


def _precinct(**overrides):
    kwargs = dict(
        state_fips="06", precinct_id="p1", election_year=2020,
        office="president", party="DEM", votes=100,
    )
    kwargs.update(overrides)
    return PrecinctElectionResultSchema(**kwargs)


def _demographics(**overrides):
    kwargs = dict(district_id=1, dataset="acs5", year=2020)
    kwargs.update(overrides)
    return DistrictDemographicsSchema(**kwargs)


class TestChamberChoices:
    def test_member_accepted(self):
        for value in CHAMBER_CHOICES:
            assert _plan(chamber=value).chamber == value

    def test_non_member_rejected(self):
        with pytest.raises(ValidationError):
            _plan(chamber="us_senate")  # not a redistricting chamber

    def test_casing_is_significant(self):
        with pytest.raises(ValidationError):
            _plan(chamber="CONGRESS")


class TestPlanTypeChoices:
    def test_member_accepted(self):
        for value in PLAN_TYPE_CHOICES:
            assert _plan(plan_type=value).plan_type == value

    def test_non_member_rejected(self):
        with pytest.raises(ValidationError):
            _plan(plan_type="congressional")  # a chamber word, not a plan type


class TestPlanSourceChoices:
    def test_member_accepted(self):
        for value in PLAN_SOURCE_CHOICES:
            assert _plan(source=value).source == value

    def test_non_member_rejected(self):
        with pytest.raises(ValidationError):
            _plan(source="datagov")


class TestDatasetChoices:
    def test_member_accepted(self):
        for value in DATASET_CHOICES:
            assert _demographics(dataset=value).dataset == value

    def test_non_member_rejected(self):
        with pytest.raises(ValidationError):
            _demographics(dataset="acs3")


class TestOfficeChoices:
    def test_member_accepted(self):
        for value in OFFICE_CHOICES:
            assert _precinct(office=value).office == value

    def test_non_member_rejected(self):
        # Uppercase / temporal_political-style codes are not this set.
        with pytest.raises(ValidationError):
            _precinct(office="US_HOUSE")
        with pytest.raises(ValidationError):
            _precinct(office="PRESIDENT")


class TestStateFipsFormat:
    def test_two_digit_accepted(self):
        assert _plan(state_fips="06").state_fips == "06"
        assert _precinct(state_fips="51").state_fips == "51"

    def test_unpadded_rejected(self):
        with pytest.raises(ValidationError):
            _plan(state_fips="6")

    def test_non_digit_rejected(self):
        with pytest.raises(ValidationError):
            _precinct(state_fips="TX")
        with pytest.raises(ValidationError):
            _plan(state_fips="Narnia")

    def test_empty_rejected(self):
        with pytest.raises(ValidationError):
            _plan(state_fips="")
