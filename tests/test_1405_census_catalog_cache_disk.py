"""Disk-cache regressions for Census dataset ids containing slashes (#1405)."""

import json
import logging
import os
from unittest.mock import Mock

import pytest

from siege_utilities.geo.census.catalog import (
    CensusCatalog,
    CensusCatalogDataset,
)
from siege_utilities.geo.census.catalog_cache import (
    CatalogCache,
    CatalogLoader,
)


LOGGER = "siege_utilities.geo.census.catalog_cache"


@pytest.mark.parametrize(
    ("dataset", "year"),
    [
        ("eits/resconst", None),
        ("timeseries/eits/resconst", None),
        ("dec/pl", 2020),
    ],
)
def test_catalog_survives_disk_round_trip(
    tmp_path, monkeypatch, dataset, year,
):
    variables = {
        "time": {"label": "Time", "predicateType": "string"},
        "cell_value": {"label": "Value", "predicateType": "float"},
        # A parseable code so the year-based (dec/pl) case builds a table — a
        # year-based dataset that yields no tables now raises (#1544). This is a
        # cache-mechanics test (slash-id round-trip), not decennial semantics,
        # so an ACS-shaped code is fine. For the timeseries (year=None) cases
        # this is just another raw variable.
        "B01001_001E": {"label": "Total", "concept": "SEX BY AGE"},
    }
    groups = [{"name": "series", "description": "Series metadata"}]
    request = Mock(side_effect=[
        Mock(json=Mock(return_value={"variables": variables})),
        Mock(json=Mock(return_value={"groups": groups})),
        # geography.json — only fetched on the year-based (dec/pl) case (#2241);
        # unused by the year=None timeseries cases.
        Mock(json=Mock(return_value={"fips": [{"name": "us"}, {"name": "state"}]})),
    ])
    monkeypatch.setattr(
        "siege_utilities.geo.census.catalog_populator.requests.get", request,
    )
    cache_dir = tmp_path / "catalog"
    cache = CatalogCache(cache_dir=cache_dir)
    original = CatalogLoader(cache=cache).load(dataset, year)

    entries = list(cache_dir.rglob("*.json"))
    assert len(entries) == 1, "The catalog must produce a readable disk entry"
    payload = json.loads(entries[0].read_text(encoding="utf-8"))
    assert payload["datasets"][0]["year"] == year

    # A fresh loader/cache must read from disk without another API request.
    reader = CatalogLoader(cache=CatalogCache(cache_dir=cache_dir))
    restored = reader.load(dataset, year)
    assert restored is not original
    # year-based populate also fetches geography.json (#2241) → 3 calls; the
    # timeseries (year=None) path fetches only variables + groups → 2.
    assert request.call_count == (2 if year is None else 3)
    dataset_id = dataset if year is None else f"{dataset}_{year}"
    restored_dataset = restored.get_dataset(dataset_id)
    assert restored_dataset is not None
    assert restored_dataset.year == year
    expected_variables = variables if year is None else None
    expected_groups = groups if year is None else None
    assert restored_dataset.timeseries_variables == expected_variables
    assert restored_dataset.timeseries_groups == expected_groups

    # Every entry must also remain discoverable by cache invalidation.
    assert cache.clear() == 1
    assert not entries[0].exists()


def test_cache_keys_stay_separate_and_inside_cache_directory(tmp_path):
    cache_dir = tmp_path / "catalog"
    cache = CatalogCache(cache_dir=cache_dir)
    keys = [
        ("eits/resconst", None),
        ("eits/resconst", 2020),
        ("eits%2Fresconst", None),
        ("eits_resconst", None),
        ("../eits/resconst", None),
        ("eits\\resconst:?*\x00", None),
    ]
    for dataset, year in keys:
        catalog = CensusCatalog()
        catalog.add_dataset(CensusCatalogDataset(
            dataset_id=dataset, survey_type=dataset, year=year,
        ))
        cache.put(dataset, year, catalog)

    # Reading the JSON proves that each key produced a real, distinct file.
    entries = list(cache_dir.glob("*.json"))
    assert len(entries) == len(keys)
    for path in entries:
        assert json.loads(path.read_text(encoding="utf-8"))
    reader = CatalogCache(cache_dir=cache_dir)
    for dataset, year in keys:
        restored = reader.get(dataset, year)
        assert restored is not None
        assert list(restored.datasets) == [dataset]
        assert restored.get_dataset(dataset).year == year
    assert len(list(tmp_path.rglob("*.json"))) == len(keys)
    assert cache.clear() == len(keys)


