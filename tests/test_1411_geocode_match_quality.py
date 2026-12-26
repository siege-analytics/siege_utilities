"""Geocoder match quality must describe what was matched (#1411).

Each test drives the provider through ``urllib.request.urlopen`` with a
recorded-shape response (or a transport failure), so the request, retry and
parse paths all run.
"""

from __future__ import annotations

import json
import time
import urllib.error
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from siege_utilities.geo.providers.batch_geocoder import (
    AddressInput,
    BatchGeocoder,
    BatchGeocodingResult,
    GeocodingResult,
    MatchQuality,
)
from siege_utilities.geo.providers.composite_geocoder import CompositeBatchGeocoder
from siege_utilities.geo.providers.nominatim_batch import NominatimBatchGeocoder
from siege_utilities.geo.providers.tamu_batch import TAMUBatchGeocoder

NOMINATIM_URLOPEN = "siege_utilities.geo.providers.nominatim_batch.urllib.request.urlopen"
# Patch each batch module's OWN ``time`` binding, not the shared
# ``time.sleep`` (#1917): the dotted "...time.sleep" target fakes sleep on the
# shared ``time`` module for every thread in the process. ``_geocode_batch``
# still needs real ``monotonic`` for rate-limit bookkeeping, so delegate it.
NOMINATIM_TIME = "siege_utilities.geo.providers.nominatim_batch.time"
TAMU_URLOPEN = "siege_utilities.geo.providers.tamu_batch.urllib.request.urlopen"
TAMU_TIME = "siege_utilities.geo.providers.tamu_batch.time"
_NO_SLEEP_TIME = SimpleNamespace(sleep=lambda *args, **kwargs: None, monotonic=time.monotonic)


def _addr(input_id: str = "row-1") -> AddressInput:
    return AddressInput(
        street="123 Main St", city="Chicago", state="IL",
        zipcode="60601", input_id=input_id,
    )


def _http_response(body) -> MagicMock:
    response = MagicMock()
    response.read.return_value = json.dumps(body).encode("utf-8")
    response.__enter__ = lambda self: self
    response.__exit__ = MagicMock(return_value=False)
    return response


def _tamu_body(*, tract: str = "010100", block: str = "1001") -> dict:
    """TAMU v4.01 JSON shape with census output, as parsed by the backend."""
    return {
        "OutputGeocodes": [
            {
                "OutputGeocode": {
                    "Latitude": "41.8781",
                    "Longitude": "-87.6298",
                    "MatchedAddress": "123 MAIN ST, CHICAGO, IL 60601",
                    "MatchType": "Exact",
                },
                "CensusValues": [
                    {
                        "CensusValue1": {
                            "CensusStateFips": "17",
                            "CensusCountyFips": "031",
                            "CensusTract": tract,
                            "CensusBlock": block,
                        }
                    }
                ],
            }
        ]
    }


# ---------------------------------------------------------------------------
# Transport failures are errors, not "address does not exist"
# ---------------------------------------------------------------------------


@patch(NOMINATIM_TIME, _NO_SLEEP_TIME)
@patch(NOMINATIM_URLOPEN)
def test_nominatim_transport_failure_is_error_not_no_match(mock_urlopen):
    mock_urlopen.side_effect = urllib.error.URLError("connection refused")
    geocoder = NominatimBatchGeocoder(rate_limit=0.0, max_retries=1)

    result = geocoder.geocode([_addr()])

    assert mock_urlopen.call_count == 2
    row = result.results[0]
    assert row.match_quality == MatchQuality.ERROR.value
    assert not row.matched
    assert row.input_id == "row-1"
    assert any("row-1" in message for message in result.errors)


@patch(NOMINATIM_TIME, _NO_SLEEP_TIME)
@patch(NOMINATIM_URLOPEN)
def test_nominatim_unparseable_response_is_error(mock_urlopen):
    mock_urlopen.return_value = _http_response([{"display_name": "no coordinates"}])
    geocoder = NominatimBatchGeocoder(rate_limit=0.0, max_retries=0)

    result = geocoder.geocode([_addr()])

    assert result.results[0].match_quality == MatchQuality.ERROR.value
    assert result.errors


@patch(NOMINATIM_URLOPEN)
def test_nominatim_empty_response_stays_no_match(mock_urlopen):
    mock_urlopen.return_value = _http_response([])
    geocoder = NominatimBatchGeocoder(rate_limit=0.0)

    result = geocoder.geocode([_addr()])

    assert result.results[0].match_quality == MatchQuality.NO_MATCH.value
    assert result.errors == []


@patch(TAMU_TIME, _NO_SLEEP_TIME)
@patch(TAMU_URLOPEN)
def test_tamu_transport_failure_is_error_not_no_match(mock_urlopen):
    mock_urlopen.side_effect = urllib.error.URLError("connection refused")
    geocoder = TAMUBatchGeocoder(api_key="test-key", rate_limit=0.0, max_retries=1)

    result = geocoder.geocode([_addr()])

    assert mock_urlopen.call_count == 2
    row = result.results[0]
    assert row.match_quality == MatchQuality.ERROR.value
    assert not row.matched
    assert any("row-1" in message for message in result.errors)
    assert all("test-key" not in message for message in result.errors)


