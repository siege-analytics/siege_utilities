"""Contract tests for the RDH enacted-plan listing/selection split (#1912).

#1797 collapsed ``get_enacted_plans`` into a single-plan selector that raised
on more than one match while keeping a plural name and a ``List`` return. This
module pins the restored contract:

- :meth:`RDHClient.list_enacted_plans` is the listing path — every match, no
  raise on multiplicity.
- :meth:`RDHClient.get_enacted_plan` is the single-selection path — one match,
  ``None`` when none match, ``ValueError`` on ambiguity.
- :meth:`RDHClient.get_enacted_plans` is a deprecated alias for the listing.
- Glued keyword forms (``cd118``, ``sldu2021``, ``StateSenate``) match.
- A federal ``US House`` title is excluded from ``state_house``.
- Precinct selection applies the same ambiguity guard (raise on >1).
"""

from unittest.mock import Mock, sentinel

import pytest

from siege_utilities.geo.providers.boundary_providers import (
    BoundaryFetchError,
    RDHProvider,
)
from siege_utilities.geo.providers.redistricting_data_hub import (
    RDHClient,
    RDHDataset,
    fetch_precinct_results,
)


@pytest.fixture
def client(tmp_path, monkeypatch):
    with RDHClient(
        username="test-user", password="test-password", cache_dir=tmp_path,
    ) as client:
        monkeypatch.setattr(client, "list_datasets", Mock(return_value=[]))
        monkeypatch.setattr(client, "load_shapefile", Mock(return_value=sentinel.plan))
        yield client


def _dataset(title, *, official=False):
    return RDHDataset(
        title=title, url=f"https://example.test/{title}.zip", official=official,
    )


# -- get_enacted_plan: single selection -------------------------------------

def test_get_enacted_plan_returns_the_single_match(client):
    plan = _dataset("va_cd_2022_enacted_plan")
    client.list_datasets.return_value = [plan, _dataset("va_sldu_2022_enacted_plan")]

    assert client.get_enacted_plan("VA", chamber="congress", year="2022") is plan


def test_get_enacted_plan_returns_none_when_no_match(client):
    client.list_datasets.return_value = [_dataset("va_sldu_2022_enacted_plan")]

    assert client.get_enacted_plan("VA", chamber="congress") is None


def test_get_enacted_plan_raises_on_ambiguity(client):
    plans = [
        _dataset("va_cd_2012_enacted_plan"),
        _dataset("va_cd_2022_enacted_plan"),
    ]
    client.list_datasets.return_value = plans

    with pytest.raises(ValueError, match="Ambiguous enacted congress plan") as exc:
        client.get_enacted_plan("VA", chamber="congress")

    message = str(exc.value)
    for detail in ("VA", "congress", *(p.title for p in plans)):
        assert detail in message
    client.load_shapefile.assert_not_called()


# -- list_enacted_plans: listing path (no raise) ----------------------------

def test_list_enacted_plans_returns_every_match(client):
    plans = [
        _dataset("va_cd_2012_enacted_plan"),
        _dataset("va_cd_2022_enacted_plan"),
    ]
    client.list_datasets.return_value = plans

    result = client.list_enacted_plans("VA", chamber="congress")

    assert result == plans  # both cycles, no ValueError


# -- glued keyword forms ----------------------------------------------------

@pytest.mark.parametrize("title, chamber", [
    ("VA_cd118_2022_enacted_plan", "congress"),
    ("VA_sldu2021_enacted_plan", "state_senate"),
    ("VA_sldl2021_enacted_plan", "state_house"),
    ("VA_StateSenate_2021_enacted_plan", "state_senate"),
    ("VA_StateHouse_2021_enacted_plan", "state_house"),
])
def test_glued_keyword_forms_match(client, title, chamber):
    plan = _dataset(title)
    client.list_datasets.return_value = [plan]

    assert client.get_enacted_plan("VA", chamber=chamber) is plan


# -- US House excluded from state_house -------------------------------------

@pytest.mark.parametrize("title", [
    "VA US House 2021 enacted plan",
    "VA_US_House_2021_enacted_plan",
    "VA U.S. House 2021 enacted plan",
])
def test_us_house_excluded_from_state_house(client, title):
    client.list_datasets.return_value = [_dataset(title)]

    # A federal US House title is not a state house: no state_house match.
    assert client.list_enacted_plans("VA", chamber="state_house") == []
    assert client.get_enacted_plan("VA", chamber="state_house") is None


def test_us_house_does_not_shadow_a_real_state_house_plan(client):
    federal = _dataset("VA US House 2021 enacted plan")
    state = _dataset("va_sldl_2021_enacted_plan")
    client.list_datasets.return_value = [federal, state]

    # Only the genuine state-house plan survives — and unambiguously.
    assert client.list_enacted_plans("VA", chamber="state_house") == [state]
    assert client.get_enacted_plan("VA", chamber="state_house") is state


# -- deprecated alias -------------------------------------------------------

def test_get_enacted_plans_alias_warns_and_lists(client):
    plans = [
        _dataset("va_cd_2012_enacted_plan"),
        _dataset("va_cd_2022_enacted_plan"),
    ]
    client.list_datasets.return_value = plans

    with pytest.warns(DeprecationWarning, match="list_enacted_plans"):
        result = client.get_enacted_plans("VA", chamber="congress")

    # The alias now behaves as the listing: every match, never raises on >1.
    assert result == plans


# -- precinct ambiguity guard -----------------------------------------------

def test_fetch_precinct_results_raises_on_ambiguity(client):
    client.list_datasets.return_value = [
        _dataset("va_precinct_2020_a"),
        _dataset("va_precinct_2020_b"),
    ]

    with pytest.raises(ValueError, match="Ambiguous precinct dataset for VA"):
        fetch_precinct_results("VA", client=client)

    client.load_shapefile.assert_not_called()


def test_provider_wraps_ambiguous_precinct_in_boundary_fetch_error(client):
    plans = [
        _dataset("va_precinct_2020_a"),
        _dataset("va_precinct_2020_b"),
    ]
    client.list_datasets.return_value = plans

    provider = RDHProvider()
    provider._client = client

    with pytest.raises(BoundaryFetchError, match="Ambiguous precinct") as exc:
        provider.get_boundary("precinct", "VA")

    assert isinstance(exc.value.__cause__, ValueError)
    for detail in ("VA", *(p.title for p in plans)):
        assert detail in str(exc.value)
    client.load_shapefile.assert_not_called()


def test_single_precinct_still_loads(client):
    only = _dataset("va_precinct_2020")
    client.list_datasets.return_value = [only]

    assert fetch_precinct_results("VA", client=client) is sentinel.plan
    client.load_shapefile.assert_called_once_with(only)
