"""Regression tests for Census dataset recommender defects (#1555).

All pure/offline. Each targets a probe from the issue that was wrong on v4.0.0.
"""

import pytest

from siege_utilities.geo.census_dataset_mapper import (
    get_best_dataset_for_analysis,
    get_best_dataset_for_use_case,
    get_census_dataset_mapper,
    compare_datasets,
    _reliability_rank,
)
from siege_utilities.geo.census_data_selector import CensusDataSelector


class TestScoringUsesVariables:
    """income@tract recommends ACS 5-year, not the Decennial Census (#1555-1)."""

    def test_income_tract_recommends_acs5(self):
        # Decennial is HIGH reliability AND is published at tract, but has no
        # income variables; pre-fix, reliability alone made it win.
        guide = get_best_dataset_for_analysis("income", "tract")
        assert guide["primary_recommendation"]["dataset"] == "ACS 5-Year Estimates (2020)"

    def test_decennial_still_wins_a_topic_it_covers(self):
        # Guard against over-correction: a topic Decennial's variables cover
        # (and where it is a demographics primary) should still favour it.
        ranked = get_best_dataset_for_use_case("race", "tract")
        assert ranked[0].dataset_id == "decennial_2020"


class TestReliabilityFilterKeepsAtOrAbove:
    """_filter_by_reliability keeps datasets AT LEAST as reliable (#1555-2)."""

    def setup_method(self):
        self.sel = CensusDataSelector()
        self.all = list(self.sel.mapper.datasets.values())

    def test_high_requirement_keeps_only_high(self):
        kept = {d.reliability.value for d in self.sel._filter_by_reliability(self.all, "high")}
        assert kept == {"high"}

    def test_low_requirement_keeps_low_and_above_not_estimated(self):
        kept = {d.reliability.value for d in self.sel._filter_by_reliability(self.all, "low")}
        assert kept == {"low", "medium", "high"}
        assert "estimated" not in kept


class TestOverrideDoesNotLeak:
    """A one-off reliability override must not mutate the shared pattern (#1555-3)."""

    def test_override_is_isolated(self):
        sel = CensusDataSelector()
        before = sel.analysis_patterns["demographics"]["reliability_requirement"]
        try:
            sel.select_datasets_for_analysis("demographics", "county",
                                             reliability_requirement="high")
        except ValueError:
            pass
        after = sel.analysis_patterns["demographics"]["reliability_requirement"]
        assert after == before  # pre-fix this became "high" permanently


class TestReliabilityOrdinal:
    """Reliability ordering is ordinal, not lexicographic (#1555-4)."""

    def test_rank_order(self):
        assert (_reliability_rank("high") > _reliability_rank("medium")
                > _reliability_rank("low") > _reliability_rank("estimated"))


class TestCatalogResolves:
    """Endpoints and alternatives are real (#1555-5)."""

    def setup_method(self):
        self.mapper = get_census_dataset_mapper()

    def test_decennial_endpoint_is_dec_pl(self):
        ep = self.mapper.datasets["decennial_2020"].api_endpoint
        assert ep.endswith("/2020/dec/pl")
        assert "pl94" not in ep

    def test_no_dangling_alternatives(self):
        ids = set(self.mapper.datasets)
        for ds in self.mapper.datasets.values():
            for alt in ds.alternatives:
                assert alt in ids, f"{ds.dataset_id} -> missing alternative {alt}"


class TestErrorsRaise:
    """Failures raise instead of returning an {'error': ...} dict (#1555-6)."""

    def test_unknown_analysis_type_raises(self):
        with pytest.raises(ValueError):
            CensusDataSelector().select_datasets_for_analysis("not_a_type", "county")

    def test_compare_unknown_raises(self):
        with pytest.raises(ValueError):
            compare_datasets("nope_1", "nope_2")

    def test_use_case_returns_list_not_dict(self):
        result = get_best_dataset_for_use_case("income", "tract")
        assert isinstance(result, list)
