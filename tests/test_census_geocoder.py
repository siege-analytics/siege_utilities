"""Tests for siege_utilities.geo.providers.census_geocoder module."""

import csv

import pytest
from unittest.mock import patch, MagicMock

from siege_utilities.geo.providers.census_geocoder import (
    CensusGeocodeError,
    CensusGeocodeResult,
    CensusVintage,
    _safe_float,
    geocode_batch,
    geocode_batch_chunked,
    geocode_single,
    select_vintage_for_cycle,
)


# --- CensusVintage ---


class TestCensusVintage:
    def test_enum_values(self):
        assert CensusVintage.CENSUS_2010.value == "Public_AR_Census2020|Census2010_Census2020"
        assert CensusVintage.CENSUS_2020.value == "Public_AR_Census2020|Census2020_Census2020"
        assert CensusVintage.CURRENT.value == "Public_AR_Current|Current_Current"

    def test_benchmark_property(self):
        assert CensusVintage.CENSUS_2010.benchmark == "Public_AR_Census2020"
        assert CensusVintage.CENSUS_2020.benchmark == "Public_AR_Census2020"
        assert CensusVintage.CURRENT.benchmark == "Public_AR_Current"

    def test_vintage_property(self):
        assert CensusVintage.CENSUS_2010.vintage == "Census2010_Census2020"
        assert CensusVintage.CENSUS_2020.vintage == "Census2020_Census2020"
        assert CensusVintage.CURRENT.vintage == "Current_Current"

    def test_is_string_enum(self):
        assert isinstance(CensusVintage.CURRENT, str)


# --- select_vintage_for_cycle ---


class TestSelectVintageForCycle:
    """Regressions for #1498 (writing-tests:1 retroactive-fix corollary).

    The old test_current_cycle and test_census_2020_era assertions encoded
    the decade-off bug: 2012-2020 cycles require 2010 geography.
    """

    @pytest.mark.parametrize("year", [2022, 2024, 2026])
    def test_2022_onward_preserves_current_vintage(self, year):
        assert select_vintage_for_cycle(year) == CensusVintage.CURRENT

    @pytest.mark.parametrize("year", [2012, 2014, 2016, 2018, 2019, 2020, 2021])
    def test_2010_geography_before_2022_redistricting(self, year):
        assert select_vintage_for_cycle(year) == CensusVintage.CENSUS_2010

    @pytest.mark.parametrize("year", [1970, 1980, 2000, 2008, 2010, 2011])
    def test_pre_2012_fallback_to_earliest_available_geography(self, year):
        assert select_vintage_for_cycle(year) == CensusVintage.CENSUS_2010


def test_doctests_and_module_docstring_agree_with_the_mapping():
    """Guard the documentation half of #1498 in CI.

    CI runs no doctests (no --doctest-modules), so a stale docstring or
    doctest can drift from the corrected mapping without any check failing.
    This runs the module's doctests and asserts the pre-fix example line is
    gone, so the documentation regression is caught here.
    """
    import doctest

    from siege_utilities.geo.providers import census_geocoder

    result = doctest.testmod(census_geocoder, verbose=False)
    assert result.failed == 0 and result.attempted >= 6
    assert (
        "select_vintage_for_cycle(2018)  # -> CensusVintage.CENSUS_2020"
        not in census_geocoder.__doc__
    )


# --- CensusGeocodeResult ---


