"""Census client: urban_area geography + dec/dhc dataset (#2186).

Pure-logic tests of the DatasetSelector additions and the canonical-level
resolution — no network, no mocks (the selector is stateless logic).
"""

import pytest

from siege_utilities.config.census_registry import resolve_geographic_level
from siege_utilities.geo.census.dataset_selector import DatasetSelector


@pytest.mark.parametrize(
    "alias", ["uac", "urban area", "urban_area", "urbanized_area", "URBAN_AREA"],
)
def test_urban_area_aliases_resolve(alias):
    assert resolve_geographic_level(alias) == "urban_area"


def test_dhc_dataset_path():
    assert DatasetSelector.get_dataset_path(2020, "dhc") == "2020/dec/dhc"
    # The pre-existing decennial PL path is unchanged.
    assert DatasetSelector.get_dataset_path(2020, "dec") == "2020/dec/pl"


def test_unknown_dataset_still_raises():
    with pytest.raises(ValueError):
        DatasetSelector.get_dataset_path(2020, "not-a-dataset")


def test_urban_area_is_api_supported():
    assert "urban_area" in DatasetSelector.API_SUPPORTED_GEOGRAPHIES
    assert DatasetSelector.validate_geography("uac", None, None) == "urban_area"


def test_urban_area_national_clause():
    assert (
        DatasetSelector.build_geography_clause("urban_area", None, None)
        == "for=urban%20area:*"
    )


def test_urban_area_refuses_state_filter():
    # UAs cross state lines; a state filter would mislabel a national pull.
    with pytest.raises(ValueError) as exc:
        DatasetSelector.build_geography_clause("urban_area", "06", None)
    assert "not state-nested" in str(exc.value)
