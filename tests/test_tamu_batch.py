"""Tests for TAMU batch geocoder backend (SU#625)."""

from __future__ import annotations

import json
import time
from types import SimpleNamespace
from unittest.mock import patch, MagicMock

import pytest

from siege_utilities.geo.providers.batch_geocoder import MatchQuality
from siege_utilities.geo.providers.tamu_batch import (
    DEFAULT_RATE_LIMIT,
    ENV_API_KEY,
    TAMUBatchGeocoder,
)

# Replace only this module's own ``time`` binding instead of patching
# "...tamu_batch.time.sleep": the dotted target resolves to the shared ``time``
# module and fakes ``sleep`` for every module and thread in the process
# (#1917). ``_geocode_batch`` still needs real ``monotonic`` for its rate-limit
# bookkeeping, so delegate that to the real clock and no-op sleep.
_NO_SLEEP_TIME = SimpleNamespace(sleep=lambda *args, **kwargs: None, monotonic=time.monotonic)


def _tamu_response(
    lat="41.8781",
    lon="-87.6298",
    matched_address="123 MAIN ST, CHICAGO, IL 60601",
    match_type="Exact",
    state_fips="17",
    county_fips="031",
    tract="010100",
    block="1001",
):
    """Build a mock TAMU JSON response."""
    return {
        "OutputGeocodes": [
            {
                "OutputGeocode": {
                    "Latitude": lat,
                    "Longitude": lon,
                    "MatchedAddress": matched_address,
                    "MatchType": match_type,
                },
                "CensusValues": [
                    {
                        "CensusValue1": {
                            "CensusStateFips": state_fips,
                            "CensusCountyFips": county_fips,
                            "CensusTract": tract,
                            "CensusBlock": block,
                        }
                    }
                ],
            }
        ]
    }


def _mock_urlopen(response_data):
    """Create a mock urlopen context manager returning given JSON data."""
    mock_resp = MagicMock()
    mock_resp.read.return_value = json.dumps(response_data).encode()
    mock_resp.__enter__ = lambda s: s
    mock_resp.__exit__ = MagicMock(return_value=False)
    return mock_resp


class TestTAMUBatchGeocoderConfig:
    def test_backend_name(self):
        g = TAMUBatchGeocoder(api_key="test-key")
        assert g.backend_name == "tamu"

    def test_is_available_with_key(self):
        g = TAMUBatchGeocoder(api_key="test-key")
        assert g.is_available()

    def test_not_available_without_key(self):
        g = TAMUBatchGeocoder(api_key="")
        assert not g.is_available()

    @patch.dict("os.environ", {ENV_API_KEY: "env-key"})
    def test_api_key_from_env(self):
        g = TAMUBatchGeocoder()
        assert g._api_key == "env-key"
        assert g.is_available()

    def test_explicit_key_overrides_env(self):
        g = TAMUBatchGeocoder(api_key="explicit")
        assert g._api_key == "explicit"

    def test_default_rate_limit(self):
        g = TAMUBatchGeocoder(api_key="k")
        assert g._rate_limit == DEFAULT_RATE_LIMIT

    def test_custom_rate_limit(self):
        g = TAMUBatchGeocoder(api_key="k", rate_limit=1.0)
        assert g._rate_limit == 1.0

    def test_default_census_year(self):
        g = TAMUBatchGeocoder(api_key="k")
        assert g._census_year == "2020"

    def test_custom_census_year(self):
        g = TAMUBatchGeocoder(api_key="k", census_year="2010")
        assert g._census_year == "2010"