class TestCensusGeocodeResult:
    def test_default_is_unmatched(self):
        r = CensusGeocodeResult()
        assert not r.matched
        assert r.match_type == "No_Match"

    def test_geoid_construction(self):
        r = CensusGeocodeResult(
            matched=True,
            state_fips="48",
            county_fips="453",
            tract="001234",
            block="5678",
        )
        assert r.state_geoid == "48"
        assert r.county_geoid == "48453"
        assert r.tract_geoid == "48453001234"
        assert r.block_geoid == "484530012345678"
        assert r.block_group_geoid == "484530012345"

    def test_empty_geoids_when_missing(self):
        r = CensusGeocodeResult()
        assert r.state_geoid == ""
        assert r.county_geoid == ""
        assert r.tract_geoid == ""
        assert r.block_geoid == ""
        assert r.block_group_geoid == ""

    def test_partial_geoids(self):
        r = CensusGeocodeResult(state_fips="48", county_fips="453")
        assert r.state_geoid == "48"
        assert r.county_geoid == "48453"
        assert r.tract_geoid == ""
        assert r.block_geoid == ""

    def test_geoids_require_every_prefix_component_present(self):
        """A GEOID must be emitted ONLY when every component up to its level is
        present; a missing component yields "" — never a truncated/wrong GEOID.
        This pins the ``and`` chains in county/tract/block_geoid (a mutant that
        turns an ``and`` into ``or`` would emit a short, wrong FIPS code, e.g.
        "48" as a county GEOID or "48453001234" as a block GEOID)."""
        # state present, county missing -> no county (or deeper) GEOID
        state_only = CensusGeocodeResult(state_fips="48")
        assert state_only.county_geoid == ""
        assert state_only.tract_geoid == ""
        assert state_only.block_geoid == ""

        # state+county+tract present, block missing -> no block GEOID
        no_block = CensusGeocodeResult(
            state_fips="48", county_fips="453", tract="001234",
        )
        assert no_block.tract_geoid == "48453001234"
        assert no_block.block_geoid == ""

        # state+county+block present, tract missing -> still no block GEOID
        no_tract = CensusGeocodeResult(
            state_fips="48", county_fips="453", block="5678",
        )
        assert no_tract.tract_geoid == ""
        assert no_tract.block_geoid == ""


# --- geocode_single (mocked) ---


class TestGeocodeSingle:
    @patch("siege_utilities.geo.providers.census_geocoder._get_geocoder")
    def test_successful_match(self, mock_get_geocoder):
        """Mock data mirrors censusgeocode v0.5+ return: ``onelineaddress``
        returns a list-like ``AddressResult`` of match dicts, not a nested
        ``{"result": {"addressMatches": [...]}}`` structure."""
        mock_cg = MagicMock()
        # censusgeocode returns an AddressResult (list-like) of match dicts
        mock_cg.onelineaddress.return_value = [
            {
                "matchedAddress": "1600 PENNSYLVANIA AVE NW, WASHINGTON, DC, 20500",
                "coordinates": {"x": -77.0365, "y": 38.8977},
                "geographies": {
                    "2020 Census Blocks": [{
                        "STATE": "11",
                        "COUNTY": "001",
                        "TRACT": "006202",
                        "BLOCK": "1031",
                    }]
                },
                "tigerLine": {"side": "L", "tigerLineId": "12345"},
            }
        ]
        mock_get_geocoder.return_value = mock_cg

        result = geocode_single(
            "1600 Pennsylvania Ave NW", "Washington", "DC", "20500"
        )

        assert result.matched
        assert result.lat == pytest.approx(38.8977)
        assert result.lon == pytest.approx(-77.0365)
        assert result.state_fips == "11"
        assert result.county_fips == "001"
        assert result.tract == "006202"
        assert result.block == "1031"
        assert result.state_geoid == "11"
        assert result.county_geoid == "11001"
        assert result.tract_geoid == "11001006202"

    @patch("siege_utilities.geo.providers.census_geocoder._get_geocoder")
    def test_no_match(self, mock_get_geocoder):
        mock_cg = MagicMock()
        # censusgeocode returns an empty list-like result for no match
        mock_cg.onelineaddress.return_value = []
        mock_get_geocoder.return_value = mock_cg

        result = geocode_single("123 Fake St", "Nowhere", "XX", "00000")
        assert not result.matched
        assert result.input_address == "123 Fake St, Nowhere, XX 00000"

    @patch("siege_utilities.geo.providers.census_geocoder._get_geocoder")
    def test_api_error_raises_census_geocode_error(self, mock_get_geocoder):
        """API failure now raises CensusGeocodeError instead of faking an
        unmatched result — see ELE-2420 FAILURE_MODES.md CC1."""
        mock_cg = MagicMock()
        mock_cg.onelineaddress.side_effect = Exception("API timeout")
        mock_get_geocoder.return_value = mock_cg

        with pytest.raises(CensusGeocodeError):
            geocode_single("1600 Pennsylvania Ave", "Washington", "DC", "20500")