@patch(TAMU_URLOPEN)
def test_tamu_empty_response_stays_no_match(mock_urlopen):
    mock_urlopen.return_value = _http_response({"OutputGeocodes": []})
    geocoder = TAMUBatchGeocoder(api_key="test-key", rate_limit=0.0)

    result = geocoder.geocode([_addr()])

    assert result.results[0].match_quality == MatchQuality.NO_MATCH.value
    assert result.errors == []


class _NoMatchBackend(BatchGeocoder):
    @property
    def backend_name(self) -> str:
        return "no-match"

    def geocode(self, addresses) -> BatchGeocodingResult:
        return BatchGeocodingResult(
            results=[
                GeocodingResult(input_id=a.input_id, input_address=a.one_line)
                for a in addresses
            ],
            backend=self.backend_name,
        )


@patch(NOMINATIM_TIME, _NO_SLEEP_TIME)
@patch(NOMINATIM_URLOPEN)
def test_composite_keeps_provider_error_visible_and_retryable(mock_urlopen):
    mock_urlopen.side_effect = urllib.error.URLError("connection refused")
    composite = CompositeBatchGeocoder(
        [NominatimBatchGeocoder(rate_limit=0.0, max_retries=0), _NoMatchBackend()],
    )

    result = composite.geocode([_addr()])

    # The outage is not reported as "address does not exist".
    assert result.results[0].match_quality == MatchQuality.ERROR.value
    assert result.errors


# ---------------------------------------------------------------------------
# Nominatim quality comes from what was matched (format=jsonv2)
# ---------------------------------------------------------------------------


def _osm_hit(*, rank, category, place_type, osm_type="node"):
    hit = {
        "lat": "30.2672", "lon": "-97.7431", "category": category,
        "type": place_type, "osm_type": osm_type,
        "display_name": "fixture",
    }
    if rank is not None:
        hit["place_rank"] = rank
    return hit


NOMINATIM_ROWS = [
    # (id, hit, expected quality)
    ("building", _osm_hit(rank=30, category="building", place_type="yes", osm_type="way"),
     MatchQuality.EXACT.value),
    ("address-point", _osm_hit(rank=30, category="place", place_type="house", osm_type="node"),
     MatchQuality.EXACT.value),
    ("interpolated-house", _osm_hit(rank=30, category="place", place_type="house", osm_type="way"),
     MatchQuality.INTERPOLATED.value),
    ("poi", _osm_hit(rank=30, category="amenity", place_type="cafe", osm_type="node"),
     MatchQuality.APPROXIMATE.value),
    ("interpolation-without-number",
     _osm_hit(rank=30, category="place", place_type="houses", osm_type="way"),
     MatchQuality.APPROXIMATE.value),
    ("rank-28", _osm_hit(rank=28, category="place", place_type="house", osm_type="way"),
     MatchQuality.INTERPOLATED.value),
    ("major-street", _osm_hit(rank=26, category="highway", place_type="primary", osm_type="way"),
     MatchQuality.APPROXIMATE.value),
    ("minor-street", _osm_hit(rank=27, category="highway", place_type="residential", osm_type="way"),
     MatchQuality.APPROXIMATE.value),
    ("postcode", _osm_hit(rank=21, category="place", place_type="postcode", osm_type=None),
     MatchQuality.CENTROID.value),
    ("city", _osm_hit(rank=16, category="boundary", place_type="administrative", osm_type="relation"),
     MatchQuality.CENTROID.value),
    ("no-rank", _osm_hit(rank=None, category="place", place_type="house"),
     MatchQuality.CENTROID.value),
    ("non-integer-rank", _osm_hit(rank="thirty", category="building", place_type="yes"),
     MatchQuality.CENTROID.value),
    ("string-rank", _osm_hit(rank="30", category="building", place_type="yes"),
     MatchQuality.EXACT.value),
]


@pytest.mark.parametrize(("hit", "expected"), [(h, q) for _, h, q in NOMINATIM_ROWS],
                         ids=[row_id for row_id, _, _ in NOMINATIM_ROWS])
@patch(NOMINATIM_URLOPEN)
def test_nominatim_quality_follows_the_matched_object(mock_urlopen, hit, expected):
    mock_urlopen.return_value = _http_response([hit])
    geocoder = NominatimBatchGeocoder(rate_limit=0.0)

    result = geocoder.geocode([_addr()])

    assert result.results[0].match_quality == expected
    assert "format=jsonv2" in mock_urlopen.call_args[0][0].full_url


class _ExactBackend(BatchGeocoder):
    @property
    def backend_name(self) -> str:
        return "exact-fixture"

    def geocode(self, addresses) -> BatchGeocodingResult:
        return BatchGeocodingResult(
            results=[
                GeocodingResult(input_id=a.input_id, input_address=a.one_line,
                                lat=30.0, lon=-97.0,
                                match_quality=MatchQuality.EXACT.value,
                                backend=self.backend_name)
                for a in addresses
            ],
            backend=self.backend_name,
        )


