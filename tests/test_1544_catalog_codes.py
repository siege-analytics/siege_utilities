"""Regression tests for CensusCatalogPopulator code-grammar defects (#1544 item 1a).

The variable/table patterns only accepted ACS detailed codes, so profile (DP),
subject (S) and Puerto-Rico codes were dropped, and a dataset that yielded no
tables returned a silently-empty catalog that logged success. Decennial / 2010
SF grammars are deliberately out of scope here (tracked as item 1b, paired with
#2241); item 2 (geography_levels) is parked on #2241.
"""

from unittest.mock import MagicMock, patch

import pytest

from siege_utilities.geo.census.catalog import parse_variable_code
from siege_utilities.geo.census.catalog_populator import CensusCatalogPopulator

BASE_URL = "https://api.census.gov/data"


def _resp(json_data):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = json_data
    r.raise_for_status.return_value = None
    return r


class TestParseVariableCode:
    def test_accepts_the_grammars_acs_only_rejected(self):
        # Profile, subject and Puerto-Rico codes were dropped pre-fix.
        assert parse_variable_code("DP02_0001E")["table_id"] == "DP02"
        assert parse_variable_code("DP1_0001C")["table_id"] == "DP1"
        assert parse_variable_code("S0101_C01_001E")["table_id"] == "S0101_C01"
        assert parse_variable_code("S0101_001E")["table_id"] == "S0101"
        assert parse_variable_code("B05001PR_001E")["table_id"] == "B05001PR"

    def test_still_parses_acs_detailed_and_moe(self):
        assert parse_variable_code("B19001_001E") == {
            "table_id": "B19001", "seq": "001", "stat_type": "E"}
        assert parse_variable_code("B19001_001M")["stat_type"] == "M"

    def test_rejects_non_codes_and_bogus_stat(self):
        for bad in ("NAME", "GEO_ID", "invalid", "B19001_001X", ""):
            assert parse_variable_code(bad) is None

    def test_decennial_and_sf_deferred_to_1b(self):
        # Decennial (P1_001N/H1_001N) and underscore-less SF (P001001) need a
        # grammar-aware table-id splitter + family-detection changes — item 1b.
        for deferred in ("P1_001N", "H1_001N", "P001001"):
            assert parse_variable_code(deferred) is None


class TestRaiseOnZeroTables:
    @patch("siege_utilities.geo.census.catalog_populator.requests.get")
    def test_year_based_nonempty_metadata_zero_tables_raises(self, mock_get):
        # Non-empty metadata that yields no tables must fail loudly, not log
        # success with an empty catalog.
        variables = {"time": {"label": "Time"}, "cell_value": {"label": "Value"}}
        mock_get.side_effect = [_resp({"variables": variables}), _resp({"groups": []})]
        with pytest.raises(ValueError, match="recognised no tables"):
            CensusCatalogPopulator(base_url=BASE_URL).populate("dec/pl", 2020)
