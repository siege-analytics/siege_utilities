"""The geocode cache is scoped by country codes and server (#1553)."""

import json
import sqlite3

import pytest

import siege_utilities.geo.geocoding as geocoding
from siege_utilities.geo.geocoding import SpatiaLiteCache, _address_hash

COORDS_BY_COUNTRY = {"us": (39.8, -89.6), "ca": (45.5, -73.6)}


@pytest.fixture
def cache(tmp_path):
    c = SpatiaLiteCache(db_path=str(tmp_path / "scope_cache.db"))
    yield c
    c.close()


@pytest.fixture
def fetches(monkeypatch):
    """Stub Nominatim: the answer depends on the country codes and server."""
    calls = []

    def fake(address, country_codes=None, server_url=None, **kwargs):
        calls.append((country_codes, server_url))
        lat, lon = COORDS_BY_COUNTRY.get(str(country_codes or "us").lower()[:2], (10.0, 10.0))
        if server_url:
            lat += 1.0
        return json.dumps({"nominatim_lat": lat, "nominatim_lng": lon})

    monkeypatch.setattr(geocoding, "use_nominatim_geocoder", fake)
    return calls


def test_same_address_with_two_country_codes_fetches_twice(cache, fetches):
    """The issue's probe: 'ca' must not be served the 'us' result."""
    us = cache.get_geocode_or_fetch("Springfield", country_codes="us")
    ca = cache.get_geocode_or_fetch("Springfield", country_codes="ca")

    assert fetches == [("us", None), ("ca", None)]
    assert (us["latitude"], ca["latitude"]) == (39.8, 45.5)

    # Each scope is now cached on its own.
    assert cache.get_geocode_or_fetch("Springfield", country_codes="us")["latitude"] == 39.8
    assert cache.get_geocode_or_fetch("Springfield", country_codes="ca")["latitude"] == 45.5
    assert len(fetches) == 2


def test_same_address_from_two_servers_fetches_twice(cache, fetches):
    public = cache.get_geocode_or_fetch("Windsor", country_codes="us")
    private = cache.get_geocode_or_fetch(
        "Windsor", country_codes="us", server_url="http://nominatim.internal:8080")

    assert len(fetches) == 2
    assert public["latitude"] != private["latitude"]
    assert private["server"] == "nominatim.internal:8080"
    assert public["server"] is None


def test_server_url_scheme_and_trailing_slash_do_not_split_the_cache(cache, fetches):
    cache.get_geocode_or_fetch("Windsor", server_url="https://Nominatim.Internal/")
    cache.get_geocode_or_fetch("Windsor", server_url="http://nominatim.internal")

    assert len(fetches) == 1


@pytest.mark.parametrize("codes", ["US,ca", "ca us", ["ca", "US"], ("us", "ca")])
def test_country_codes_are_normalized(cache, codes):
    cache.put_geocode("Windsor", 42.3, -83.0, country_codes="ca,us")

    hit = cache.get_geocode("Windsor", country_codes=codes)

    assert hit is not None and hit["country_codes"] == "ca,us"


def test_scoped_and_unscoped_entries_do_not_answer_each_other(cache):
    cache.put_geocode("Windsor", 41.85, -72.64)  # no scope, as before #1553

    assert cache.get_geocode("Windsor")["latitude"] == 41.85
    assert cache.get_geocode("Windsor", country_codes="ca") is None
    assert cache.get_geocode("Windsor", server_url="http://other") is None

    cache.put_geocode("Windsor", 42.3, -83.0, country_codes="ca")
    assert cache.get_geocode("Windsor")["latitude"] == 41.85
    assert cache.get_geocode("Windsor", country_codes="ca")["latitude"] == 42.3
    assert cache.stats()["geocodes"] == 2


def test_unscoped_key_is_unchanged(cache):
    assert cache.put_geocode("123 Main St", 40.0, -89.0) == _address_hash("123 Main St")


def test_cache_file_from_before_scope_columns_is_migrated(tmp_path):
    db_path = tmp_path / "old_cache.db"
    conn = sqlite3.connect(db_path, timeout=30)
    conn.execute("""
        CREATE TABLE geocode_cache (
            address_hash TEXT PRIMARY KEY,
            address_raw TEXT NOT NULL,
            latitude REAL NOT NULL,
            longitude REAL NOT NULL,
            point_wkt TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'nominatim',
            raw_response TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
    """)
    conn.execute(
        "INSERT INTO geocode_cache (address_hash, address_raw, latitude, longitude, point_wkt) "
        "VALUES (?, ?, ?, ?, ?)",
        (_address_hash("Old Row"), "Old Row", 40.0, -89.0, "POINT(-89.0 40.0)"),
    )
    conn.commit()
    conn.close()

    cache = SpatiaLiteCache(db_path=str(db_path))
    try:
        old = cache.get_geocode("Old Row")
        assert old["latitude"] == 40.0
        assert old["country_codes"] is None and old["server"] is None
        cache.put_geocode("New Row", 41.0, -88.0, country_codes="us")
        assert cache.get_geocode("New Row", country_codes="us")["country_codes"] == "us"
    finally:
        cache.close()
