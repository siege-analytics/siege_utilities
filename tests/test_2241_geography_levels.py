"""Tests for geography_levels population from geography.json (#2241).

`_fetch_geography_levels` parses the dataset-level geography.json into the list
of published level NAMES, uniformly across datasets, and is DEFENSIVE: a
missing endpoint is a loud warn + [] (never silent), a present-but-unexpected
shape RAISES rather than emitting empty geography_levels.
"""

from unittest.mock import MagicMock, patch

import pytest
import requests

from siege_utilities.geo.census.catalog_populator import CensusCatalogPopulator

BASE_URL = "https://api.census.gov/data"

# The uniform shape confirmed across acs5/acs1/dec-pl/dec-dhc/dec-dp/dec-sf1.
_GEO_JSON = {
    "fips": [
        {"name": "us", "geoLevelDisplay": "010", "requires": None},
        {"name": "state", "geoLevelDisplay": "040", "requires": None},
        {"name": "county", "geoLevelDisplay": "050", "requires": ["state"]},
        {"name": "tract", "geoLevelDisplay": "140", "requires": ["state", "county"]},
    ]
}


def _resp(json_data):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = json_data
    r.raise_for_status.return_value = None
    return r


class TestFetchGeographyLevels:
    @patch("siege_utilities.geo.census.catalog_populator.requests.get")
    def test_parses_level_names(self, mock_get):
        mock_get.return_value = _resp(_GEO_JSON)
        pop = CensusCatalogPopulator(base_url=BASE_URL)
        assert pop._fetch_geography_levels("acs/acs5", 2022) == [
            "us", "state", "county", "tract"]

    @patch("siege_utilities.geo.census.catalog_populator.requests.get")
    def test_missing_endpoint_warns_and_returns_empty(self, mock_get, caplog):
        import logging
        mock_get.side_effect = requests.RequestException("404")
        pop = CensusCatalogPopulator(base_url=BASE_URL)
        with caplog.at_level(logging.WARNING):
            assert pop._fetch_geography_levels("dec/pl", 2020) == []
        assert any("geography.json" in r.message for r in caplog.records)

    @patch("siege_utilities.geo.census.catalog_populator.requests.get")
    def test_unexpected_shape_raises_not_silent_empty(self, mock_get):
        # A present-but-wrong shape must be detected, not dropped (aperture guard).
        for bad in ({"groups": []}, {"fips": {}}, {"fips": []}, {"fips": [{"x": 1}]}):
            mock_get.return_value = _resp(bad)
            pop = CensusCatalogPopulator(base_url=BASE_URL)
            with pytest.raises(ValueError, match="geography.json shape"):
                pop._fetch_geography_levels("acs/acs5", 2022)


class TestPopulateEndToEnd:
    """The guard that keeps Option A honest: populate must actually POPULATE
    geography_levels on the happy path, not silently ship always-empty."""

    _VARS = {"variables": {"B01001_001E": {"label": "T", "concept": "SEX BY AGE", "group": "B01001"}}}
    _GROUPS = {"groups": [{"name": "B01001", "description": "SEX BY AGE"}]}

    @patch("siege_utilities.geo.census.catalog_populator.requests.get")
    def test_populate_sets_geography_levels_end_to_end(self, mock_get):
        # 3-response mock: variables + groups + geography. Table must carry the
        # dataset's geography levels.
        mock_get.side_effect = [_resp(self._VARS), _resp(self._GROUPS), _resp(_GEO_JSON)]
        catalog = CensusCatalogPopulator(base_url=BASE_URL).populate("acs5", 2022)
        table = catalog.tables["B01001"]
        assert table.geography_levels == ["us", "state", "county", "tract"]
        assert catalog.tables_for_geography("tract") == [table]
        assert catalog.tables_for_geography("block group") == []

    @patch("siege_utilities.geo.census.catalog_populator.requests.get")
    def test_populate_degrades_to_empty_when_geography_unavailable(self, mock_get, caplog):
        import logging
        mock_get.side_effect = [
            _resp(self._VARS), _resp(self._GROUPS),
            requests.RequestException("geography.json 404"),
        ]
        with caplog.at_level(logging.WARNING):
            catalog = CensusCatalogPopulator(base_url=BASE_URL).populate("acs5", 2022)
        # Catalog still builds; geography_levels degrades to [] with a WARN.
        assert catalog.tables["B01001"].geography_levels == []
        assert any("geography.json" in r.message for r in caplog.records)

    @patch("siege_utilities.geo.census.catalog_populator.requests.get")
    def test_populate_raises_on_malformed_geography(self, mock_get):
        # A present-but-malformed geography.json must raise through populate,
        # not be swallowed into empty geography_levels.
        mock_get.side_effect = [_resp(self._VARS), _resp(self._GROUPS), _resp({"nope": 1})]
        with pytest.raises(ValueError, match="geography.json shape"):
            CensusCatalogPopulator(base_url=BASE_URL).populate("acs5", 2022)
