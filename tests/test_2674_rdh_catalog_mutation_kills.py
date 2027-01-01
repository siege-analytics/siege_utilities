"""Mutation-kill coverage for ``siege_utilities.geo.rdh_catalog`` (#2674, part
of #2655).

The RDH catalog ranks and filters redistricting datasets. A wrong score weight
silently re-orders search hits (a wrong plan surfaces as the top result); a
wrong hard-filter comparison leaks a wrong-state/wrong-vintage dataset; a wrong
coverage count or cache-TTL check misreports availability or serves stale data.
These tests pin the exact scores, the filter/coverage membership, the cache TTL
boundary, and the default-TTL constant.
"""

import time

import pytest

from siege_utilities.geo import rdh_catalog as rc
from siege_utilities.geo.rdh_catalog import (
    DEFAULT_CACHE_TTL,
    CatalogEntry,
    DictRDHCatalogProvider,
    RDHCatalog,
    _score_entry,
)


def _entry(**kw):
    base = dict(title="TX Congress PL94-171 2020", url="http://x", state="TX",
               year="2020", chamber="congress", dataset_type="pl94171",
               format="csv", geography="block", official=True)
    base.update(kw)
    return CatalogEntry(**base)


# --- _score_entry exact weights (lines 192-211) -----------------------------

def test_score_weights_are_exact():
    e = _entry()
    assert _score_entry(e, state="TX") == 12.0                      # 10 state + 2 official
    assert _score_entry(e, year="2020") == 7.0                      # 5 year + 2 official
    assert _score_entry(e, chamber="congress") == 7.0               # 5 chamber + 2 official
    assert _score_entry(e, dataset_type="pl94171") == 7.0           # 5 dtype + 2 official
    assert _score_entry(_entry(official=False)) == 0.0              # nothing matches
    assert _score_entry(e) == 2.0                                   # official only
    assert _score_entry(e, state="TX", year="2020", chamber="congress",
                        dataset_type="pl94171") == 27.0             # 10+5+5+5+2


def test_score_case_insensitive_and_year_coercion():
    e = _entry()
    assert _score_entry(e, state="tx") == 12.0                      # state compared upper-case
    assert _score_entry(e, chamber="CONGRESS") == 7.0               # chamber lower-case
    assert _score_entry(e, year=2020) == 7.0                        # year coerced to str


def test_score_query_substring_vs_word_ratio():
    e = _entry(official=False)
    # whole query is a substring of the title -> +3
    assert _score_entry(e, query="congress") == 3.0
    # partial: 1 of 2 query words present -> (1/2)*2 = 1.0
    assert _score_entry(e, query="foo congress") == pytest.approx(1.0)
    # none present -> 0
    assert _score_entry(e, query="foo bar") == 0.0


# --- CatalogEntry.matches hard filters (lines 72-82) ------------------------

def test_matches_hard_filters_exclude_mismatches():
    e = _entry()
    assert e.matches(state="TX") is True
    assert e.matches(state="CA") is False          # wrong state excluded
    assert e.matches(year="2018") is False         # wrong vintage excluded
    assert e.matches(chamber="state_senate") is False
    assert e.matches(dataset_type="cvap") is False
    assert e.matches(format="shp") is False
    assert e.matches(state="TX", year="2020", chamber="congress",
                     dataset_type="pl94171", format="csv") is True
    assert e.matches() is True                      # no filter -> matches


# --- search: filters gate membership, score only orders (lines 309-345) -----

def _catalog(entries):
    cat = RDHCatalog(provider=DictRDHCatalogProvider(entries))
    cat.load()
    return cat


def test_search_excludes_wrong_state_and_orders_by_score():
    tx_off = _entry(title="TX congress", official=True)
    tx_un = _entry(title="TX congress unofficial", official=False)
    ca = _entry(state="CA", title="CA congress")
    cat = _catalog([tx_un, tx_off, ca])
    res = cat.search(state="TX")
    assert [r.entry for r in res] == [tx_off, tx_un]   # official scores higher -> first
    assert all(r.entry.state == "TX" for r in res)     # CA excluded by hard filter


def test_search_requires_a_filter_or_query():
    cat = _catalog([_entry()])
    with pytest.raises(ValueError):
        cat.search()


def test_search_limit_caps_results():
    entries = [_entry(title=f"TX {i}") for i in range(10)]
    cat = _catalog(entries)
    assert len(cat.search(state="TX", limit=3)) == 3


# --- coverage_matrix counts (lines 362-382) ---------------------------------

def test_coverage_matrix_counts_per_state_year_type():
    cat = _catalog([
        _entry(state="TX", year="2020", dataset_type="pl94171", format="csv"),
        _entry(state="TX", year="2020", dataset_type="pl94171", format="shp"),
        _entry(state="CA", year="2020", dataset_type="pl94171", format="csv"),
    ])
    cells = {(c.state, c.year, c.dataset_type): c for c in cat.coverage_matrix()}
    assert cells[("TX", "2020", "pl94171")].count == 2
    assert cells[("TX", "2020", "pl94171")].formats == ["csv", "shp"]
    assert cells[("CA", "2020", "pl94171")].count == 1


# --- cache TTL boundary + save (lines 420-447) ------------------------------

def test_cache_fresh_is_loaded_expired_is_not(tmp_path, monkeypatch):
    src = [_entry(title="TX fresh")]
    cat = RDHCatalog(provider=DictRDHCatalogProvider(src), cache_dir=tmp_path, cache_ttl=100)
    cat.load()            # populates + saves cache
    # a second catalog loads from fresh cache (no provider needed)
    cat2 = RDHCatalog(provider=DictRDHCatalogProvider([]), cache_dir=tmp_path, cache_ttl=100)
    assert cat2.load() == 1                      # served from fresh cache
    # now make the cache older than the TTL -> must NOT load from cache
    real = time.time
    monkeypatch.setattr(rc.time, "time", lambda: real() + 1000)
    cat3 = RDHCatalog(provider=DictRDHCatalogProvider([]), cache_dir=tmp_path, cache_ttl=100)
    assert cat3.load() == 0                      # expired -> refetch (empty provider)


def test_save_cache_creates_nested_parent(tmp_path):
    nested = tmp_path / "a" / "b" / "c"
    cat = RDHCatalog(provider=DictRDHCatalogProvider([_entry()]), cache_dir=nested)
    cat.load()
    assert (nested / rc.CACHE_FILENAME).exists()   # kills mkdir parents=True->False


# --- DEFAULT_CACHE_TTL constant (line 32) -----------------------------------

def test_default_cache_ttl_is_30_days():
    assert DEFAULT_CACHE_TTL == 2_592_000          # 30 * 24 * 3600


# --- abstract provider + dataclass defaults (lines 149, 124, 142) -----------

from siege_utilities.geo.rdh_catalog import RDHCatalogProvider, SearchResult, CoverageCell


def test_rdh_provider_is_abstract():
    class _Incomplete(RDHCatalogProvider):
        pass
    with pytest.raises(TypeError):
        _Incomplete()                                   # kills RemoveDecorator @ 149


def test_search_result_default_score_is_one():
    assert SearchResult(entry=CatalogEntry()).score == 1.0   # kills NumberReplacer @ 124


def test_coverage_cell_default_count_is_zero():
    assert CoverageCell(state="TX", year="2020", dataset_type="pl94171").count == 0  # @ 142