# --- geocode_batch (mocked) ---


class TestGeocodeBatch:
    def test_empty_input(self):
        assert geocode_batch([]) == []

    def test_exceeds_max_raises(self):
        with pytest.raises(ValueError, match="max 10,000"):
            geocode_batch([{"id": str(i)} for i in range(10_001)])

    @patch("siege_utilities.geo.providers.census_geocoder._get_geocoder")
    def test_batch_results(self, mock_get_geocoder):
        """Mock data mirrors censusgeocode v0.5+ return format: ``match``
        is a boolean, the matched address is ``parsed``, and lat/lon are
        already floats after the library's own parsing step."""
        mock_cg = MagicMock()
        response_rows = [
            {
                "id": "1",
                "match": True,
                "matchtype": "Exact",
                "address": "1600 Pennsylvania Ave, Washington, DC 20500",
                "parsed": "1600 PENNSYLVANIA AVE NW, WASHINGTON, DC, 20500",
                "lat": 38.8977,
                "lon": -77.0365,
                "statefp": "11",
                "countyfp": "001",
                "tract": "006202",
                "block": "1031",
                "tigerlineid": "12345",
                "side": "L",
            },
            {
                "id": "2",
                "match": False,
                "matchtype": None,
                "address": "123 Fake St, Nowhere, XX 00000",
                "parsed": None,
                "tigerlineid": None,
                "side": None,
                "statefp": None,
                "countyfp": None,
                "tract": None,
                "block": None,
                "lat": None,
                "lon": None,
            },
        ]

        def respond(path, **kwargs):
            with open(path, newline="") as stream:
                submitted = list(csv.reader(stream))
            return [dict(response_rows[i], id=row[0]) for i, row in enumerate(submitted)]

        mock_cg.addressbatch.side_effect = respond
        mock_get_geocoder.return_value = mock_cg

        addresses = [
            {"id": "1", "street": "1600 Pennsylvania Ave", "city": "Washington", "state": "DC", "zipcode": "20500"},
            {"id": "2", "street": "123 Fake St", "city": "Nowhere", "state": "XX", "zipcode": "00000"},
        ]
        results = geocode_batch(addresses)

        assert len(results) == 2
        assert results[0].matched
        assert results[0].state_fips == "11"
        assert results[0].matched_address == "1600 PENNSYLVANIA AVE NW, WASHINGTON, DC, 20500"
        assert results[0].lat == pytest.approx(38.8977)
        assert not results[1].matched


# --- geocode_batch_chunked ---


class TestGeocodeBatchChunked:
    @patch("siege_utilities.geo.providers.census_geocoder.geocode_batch")
    def test_chunks_correctly(self, mock_batch):
        mock_batch.return_value = [CensusGeocodeResult(input_id="0")]

        addresses = [{"id": str(i), "street": "x"} for i in range(25_000)]
        geocode_batch_chunked(addresses, chunk_size=10_000)

        assert mock_batch.call_count == 3
        assert len(mock_batch.call_args_list[0][0][0]) == 10_000
        assert len(mock_batch.call_args_list[1][0][0]) == 10_000
        assert len(mock_batch.call_args_list[2][0][0]) == 5_000


# --- _safe_float ---


class TestSafeFloat:
    def test_valid_float(self):
        assert _safe_float("38.8977") == pytest.approx(38.8977)

    def test_none(self):
        assert _safe_float(None) is None

    def test_empty_string(self):
        assert _safe_float("") is None

    def test_non_numeric(self):
        assert _safe_float("abc") is None