class TestTAMUBatchGeocoderGeocode:
    def test_empty_input(self):
        g = TAMUBatchGeocoder(api_key="k")
        result = g.geocode([])
        assert result.total == 0

    def test_no_api_key_returns_error(self):
        g = TAMUBatchGeocoder(api_key="")
        result = g.geocode(["123 Main St"])
        assert len(result.errors) == 1
        assert "API key" in result.errors[0]

    @patch("siege_utilities.geo.providers.tamu_batch.time", _NO_SLEEP_TIME)
    @patch.object(TAMUBatchGeocoder, "_tamu_request")
    def test_single_match(self, mock_request):
        mock_request.return_value = GeocodingResult(
            input_address="123 Main St, Chicago, IL",
            input_id="0",
            matched_address="123 MAIN ST",
            lat=41.8781,
            lon=-87.6298,
            match_quality=MatchQuality.EXACT.value,
            state_geoid="17",
            county_geoid="17031",
            tract_geoid="17031010100",
            block_geoid="170310101001001",
            backend="tamu",
        )
        g = TAMUBatchGeocoder(api_key="k", rate_limit=0.0)
        result = g.geocode(["123 Main St, Chicago, IL"])

        assert result.total == 1
        assert result.results[0].matched
        assert result.results[0].lat == 41.8781
        assert result.results[0].backend == "tamu"
        assert result.results[0].block_geoid == "170310101001001"

    @patch("siege_utilities.geo.providers.tamu_batch.time", _NO_SLEEP_TIME)
    @patch.object(TAMUBatchGeocoder, "_tamu_request")
    def test_no_match(self, mock_request):
        mock_request.return_value = None
        g = TAMUBatchGeocoder(api_key="k", rate_limit=0.0)
        result = g.geocode(["fake address"])

        assert result.total == 1
        assert not result.results[0].matched

    @patch("siege_utilities.geo.providers.tamu_batch.time", _NO_SLEEP_TIME)
    @patch.object(TAMUBatchGeocoder, "_tamu_request")
    def test_multiple_results(self, mock_request):
        gr_match = GeocodingResult(
            input_address="a", input_id="0",
            lat=41.0, lon=-87.0,
            match_quality=MatchQuality.EXACT.value, backend="tamu",
        )
        mock_request.side_effect = [gr_match, None, gr_match]
        g = TAMUBatchGeocoder(api_key="k", rate_limit=0.0)
        result = g.geocode(["a", "b", "c"])

        assert result.total == 3
        assert result.matched_count == 2

    @patch("siege_utilities.geo.providers.tamu_batch.time", _NO_SLEEP_TIME)
    @patch.object(TAMUBatchGeocoder, "_tamu_request")
    def test_handles_exception(self, mock_request):
        # A real transient request failure; a bare Exception would now be
        # treated as a programming error and propagate, not degrade (#1107).
        mock_request.side_effect = OSError("API error")
        g = TAMUBatchGeocoder(api_key="k", rate_limit=0.0)
        result = g.geocode(["123 Main St"])

        assert result.total == 1
        assert not result.results[0].matched
        assert result.results[0].match_quality == MatchQuality.ERROR.value
        assert len(result.errors) == 1

    @patch("siege_utilities.geo.providers.tamu_batch.time", _NO_SLEEP_TIME)
    @patch.object(TAMUBatchGeocoder, "_tamu_request")
    def test_empty_query_returns_no_match(self, mock_request):
        g = TAMUBatchGeocoder(api_key="k", rate_limit=0.0)
        result = g.geocode([{"street": "", "city": "", "state": "", "zipcode": ""}])
        assert result.total == 1
        assert not result.results[0].matched
        mock_request.assert_not_called()


# Need to import GeocodingResult for test construction
from siege_utilities.geo.providers.batch_geocoder import GeocodingResult