@patch(NOMINATIM_URLOPEN)
def test_city_centroid_no_longer_blocks_a_better_provider(mock_urlopen):
    # The #1411 falsifier's input: "Austin, TX" matches a city boundary.
    mock_urlopen.return_value = _http_response([
        _osm_hit(rank=16, category="boundary", place_type="administrative", osm_type="relation"),
    ])
    composite = CompositeBatchGeocoder(
        [NominatimBatchGeocoder(rate_limit=0.0), _ExactBackend()],
    )

    result = composite.geocode(["Austin, TX"])

    assert result.results[0].backend == "exact-fixture"
    assert result.results[0].match_quality == MatchQuality.EXACT.value


# ---------------------------------------------------------------------------
# Census points are interpolated along address ranges, never EXACT
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("census_type", "expected"),
    [
        ("Exact", MatchQuality.INTERPOLATED.value),
        ("Non_Exact", MatchQuality.APPROXIMATE.value),
        ("Matched", MatchQuality.INTERPOLATED.value),
        ("No_Match", MatchQuality.NO_MATCH.value),
        ("Error", MatchQuality.ERROR.value),
    ],
)
def test_census_match_types_map_to_quality(census_type, expected):
    from siege_utilities.geo.providers.census_batch import _census_result_to_geocoding_result
    from siege_utilities.geo.providers.census_geocoder import CensusGeocodeResult

    row = CensusGeocodeResult(
        matched=census_type in {"Exact", "Non_Exact", "Matched"},
        lat=38.8977, lon=-77.0365, match_type=census_type, input_id="row-1",
    )

    assert _census_result_to_geocoding_result(row).match_quality == expected


@patch("siege_utilities.geo.providers.census_geocoder._get_geocoder")
def test_census_single_lookup_does_not_claim_exact(mock_get_geocoder):
    from siege_utilities.geo.providers.census_geocoder import geocode_single

    # One-line response shape: tigerLine, coordinates, addressComponents and
    # matchedAddress (plus geographies for returntype="geographies"); no
    # match-type field.
    geocoder = MagicMock()
    geocoder.onelineaddress.return_value = [
        {
            "tigerLine": {"side": "L", "tigerLineId": "76225813"},
            "coordinates": {"x": -77.0365, "y": 38.8977},
            "addressComponents": {"zip": "20500", "streetName": "PENNSYLVANIA"},
            "matchedAddress": "1600 PENNSYLVANIA AVE NW, WASHINGTON, DC, 20500",
            "geographies": {
                "2020 Census Blocks": [
                    {"STATE": "11", "COUNTY": "001", "TRACT": "006202", "BLOCK": "1031"},
                ],
            },
        }
    ]
    mock_get_geocoder.return_value = geocoder

    result = geocode_single("1600 Pennsylvania Ave NW", "Washington", "DC", "20500")

    assert result.matched
    assert result.match_type == "Matched"


# ---------------------------------------------------------------------------
# TAMU tract and block GEOIDs are validated
# ---------------------------------------------------------------------------


@patch(TAMU_URLOPEN)
def test_tamu_valid_geoids_are_kept(mock_urlopen):
    mock_urlopen.return_value = _http_response(_tamu_body())
    geocoder = TAMUBatchGeocoder(api_key="test-key", rate_limit=0.0)

    result = geocoder.geocode([_addr()])

    row = result.results[0]
    assert row.tract_geoid == "17031010100"
    assert row.block_geoid == "170310101001001"
    assert result.errors == []


@pytest.mark.parametrize(
    "tract",
    ["10100", "0101000", "01A100", " 10100"],
    ids=["short", "long", "non-digit", "padded"],
)
@patch(TAMU_URLOPEN)
def test_tamu_malformed_tract_is_not_returned_as_geoid(mock_urlopen, tract):
    mock_urlopen.return_value = _http_response(_tamu_body(tract=tract))
    geocoder = TAMUBatchGeocoder(api_key="test-key", rate_limit=0.0)

    result = geocoder.geocode([_addr()])

    row = result.results[0]
    assert row.tract_geoid == ""
    assert row.block_geoid == ""
    # The point and the coarser GEOIDs are still valid.
    assert row.lat == pytest.approx(41.8781)
    assert row.state_geoid == "17"
    assert row.county_geoid == "17031"
    assert any("row-1" in message and "tract" in message for message in result.errors)


@pytest.mark.parametrize("block", ["101", "10011", "10A1"], ids=["short", "long", "non-digit"])
@patch(TAMU_URLOPEN)
def test_tamu_malformed_block_is_not_returned_as_geoid(mock_urlopen, block):
    mock_urlopen.return_value = _http_response(_tamu_body(block=block))
    geocoder = TAMUBatchGeocoder(api_key="test-key", rate_limit=0.0)

    result = geocoder.geocode([_addr()])

    row = result.results[0]
    assert row.tract_geoid == "17031010100"
    assert row.block_geoid == ""
    assert any("row-1" in message and "block" in message for message in result.errors)
