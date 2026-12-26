"""Behavioral tests for CensusAPIClient cache-backend dispatch (#2538).

Replaces the prior signature / ``hasattr`` / ``inspect.getsource`` checks —
which stayed green even if ``_get_from_cache`` / ``_save_to_cache`` routed to
the wrong backend — with assertions on the real dispatch OUTCOME:

- the parquet backend writes and reads back a real ``.parquet`` file on disk;
- the ``cache_backend`` selection routes to exactly one backend and never
  touches the other;
- ``cache_ttl`` actually governs parquet expiry;
- the default backend behaves as parquet (proved by a round-trip, not a
  signature default).

The real Django cache set/get round-trip is covered by
``test_census_cache_django_roundtrip.py``; the django-dispatch test here uses a
spy backend so it runs even where Django is not installed.
"""
from __future__ import annotations

import os
import time

import pandas as pd
import pytest

from siege_utilities.geo.census_api_client import CensusAPIClient


@pytest.fixture
def df():
    return pd.DataFrame(
        {"GEOID": ["06037", "06059"], "B01001_001E": [10000000, 3200000]}
    )


class TestParquetBackendRoundTrip:
    def test_default_backend_is_parquet_and_round_trips_a_file(self, df, tmp_path):
        # No cache_backend passed: the default must BEHAVE as parquet — a real
        # .parquet file is written and read back unchanged (not merely a
        # signature default of "parquet").
        client = CensusAPIClient(cache_dir=tmp_path)
        assert client.cache_backend == "parquet"

        client._save_to_cache("k1", df)
        assert (tmp_path / "k1.parquet").exists()
        pd.testing.assert_frame_equal(client._get_from_cache("k1"), df)

    def test_parquet_dispatch_writes_file_and_never_touches_django(
        self, df, tmp_path, monkeypatch
    ):
        client = CensusAPIClient(cache_backend="parquet", cache_dir=tmp_path)

        def boom(*_a, **_k):
            raise AssertionError("django backend must not run for a parquet client")

        monkeypatch.setattr(client._api, "_django_cache_set", boom)
        monkeypatch.setattr(client._api, "_django_cache_get", boom)

        client._save_to_cache("k", df)
        assert (tmp_path / "k.parquet").exists()            # routed to parquet
        pd.testing.assert_frame_equal(client._get_from_cache("k"), df)

    def test_parquet_get_respects_cache_ttl_expiry(self, df, tmp_path):
        client = CensusAPIClient(
            cache_backend="parquet", cache_dir=tmp_path, cache_ttl=1
        )
        client._save_to_cache("k", df)
        cache_file = tmp_path / "k.parquet"
        assert cache_file.exists()

        # Backdate the file past the TTL: get must treat it as expired (None)
        # and drop the stale entry rather than silently returning it.
        old = time.time() - 3600
        os.utime(cache_file, (old, old))
        assert client._get_from_cache("k") is None
        assert not cache_file.exists()

    def test_parquet_cache_miss_returns_none(self, tmp_path):
        client = CensusAPIClient(cache_backend="parquet", cache_dir=tmp_path)
        assert client._get_from_cache("absent") is None


class TestDjangoDispatchRouting:
    """Routing for cache_backend='django' verified with a spy backend so it
    runs without Django installed; the real Django cache effect is covered by
    test_census_cache_django_roundtrip.py."""

    def test_django_backend_routes_to_django_and_not_parquet(
        self, df, tmp_path, monkeypatch
    ):
        client = CensusAPIClient(cache_backend="django", cache_dir=tmp_path)

        store: dict[str, pd.DataFrame] = {}
        monkeypatch.setattr(
            client._api, "_django_cache_set", lambda k, d: store.__setitem__(k, d)
        )
        monkeypatch.setattr(client._api, "_django_cache_get", lambda k: store.get(k))

        def no_parquet(*_a, **_k):
            raise AssertionError("parquet backend must not run for a django client")

        monkeypatch.setattr(client._api, "_parquet_cache_set", no_parquet)
        monkeypatch.setattr(client._api, "_parquet_cache_get", no_parquet)

        client._save_to_cache("k", df)
        assert "k" in store                                 # routed to django
        assert list(tmp_path.glob("*.parquet")) == []       # parquet untouched
        pd.testing.assert_frame_equal(client._get_from_cache("k"), df)
