"""Regression tests for Census API convenience defects (#1587).

1. default year defaulted to now().year-1, an unpublished ACS vintage for most
   of the year;
2. a zcta request silently ignored the state and returned national ZCTAs;
3. MOE expansion turned any name ending in E (e.g. NAME) into a bogus M name.
"""

from datetime import datetime

import pytest

from siege_utilities.geo import census_api_client as cac
from siege_utilities.geo.census_api_client import latest_published_acs_year
from siege_utilities.geo.census.dataset_selector import DatasetSelector
from siege_utilities.geo.census.variable_registry import VariableRegistry


class TestLatestPublishedAcsYear:
    """acs5 vintage Y publishes ~December Y+1; acs1 ~September Y+1 (#1587-1)."""

    def test_acs5_before_december_is_two_years_back(self):
        # October 2026: the 2025 acs5 is unpublished; latest is 2024.
        assert latest_published_acs_year("acs5", datetime(2026, 10, 15)) == 2024

    def test_acs5_in_december_advances(self):
        assert latest_published_acs_year("acs5", datetime(2026, 12, 20)) == 2025

    def test_acs1_release_lag_september(self):
        assert latest_published_acs_year("acs1", datetime(2026, 9, 2)) == 2025
        assert latest_published_acs_year("acs1", datetime(2026, 8, 31)) == 2024

    def test_never_requests_current_year(self):
        # The pre-fix default (now.year - 1) asked for 2025 in Oct 2026.
        for month in range(1, 13):
            y = latest_published_acs_year("acs5", datetime(2026, month, 15))
            assert y <= 2025 and y >= 2024

    @pytest.mark.parametrize(
        "func",
        ["get_demographics", "get_population", "get_income_data",
         "get_education_data", "get_housing_data"],
    )
    def test_convenience_funcs_route_year_through_helper(self, func, monkeypatch):
        captured = {}

        class FakeClient:
            def fetch_data(self, *, year, **kw):
                captured["year"] = year
                import pandas as pd
                return pd.DataFrame()

        monkeypatch.setattr(cac, "CensusAPIClient", lambda *a, **k: FakeClient())
        monkeypatch.setattr(cac, "latest_published_acs_year", lambda dataset: 2024)
        getattr(cac, func)("TX", year=None)
        assert captured["year"] == 2024


class TestZctaGeographyClause:
    """A zcta request with a state must refuse, not silently go national (#1587-2)."""

    def test_zcta_with_state_raises(self):
        with pytest.raises(ValueError, match="state"):
            DatasetSelector.build_geography_clause("zcta", "06", None)

    def test_zcta_without_state_is_national(self):
        clause = DatasetSelector.build_geography_clause("zcta", None, None)
        assert clause == "for=zip%20code%20tabulation%20area:*"

    def test_county_still_works(self):
        clause = DatasetSelector.build_geography_clause("county", "06", None)
        assert clause == "for=county:*&in=state:06"


class TestMoeExpansion:
    """MOE expansion applies only to ACS estimate cells (#1587-3)."""

    def setup_method(self):
        self.reg = VariableRegistry()

    def test_name_is_not_expanded(self):
        result = self.reg.add_moe_variables(["NAME", "GEO_ID", "B01001_001E"])
        assert result == ["NAME", "GEO_ID", "B01001_001E", "B01001_001M"]
        assert "NAMM" not in result

    def test_detailed_estimate_expanded(self):
        assert self.reg.add_moe_variables(["B19013_001E"]) == [
            "B19013_001E", "B19013_001M"]

    def test_profile_and_subject_tables_still_expanded(self):
        # 4-digit DP and segmented S tables are real estimates with MOE too.
        assert self.reg.add_moe_variables(["DP05_0001E"]) == [
            "DP05_0001E", "DP05_0001M"]
        assert self.reg.add_moe_variables(["S0101_C01_001E"]) == [
            "S0101_C01_001E", "S0101_C01_001M"]
