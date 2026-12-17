"""Regression tests for #1512.

GEOID handling in locale/validators:
  1. ``LocaleIndex.from_dataframe`` dropped leading zeros when the GEOID column
     was read as int64/float (every lookup for states 01-09 missed).
  2. ``is_valid_*_geoid`` accepted a trailing newline (``re.match`` + ``$``) and
     non-ASCII decimal digits (``\\d``).

Each test below fails on the pre-fix tree and passes after the fix.
"""

import pandas as pd
from siege_utilities.geo.locale import LocaleIndex
from siege_utilities.geo.validators import (
    is_valid_block_group_geoid,
    is_valid_county_fips,
    is_valid_tract_geoid,
)


class TestLocaleIndexLeadingZeros:
    def test_int64_tract_geoids_keep_their_leading_zero(self):
        # Column read as int64 (pandas default): canonical 11-digit lookups
        # must hit for states 01-09.
        df = pd.DataFrame(
            {"geoid": [6037101100, 1001020100], "locale_code": [11, 41]}
        )
        idx = LocaleIndex.from_dataframe(df, geography_level="tract")
        assert "06037101100" in idx
        assert "01001020100" in idx
        assert idx.get("06037101100").code == 11
        # No zero-stripped keys leak in.
        assert "6037101100" not in idx

    def test_float_tract_geoids_do_not_keep_a_dot_zero_suffix(self):
        df = pd.DataFrame(
            {"geoid": [6037101100.0, 1001020100.0], "locale_code": [11, 41]}
        )
        idx = LocaleIndex.from_dataframe(df, geography_level="tract")
        assert "06037101100" in idx
        assert "06037101100.0" not in idx
        assert "6037101100.0" not in idx

    def test_county_level_padding(self):
        df = pd.DataFrame({"geoid": [1001, 6037], "locale_code": [11, 21]})
        idx = LocaleIndex.from_dataframe(df, geography_level="county")
        assert "01001" in idx
        assert "06037" in idx

    def test_string_column_without_level_is_unchanged(self):
        # Backward compatibility: the existing level-less string path still works.
        df = pd.DataFrame({"geoid": ["01001", "48453001100"], "locale_code": [11, 21]})
        idx = LocaleIndex.from_dataframe(df)
        assert idx.get("01001").code == 11
        assert idx.get("48453001100").code == 21


class TestGeoidValidatorsRejectTrailingNewline:
    def test_county_fips_rejects_trailing_newline(self):
        assert is_valid_county_fips("06037\n") is False
        assert is_valid_county_fips("06037") is True

    def test_tract_geoid_rejects_trailing_newline(self):
        assert is_valid_tract_geoid("06037101100\n") is False
        assert is_valid_tract_geoid("06037101100") is True

    def test_block_group_geoid_rejects_trailing_newline(self):
        assert is_valid_block_group_geoid("060371011001\n") is False
        assert is_valid_block_group_geoid("060371011001") is True


class TestGeoidValidatorsRejectNonAsciiDigits:
    def test_county_fips_rejects_arabic_indic_digits(self):
        # "06٠٣٧" - leading ASCII "06" then Arabic-Indic 0,3,7.
        assert is_valid_county_fips("06٠٣٧") is False

    def test_tract_geoid_rejects_full_width_digits(self):
        # Full-width digits are Unicode decimals that \\d matched.
        assert is_valid_tract_geoid("０" * 11) is False
