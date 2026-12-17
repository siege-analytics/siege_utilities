"""Regression tests for #1534.

`RDHCatalog.search` documented `state`, `year`, `chamber` and `dataset_type` as
filters, but only `format` was actually applied as one. The rest merely boosted
the relevance score, and every entry scoring above 0 was returned -- and because
an ``official`` dataset gets a +2 boost unconditionally, every official dataset
from every state appeared in every search. So:

* searches returned datasets from other states;
* when the requested year/chamber did not exist, the top result was the closest
  wrong entry (different vintage or chamber), with no signal that the request
  was not met;
* a no-criteria search did not raise, despite the documented contract.

These tests use the issue's in-memory probe catalog (no network) and assert the
hard-filter behaviour. The expected result sets are derived by hand from the
filter semantics, not read back from the code under test.
"""

import pytest

from siege_utilities.geo.rdh_catalog import (
    CatalogEntry,
    DictRDHCatalogProvider,
    RDHCatalog,
)


def _catalog(entries):
    cat = RDHCatalog(provider=DictRDHCatalogProvider(entries))
    cat.load()
    return cat


def _probe_catalog():
    # The three official datasets from the issue probe. All are ``official`` so
    # the old +2 boost made each of them score > 0 in every search.
    return _catalog(
        [
            CatalogEntry(
                title="TX legislative 2020",
                url="https://example.com/tx_leg_2020.csv",
                state="TX",
                year="2020",
                chamber="congress",
                dataset_type="legislative",
                format="csv",
                official=True,
            ),
            CatalogEntry(
                title="CA pl94171 2020",
                url="https://example.com/ca_pl_2020.csv",
                state="CA",
                year="2020",
                chamber="congress",
                dataset_type="pl94171",
                format="csv",
                official=True,
            ),
            CatalogEntry(
                title="NY election 2016",
                url="https://example.com/ny_elec_2016.csv",
                state="NY",
                year="2016",
                chamber="congress",
                dataset_type="election",
                format="csv",
                official=True,
            ),
        ]
    )


def test_state_filter_excludes_other_states():
    cat = _probe_catalog()
    results = cat.search(state="TX")
    assert [r.entry.state for r in results] == ["TX"]


def test_year_that_does_not_exist_returns_empty():
    # No TX 2022 entry exists -> the search must be empty, not the TX 2020 plan.
    cat = _probe_catalog()
    assert cat.search(state="TX", year="2022") == []


def test_wrong_chamber_returns_empty():
    # The only TX entry is a congress plan, so state_house must return nothing.
    cat = _probe_catalog()
    assert cat.search(state="TX", chamber="state_house") == []


def test_dataset_type_is_a_hard_filter():
    cat = _probe_catalog()
    # Only CA is pl94171; a dataset_type filter must not leak TX/NY.
    results = cat.search(dataset_type="pl94171")
    assert [r.entry.state for r in results] == ["CA"]


def test_matching_year_returns_the_right_entry():
    cat = _probe_catalog()
    results = cat.search(state="TX", year="2020")
    assert len(results) == 1
    assert results[0].entry.state == "TX"
    assert results[0].entry.year == "2020"


def test_no_criteria_raises():
    cat = _probe_catalog()
    with pytest.raises(ValueError):
        cat.search()


def test_query_ranks_but_does_not_leak_across_a_hard_filter():
    # Two TX entries differing in title; a state filter keeps both, and the
    # query only orders them. A CA entry stays out because of the state filter,
    # even though its title also contains the query word.
    cat = _catalog(
        [
            CatalogEntry(
                title="TX congressional districts 2020",
                url="https://example.com/tx_cong.csv",
                state="TX",
                year="2020",
                dataset_type="legislative",
                format="csv",
            ),
            CatalogEntry(
                title="TX block data 2020",
                url="https://example.com/tx_block.csv",
                state="TX",
                year="2020",
                dataset_type="pl94171",
                format="csv",
            ),
            CatalogEntry(
                title="CA congressional districts 2020",
                url="https://example.com/ca_cong.csv",
                state="CA",
                year="2020",
                dataset_type="legislative",
                format="csv",
            ),
        ]
    )
    results = cat.search(state="TX", query="congressional")
    states = {r.entry.state for r in results}
    assert states == {"TX"}  # CA never leaks past the hard state filter
    # The congressional TX title ranks above the block-data TX title.
    assert results[0].entry.title == "TX congressional districts 2020"
