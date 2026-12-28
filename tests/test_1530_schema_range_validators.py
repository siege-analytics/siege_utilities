"""Regression tests for #1530 (scoped subset).

Per the triage on #1530, this covers only the genuinely-safe cross-field and
count validators — the ones that reject data no caller legitimately produces.
The choice-set (``*_CHOICES``) and FIPS/GEOID digit+exact-length parts are NOT
covered here: enforcing them was a product decision + fixture migration
tracked in #2235. Its first pass now enforces the redistricting ``*_CHOICES``
and 2-digit ``state_fips`` (see ``test_2235_schema_choice_validators.py``); the
base-class GEOID per-summary-level validator and the temporal_events /
temporal_political / demographics choice sets remain enumerated #2235
follow-ups.

Each test below constructs the probe value the issue reported as wrongly
accepted on v4.0.0 and asserts it now raises; positive controls confirm valid
data is still accepted.
"""

from __future__ import annotations

from datetime import date, datetime

import pytest
from pydantic import ValidationError

from siege_utilities.geo.schemas.redistricting import (
    PrecinctElectionResultSchema,
    RedistrictingPlanSchema,
)
from siege_utilities.geo.schemas.temporal_political import CongressionalTermSchema
from siege_utilities.geo.schemas.temporal_events import SpatioTemporalEventSchema
from siege_utilities.geo.schemas.demographics import DemographicTimeSeriesSchema


class TestVoteCounts:
    def test_negative_votes_rejected(self):
        with pytest.raises(ValidationError):
            PrecinctElectionResultSchema(
                state_fips="51", precinct_id="p1", election_year=2020,
                office="president", party="DEM", votes=-50,
            )

    def test_votes_exceeding_total_rejected(self):
        with pytest.raises(ValidationError):
            PrecinctElectionResultSchema(
                state_fips="51", precinct_id="p1", election_year=2020,
                office="president", party="DEM", votes=50, total_votes=10,
            )

    def test_valid_votes_accepted(self):
        s = PrecinctElectionResultSchema(
            state_fips="51", precinct_id="p1", election_year=2020,
            office="president", party="DEM", votes=1500, total_votes=3000,
        )
        assert s.votes == 1500
        # total_votes unset is allowed (no upper bound to compare against).
        s2 = PrecinctElectionResultSchema(
            state_fips="51", precinct_id="p1", election_year=2020,
            office="president", party="DEM", votes=1500,
        )
        assert s2.total_votes is None


class TestNumDistricts:
    def test_negative_rejected(self):
        with pytest.raises(ValidationError):
            RedistrictingPlanSchema(
                state_fips="06", chamber="congress", cycle_year=2020,
                plan_name="x", num_districts=-3,
            )

    def test_zero_rejected(self):
        with pytest.raises(ValidationError):
            RedistrictingPlanSchema(
                state_fips="06", chamber="congress", cycle_year=2020,
                plan_name="x", num_districts=0,
            )

    def test_valid_accepted(self):
        s = RedistrictingPlanSchema(
            state_fips="06", chamber="congress", cycle_year=2020,
            plan_name="x", num_districts=52,
        )
        assert s.num_districts == 52


class TestCongressionalTermDates:
    def test_inverted_range_rejected(self):
        with pytest.raises(ValidationError):
            CongressionalTermSchema(
                congress_number=119,
                start_date=date(2027, 1, 3), end_date=date(2025, 1, 3),
                election_year=2024,
            )

    def test_valid_range_accepted(self):
        s = CongressionalTermSchema(
            congress_number=119,
            start_date=date(2025, 1, 3), end_date=date(2027, 1, 3),
            election_year=2024,
        )
        assert s.end_date > s.start_date


class TestSpatioTemporalEventDates:
    def test_inverted_range_rejected(self):
        with pytest.raises(ValidationError):
            SpatioTemporalEventSchema(
                feature_id="e1", name="E", vintage_year=2024,
                event_start=datetime(2024, 9, 28),
                event_end=datetime(2024, 9, 24),
                event_category="NATURAL_DISASTER",
            )

    def test_open_ended_and_valid_accepted(self):
        s = SpatioTemporalEventSchema(
            feature_id="e1", name="E", vintage_year=2024,
            event_start=datetime(2024, 9, 24),
            event_category="NATURAL_DISASTER",
        )
        assert s.event_end is None
        s2 = SpatioTemporalEventSchema(
            feature_id="e2", name="E2", vintage_year=2024,
            event_start=datetime(2024, 9, 24),
            event_end=datetime(2024, 9, 28),
            event_category="NATURAL_DISASTER",
        )
        assert s2.event_end > s2.event_start


class TestDemographicTimeSeries:
    def test_inverted_year_range_rejected(self):
        with pytest.raises(ValidationError):
            DemographicTimeSeriesSchema(
                boundary_type="tract", boundary_id="06037101100",
                variable_code="B01001_001E", dataset="acs5",
                start_year=2020, end_year=2010,
                years=[2010, 2011, 2012], values=[1.0, 2.0, 3.0],
            )

    def test_years_values_length_mismatch_rejected(self):
        with pytest.raises(ValidationError):
            DemographicTimeSeriesSchema(
                boundary_type="tract", boundary_id="06037101100",
                variable_code="B01001_001E", dataset="acs5",
                start_year=2010, end_year=2012,
                years=[2010, 2011, 2012], values=[1.0],
            )

    def test_valid_sparse_series_accepted(self):
        # years/values need not span every year — only match each other.
        s = DemographicTimeSeriesSchema(
            boundary_type="tract", boundary_id="06037101100",
            variable_code="B01001_001E", dataset="acs5",
            start_year=2015, end_year=2020,
            years=[2015, 2020], values=[4000, 4500],
        )
        assert len(s.years) == len(s.values) == 2
