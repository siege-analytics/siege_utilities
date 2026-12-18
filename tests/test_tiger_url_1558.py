"""Regression tests for get_tiger_url vintage/directory correctness (#1558).

Every expected URL below was verified to return HTTP 200 against the live
www2.census.gov TIGER directory listings; the pre-fix builder produced the
BLOCK_GROUP/BLOCK/ZCTA directories, 2020-vintage filenames for every year, and
raised KeyError for `cd`.
"""

import pytest

from siege_utilities.config.census_registry import get_tiger_url

T = "https://www2.census.gov/geo/tiger"


class TestDirectoryNames:
    def test_block_group_uses_bg_directory(self):
        # Pre-fix: .../TIGER2020/BLOCK_GROUP/... (404).
        assert get_tiger_url(2020, "06", "block_group") == (
            f"{T}/TIGER2020/BG/tl_2020_06_bg.zip"
        )

    def test_block_group_alias_bg(self):
        assert get_tiger_url(2020, "06", "bg") == (
            f"{T}/TIGER2020/BG/tl_2020_06_bg.zip"
        )


class TestVintageSuffixes:
    def test_block_pre_2020_is_tabblock10(self):
        # Pre-fix: BLOCK/tl_2015_06_tabblock20.zip (404 — wrong dir AND suffix).
        assert get_tiger_url(2015, "06", "block") == (
            f"{T}/TIGER2015/TABBLOCK/tl_2015_06_tabblock10.zip"
        )

    def test_block_2020_is_tabblock20(self):
        assert get_tiger_url(2020, "06", "block") == (
            f"{T}/TIGER2020/TABBLOCK20/tl_2020_06_tabblock20.zip"
        )

    def test_zcta_pre_2020_is_zcta510(self):
        assert get_tiger_url(2019, "06", "zcta") == (
            f"{T}/TIGER2019/ZCTA5/tl_2019_us_zcta510.zip"
        )

    def test_zcta_2020_is_zcta520(self):
        assert get_tiger_url(2020, "06", "zcta") == (
            f"{T}/TIGER2020/ZCTA520/tl_2020_us_zcta520.zip"
        )

    def test_puma_pre_2022_is_puma10(self):
        assert get_tiger_url(2020, "06", "puma") == (
            f"{T}/TIGER2020/PUMA/tl_2020_06_puma10.zip"
        )

    def test_puma_2022_is_puma20(self):
        assert get_tiger_url(2022, "06", "puma") == (
            f"{T}/TIGER2022/PUMA/tl_2022_06_puma20.zip"
        )


class TestCongressionalDistricts:
    def test_cd_defaults_to_vintage_congress_national(self):
        # Pre-fix: KeyError: 'congress_number'.
        assert get_tiger_url(2020, None, "cd") == (
            f"{T}/TIGER2020/CD/tl_2020_us_cd116.zip"
        )

    def test_cd_explicit_congress_number(self):
        assert get_tiger_url(2016, None, "cd", congress_number=115) == (
            f"{T}/TIGER2016/CD/tl_2016_us_cd115.zip"
        )

    def test_cd_per_state_from_2022(self):
        # Census dropped the national file; 2022+ is per-state (118th plan).
        assert get_tiger_url(2022, "06", "cd") == (
            f"{T}/TIGER2022/CD/tl_2022_06_cd118.zip"
        )

    def test_cd_per_state_requires_state_fips(self):
        with pytest.raises(ValueError, match="per state"):
            get_tiger_url(2024, None, "cd")


class TestUnchangedLevels:
    def test_tract_directory_and_name_unchanged(self):
        assert get_tiger_url(2020, "06", "tract") == (
            f"{T}/TIGER2020/TRACT/tl_2020_06_tract.zip"
        )

    def test_county_national(self):
        assert get_tiger_url(2020, None, "county") == (
            f"{T}/TIGER2020/COUNTY/tl_2020_us_county.zip"
        )


class TestTwoThousandTen:
    def test_2010_raises_pointing_to_tigerdiscovery(self):
        with pytest.raises(ValueError, match="2010"):
            get_tiger_url(2010, "06", "tract")