def test_yearless_write_failure_logs_warning(tmp_path, caplog):
    cache = CatalogCache(cache_dir=tmp_path)
    # A directory at the destination causes a real atomic-replace failure.
    path = cache._cache_path("eits/resconst", None)
    path.mkdir(parents=True)

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        cache.put("eits/resconst", None, CensusCatalog())

    assert path.is_dir()
    assert "Failed to cache catalog for eits/resconst/None:" in caplog.text


@pytest.mark.parametrize("entry_state", ["valid", "expired", "corrupt"])
def test_yearless_cache_logging(tmp_path, caplog, entry_state):
    cache = CatalogCache(cache_dir=tmp_path)
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        cache.put("eits/resconst", None, CensusCatalog())
        path = cache._cache_path("eits/resconst", None)
        if entry_state == "expired":
            os.utime(path, (0, 0))
        elif entry_state == "corrupt":
            path.write_text("not json", encoding="utf-8")
        restored = cache.get("eits/resconst", None)

    assert "Cached catalog for eits/resconst/None" in caplog.text
    if entry_state == "valid":
        assert restored is not None
        assert "Cache hit for eits/resconst/None" in caplog.text
    elif entry_state == "expired":
        assert restored is None
        assert not path.exists()
        assert "Cache expired for eits/resconst/None" in caplog.text
    else:
        assert restored is None
        assert "Failed to read cache for eits/resconst/None" in caplog.text


def _populated_cache(tmp_path):
    cache = CatalogCache(cache_dir=tmp_path)
    keys = [("eits/resconst", None), ("eits/resconst", 2020), ("dec/pl", 2020)]
    for dataset, year in keys:
        catalog = CensusCatalog()
        catalog.add_dataset(CensusCatalogDataset(
            dataset_id=dataset, survey_type=dataset, year=year,
        ))
        cache.put(dataset, year, catalog)
    return cache


@pytest.mark.parametrize(("dataset", "year"), [("eits/resconst", None), ("eits/resconst", 2020)])
def test_clear_removes_only_the_named_entry(tmp_path, dataset, year):
    cache = _populated_cache(tmp_path)

    assert cache.clear(dataset, year) == 1

    assert cache.get(dataset, year) is None
    remaining = {("eits/resconst", None), ("eits/resconst", 2020), ("dec/pl", 2020)} - {(dataset, year)}
    for other_dataset, other_year in remaining:
        assert cache.get(other_dataset, other_year) is not None
    assert cache.clear(dataset, year) == 0


@pytest.mark.parametrize("kwargs", [{"dataset": "eits/resconst"}, {"year": 2020}, {"year": None}])
def test_clear_with_a_partial_key_raises_and_removes_nothing(tmp_path, kwargs):
    cache = _populated_cache(tmp_path)

    with pytest.raises(ValueError, match="both dataset and year"):
        cache.clear(**kwargs)

    assert len(list(tmp_path.glob("*.json"))) == 3


def test_clear_with_a_partial_key_raises_even_without_a_cache_directory(tmp_path):
    cache = CatalogCache(cache_dir=tmp_path / "absent")

    with pytest.raises(ValueError, match="both dataset and year"):
        cache.clear("eits/resconst")


def test_clear_without_arguments_still_removes_every_entry(tmp_path):
    cache = _populated_cache(tmp_path)

    assert cache.clear() == 3
    assert list(tmp_path.glob("*.json")) == []
