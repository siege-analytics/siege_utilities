"""#1610 (defect 1) — NLRB cache preserves fetch errors; partials aren't pinned.

Before: `_result_to_dict` dropped `errors`, so a cached partial result round-
tripped as `success == True` / `errors == []` and was served as complete for
the 30-day TTL; `load` also cached partials (`success or total_records > 0`).
"""
from unittest.mock import MagicMock

from siege_utilities.geo.providers.nlrb_cache import (
    NLRBCache,
    NLRBLoader,
    _dict_to_result,
    _result_to_dict,
)
from siege_utilities.geo.providers.nlrb_clients import (
    NLRBCaseRecord,
    NLRBFetchResult,
)


def _partial():
    return NLRBFetchResult(
        cases=[NLRBCaseRecord("05-RC-1", "RC")],
        errors=["datagov: HTTP 503"],
        source="unified",
    )


def test_errors_round_trip_through_cache_dict():
    restored = _dict_to_result(_result_to_dict(_partial()))
    assert restored.errors == ["datagov: HTTP 503"]
    assert restored.success is False  # was True before the fix


def test_load_does_not_cache_a_partial_result(tmp_path):
    cache = NLRBCache(cache_dir=tmp_path, ttl_days=30)
    client = MagicMock()
    client.fetch_all.return_value = _partial()

    loader = NLRBLoader(cache=cache, client=client)
    result = loader.load("unified")

    assert result.success is False
    assert result.total_records > 0        # it did return partial data
    assert cache.get("unified") is None     # but it was NOT pinned in the cache


def test_load_still_caches_a_fully_successful_result(tmp_path):
    cache = NLRBCache(cache_dir=tmp_path, ttl_days=30)
    client = MagicMock()
    client.fetch_all.return_value = NLRBFetchResult(
        cases=[NLRBCaseRecord("05-RC-2", "RC")], source="unified",
    )
    loader = NLRBLoader(cache=cache, client=client)
    result = loader.load("unified")

    assert result.success is True
    cached = cache.get("unified")
    assert cached is not None and cached.success is True