class TestTAMUParseResponse:
    """Tests for the TAMU response parser."""

    def _make_geocoder(self):
        return TAMUBatchGeocoder(api_key="test-key", rate_limit=0.0)

    def _make_addr(self):
        from siege_utilities.geo.providers.batch_geocoder import AddressInput
        return AddressInput(
            street="123 Main St", city="Chicago", state="IL",
            zipcode="60601", input_id="test-1",
        )

    def test_exact_match(self):
        g = self._make_geocoder()
        addr = self._make_addr()
        data = _tamu_response(match_type="Exact")
        result = g._parse_response(data, addr)

        assert result is not None
        assert result.lat == 41.8781
        assert result.lon == -87.6298
        assert result.match_quality == MatchQuality.EXACT.value
        assert result.state_geoid == "17"
        assert result.county_geoid == "17031"
        assert result.tract_geoid == "17031010100"
        assert result.block_geoid == "170310101001001"

    def test_interpolated_match(self):
        g = self._make_geocoder()
        addr = self._make_addr()
        data = _tamu_response(match_type="Interpolated")
        result = g._parse_response(data, addr)

        assert result is not None
        assert result.match_quality == MatchQuality.INTERPOLATED.value

    def test_approximate_match(self):
        g = self._make_geocoder()
        addr = self._make_addr()
        data = _tamu_response(match_type="Approximate")
        result = g._parse_response(data, addr)

        assert result is not None
        assert result.match_quality == MatchQuality.APPROXIMATE.value

    def test_nearexact_maps_to_exact(self):
        g = self._make_geocoder()
        addr = self._make_addr()
        data = _tamu_response(match_type="NearExact")
        result = g._parse_response(data, addr)

        assert result is not None
        assert result.match_quality == MatchQuality.EXACT.value

    def test_empty_geocodes(self):
        g = self._make_geocoder()
        addr = self._make_addr()
        result = g._parse_response({"OutputGeocodes": []}, addr)
        assert result is None

    def test_missing_lat_lon(self):
        g = self._make_geocoder()
        addr = self._make_addr()
        data = _tamu_response(lat="", lon="")
        result = g._parse_response(data, addr)
        assert result is None

    def test_zero_lat_lon_treated_as_no_match(self):
        g = self._make_geocoder()
        addr = self._make_addr()
        data = _tamu_response(lat="0.0", lon="0.0")
        result = g._parse_response(data, addr)
        assert result is None

    @pytest.mark.parametrize("lat,lon", [
        ("-5.0", "0.0"),   # on the prime meridian, south of equator
        ("5.0", "0.0"),    # on the prime meridian, north of equator
        ("0.0", "-5.0"),   # on the equator, west of prime meridian
        ("0.0", "5.0"),    # on the equator, east of prime meridian
    ])
    def test_single_zero_coordinate_is_not_null_island(self, lat, lon):
        """Only the exact (0,0) null-island sentinel is rejected; a coordinate
        with ONE zero component (a real point on the equator or the prime
        meridian) is a valid hit and must be kept. Pins the null-island guard
        to ``lat == 0 AND lon == 0`` (not <=/>=/or, which would wrongly discard
        valid equator/meridian geocodes)."""
        g = self._make_geocoder()
        addr = self._make_addr()
        data = _tamu_response(lat=lat, lon=lon)
        result = g._parse_response(data, addr)
        assert result is not None
        assert result.lat == float(lat)
        assert result.lon == float(lon)

    def test_no_census_values(self):
        g = self._make_geocoder()
        addr = self._make_addr()
        data = _tamu_response()
        data["OutputGeocodes"][0]["CensusValues"] = []
        result = g._parse_response(data, addr)

        assert result is not None
        assert result.lat == 41.8781
        assert result.state_geoid == ""
        assert result.block_geoid == ""

    def test_partial_geoid_hierarchy(self):
        g = self._make_geocoder()
        addr = self._make_addr()
        data = _tamu_response(tract="", block="")
        result = g._parse_response(data, addr)

        assert result is not None
        assert result.state_geoid == "17"
        assert result.county_geoid == "17031"
        assert result.tract_geoid == ""
        assert result.block_geoid == ""

    def test_preserves_input_id(self):
        g = self._make_geocoder()
        addr = self._make_addr()
        data = _tamu_response()
        result = g._parse_response(data, addr)
        assert result.input_id == "test-1"

    def test_matched_address_preserved(self):
        g = self._make_geocoder()
        addr = self._make_addr()
        data = _tamu_response(matched_address="123 MAIN ST, CHICAGO IL")
        result = g._parse_response(data, addr)
        assert result.matched_address == "123 MAIN ST, CHICAGO IL"


