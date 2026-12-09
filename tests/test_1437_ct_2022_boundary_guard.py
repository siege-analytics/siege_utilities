"""Connecticut's 2022 recode must not pass through as unchanged geography."""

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


def test_place_history_ct_tract_crossing_raises():
    with pytest.raises(ValueError, match=CT_CROSSWALK_ERROR):
        place_history("09001010100", 2020, 2023, provider=DictCrosswalkProvider())


@pytest.mark.parametrize("county", [
    "09001", "09003", "09005", "09007", "09009", "09011", "09013", "09015",
    "09110", "09120", "09130", "09140", "09150", "09160", "09170", "09180",
    "09190",
])
@pytest.mark.parametrize("years", [(2021, 2022), (2022, 2021)])
def test_place_history_ct_county_crossing_raises(county, years):
    with pytest.raises(ValueError, match=CT_CROSSWALK_ERROR):
        place_history(county, *years, provider=DictCrosswalkProvider())


@pytest.mark.parametrize("geoid", [
    "09001010100", "090010101001", "090010101001001",
    "09190010100", "091900101001", "091900101001001",
])
@pytest.mark.parametrize("years", [(2010, 2023), (2023, 2010)])
def test_place_history_ct_descendant_crossing_raises(geoid, years):
    with pytest.raises(ValueError, match=CT_CROSSWALK_ERROR):
        place_history(geoid, *years, provider=DictCrosswalkProvider())


@pytest.mark.parametrize("geoid,from_year,to_year", [
    ("17031010100", 2020, 2023),
    ("09", 2020, 2023),  # State GEOIDs do not encode a county.
    ("0900100", 2020, 2023),  # Place GEOIDs are not county descendants.
    ("1703114000", 2020, 2023),  # A county subdivision outside Connecticut.
    ("0900100100", 2020, 2021),  # A CT county subdivision within one side of 2022.
    ("0919000100", 2022, 2023),
    ("09002010100", 2020, 2023),  # Not an old or new CT county code.
    ("09111010100", 2020, 2023),
    ("09001010100", 2020, 2021),
    ("09001010100", 2021, 2020),
    ("09001010100", 2021, 2021),
    ("09190010100", 2022, 2022),
    ("09190010100", 2022, 2023),
])
def test_place_history_outside_ct_crossing_is_unchanged(geoid, from_year, to_year):
    result = place_history(geoid, from_year, to_year, provider=DictCrosswalkProvider())

    assert not result.errors
    assert result.lineage.is_unchanged
    assert result.lineage.terminal_geoids == [geoid]


@pytest.mark.parametrize("geoid", ["0900100100", "0919000100"])
@pytest.mark.parametrize("years", [(2020, 2023), (2023, 2020)])
def test_place_history_ct_county_subdivision_crossing_raises(geoid, years):
    # A county subdivision GEOID embeds the recoded CT county code (#1869).
    with pytest.raises(ValueError, match=CT_CROSSWALK_ERROR):
        place_history(geoid, *years, provider=DictCrosswalkProvider())


def test_integer_geoid_without_a_level_is_ambiguous():
    # 9001010100 could be a CT tract that lost its leading zero (11 digits) or
    # a valid 10-digit county subdivision of state 90; without a level it is
    # not guessed.
    with pytest.raises(ValueError, match="ambiguous without a geography level"):
        _raise_for_ct_2022_crossing([9001010100], 2020, 2023)


@pytest.mark.parametrize("level, geoid", [
    ("tract", 9001010100),          # 09001010100
    ("county", 9001),               # 09001
    ("cousub", 900100100),          # 0900100100
    ("county subdivision", 900100100),
    ("block_group", 90010101001),   # 090010101001
])
def test_integer_ct_geoid_with_a_known_level_is_caught(level, geoid):
    with pytest.raises(ValueError, match=CT_CROSSWALK_ERROR):
        _raise_for_ct_2022_crossing([geoid], 2021, 2022, geography_level=level)


@pytest.mark.parametrize("level, geoid", [("tract", 17031010100), ("cousub", 1703114000)])
def test_integer_non_ct_geoid_with_a_known_level_passes(level, geoid):
    _raise_for_ct_2022_crossing([geoid], 2021, 2022, geography_level=level)


def test_integer_geoid_outside_the_crossing_window_is_not_checked():
    _raise_for_ct_2022_crossing([9001010100], 2020, 2021)


def _frame(geoids):
    return pd.DataFrame({"GEOID": geoids, "B01001_001E": [100] * len(geoids)})


@pytest.mark.parametrize("target_year", [2020, 2021, 2022, 2023])
@pytest.mark.parametrize("state_fips", ["09", None])
@pytest.mark.parametrize("geography,suffix", [
    ("county", ""), ("tract", "010100"),
    ("block_group", "0101001"), ("block", "0101001001"),
])
def test_normalization_ct_crossing_raises(target_year, state_fips, geography, suffix):
    # Including non-CT rows covers a nationwide request without a state filter.
    yearly_data = {
        2021: _frame(["17031" + suffix, "09001" + suffix]),
        2022: _frame(["17031" + suffix, "09190" + suffix]),
    }

    with pytest.raises(ValueError, match=CT_CROSSWALK_ERROR):
        _normalize_boundaries_multi_year(
            yearly_data, target_year, geography, state_fips,
        )


