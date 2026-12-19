"""The crosswalk parquet cache verifies an integrity checksum on read (#2021).

Without a checksum a damaged cache file that still parses was returned as valid
data, silently corrupting every downstream reallocation. Each cache write now
stores a SHA-256 sidecar; a read with a mismatched or absent sidecar is treated
as a miss, so the caller re-downloads and the file is rewritten.
"""
import logging

import pandas as pd
import pytest

pytest.importorskip("pyarrow")

from siege_utilities.geo.crosswalk.crosswalk_client import (
    CrosswalkClient,
    _cache_checksum_path,
    _file_sha256,
)

LOGGER = "siege_utilities.geo.crosswalk.crosswalk_client"


def _df():
    return pd.DataFrame(
        {"source_geoid": ["06001"], "target_geoid": ["06002"], "area_weight": [1.0]}
    )


def test_roundtrip_writes_and_verifies_checksum(tmp_path):
    client = CrosswalkClient(cache_dir=tmp_path)
    cf = tmp_path / "cw.parquet"
    client._save_to_cache(_df(), cf)

    sidecar = _cache_checksum_path(cf)
    assert sidecar.exists()
    assert sidecar.read_text(encoding="utf-8").strip() == _file_sha256(cf)

    loaded = client._load_from_cache(cf)
    assert loaded is not None
    assert loaded["source_geoid"].tolist() == ["06001"]


def test_silent_corruption_that_still_parses_is_a_miss(tmp_path, caplog):
    client = CrosswalkClient(cache_dir=tmp_path)
    cf = tmp_path / "cw.parquet"
    client._save_to_cache(_df(), cf)

    # Replace the parquet bytes with DIFFERENT, still-valid parquet data while
    # leaving the original sidecar: the "parses fine but altered" case #2021 is
    # about. The checksum no longer matches.
    altered = pd.DataFrame(
        {"source_geoid": ["EVIL"], "target_geoid": ["EVIL"], "area_weight": [9.9]}
    )
    altered.to_parquet(cf, index=False)

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        result = client._load_from_cache(cf)

    assert result is None  # altered data is NOT returned
    assert any("integrity check" in r.getMessage() for r in caplog.records)


def test_legacy_file_without_sidecar_is_a_miss(tmp_path, caplog):
    client = CrosswalkClient(cache_dir=tmp_path)
    cf = tmp_path / "cw.parquet"
    _df().to_parquet(cf, index=False)  # no sidecar, as written before #2021
    assert not _cache_checksum_path(cf).exists()

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        result = client._load_from_cache(cf)

    assert result is None
    assert any("no integrity sidecar" in r.getMessage() for r in caplog.records)


def test_get_crosswalk_rejects_altered_cache_and_redownloads(tmp_path, monkeypatch, caplog):
    client = CrosswalkClient(cache_dir=tmp_path)
    good = pd.DataFrame({"source_geoid": ["06001"], "target_geoid": ["06002"]})
    calls = {"n": 0}

    def fake_download(source_year, target_year, geography_level):
        calls["n"] += 1
        return good.copy()

    monkeypatch.setattr(client, "_download_crosswalk", fake_download)

    # First call downloads and caches the parquet plus its sidecar.
    client.get_crosswalk(2010, 2020, "tract")
    assert calls["n"] == 1
    cf = tmp_path / "crosswalk_2010_2020_tract.parquet"
    assert cf.exists() and _cache_checksum_path(cf).exists()

    # Silently corrupt the cached parquet (altered but valid), stale sidecar.
    pd.DataFrame({"source_geoid": ["EVIL"], "target_geoid": ["EVIL"]}).to_parquet(
        cf, index=False
    )

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        df2 = client.get_crosswalk(2010, 2020, "tract")

    # The mismatch forced a re-download; the altered data was never returned.
    assert calls["n"] == 2
    assert "EVIL" not in df2["source_geoid"].tolist()
    assert df2["source_geoid"].tolist() == ["06001"]
    # The cache was rewritten with a fresh, matching sidecar.
    assert _cache_checksum_path(cf).read_text(encoding="utf-8").strip() == _file_sha256(cf)