class TestTAMURequest:
    """Tests for the low-level _tamu_request method."""

    @patch("siege_utilities.geo.providers.tamu_batch.urllib.request.urlopen")
    def test_successful_request(self, mock_urlopen):
        mock_urlopen.return_value = _mock_urlopen(_tamu_response())
        g = TAMUBatchGeocoder(api_key="test-key", rate_limit=0.0)
        from siege_utilities.geo.providers.batch_geocoder import AddressInput
        addr = AddressInput(
            street="123 Main St", city="Chicago", state="IL",
            zipcode="60601", input_id="0",
        )
        result = g._tamu_request(addr)
        assert result is not None
        assert result.lat == 41.8781

    @patch("siege_utilities.geo.providers.tamu_batch.time", _NO_SLEEP_TIME)
    @patch("siege_utilities.geo.providers.tamu_batch.urllib.request.urlopen")
    def test_retries_on_failure(self, mock_urlopen):
        mock_urlopen.side_effect = [
            OSError("timeout"),  # real transient: retried, then succeeds (#1107)
            _mock_urlopen(_tamu_response()),
        ]
        g = TAMUBatchGeocoder(api_key="test-key", rate_limit=0.0, max_retries=2)
        from siege_utilities.geo.providers.batch_geocoder import AddressInput
        addr = AddressInput(
            street="123 Main St", city="Chicago", state="IL",
            zipcode="60601", input_id="0",
        )
        result = g._tamu_request(addr)
        assert result is not None
        assert mock_urlopen.call_count == 2

    @patch("siege_utilities.geo.providers.tamu_batch.time", _NO_SLEEP_TIME)
    @patch("siege_utilities.geo.providers.tamu_batch.urllib.request.urlopen")
    def test_raises_after_max_retries(self, mock_urlopen):
        mock_urlopen.side_effect = OSError("persistent failure")
        g = TAMUBatchGeocoder(api_key="test-key", rate_limit=0.0, max_retries=1)
        from siege_utilities.geo.providers.batch_geocoder import AddressInput
        addr = AddressInput(
            street="123 Main St", city="Chicago", state="IL",
            zipcode="60601", input_id="0",
        )
        # _tamu_request wraps the exhausted-retries failure in a redacted
        # RuntimeError (#2039); the original message is preserved in it.
        with pytest.raises(RuntimeError, match="persistent failure"):
            g._tamu_request(addr)
        assert mock_urlopen.call_count == 2


class TestTAMUErrorClassification:
    """#2039: distinct messages for auth (401), rate limiting (429) and timeouts."""

    def _geocoder(self):
        return TAMUBatchGeocoder(api_key="test-key", rate_limit=0.0, max_retries=0)

    def _addr(self):
        from siege_utilities.geo.providers.batch_geocoder import AddressInput
        return AddressInput(street="123 Main St", city="Chicago", state="IL",
                            zipcode="60601", input_id="0")

    @patch("siege_utilities.geo.providers.tamu_batch.time", _NO_SLEEP_TIME)
    @patch("siege_utilities.geo.providers.tamu_batch.urllib.request.urlopen")
    def test_http_401_reports_authentication(self, mock_urlopen):
        import urllib.error
        mock_urlopen.side_effect = urllib.error.HTTPError(
            "https://tamu/x", 401, "Unauthorized", {}, None)
        with pytest.raises(RuntimeError, match="authentication failed .HTTP 401."):
            self._geocoder()._tamu_request(self._addr())

    @patch("siege_utilities.geo.providers.tamu_batch.time", _NO_SLEEP_TIME)
    @patch("siege_utilities.geo.providers.tamu_batch.urllib.request.urlopen")
    def test_http_429_reports_rate_limit(self, mock_urlopen):
        import urllib.error
        mock_urlopen.side_effect = urllib.error.HTTPError(
            "https://tamu/x", 429, "Too Many Requests", {}, None)
        with pytest.raises(RuntimeError, match="rate limited .HTTP 429."):
            self._geocoder()._tamu_request(self._addr())

    @patch("siege_utilities.geo.providers.tamu_batch.time", _NO_SLEEP_TIME)
    @patch("siege_utilities.geo.providers.tamu_batch.urllib.request.urlopen")
    def test_socket_timeout_reports_timeout(self, mock_urlopen):
        import socket
        # Message deliberately does NOT contain "timed out", so the assertion
        # pins the classifier's prefix, not the echoed exception text.
        mock_urlopen.side_effect = socket.timeout("_s_")
        with pytest.raises(RuntimeError, match="TAMU request timed out"):
            self._geocoder()._tamu_request(self._addr())

    @patch("siege_utilities.geo.providers.tamu_batch.time", _NO_SLEEP_TIME)
    @patch("siege_utilities.geo.providers.tamu_batch.urllib.request.urlopen")
    def test_urlerror_timeout_reason_reports_timeout(self, mock_urlopen):
        import socket
        import urllib.error
        mock_urlopen.side_effect = urllib.error.URLError(socket.timeout("_s_"))
        with pytest.raises(RuntimeError, match="TAMU request timed out"):
            self._geocoder()._tamu_request(self._addr())

    @patch("siege_utilities.geo.providers.tamu_batch.time", _NO_SLEEP_TIME)
    @patch("siege_utilities.geo.providers.tamu_batch.urllib.request.urlopen")
    def test_generic_failure_distinct_from_the_above(self, mock_urlopen):
        mock_urlopen.side_effect = ValueError("boom")
        with pytest.raises(RuntimeError, match="TAMU request failed: boom"):
            self._geocoder()._tamu_request(self._addr())
