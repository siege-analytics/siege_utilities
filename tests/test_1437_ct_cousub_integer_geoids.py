"""#1437: CT county subdivisions and integer GEOIDs must not skip the guard.

County-subdivision GEOIDs (state + county + cousub, 10 digits) embed the
recoded CT county code. Integer GEOIDs lose their leading zero, so a string
check never matches them. Both used to pass through as unchanged geography.
"""

import math

import numpy as np
import pandas as pd
import pytest

from siege_utilities.geo.place_history import (
    DictCrosswalkProvider,
    _raise_for_ct_2022_crossing,
    place_history,
)
from siege_utilities.geo.timeseries.longitudinal_data import (
    _normalize_boundaries_multi_year,
)


CT_CROSSWALK_ERROR = r"Connecticut.*2020->2022 crosswalk"
UNKNOWN_LEVEL_ERROR = r"[Ii]nteger GEOIDs.*geography level"


def _frame(geoids):
    return pd.DataFrame(
        {"GEOID": geoids, "B01001_001E": [100] * len(geoids)},
    )


def _normalize(yearly_data, target_year, geography, state_fips=None):
    return _normalize_boundaries_multi_year(
        yearly_data, target_year, geography, state_fips,
    )


def _assert_unchanged(yearly_data, result):
    assert result.keys() == yearly_data.keys()
    for year, frame in yearly_data.items():
        pd.testing.assert_frame_equal(result[year], frame)


# --- County subdivisions ---------------------------------------------------

@pytest.mark.parametrize("geoid", ["0900100100", "0901560750", "0919000100"])
@pytest.mark.parametrize("years", [(2020, 2023), (2023, 2020), (2021, 2022)])
def test_place_history_ct_cousub_crossing_raises(geoid, years):
    with pytest.raises(ValueError, match=CT_CROSSWALK_ERROR):
        place_history(geoid, *years, provider=DictCrosswalkProvider())


@pytest.mark.parametrize("geoid,from_year,to_year", [
    ("1703114000", 2020, 2023),  # Not CT.
    ("0900100100", 2020, 2021),  # CT, both before 2022.
    ("0919000100", 2022, 2023),  # CT, both from 2022 on.
    ("0900200100", 2020, 2023),  # 09002 is not a CT county code.
])
def test_place_history_cousub_outside_ct_crossing_is_unchanged(
    geoid, from_year, to_year,
):
    result = place_history(
        geoid, from_year, to_year, provider=DictCrosswalkProvider(),
    )

    assert not result.errors
    assert result.lineage.is_unchanged
    assert result.lineage.terminal_geoids == [geoid]


@pytest.mark.parametrize("geography", [
    "cousub", "county_subdivision", "county subdivision", " COUSUB ",
])
@pytest.mark.parametrize("target_year", [2020, 2023])
def test_normalization_ct_cousub_crossing_raises(geography, target_year):
    yearly_data = {
        2021: _frame(["1703114000", "0900100100"]),
        2022: _frame(["1703114000", "0919000100"]),
    }

    with pytest.raises(ValueError, match=CT_CROSSWALK_ERROR):
        _normalize(yearly_data, target_year, geography)


@pytest.mark.parametrize("yearly_geoids,target_year", [
    ({2021: ["1703114000"], 2022: ["1703114000"]}, 2020),
    ({2020: ["0900100100"], 2021: ["0900100100"]}, 2020),
    ({2022: ["0919000100"], 2023: ["0919000100"]}, 2022),
])
def test_normalization_cousub_outside_ct_crossing_is_unchanged(
    yearly_geoids, target_year,
):
    yearly_data = {
        year: _frame(geoids) for year, geoids in yearly_geoids.items()
    }

    result = _normalize(yearly_data, target_year, "cousub")

    _assert_unchanged(yearly_data, result)


# --- Integer GEOIDs with a known level -------------------------------------

@pytest.mark.parametrize("geography,old,new", [
    ("county", 9001, 9110),
    ("cousub", 900100100, 919000100),
    ("tract", 9001010100, 9190010100),
    ("bg", 90010101001, 91900101001),
    ("block", 90010101001001, 91900101001001),
])
@pytest.mark.parametrize("target_year", [2020, 2023])
def test_normalization_ct_integer_geoids_raise(
    geography, old, new, target_year,
):
    # pandas reads a GEOID column without dtype=str as int64.
    yearly_data = {
        2021: _frame([17031010100, old]),
        2022: _frame([17031010100, new]),
    }
    assert yearly_data[2021]["GEOID"].dtype == np.int64

    with pytest.raises(ValueError, match=CT_CROSSWALK_ERROR):
        _normalize(yearly_data, target_year, geography)


def test_normalization_ct_integer_valued_float_geoids_raise():
    # A missing GEOID turns an integer column into float64.
    yearly_data = {
        2021: _frame([9001010100.0, math.nan]),
        2022: _frame([9190010100.0, math.nan]),
    }

    with pytest.raises(ValueError, match=CT_CROSSWALK_ERROR):
        _normalize(yearly_data, 2020, "tract", "09")


@pytest.mark.parametrize("geography,geoids", [
    ("tract", [17031010100, 6037101110]),  # Illinois and California.
    ("county", [17031, 6037]),
    ("sldu", [9001, 9015, 9110]),  # Exempt level; collides with counties.
    ("sldl", [9001, 9151]),
])
def test_normalization_integer_geoids_outside_recode_are_unchanged(
    geography, geoids,
):
    yearly_data = {2021: _frame(geoids), 2022: _frame(geoids)}

    result = _normalize(yearly_data, 2020, geography)

    _assert_unchanged(yearly_data, result)


# --- Integer GEOIDs without a known level ----------------------------------

@pytest.mark.parametrize("geoid", [9001010100, 17031010100, np.int64(9001)])
@pytest.mark.parametrize("years", [(2020, 2023), (2023, 2020)])
def test_place_history_integer_geoid_crossing_raises(geoid, years):
    # place_history takes no level, so it cannot zero-pad an integer GEOID.
    with pytest.raises(ValueError, match=UNKNOWN_LEVEL_ERROR):
        place_history(geoid, *years, provider=DictCrosswalkProvider())


@pytest.mark.parametrize("geography", [None, "", "not-a-level"])
def test_normalization_integer_geoids_unknown_level_raise(geography):
    yearly_data = {
        2021: _frame([17031010100]),
        2022: _frame([17031010100]),
    }

    with pytest.raises(ValueError, match=UNKNOWN_LEVEL_ERROR):
        _normalize(yearly_data, 2020, geography)


@pytest.mark.parametrize("geoid", [9001010100, 17031010100])
def test_integer_geoid_not_crossing_2022_is_not_checked(geoid):
    # Outside a 2022 crossing the guard does not look at the GEOID at all.
    _raise_for_ct_2022_crossing([geoid], 2020, 2021)
    _raise_for_ct_2022_crossing([geoid], 2022, 2023)


@pytest.mark.parametrize("geography", [None, "tract"])
def test_missing_geoids_are_not_integer_geoids(geography):
    # NaN, None and non-integral numbers are not GEOIDs; they must not trip
    # the unknown-level error or be padded into a CT code.
    _raise_for_ct_2022_crossing(
        ["17031010100", None, math.nan, math.inf, pd.NA, 9.5],
        2020, 2023, geography,
    )


def test_bool_is_not_an_integer_geoid():
    _raise_for_ct_2022_crossing([True, False], 2020, 2023, None)
