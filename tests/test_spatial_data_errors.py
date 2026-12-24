"""Tests for the SpatialDataError hierarchy in geo.spatial_data (ELE-2420).

See docs/FAILURE_MODES.md CC1. Previously, every HTTP / parse failure in
GovernmentDataSource and OpenStreetMapDataSource was caught and silently
turned into ``return None`` — producing fake "no data" results
indistinguishable from legitimate empty responses.
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from siege_utilities.exceptions import SiegeGeoError

import requests

from siege_utilities.geo.spatial_data import (
    CensusDirectoryDiscovery,
    GovernmentDataSource,
    OpenStreetMapDataSource,
    SpatialDataError,
    _known_tiger_directories_for_year,
)


class TestExceptionHierarchy:
    def test_is_runtime_error(self):
        assert issubclass(SpatialDataError, RuntimeError)


class TestGovernmentDataSource:
    def test_metadata_http_failure_raises(self):
        src = GovernmentDataSource(portal_url="https://example.com")
        with patch(
            "siege_utilities.geo.spatial_data.requests.get",
            side_effect=ConnectionError("network down"),
        ):
            with pytest.raises(SpatialDataError) as exc_info:
                src._get_dataset_metadata("https://example.com/api/x")
        assert isinstance(exc_info.value.__cause__, ConnectionError)

    def test_metadata_http_error_status_raises(self):
        """HTTP 4xx/5xx raises SpatialDataError per writing-code:13
        (single failure-indication mechanism per function).

        Per writing-tests:1 retroactive-fix corollary (v2.3.1): this
        test was previously named test_metadata_http_error_status_returns_none
        and asserted None-on-HTTP-failure as feature. writing-code:13
        ratified at v2.3.1-rc1 collapsed the mixed contract (return None
        for non-2xx, raise for everything else) to a single raise-
        everything-non-success contract. The author's writing-tests:1
        check passed at original-author time because the test was
        designed for the now-banned mixed-contract impl; correctness
        against the implementation did not equal correctness against
        the rule. Rules win on conflict.

        Third instance of the test-codifies-banned-behaviour pattern
        (after PR #478 + PR #484) -- evidence that writing-tests:1's
        corollary discipline transfers across module shapes.
        """
        src = GovernmentDataSource(portal_url="https://example.com")
        fake_response = MagicMock()
        fake_response.ok = False
        fake_response.status_code = 404
        fake_response.text = "Not Found"
        with patch(
            "siege_utilities.geo.spatial_data.requests.get",
            return_value=fake_response,
        ):
            with pytest.raises(SpatialDataError, match="HTTP 404"):
                src._get_dataset_metadata("https://example.com/api/x")

    def test_format_finder_propagates_programming_errors(self):
        """_find_best_format does NOT wrap programming errors as
        SpatialDataError. An earlier version wrapped any Exception from
        the dict-manipulation body into SpatialDataError, which hid
        programming errors (a non-dict metadata, a non-dict resource)
        as if they were data errors. Per writing-code:7 (silent error
        swallowing): programming errors propagate as themselves.
        """
        src = GovernmentDataSource(portal_url="https://example.com")
        # A non-dict metadata is a programming-error shape; .get raises
        # AttributeError. The error should propagate AS the underlying
        # AttributeError, not wrapped.
        with pytest.raises(AttributeError):
            src._find_best_format("not a dict", "geojson")

    def test_format_finder_raises_on_empty_metadata(self):
        """No downloadable resource is a failure, not data.

        _find_best_format is typed `-> str` and documents "Raises
        SpatialDataError if no downloadable resource URL is found" (SU-1,
        writing-code:13). Previously asserted a None return -- the same
        retroactive-fix as test_metadata_http_error_status_raises above.
        """
        src = GovernmentDataSource(portal_url="https://example.com")
        with pytest.raises(SpatialDataError):
            src._find_best_format({}, "geojson")
        with pytest.raises(SpatialDataError):
            src._find_best_format({"resources": []}, "geojson")

    def test_download_dataset_surface_raises(self):
        """download_dataset() wraps helper SpatialDataError cleanly
        (no double-wrap via the outer except Exception)."""
        src = GovernmentDataSource(portal_url="https://example.com")
        with patch.object(
            src,
            "_get_dataset_metadata",
            side_effect=SpatialDataError("helper failed"),
        ):
            with pytest.raises(SpatialDataError, match="helper failed"):
                src.download_dataset("abc")


class TestOpenStreetMapDataSource:
    def test_overpass_network_failure_raises(self):
        src = OpenStreetMapDataSource()
        with patch(
            "siege_utilities.geo.spatial_data.requests.get",
            side_effect=ConnectionError("network down"),
        ):
            with pytest.raises(SpatialDataError) as exc_info:
                src.download_osm_data("node[highway]")
        assert isinstance(exc_info.value.__cause__, ConnectionError)

    def test_overpass_http_error_status_raises(self):
        """A non-2xx Overpass response is a failure, not data.

        download_osm_data is typed `-> GeoDataFrame` and documents "Raises
        SpatialDataError on HTTP or processing failure" (SU-1). Previously
        asserted a None return.
        """
        src = OpenStreetMapDataSource()
        fake_response = MagicMock()
        fake_response.ok = False
        fake_response.status_code = 429
        with patch(
            "siege_utilities.geo.spatial_data.requests.get",
            return_value=fake_response,
        ):
            with pytest.raises(SpatialDataError):
                src.download_osm_data("node[highway]")


class TestKnownTigerDirectories:
    """Unit tests for the static 429-fallback directory list."""

    def test_core_dirs_present_for_all_years(self):
        for year in [2010, 2015, 2018, 2020, 2022, 2024]:
            dirs = _known_tiger_directories_for_year(year)
            for expected in ["BG", "CD", "COUNTY", "SLDL", "SLDU", "STATE", "TRACT"]:
                assert expected in dirs, f"{expected} missing for year {year}"

    def test_zcta_dir_name_changes_at_2020_vintage(self):
        # ZCTA5 is present in 2010 but absent from the 2011 annual release.
        assert "ZCTA5" in _known_tiger_directories_for_year(2010)
        assert "ZCTA5" not in _known_tiger_directories_for_year(2011)
        assert "ZCTA520" not in _known_tiger_directories_for_year(2011)
        # 2012-2019: legacy directory + filename suffix (zcta510).
        assert "ZCTA5" in _known_tiger_directories_for_year(2012)
        assert "ZCTA5" in _known_tiger_directories_for_year(2019)
        assert "ZCTA520" not in _known_tiger_directories_for_year(2019)
        # 2020: transition year — both directories are published.
        dirs_2020 = _known_tiger_directories_for_year(2020)
        assert "ZCTA5" in dirs_2020
        assert "ZCTA520" in dirs_2020
        # 2021+: only the 2020-vintage directory.
        assert "ZCTA5" not in _known_tiger_directories_for_year(2024)
        assert "ZCTA520" in _known_tiger_directories_for_year(2024)

    def test_2020_decennial_extras(self):
        dirs = _known_tiger_directories_for_year(2020)
        assert "TABBLOCK20" in dirs
        assert "VTD20" not in dirs

    def test_2010_decennial_extras(self):
        dirs = _known_tiger_directories_for_year(2010)
        assert "TABBLOCK" in dirs
        assert "VTD" in dirs

    def test_uac_dir_tracks_decennial_vintage(self):
        # The directory does not always match the vintage suffix.
        assert "UA" in _known_tiger_directories_for_year(2010)
        assert "UAC" in _known_tiger_directories_for_year(2015)
        # 2020-2021 transitional unsuffixed UAC.
        assert "UAC" in _known_tiger_directories_for_year(2020)
        assert "UAC" in _known_tiger_directories_for_year(2021)
        # UAC20 starts in 2024; 2022 and 2023 still use UAC.
        assert "UAC" in _known_tiger_directories_for_year(2022)
        assert "UAC20" in _known_tiger_directories_for_year(2024)
        # No suffix mixing.
        assert "UAC10" not in _known_tiger_directories_for_year(2022)
        assert "UAC20" not in _known_tiger_directories_for_year(2015)

    def test_expanded_layer_coverage(self):
        """The conservative baseline should cover ~30+ layers, not just ~10."""
        dirs = _known_tiger_directories_for_year(2022)
        # Sample of layers a downstream user is plausibly going to ask for
        # via a directory listing fallback.
        for layer in [
            "PUMA", "AIANNH", "ANRC", "CSA", "METDIV", "NECTA",
            "PRIMARYROADS", "PRISECROADS", "ROADS", "RAILS",
            "ELSD", "SCSD", "UNSD",
            "EDGES", "FACES", "POINTLM", "LINEARWATER", "AREAWATER",
            "TBG", "TTRACT", "COUSUB", "ADDRFEAT",
        ]:
            assert layer in dirs, f"{layer} missing from 2022 fallback list"
        # Not TIGER directory names (#1464): the county-subdivision directory
        # is COUSUB, and SDELM/SDSEC/SDUNI do not exist.
        for bogus in ["COUNTYSUB", "SDELM", "SDSEC", "SDUNI"]:
            assert bogus not in dirs, f"{bogus} is not a TIGER directory"
        # Sanity floor: at least 30 layers in the modern era.
        assert len(dirs) >= 30, f"only {len(dirs)} layers in 2022 fallback"

    def test_returns_sorted_list(self):
        dirs = _known_tiger_directories_for_year(2022)
        assert dirs == sorted(dirs)


class TestCensusDirectoryDiscovery429Fallback:
    """get_year_directory_contents() must return the static fallback on 429."""

    def _make_429_error(self) -> requests.exceptions.HTTPError:
        resp = MagicMock()
        resp.status_code = 429
        return requests.exceptions.HTTPError(response=resp)

    def test_returns_fallback_on_429(self):
        discovery = CensusDirectoryDiscovery()
        with patch(
            "siege_utilities.geo.spatial_data.requests.get",
            side_effect=self._make_429_error(),
        ):
            result = discovery.get_year_directory_contents(2020)
        assert "CD" in result
        assert "BG" in result
        assert "SLDL" in result
        assert "SLDU" in result

    def test_fallback_is_cached(self):
        discovery = CensusDirectoryDiscovery()
        with patch(
            "siege_utilities.geo.spatial_data.requests.get",
            side_effect=self._make_429_error(),
        ) as mock_get:
            first = discovery.get_year_directory_contents(2018)
            second = discovery.get_year_directory_contents(2018)
            assert first == second
            assert mock_get.call_count == 1, "second call must hit the cache, not the network"

    def test_429_fallback_only_for_skip_strategy(self):
        """Callers with on_error='raise' must still receive the error.

        The discovery wraps the underlying ``requests.HTTPError`` in the
        library's typed ``SiegeGeoError`` (consistent provider failure mode),
        preserving the original via ``raise ... from``; ``on_error='raise'``
        propagates that typed error rather than swallowing to an empty list.
        """
        discovery = CensusDirectoryDiscovery()
        with patch(
            "siege_utilities.geo.spatial_data.requests.get",
            side_effect=self._make_429_error(),
        ):
            with pytest.raises(SiegeGeoError, match="Failed to get contents"):
                discovery.get_year_directory_contents(2020, on_error="raise")

    def test_non_429_http_error_still_returns_empty(self):
        discovery = CensusDirectoryDiscovery()
        resp = MagicMock()
        resp.status_code = 503
        with patch(
            "siege_utilities.geo.spatial_data.requests.get",
            side_effect=requests.exceptions.HTTPError(response=resp),
        ):
            result = discovery.get_year_directory_contents(2020, on_error="skip")
        assert result == []


class TestCensusDirectoryDiscoveryValidateUrl:
    """validate_download_url() must pass through on 429 (rate-limit ≠ file absent)."""

    def test_429_returns_true(self):
        """A 429 response means rate-limited, not missing — validation should pass."""
        discovery = CensusDirectoryDiscovery()
        fake_response = MagicMock()
        fake_response.status_code = 429
        with patch(
            "siege_utilities.geo.spatial_data.requests.get",
            return_value=fake_response,
        ):
            result = discovery.validate_download_url("https://www2.census.gov/geo/tiger/TIGER2020/CD/tl_2020_us_cd116.zip")
        assert result is True

    def test_404_raises(self):
        """A genuine 404 must still raise BoundaryUrlValidationError."""
        from siege_utilities.geo.spatial_data import BoundaryUrlValidationError
        discovery = CensusDirectoryDiscovery()
        fake_response = MagicMock()
        fake_response.status_code = 404
        with patch(
            "siege_utilities.geo.spatial_data.requests.get",
            return_value=fake_response,
        ):
            with pytest.raises(BoundaryUrlValidationError):
                discovery.validate_download_url("https://www2.census.gov/geo/tiger/TIGER2020/CD/tl_2020_us_cd116.zip")


class TestCensusUrlConstruction:
    """URL construction edge cases: filename abbreviations and per-state CD 2022+."""

    def _make_discovery(self, available_types: dict) -> CensusDirectoryDiscovery:
        d = CensusDirectoryDiscovery()
        d.discover_boundary_types = MagicMock(return_value=available_types)
        return d

    def test_block_group_uses_bg_abbreviation(self):
        """Census filenames use 'bg' not 'block_group' — URL must reflect that."""
        discovery = self._make_discovery({"block_group": "BG"})
        url = discovery.construct_download_url(2020, "block_group", state_fips="01")
        assert "block_group" not in url
        assert url.endswith("tl_2020_01_bg.zip")

    def test_cd_2022_uses_per_state_url(self):
        """Census dropped the national CD file for 2022+; per-state URL must be used."""
        discovery = self._make_discovery({"cd": "CD"})
        url = discovery.construct_download_url(2022, "cd", state_fips="01", congress_number=118)
        assert "_us_" not in url
        assert url.endswith("tl_2022_01_cd118.zip")

    def test_cd_pre_2022_uses_national_url(self):
        """Before 2022, CD is a single national file."""
        discovery = self._make_discovery({"cd": "CD"})
        url = discovery.construct_download_url(2020, "cd", congress_number=116)
        assert "_us_" in url
        assert url.endswith("tl_2020_us_cd116.zip")
