"""Regression tests for decennial / 2010-SF catalog grammar (#1544 item 1b).

CensusCatalogPopulator now recognises decennial (dec/pl: P1_001N) and 2010-SF
(dec/sf1: P001001) variables via the authoritative Census `group` field, so
populate('dec/pl', 2020) builds the P1/H1 tables instead of raising the 1a
"recognised no tables" guard. The P001-vs-P1 ambiguity is resolved by the API
(group of P001001 is P1, not P001).
"""

from unittest.mock import MagicMock, patch

from siege_utilities.geo.census.catalog_populator import CensusCatalogPopulator

BASE_URL = "https://api.census.gov/data"


def _resp(json_data):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = json_data
    r.raise_for_status.return_value = None
    return r


class TestDecennialViaGroup:
    @patch("siege_utilities.geo.census.catalog_populator.requests.get")
    def test_dec_pl_2020_builds_p1_h1(self, mock_get):
        variables = {
            "P1_001N": {"label": "Total:", "concept": "RACE", "group": "P1"},
            "P1_002N": {"label": "White alone", "concept": "RACE", "group": "P1"},
            "H1_001N": {"label": "Total", "concept": "OCCUPANCY", "group": "H1"},
            "NAME": {"label": "Geography", "group": "N/A"},  # metadata, no table
        }
        mock_get.side_effect = [_resp({"variables": variables}), _resp({"groups": []}), _resp({"fips": [{"name": "us"}, {"name": "state"}, {"name": "county"}, {"name": "tract"}]})]
        catalog = CensusCatalogPopulator(base_url=BASE_URL).populate("dec/pl", 2020)
        assert set(catalog.tables) >= {"P1", "H1"}
        assert "NAME" not in catalog.tables  # metadata var not a table

    @patch("siege_utilities.geo.census.catalog_populator.requests.get")
    def test_2010_sf1_p001001_is_table_p1_not_p001(self, mock_get):
        # The authoritative group for 2010-SF P001001 is P1 (verified via the
        # Census API), NOT the P001 that string-parsing the code would guess.
        variables = {
            "P001001": {"label": "Total", "concept": "POP", "group": "P1"},
            "H001001": {"label": "Total", "concept": "HU", "group": "H1"},
        }
        mock_get.side_effect = [_resp({"variables": variables}), _resp({"groups": []}), _resp({"fips": [{"name": "us"}, {"name": "state"}, {"name": "county"}, {"name": "tract"}]})]
        catalog = CensusCatalogPopulator(base_url=BASE_URL).populate("dec/sf1", 2010)
        assert set(catalog.tables) >= {"P1", "H1"}
        assert "P001" not in catalog.tables

    @patch("siege_utilities.geo.census.catalog_populator.requests.get")
    def test_acs_still_groups_by_table(self, mock_get):
        # ACS behaviour unchanged: group == the parsed table id.
        variables = {
            "B01001_001E": {"label": "Total", "concept": "SEX BY AGE", "group": "B01001"},
            "B01001_001M": {"label": "MOE", "group": "B01001"},
        }
        mock_get.side_effect = [_resp({"variables": variables}), _resp({"groups": []}), _resp({"fips": [{"name": "us"}, {"name": "state"}, {"name": "county"}, {"name": "tract"}]})]
        catalog = CensusCatalogPopulator(base_url=BASE_URL).populate("acs5", 2022)
        assert "B01001" in catalog.tables


class TestGroupFallback:
    """The no-group fallback is a LIVE path: every dataset carries ~20-36
    group-less geography-predicate columns (STATE, PLACE, CD, UA, …) that must
    be skipped, while a genuinely group-less estimate code must still build via
    parse_variable_code. Verified against the real variables.json for all six
    supported datasets (every data-table variable has a group)."""

    @patch("siege_utilities.geo.census.catalog_populator.requests.get")
    def test_no_group_code_builds_via_parse(self, mock_get):
        # A real estimate code without a group still resolves through the parse
        # fallback (so the fallback is exercised, not dead).
        variables = {"B01001_001E": {"label": "Total", "concept": "SEX BY AGE"}}
        mock_get.side_effect = [_resp({"variables": variables}), _resp({"groups": []}), _resp({"fips": [{"name": "us"}, {"name": "state"}, {"name": "county"}, {"name": "tract"}]})]
        catalog = CensusCatalogPopulator(base_url=BASE_URL).populate("acs5", 2022)
        assert "B01001" in catalog.tables

    @patch("siege_utilities.geo.census.catalog_populator.requests.get")
    def test_geography_predicates_without_group_are_skipped(self, mock_get):
        # The group-less geography columns the real API returns are not tables.
        variables = {
            "B01001_001E": {"label": "T", "concept": "SEX BY AGE", "group": "B01001"},
            "STATE": {"label": "State FIPS"},
            "PLACE": {"label": "Place"},
            "CD": {"label": "Congressional District"},
        }
        mock_get.side_effect = [_resp({"variables": variables}), _resp({"groups": []}), _resp({"fips": [{"name": "us"}, {"name": "state"}, {"name": "county"}, {"name": "tract"}]})]
        catalog = CensusCatalogPopulator(base_url=BASE_URL).populate("acs5", 2022)
        assert set(catalog.tables) == {"B01001"}

    @patch("siege_utilities.geo.census.catalog_populator.requests.get")
    def test_empty_or_na_group_falls_back_not_used_as_table_id(self, mock_get):
        # A present-but-empty/"N/A" group must fall back, never become a table id.
        variables = {
            "B19013_001E": {"label": "x", "concept": "INCOME", "group": ""},
            "B19013_001M": {"label": "m", "group": "N/A"},
        }
        mock_get.side_effect = [_resp({"variables": variables}), _resp({"groups": []}), _resp({"fips": [{"name": "us"}, {"name": "state"}, {"name": "county"}, {"name": "tract"}]})]
        catalog = CensusCatalogPopulator(base_url=BASE_URL).populate("acs5", 2022)
        assert "B19013" in catalog.tables
        assert "" not in catalog.tables and "N/A" not in catalog.tables
