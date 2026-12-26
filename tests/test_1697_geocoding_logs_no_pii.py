"""Geocoding must not log the address or its coordinates (#1697).

Each test geocodes a sentinel address with the provider stubbed, captures
every log record at DEBUG and above, and checks that no record contains the
address, a recognisable part of it, or the coordinates.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from geopy.exc import GeocoderTimedOut

from siege_utilities.geo import geocoding
from siege_utilities.geo.geocoding import (
    GeocodingError,
    geocode_addresses_with_nominatim,
    use_nominatim_geocoder,
)

SENTINEL = "742 Evergreen Terrace, Springfield, IL 62704"
SENTINEL_PARTS = ("742 Evergreen", "Evergreen Terrace", "62704")
LAT, LON = 39.781721, -89.650148
COORD_TEXT = ("39.7817", "-89.6501")


def _assert_no_pii(caplog):
    assert caplog.records, "expected the geocoder to log something"
    for record in caplog.records:
        message = record.getMessage()
        for part in SENTINEL_PARTS + COORD_TEXT:
            assert part not in message, (record.levelname, message)


def _nominatim_returning(result=None, side_effect=None):
    geocoder = MagicMock()
    geocoder.geocode.return_value = result
    if side_effect is not None:
        geocoder.geocode.side_effect = side_effect
    return MagicMock(return_value=geocoder)


def _hit():
    hit = MagicMock()
    hit.raw = {"display_name": SENTINEL, "lat": str(LAT), "lon": str(LON)}
    hit.latitude = LAT
    hit.longitude = LON
    return hit


@pytest.fixture(autouse=True)
def _no_sleep():
    # Replace the module's own ``time`` binding, not ``geocoding.time.sleep``
    # (the shared ``time`` module) (#1917). geocoding.py uses ``time`` only for
    # ``sleep``.
    with patch.object(geocoding, "time", SimpleNamespace(sleep=lambda *_a, **_k: None)):
        yield


def test_successful_nominatim_geocode_logs_no_address_or_coordinates(caplog):
    with patch.object(geocoding, "Nominatim", _nominatim_returning(_hit())), \
            caplog.at_level(logging.DEBUG):
        result = use_nominatim_geocoder(SENTINEL, server_url="http://nominatim.test")

    assert result is not None and str(LAT) in result  # the result still carries it
    _assert_no_pii(caplog)


def test_nominatim_no_match_logs_no_address(caplog):
    with patch.object(geocoding, "Nominatim", _nominatim_returning(None)), \
            caplog.at_level(logging.DEBUG):
        assert use_nominatim_geocoder(SENTINEL, server_url="http://nominatim.test") is None

    _assert_no_pii(caplog)
    assert any(r.levelno >= logging.WARNING for r in caplog.records)


def test_nominatim_failure_logs_no_address_even_from_exception_text(caplog):
    # geopy's exception text can carry the request URL, and so the address.
    failure = GeocoderTimedOut(f"timed out: /search?q={SENTINEL}")
    with patch.object(geocoding, "Nominatim", _nominatim_returning(side_effect=failure)), \
            caplog.at_level(logging.DEBUG), pytest.raises(GeocodingError):
        use_nominatim_geocoder(SENTINEL, max_retries=2, server_url="http://nominatim.test")

    _assert_no_pii(caplog)
    assert any("GeocoderTimedOut" in r.getMessage() for r in caplog.records)


def test_unexpected_nominatim_error_logs_no_address(caplog):
    failure = RuntimeError(f"bad response for {SENTINEL}")
    with patch.object(geocoding, "Nominatim", _nominatim_returning(side_effect=failure)), \
            caplog.at_level(logging.DEBUG), pytest.raises(GeocodingError):
        use_nominatim_geocoder(SENTINEL, server_url="http://nominatim.test")

    _assert_no_pii(caplog)


def test_batch_failure_logs_position_not_address(caplog):
    # GeocodingError messages name the address; the batch log must not.
    failure = GeocodingError(f"Nominatim geocoding failed for {SENTINEL!r} after 3 attempts")
    with patch.object(geocoding, "get_coordinates", side_effect=["ok", failure]), \
            caplog.at_level(logging.DEBUG):
        results = geocode_addresses_with_nominatim(["first", SENTINEL])

    assert [r["lat"] for r in results][1] is None
    _assert_no_pii(caplog)
    assert any("position 1" in r.getMessage() and "GeocodingError" in r.getMessage()
               for r in caplog.records)


@pytest.mark.parametrize("matched", [True, False], ids=["match", "no-match"])
def test_census_single_lookup_logs_no_address(caplog, matched):
    from siege_utilities.geo.providers import census_geocoder

    response = [{
        "matchedAddress": SENTINEL.upper(),
        "coordinates": {"x": LON, "y": LAT},
        "geographies": {"2020 Census Blocks": [
            {"STATE": "17", "COUNTY": "167", "TRACT": "001100", "BLOCK": "1001"},
        ]},
        "tigerLine": {"side": "L", "tigerLineId": "1"},
    }] if matched else []
    geocoder = MagicMock()
    geocoder.onelineaddress.return_value = response
    with patch.object(census_geocoder, "_get_geocoder", return_value=geocoder), \
            caplog.at_level(logging.DEBUG):
        result = census_geocoder.geocode_single(
            "742 Evergreen Terrace", "Springfield", "IL", "62704")

    assert result.matched is matched
    _assert_no_pii(caplog)
