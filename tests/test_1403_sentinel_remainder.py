"""#1403 remainder: MOE semantics for -555555555 and downstream raw sentinels.

A -555555555 margin of error means the estimate is controlled (no sampling
error), so it is 0 on both Census paths; every other jam value is missing.
Downstream schema summaries and the time-series builder never treat a jam
value as a number.
"""

from unittest.mock import Mock

import pandas as pd
import pytest

from siege_utilities.geo.census.api import CensusAPI
from siege_utilities.geo.census.variable_registry import (
    ACS_SENTINELS, _acs_scalar, _is_acs_sentinel, _is_controlled_moe,
)
from siege_utilities.geo.django.services.timeseries_service import _resolve_observation
from siege_utilities.geo.schemas.demographics import DemographicSnapshotSchema
from siege_utilities.geo.schemas.redistricting import DistrictDemographicsSchema

JAM_VALUES = sorted(ACS_SENTINELS, reverse=True)  # -111111111 ... -999999999
CONTROLLED = -555555555


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(
        "requests.sessions.Session.request",
        Mock(side_effect=AssertionError("Live network is forbidden")),
    )


def _expected_moe(value):
    return 0.0 if value == CONTROLLED else float("nan")


def test_api_controlled_moe_is_zero_and_other_jam_values_are_nan():
    raw = pd.DataFrame({
        "B19013_001E": [str(v) for v in JAM_VALUES],
        "B19013_001M": [str(v) for v in JAM_VALUES],
    })

    result = CensusAPI._convert_numeric_columns(raw)

    assert result["B19013_001E"].isna().all()
    pd.testing.assert_series_equal(
        result["B19013_001M"],
        pd.Series([_expected_moe(v) for v in JAM_VALUES], name="B19013_001M"),
    )


def test_both_sources_resolve_every_jam_value_identically(tmp_path, monkeypatch):
    """Parity on every sentinel code in estimate and MOE columns (Done-when 1 and 3)."""
    from siege_utilities.geo.census.dual_source import BulkFileSource

    values = [str(v) for v in JAM_VALUES] + ["1234", "0", "12.5"]
    raw = pd.DataFrame({"B01001_001E": values, "B01001_001M": values})
    bulk_raw = raw.copy()
    bulk_raw.index = pd.Index([f"06{i:03d}" for i in range(1, len(values) + 1)], name="GEOID")
    source = BulkFileSource(cache_dir=tmp_path)
    monkeypatch.setattr(source, "_download", Mock(return_value=(tmp_path / "t.dat", False)))
    monkeypatch.setattr(source, "_read_table", Mock(return_value=bulk_raw))

    api_result = CensusAPI._convert_numeric_columns(raw)
    bulk_result, _ = source.fetch(
        variables=list(raw.columns), year=2022, geography="county", state_fips="06", include_moe=False,
    )
    bulk_result = bulk_result[list(raw.columns)]

    pd.testing.assert_frame_equal(api_result, bulk_result)
    moe = api_result["B01001_001M"].tolist()
    assert moe[JAM_VALUES.index(CONTROLLED)] == 0.0
    assert pd.isna([m for i, m in enumerate(moe[:9]) if JAM_VALUES[i] != CONTROLLED]).all()
    assert moe[9:] == [1234.0, 0.0, 12.5]


@pytest.mark.parametrize("encoding", [str, int, float, lambda v: f" {v}.0 "],
                         ids=["string", "int", "float", "padded-decimal"])
def test_acs_scalar_resolves_jam_values(encoding):
    for value in JAM_VALUES:
        assert _acs_scalar(encoding(value)) is None
        assert _acs_scalar(encoding(value), moe=True) == (0.0 if value == CONTROLLED else None)


@pytest.mark.parametrize("encoding", [str, int, float, lambda v: f" {v}.0 ", lambda v: format(v, ".8e")],
                         ids=["string", "int", "float", "padded-decimal", "scientific"])
def test_shared_scalar_predicates_recognise_every_jam_encoding(encoding):
    for value in JAM_VALUES:
        assert _is_acs_sentinel(encoding(value))
        assert _is_controlled_moe(encoding(value)) is (value == CONTROLLED)


@pytest.mark.parametrize("value", [
    1234, 0, -42, -555555554, -666666666.5, 12.5, "1234", "(X)", "null", "", None, True, False,
])
def test_shared_scalar_predicates_reject_other_values(value):
    assert not _is_acs_sentinel(value)
    assert not _is_controlled_moe(value)


@pytest.mark.parametrize("value", [1234, 0, -42, 12.5, "1234", "(X)", "null", None, True])
def test_acs_scalar_keeps_other_values(value):
    assert _acs_scalar(value) is value
    assert _acs_scalar(value, moe=True) is value


def test_snapshot_schema_does_not_store_a_jam_value_as_a_summary():
    snapshot = DemographicSnapshotSchema(
        boundary_type="county", boundary_id="06037", year=2022, dataset="acs5",
        values={"B01001_001E": 9721138, "B19013_001E": -666666666, "B01002_001E": "-999999999"},
    )

    assert snapshot.total_population == 9721138
    assert snapshot.median_household_income is None
    assert snapshot.median_age is None
    assert snapshot.values["B19013_001E"] == -666666666  # the raw payload is unchanged


def test_district_schema_does_not_store_a_jam_value_as_a_count():
    district = DistrictDemographicsSchema(
        district_id=1, dataset="acs5", year=2022,
        values={"B02001_002E": 1200, "B02001_003E": -333333333, "B19013_001E": "-666666666"},
    )

    assert district.pop_white == 1200
    assert district.pop_black is None
    assert district.median_household_income is None


@pytest.mark.parametrize("value", JAM_VALUES + [str(v) for v in JAM_VALUES])
def test_timeseries_observation_with_a_jam_value_is_missing(value):
    assert _resolve_observation(value, 50) is None


@pytest.mark.parametrize("moe,expected", [
    (50, 50), (None, None), (CONTROLLED, 0.0), (str(CONTROLLED), 0.0),
    (-222222222, None), (-666666666, None),
])
def test_timeseries_observation_moe_semantics(moe, expected):
    assert _resolve_observation(1000, moe) == (1000, expected)
