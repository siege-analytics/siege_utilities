"""The public 9.0 recommender retains ranked objects, not the old keyword."""

import pytest

from siege_utilities import get_best_dataset_for_use_case
from siege_utilities.geo.census_dataset_mapper import CensusDataset


def test_legacy_time_sensitivity_keyword_is_rejected():
    with pytest.raises(TypeError, match="unexpected keyword argument 'time_sensitivity'"):
        get_best_dataset_for_use_case("income", "tract", time_sensitivity="high")


@pytest.mark.parametrize("options", [{}, {"time_period": "2020-04-01"}])
def test_migrated_income_caller_reads_ranked_datasets(options):
    ranked = get_best_dataset_for_use_case("income", "tract", **options)
    assert isinstance(ranked, list)
    assert all(isinstance(dataset, CensusDataset) for dataset in ranked)
    assert ranked[0].dataset_id == "acs_5yr_2020"
