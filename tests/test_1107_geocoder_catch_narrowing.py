"""Regression for #1107 (post-merge review of #1065, item 2).

The geocoder ``_geocode_single`` methods used ``except Exception``, so a pure
programming error (NameError/AttributeError) raised anywhere in the try body
was silently degraded to an "error" :class:`GeocodingResult` — a real bug read
as a geocoding outage.

The catches are now narrowed to the documented per-row failure modes only,
preserving the #2039 "one bad row is confined, not fatal to the batch"
contract while letting a genuine bug surface:

* Nominatim: ``(OSError, ValueError, TypeError, KeyError)``
* TAMU: ``(OSError, ValueError, TypeError, KeyError, RuntimeError)`` —
  RuntimeError is ``_tamu_request``'s redacted exhausted-retries signal.

``NameError`` and ``AttributeError`` are not subclasses of any of those, so
they propagate.

Each behaviour is pinned both ways (tamper-both-directions): a documented
failure STILL degrades to an error result, and a pure programming error now
PROPAGATES.
"""
from __future__ import annotations

from unittest.mock import patch

import pytest

from siege_utilities.geo.providers.batch_geocoder import AddressInput, MatchQuality
from siege_utilities.geo.providers.nominatim_batch import NominatimBatchGeocoder
from siege_utilities.geo.providers.tamu_batch import TAMUBatchGeocoder

_NOMINATIM = "siege_utilities.geo.providers.nominatim_batch"
_TAMU = "siege_utilities.geo.providers.tamu_batch"


def _addr() -> AddressInput:
    return AddressInput(
        street="1 Main St", city="Springfield", state="IL",
        zipcode="62701", input_id="row1",
    )


# Pure programming errors that must NEVER be mistaken for a geocoding outage.
_PROGRAMMING_ERRORS = [AttributeError, NameError]


# --------------------------------------------------------------------------- #
# Nominatim
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("genuine", [OSError, ValueError, KeyError])
def test_nominatim_documented_failure_still_degrades_to_error_result(genuine):
    g = NominatimBatchGeocoder(rate_limit=0.0)

    def boom(query):
        raise genuine("simulated request/response failure")

    g._nominatim_request = boom
    errors: list[str] = []
    result = g._geocode_single(_addr(), errors)

    assert result.match_quality == MatchQuality.ERROR.value
    assert errors == [f"Nominatim geocode failed for row1: {genuine.__name__}"]


@pytest.mark.parametrize("bug", _PROGRAMMING_ERRORS)
def test_nominatim_programming_error_propagates(bug):
    g = NominatimBatchGeocoder(rate_limit=0.0)

    def boom(query):
        raise bug("a real bug, not a geocoding outage")

    g._nominatim_request = boom
    errors: list[str] = []
    with pytest.raises(bug):
        g._geocode_single(_addr(), errors)
    # The bug was not swallowed into a reported "error" row.
    assert errors == []


# --------------------------------------------------------------------------- #
# TAMU
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("genuine", [RuntimeError, OSError, ValueError, KeyError])
def test_tamu_documented_failure_still_degrades_to_error_result(genuine):
    g = TAMUBatchGeocoder(api_key="test-key", rate_limit=0.0)

    def boom(addr):
        raise genuine("simulated request/response failure")

    g._tamu_request = boom
    errors: list[str] = []
    result = g._geocode_single(_addr(), errors)

    assert result.match_quality == MatchQuality.ERROR.value
    assert errors == [f"TAMU geocode failed for row1: {genuine.__name__}"]


@pytest.mark.parametrize("bug", _PROGRAMMING_ERRORS)
def test_tamu_programming_error_propagates(bug):
    g = TAMUBatchGeocoder(api_key="test-key", rate_limit=0.0)

    def boom(addr):
        raise bug("a real bug, not a geocoding outage")

    g._tamu_request = boom
    errors: list[str] = []
    with pytest.raises(bug):
        g._geocode_single(_addr(), errors)
    assert errors == []


# --------------------------------------------------------------------------- #
# Sibling request methods: retry on transients, propagate pure bugs (#1107).
# Patch urlopen at the module boundary so the whole retry loop is exercised.
# --------------------------------------------------------------------------- #
def test_nominatim_request_retries_transient_then_degrades_to_error_result():
    g = NominatimBatchGeocoder(rate_limit=0.0)
    with patch(f"{_NOMINATIM}.urllib.request.urlopen",
               side_effect=OSError("simulated 503")) as urlopen, \
         patch(f"{_NOMINATIM}.time.sleep") as sleep:
        errors: list[str] = []
        result = g._geocode_single(_addr(), errors)
    # retried across every attempt, slept between them, then confined per-row
    assert urlopen.call_count == g._max_retries + 1
    assert sleep.call_count == g._max_retries
    assert result.match_quality == MatchQuality.ERROR.value
    assert errors == ["Nominatim geocode failed for row1: OSError"]


def test_nominatim_request_programming_error_propagates_without_retry():
    g = NominatimBatchGeocoder(rate_limit=0.0)
    with patch(f"{_NOMINATIM}.urllib.request.urlopen",
               side_effect=NameError("a real bug")) as urlopen, \
         patch(f"{_NOMINATIM}.time.sleep") as sleep, \
         pytest.raises(NameError):
        g._geocode_single(_addr(), [])
    # not retried (bug surfaces on the first attempt), not swallowed
    assert urlopen.call_count == 1
    assert sleep.call_count == 0


def test_tamu_request_retries_transient_then_degrades_to_error_result():
    g = TAMUBatchGeocoder(api_key="test-key", rate_limit=0.0)
    with patch(f"{_TAMU}.urllib.request.urlopen",
               side_effect=OSError("simulated 503")) as urlopen, \
         patch(f"{_TAMU}.time.sleep") as sleep:
        errors: list[str] = []
        result = g._geocode_single(_addr(), errors)
    assert urlopen.call_count == g._max_retries + 1
    assert sleep.call_count == g._max_retries
    # _tamu_request wraps the exhausted-retries failure in a redacted
    # RuntimeError, which _geocode_single confines to a per-row error result.
    assert result.match_quality == MatchQuality.ERROR.value
    assert errors == ["TAMU geocode failed for row1: RuntimeError"]


def test_tamu_request_programming_error_propagates_without_retry():
    g = TAMUBatchGeocoder(api_key="test-key", rate_limit=0.0)
    with patch(f"{_TAMU}.urllib.request.urlopen",
               side_effect=NameError("a real bug")) as urlopen, \
         patch(f"{_TAMU}.time.sleep") as sleep, \
         pytest.raises(NameError):
        g._geocode_single(_addr(), [])
    assert urlopen.call_count == 1
    assert sleep.call_count == 0