@pytest.mark.parametrize("year,geoid,target_year", [
    (2021, "09001010100", 2022),
    (2022, "09190010100", 2021),
])
def test_normalization_ct_source_to_target_crossing_raises(year, geoid, target_year):
    with pytest.raises(ValueError, match=CT_CROSSWALK_ERROR):
        _normalize_boundaries_multi_year(
            {year: _frame([geoid])}, target_year, "tract", "09",
        )


def test_normalization_integer_ct_geoids_with_the_frame_level_raise():
    # A GEOID column read as integers loses CT's leading zero; the frame's
    # geography level restores the width so the crossing is still caught.
    frame = pd.DataFrame({"GEOID": [9001010100, 17031010100], "B01001_001E": [1, 2]})
    with pytest.raises(ValueError, match=CT_CROSSWALK_ERROR):
        _normalize_boundaries_multi_year({2021: frame}, 2022, "tract", None)


def test_normalization_non_ct_county_subdivisions_pass():
    frame = _frame(["1703114000"])
    result = _normalize_boundaries_multi_year({2021: frame}, 2021, "cousub", "17")
    pd.testing.assert_frame_equal(result[2021], frame)


@pytest.mark.parametrize("yearly_geoids,target_year,geography,state_fips", [
    ({2021: ["17031010100"], 2022: ["17031010100"]}, 2020, "tract", "17"),
    ({2021: ["09"], 2022: ["09"]}, 2020, "state", "09"),
    ({2021: ["0900100"], 2022: ["0900100"]}, 2020, "place", "09"),
    ({2020: ["09001010100"], 2021: ["09001010100"]}, 2020, "tract", "09"),
    ({2021: ["09001010100"]}, 2021, "tract", "09"),
    ({2022: ["09190010100"]}, 2022, "tract", "09"),
    ({2022: ["09190010100"], 2023: ["09190010100"]}, 2022, "tract", "09"),
    ({2021: [], 2022: []}, 2020, "tract", "09"),
    ({}, 2020, "tract", "09"),
])
def test_normalization_outside_ct_crossing_is_unchanged(
    yearly_geoids, target_year, geography, state_fips,
):
    yearly_data = {year: _frame(geoids) for year, geoids in yearly_geoids.items()}

    result = _normalize_boundaries_multi_year(
        yearly_data, target_year, geography, state_fips,
    )

    assert result.keys() == yearly_data.keys()
    for year, frame in yearly_data.items():
        pd.testing.assert_frame_equal(result[year], frame)


# CT SLDU/SLDL GEOIDs are five digits and collide with the county codes, but
# legislative districts are not part of the county-to-planning-region recode.
@pytest.mark.parametrize("geography", [
    "sldu", "sldl", "SLDU", "state_legislative_upper", "state legislative lower",
])
@pytest.mark.parametrize("geoids", [
    ["09001", "09009", "09015"],  # Collide with old county codes.
    ["09110", "09120", "09130", "09140", "09150"],  # Collide with new codes.
])
@pytest.mark.parametrize("target_year", [2020, 2023])
def test_normalization_ct_legislative_districts_pass(geography, geoids, target_year):
    yearly_data = {2020: _frame(geoids), 2023: _frame(geoids)}

    result = _normalize_boundaries_multi_year(
        yearly_data, target_year, geography, "09",
    )

    assert result.keys() == yearly_data.keys()
    for year, frame in yearly_data.items():
        pd.testing.assert_frame_equal(result[year], frame)


@pytest.mark.parametrize("geography,geoid", [
    ("bg", "090010101001"),
    ("blockgroup", "090010101001"),
    ("tabblock", "090010101001001"),
    ("tabblock20", "090010101001001"),
    ("COUNTY", "09001"),
    (" Tract ", "09001010100"),
    ("cousub", "0900100100"),
    ("county_subdivision", "0900100100"),
    ("county subdivision", "0919000100"),
])
def test_normalization_ct_recoded_level_aliases_raise(geography, geoid):
    with pytest.raises(ValueError, match=CT_CROSSWALK_ERROR):
        _normalize_boundaries_multi_year(
            {2021: _frame([geoid]), 2022: _frame([geoid])}, 2020, geography, "09",
        )


@pytest.mark.parametrize("geography", ["not-a-level", "", None])
def test_normalization_ct_unresolvable_level_fails_closed(geography):
    # An unknown level falls back to the GEOID-shape check instead of skipping it.
    with pytest.raises(ValueError, match=CT_CROSSWALK_ERROR):
        _normalize_boundaries_multi_year(
            {2021: _frame(["09001"]), 2022: _frame(["09110"])}, 2020, geography, "09",
        )
