"""
Comprehensive unit tests for enhanced Census utilities.

Tests the dynamic discovery system, data source functionality, and all new features.
"""

import pytest
import sys
import os
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

# Patch only spatial_data's own ``time`` binding; a bare @patch('time.sleep')
# fakes ``sleep`` on the shared ``time`` module for the whole process and every
# thread (#1917). spatial_data.py also calls ``time.time()`` for cache
# bookkeeping, so delegate that to the real clock and no-op only ``sleep``.
_NO_SLEEP_TIME = SimpleNamespace(sleep=lambda *args, **kwargs: None, time=time.time)

# Add the project root to the path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from siege_utilities.geo.spatial_data import (
    CensusDirectoryDiscovery,
    CensusDataSource,
    SpatialDataSource,
    BoundaryConfigurationError,
    YEAR_TO_CONGRESS,
)


class TestCensusDirectoryDiscovery:
    """Test the Census directory discovery functionality."""
    
    def setup_method(self):
        """Set up test fixtures."""
        self.discovery = CensusDirectoryDiscovery()
        self.mock_html_content = """
        <html>
            <body>
                <a href="TIGER1990/">TIGER1990</a>
                <a href="TIGER2000/">TIGER2000</a>
                <a href="TIGER2010/">TIGER2010</a>
                <a href="TIGER2020/">TIGER2020</a>
                <a href="TIGER2024/">TIGER2024</a>
                <a href="GENZ2010/">GENZ2010</a>
                <a href="GENZ2020/">GENZ2020</a>
                <a href="TGRGDB13/">TGRGDB13</a>
                <a href="TGRGDB24/">TGRGDB24</a>
                <a href="TGRGPKG24/">TGRGPKG24</a>
                <a href="TGRGPKG25/">TGRGPKG25</a>
                <a href="other_dir/">other_dir</a>
            </body>
        </html>
        """
    
    @patch('requests.get')
    def test_get_available_years_success(self, mock_get):
        """Test successful year discovery."""
        mock_response = Mock()
        mock_response.content = self.mock_html_content.encode()
        mock_response.raise_for_status.return_value = None
        mock_get.return_value = mock_response
        
        years = self.discovery.get_available_years()
        
        assert 1990 in years
        assert 2000 in years
        assert 2010 in years
        assert 2020 in years
        assert 2024 in years
        assert 2013 in years  # TGRGDB13 -> 2013
        assert 2024 in years  # TGRGDB24 -> 2024
        assert 2024 in years  # TGRGPKG24 -> 2024
        assert 2025 in years  # TGRGPKG25 -> 2025
        assert len(years) > 0
        assert years == sorted(years)  # Should be sorted
    
    @patch('requests.get')
    def test_get_available_years_ssl_error_then_success(self, mock_get):
        """Test SSL error followed by successful fallback."""
        # First call fails with SSL error
        from requests.exceptions import SSLError
        ssl_error = SSLError("SSL error")
        
        # Second call succeeds
        success_response = Mock()
        success_response.content = self.mock_html_content.encode()
        success_response.raise_for_status.return_value = None
        
        mock_get.side_effect = [ssl_error, success_response]
        
        years = self.discovery.get_available_years()
        
        # Should get years from successful fallback
        assert 1990 in years
        assert 2020 in years
        assert len(years) > 0
    
    @patch('requests.get')
    def test_get_available_years_ssl_fallback(self, mock_get):
        """Test SSL fallback when discovery fails."""
        # First call fails with SSL error
        from requests.exceptions import SSLError
        ssl_error = SSLError("SSL error")
        
        # Second call succeeds
        success_response = Mock()
        success_response.content = self.mock_html_content.encode()
        success_response.raise_for_status.return_value = None
        
        mock_get.side_effect = [ssl_error, success_response]
        
        years = self.discovery.get_available_years()
        
        # Should get years from successful fallback
        assert 1990 in years
        assert 2020 in years
        assert len(years) > 0
    
    @patch('siege_utilities.geo.spatial_data.time', _NO_SLEEP_TIME)
    @patch('requests.get')
    def test_get_available_years_fallback(self, mock_get):
        """Discovery falls back to the known-years range when every retry
        attempt fails with a real network error. The realistic failure
        mode is requests.exceptions.RequestException (or one of its
        subclasses); a bare Exception is not what the production code
        catches, by design -- programming errors should propagate.
        """
        import requests as _requests
        mock_get.side_effect = _requests.exceptions.RequestException(
            "Network error"
        )

        years = self.discovery.get_available_years()

        # Should fall back to known years (2010 to current year)
        import datetime
        current_year = datetime.datetime.now().year
        assert len(years) > 0
        assert all(2010 <= year <= current_year for year in years)
    
    @patch('requests.get')
    def test_get_year_directory_contents(self, mock_get):
        """Test getting directory contents for a specific year."""
        mock_response = Mock()
        mock_response.content = """
        <html>
            <body>
                <a href="../">../</a>
                <a href="STATE/">STATE</a>
                <a href="COUNTY/">COUNTY</a>
                <a href="TRACT/">TRACT</a>
                <a href="BG/">BG</a>
                <a href="TABBLOCK20/">TABBLOCK20</a>
                <a href="PLACE/">PLACE</a>
                <a href="ZCTA5/">ZCTA5</a>
            </body>
        </html>
        """.encode()
        mock_response.raise_for_status.return_value = None
        mock_get.return_value = mock_response
        
        contents = self.discovery.get_year_directory_contents(2020)
        
        assert 'STATE' in contents
        assert 'COUNTY' in contents
        assert 'TRACT' in contents
        assert 'BG' in contents
        assert 'TABBLOCK20' in contents
        assert 'PLACE' in contents
        assert 'ZCTA5' in contents
        assert '../' not in contents  # Should exclude parent directory
    
    @patch('requests.get')
    def test_get_year_directory_contents_ssl_fallback(self, mock_get):
        """Test SSL fallback for directory contents.

        The legacy verify=False fallback is now gated behind
        SIEGE_INSECURE_SSL=1. Patch the module-level flag directly so
        we exercise the fallback path without needing module reload.
        """
        from siege_utilities.geo import spatial_data
        with patch.object(spatial_data, "_ALLOW_INSECURE_SSL", True):
            self._run_ssl_fallback_for_directory(mock_get)

    def _run_ssl_fallback_for_directory(self, mock_get):
        # First call fails with SSL error
        from requests.exceptions import SSLError
        ssl_error = SSLError("SSL error")

        # Second call succeeds
        success_response = Mock()
        success_response.content = """
        <html><body><a href="STATE/">STATE</a></body></html>
        """.encode()
        success_response.raise_for_status.return_value = None

        mock_get.side_effect = [ssl_error, success_response]

        contents = self.discovery.get_year_directory_contents(2020)

        assert 'STATE' in contents
    
    def test_discover_boundary_types(self):
        """Test boundary type discovery."""
        # Mock the directory contents
        self.discovery.get_year_directory_contents = Mock(return_value=[
            'STATE', 'COUNTY', 'TRACT', 'BG', 'TABBLOCK20', 'PLACE', 'ZCTA5'
        ])
        
        boundary_types = self.discovery.discover_boundary_types(2020)
        
        assert 'state' in boundary_types
        assert 'county' in boundary_types
        assert 'tract' in boundary_types
        assert 'block_group' in boundary_types
        assert 'tabblock20' in boundary_types
        assert 'place' in boundary_types
        assert 'zcta' in boundary_types
    
    def test_discover_boundary_types_with_variations(self):
        """Test boundary type discovery with naming variations."""
        # Mock the directory contents with variations
        self.discovery.get_year_directory_contents = Mock(return_value=[
            'STATE', 'COUNTY', 'TRACT', 'BG', 'TABBLOCK20', 'PLACE', 'ZCTA5',
            'CD118', 'SLDU', 'SLDL', 'CBSA', 'CSA', 'AIANNH'
        ])
        
        boundary_types = self.discovery.discover_boundary_types(2020)
        
        # Test specific congress number
        assert 'cd118' in boundary_types
        
        # Test legislative districts
        assert 'sldu' in boundary_types
        assert 'sldl' in boundary_types
        
        # Test statistical areas
        assert 'cbsa' in boundary_types
        assert 'csa' in boundary_types
        
        # Test tribal boundaries
        assert 'aiannh' in boundary_types
    
    def test_construct_download_url_national(self):
        """Test URL construction for national-level boundaries."""
        # Mock available boundary types
        self.discovery.discover_boundary_types = Mock(return_value={
            'state': 'STATE',
            'county': 'COUNTY',
            'place': 'PLACE'
        })
        
        # Test state boundaries
        url = self.discovery.construct_download_url(2020, 'state')
        assert url == "https://www2.census.gov/geo/tiger/TIGER2020/STATE/tl_2020_us_state.zip"
        
        # Test county boundaries
        url = self.discovery.construct_download_url(2020, 'county')
        assert url == "https://www2.census.gov/geo/tiger/TIGER2020/COUNTY/tl_2020_us_county.zip"
    
    def test_construct_download_url_state_specific(self):
        """Test URL construction for state-specific boundaries."""
        # Mock available boundary types
        self.discovery.discover_boundary_types = Mock(return_value={
            'tract': 'TRACT',
            'block_group': 'BG',
            'tabblock20': 'TABBLOCK20'
        })
        
        # Test tract boundaries for California (FIPS 06)
        url = self.discovery.construct_download_url(2020, 'tract', state_fips='06')
        assert url == "https://www2.census.gov/geo/tiger/TIGER2020/TRACT/tl_2020_06_tract.zip"
        
        # Test block groups for Texas (FIPS 48) — Census uses 'bg' not 'block_group' in filenames.
        url = self.discovery.construct_download_url(2020, 'block_group', state_fips='48')
        assert url == "https://www2.census.gov/geo/tiger/TIGER2020/BG/tl_2020_48_bg.zip"
    
    def test_construct_download_url_congressional_districts(self):
        """Test URL construction for congressional districts."""
        # Mock available boundary types
        self.discovery.discover_boundary_types = Mock(return_value={
            'cd': 'CD',
            'cd118': 'CD118'
        })
        
        # Test with congress number parameter
        url = self.discovery.construct_download_url(2020, 'cd', congress_number=118)
        assert url == "https://www2.census.gov/geo/tiger/TIGER2020/CD/tl_2020_us_cd118.zip"
        
        # Test with specific congress number in boundary type
        url = self.discovery.construct_download_url(2020, 'cd118')
        assert url == "https://www2.census.gov/geo/tiger/TIGER2020/CD118/tl_2020_us_cd118.zip"
    
    def test_construct_download_url_unknown_type(self):
        """Test URL construction for unknown boundary types."""
        # Mock available boundary types
        self.discovery.discover_boundary_types = Mock(return_value={
            'custom': 'CUSTOM'
        })
        
        # Test custom boundary type
        url = self.discovery.construct_download_url(2020, 'custom')
        assert url == "https://www2.census.gov/geo/tiger/TIGER2020/CUSTOM/tl_2020_us_custom.zip"
    
    def test_construct_download_url_place_requires_state_fips(self):
        """Census publishes place files per state; a national URL would 404."""
        # Mock available boundary types
        self.discovery.discover_boundary_types = Mock(return_value={
            'place': 'PLACE'
        })
        
        with pytest.raises(BoundaryConfigurationError, match="State FIPS code required"):
            self.discovery.construct_download_url(2020, 'place')
        
        # Test with state FIPS (state-specific)
        url = self.discovery.construct_download_url(2020, 'place', state_fips='06')
        assert url == "https://www2.census.gov/geo/tiger/TIGER2020/PLACE/tl_2020_06_place.zip"
    
    def test_get_optimal_year(self):
        """Test finding the optimal year when requested year isn't available."""
        # Mock available years
        self.discovery.get_available_years = Mock(return_value=[2010, 2015, 2020, 2024])
        
        # Request 2018, should get 2020 (closest)
        optimal = self.discovery.get_optimal_year(2018, 'county')
        assert optimal == 2020
        
        # Request 2012, should get 2010 (closest)
        optimal = self.discovery.get_optimal_year(2012, 'county')
        assert optimal == 2010
        
        # Request 2025, should get 2024 (closest)
        optimal = self.discovery.get_optimal_year(2025, 'county')
        assert optimal == 2024
    
    @patch('requests.get')
    def test_validate_download_url_success(self, mock_get):
        """Test successful URL validation."""
        mock_response = Mock()
        mock_response.status_code = 200
        mock_get.return_value = mock_response

        is_valid = self.discovery.validate_download_url("https://example.com/test.zip")
        assert is_valid is True

    @patch('requests.get')
    def test_validate_download_url_ssl_fallback(self, mock_get):
        """Test SSL fallback for URL validation when opted in."""
        from siege_utilities.geo import spatial_data
        with patch.object(spatial_data, "_ALLOW_INSECURE_SSL", True):
            # First call fails with SSL error
            from requests.exceptions import SSLError
            ssl_error = SSLError("SSL error")

            # Second call succeeds
            success_response = Mock()
            success_response.status_code = 200

            mock_get.side_effect = [ssl_error, success_response]

            is_valid = self.discovery.validate_download_url("https://example.com/test.zip")
            assert is_valid is True

    @patch('requests.get')
    def test_validate_download_url_ssl_refused_by_default(self, mock_get):
        """Without SIEGE_INSECURE_SSL=1, an SSL failure is no longer
        silently bypassed; the URL is reported as not valid."""
        from requests.exceptions import SSLError
        from siege_utilities.geo.boundary_result import BoundaryUrlValidationError
        from siege_utilities.geo import spatial_data
        with patch.object(spatial_data, "_ALLOW_INSECURE_SSL", False):
            mock_get.side_effect = SSLError("SSL error")
            with pytest.raises((BoundaryUrlValidationError, SSLError)):
                self.discovery.validate_download_url("https://example.com/test.zip")

    @patch('requests.get')
    def test_validate_download_url_failure(self, mock_get):
        """Test failed URL validation raises BoundaryUrlValidationError."""
        from siege_utilities.geo.boundary_result import BoundaryUrlValidationError
        mock_get.side_effect = Exception("Network error")

        with pytest.raises(BoundaryUrlValidationError):
            self.discovery.validate_download_url("https://example.com/test.zip")

    def test_construct_download_url_zcta_pre2020(self):
        """ZCTA pre-2020: directory ZCTA5, filename abbreviation zcta510."""
        self.discovery.discover_boundary_types = Mock(return_value={'zcta': 'ZCTA5'})
        url = self.discovery.construct_download_url(2019, 'zcta')
        assert url == "https://www2.census.gov/geo/tiger/TIGER2019/ZCTA5/tl_2019_us_zcta510.zip"

    def test_construct_download_url_zcta_2020plus(self):
        """ZCTA 2020+: directory ZCTA520, filename abbreviation zcta520."""
        self.discovery.discover_boundary_types = Mock(return_value={'zcta': 'ZCTA520'})
        url = self.discovery.construct_download_url(2022, 'zcta')
        assert url == "https://www2.census.gov/geo/tiger/TIGER2022/ZCTA520/tl_2022_us_zcta520.zip"

    def test_year_to_congress_2012_is_cd112(self):
        """Year 2012 uses cd112, NOT cd113 (113th elected Nov 2012 but not seated until Jan 2013)."""
        self.discovery.discover_boundary_types = Mock(return_value={'cd': 'CD'})
        url = self.discovery.construct_download_url(2012, 'cd')
        assert 'cd112' in url, f"Expected cd112 in URL for year 2012, got: {url}"
        assert url == "https://www2.census.gov/geo/tiger/TIGER2012/CD/tl_2012_us_cd112.zip"

    def test_year_to_congress_2021_is_cd116(self):
        """Year 2021 uses cd116, NOT cd117 (117th Congress is entirely absent from TIGER)."""
        self.discovery.discover_boundary_types = Mock(return_value={'cd': 'CD'})
        url = self.discovery.construct_download_url(2021, 'cd')
        assert 'cd116' in url, f"Expected cd116 in URL for year 2021, got: {url}"
        assert url == "https://www2.census.gov/geo/tiger/TIGER2021/CD/tl_2021_us_cd116.zip"

    def test_cd_2022_per_state(self):
        """CD 2022+: Census dropped the national file; per-state files only."""
        self.discovery.discover_boundary_types = Mock(return_value={'cd': 'CD'})
        url = self.discovery.construct_download_url(2022, 'cd', state_fips='48')
        assert url == "https://www2.census.gov/geo/tiger/TIGER2022/CD/tl_2022_48_cd118.zip"

    def test_cd_2022_without_state_fips_raises(self):
        """CD 2022+ without state_fips must raise: Census dropped the national file after 2021."""
        self.discovery.discover_boundary_types = Mock(return_value={'cd': 'CD'})
        with pytest.raises(BoundaryConfigurationError):
            self.discovery.construct_download_url(2022, 'cd')

    def test_year_to_congress_new_entries(self):
        """YEAR_TO_CONGRESS must include 2010, 2025, and 2026."""
        assert YEAR_TO_CONGRESS[2010] == 111
        assert YEAR_TO_CONGRESS[2025] == 119
        assert YEAR_TO_CONGRESS[2026] == 120

    def test_zcta520_directory_recognized(self):
        """ZCTA520 directory name (2020+) should map to 'zcta' boundary type."""
        # When Census returns ZCTA520 as directory, boundary_mapping must recognize it.
        self.discovery.discover_boundary_types = Mock(return_value={'zcta': 'ZCTA520'})
        url = self.discovery.construct_download_url(2021, 'zcta')
        assert 'zcta520' in url
        assert url == "https://www2.census.gov/geo/tiger/TIGER2021/ZCTA520/tl_2021_us_zcta520.zip"


class TestCensusDataSource:
    """Test the Census data source functionality."""
    
    def setup_method(self):
        """Set up test fixtures."""
        self.census = CensusDataSource()
    
    def test_initialization(self):
        """Test CensusDataSource initialization."""
        assert self.census.name == "Census Bureau"
        assert self.census.base_url == "https://www2.census.gov/geo/tiger"
        assert hasattr(self.census, 'discovery')
        assert hasattr(self.census, 'available_years')
        assert hasattr(self.census, 'state_required_levels')
        assert hasattr(self.census, 'national_levels')
    
    def test_get_available_state_fips(self):
        """Test getting available state FIPS codes."""
        fips_codes = self.census.get_available_state_fips()
        
        assert '06' in fips_codes  # California
        assert '48' in fips_codes  # Texas
        assert '36' in fips_codes  # New York
        assert fips_codes['06'] == 'California'
        assert fips_codes['48'] == 'Texas'
        assert fips_codes['36'] == 'New York'
        assert len(fips_codes) >= 56  # 50 states + DC + territories (may vary by data source)
    
    def test_get_state_abbreviations(self):
        """Test getting state abbreviations."""
        abbreviations = self.census.get_state_abbreviations()
        
        assert abbreviations['06'] == 'CA'  # California
        assert abbreviations['48'] == 'TX'  # Texas
        assert abbreviations['36'] == 'NY'  # New York
        assert abbreviations['11'] == 'DC'  # District of Columbia
        assert len(abbreviations) >= 56  # 50 states + DC + territories (may vary by data source)
    
    def test_get_comprehensive_state_info(self):
        """Test getting comprehensive state information."""
        comprehensive = self.census.get_comprehensive_state_info()
        
        # Test California
        ca_info = comprehensive['06']
        assert ca_info['name'] == 'California'
        assert ca_info['abbreviation'] == 'CA'
        assert ca_info['fips'] == '06'
        
        # Test Texas
        tx_info = comprehensive['48']
        assert tx_info['name'] == 'Texas'
        assert tx_info['abbreviation'] == 'TX'
        assert tx_info['fips'] == '48'
        
        assert len(comprehensive) >= 56  # 50 states + DC + territories (may vary by data source)
    
    def test_get_state_by_abbreviation(self):
        """Test getting state information by abbreviation."""
        # Test valid abbreviations
        ca_info = self.census.get_state_by_abbreviation('CA')
        assert ca_info['name'] == 'California'
        assert ca_info['abbreviation'] == 'CA'
        assert ca_info['fips'] == '06'
        
        tx_info = self.census.get_state_by_abbreviation('TX')
        assert tx_info['name'] == 'Texas'
        assert tx_info['abbreviation'] == 'TX'
        assert tx_info['fips'] == '48'
        
        # Test case insensitivity
        ca_info_lower = self.census.get_state_by_abbreviation('ca')
        assert ca_info_lower['name'] == 'California'
        
        # Test invalid abbreviations
        assert self.census.get_state_by_abbreviation('XX') is None
        assert self.census.get_state_by_abbreviation('') is None
        assert self.census.get_state_by_abbreviation('ABC') is None
    
    def test_get_state_by_name(self):
        """Test getting state information by name."""
        # Test exact matches
        ca_info = self.census.get_state_by_name('California')
        assert ca_info['name'] == 'California'
        assert ca_info['abbreviation'] == 'CA'
        assert ca_info['fips'] == '06'
        
        # Test partial matches
        ca_info_partial = self.census.get_state_by_name('Calif')
        assert ca_info_partial['name'] == 'California'
        
        tx_info_partial = self.census.get_state_by_name('tex')
        assert tx_info_partial['name'] == 'Texas'
        
        # Test case insensitivity
        ca_info_lower = self.census.get_state_by_name('california')
        assert ca_info_lower['name'] == 'California'
        
        # Test invalid names
        assert self.census.get_state_by_name('') is None
        assert self.census.get_state_by_name('InvalidState') is None
    
    def test_get_state_abbreviation(self):
        """Test getting state abbreviation from FIPS code."""
        assert self.census.get_state_abbreviation('06') == 'CA'  # California
        assert self.census.get_state_abbreviation('48') == 'TX'  # Texas
        assert self.census.get_state_abbreviation('36') == 'NY'  # New York
        assert self.census.get_state_abbreviation('11') == 'DC'  # District of Columbia
        assert self.census.get_state_abbreviation('99') is None  # Invalid FIPS
        assert self.census.get_state_abbreviation('') is None    # Empty string
    
    def test_validate_state_fips(self):
        """Test state FIPS validation."""
        assert self.census.validate_state_fips('06') is True   # California
        assert self.census.validate_state_fips('48') is True   # Texas
        assert self.census.validate_state_fips('99') is False  # Invalid
        assert self.census.validate_state_fips('ABC') is False # Invalid
        assert self.census.validate_state_fips('') is False    # Empty string
    
    def test_get_state_name(self):
        """Test getting state name from FIPS code."""
        assert self.census.get_state_name('06') == 'California'
        assert self.census.get_state_name('48') == 'Texas'
        assert self.census.get_state_name('99') is None  # Invalid
        assert self.census.get_state_name('') is None    # Empty string
    
    def test_get_available_boundary_types(self):
        """Test getting available boundary types for a year."""
        # Mock the discovery method
        self.census.discovery.discover_boundary_types = Mock(return_value={
            'state': 'STATE',
            'county': 'COUNTY',
            'tract': 'TRACT'
        })
        
        boundary_types = self.census.get_available_boundary_types(2020)
        
        assert 'state' in boundary_types
        assert 'county' in boundary_types
        assert 'tract' in boundary_types
    
    def test_parameter_validation_valid(self):
        """Test parameter validation with valid parameters."""
        # Mock discovery to return valid boundary types
        self.census.discovery.discover_boundary_types = Mock(return_value={
            'county': 'COUNTY'
        })

        # _validate_census_parameters returns None on success, raises ValueError on failure
        result = self.census._validate_census_parameters(2020, 'county', None)
        assert result is None
    
    def test_parameter_validation_invalid_year(self):
        """Test parameter validation with invalid year."""
        with pytest.raises(ValueError, match="Year 1800 is outside valid range"):
            self.census._validate_census_parameters(1800, 'county', None)
        
        with pytest.raises(ValueError, match="Year 2030 is outside valid range"):
            self.census._validate_census_parameters(2030, 'county', None)
    
    def test_parameter_validation_missing_state_fips(self):
        """Test parameter validation when state FIPS is required but missing."""
        with pytest.raises(ValueError, match="State FIPS required for tract-level data"):
            self.census._validate_census_parameters(2020, 'tract', None)
        
        with pytest.raises(ValueError, match="State FIPS required for block_group-level data"):
            self.census._validate_census_parameters(2020, 'block_group', None)
    
    def test_parameter_validation_invalid_state_fips(self):
        """Test parameter validation with invalid state FIPS."""
        with pytest.raises(ValueError, match="Invalid state FIPS code: 99"):
            self.census._validate_census_parameters(2020, 'tract', '99')
        
        with pytest.raises(ValueError, match="Invalid state FIPS code: ABC"):
            self.census._validate_census_parameters(2020, 'tract', 'ABC')
    
    def test_parameter_validation_invalid_geographic_level(self):
        """Test parameter validation with invalid geographic level."""
        # Mock discovery to return limited boundary types
        self.census.discovery.discover_boundary_types = Mock(return_value={
            'state': 'STATE',
            'county': 'COUNTY'
        })
        
        with pytest.raises(ValueError, match="Invalid geographic level: invalid_level"):
            self.census._validate_census_parameters(2020, 'invalid_level', None)
    
    def test_refresh_discovery_cache(self):
        """Test refreshing the discovery cache."""
        # Mock the discovery methods
        self.census.discovery.cache = {'test': 'data'}
        self.census.discovery.get_available_years = Mock(return_value=[2020, 2024])
        
        self.census.refresh_discovery_cache()
        
        # Cache should be cleared
        assert self.census.discovery.cache == {}
        # Available years should be refreshed
        assert self.census.available_years == [2020, 2024]
    
    def test_state_required_levels(self):
        """Test that state-required levels are correctly identified."""
        state_required = self.census.state_required_levels
        
        assert 'tract' in state_required
        assert 'block_group' in state_required
        assert 'block' in state_required
        assert 'tabblock20' in state_required
        assert 'sldu' in state_required
        assert 'sldl' in state_required
    
    def test_national_levels(self):
        """Test that national levels are correctly identified."""
        national = self.census.national_levels
        
        assert 'nation' in national
        assert 'state' in national
        assert 'county' in national
        assert 'place' not in national
        assert 'place' in self.census.state_required_levels
        assert 'zcta' in national
        assert 'cd' in national


class TestSpatialDataSource:
    """Test the base spatial data source class."""
    
    def test_initialization(self):
        """Test SpatialDataSource initialization."""
        source = SpatialDataSource("Test Source", "https://example.com")
        
        assert source.name == "Test Source"
        assert source.base_url == "https://example.com"
        assert source.api_key is None
    
    def test_initialization_with_api_key(self):
        """Test SpatialDataSource initialization with API key."""
        source = SpatialDataSource("Test Source", "https://example.com", "test_key")
        
        assert source.name == "Test Source"
        assert source.base_url == "https://example.com"
        assert source.api_key == "test_key"
    
    def test_download_data_not_implemented(self):
        """Test that download_data raises NotImplementedError."""
        source = SpatialDataSource("Test Source", "https://example.com")
        
        with pytest.raises(NotImplementedError):
            source.download_data()


class TestCensusIntegration:
    """Integration tests for Census utilities."""
    
    @pytest.mark.integration
    def test_full_census_workflow(self):
        """Test the complete Census data workflow."""
        # This test requires actual network access and is skipped in CI.
        # Marked as integration test to be run separately.
        pytest.skip("Integration test requires network access")

    @pytest.mark.integration
    def test_census_discovery_real_data(self):
        """Test Census discovery with real Census Bureau data."""
        # This test requires actual network access and is skipped in CI.
        # Marked as integration test to be run separately.
        pytest.skip("Integration test requires network access")


class TestErrorHandling:
    """Test error handling and edge cases."""
    
    def test_discovery_with_empty_response(self):
        """Test discovery with empty HTML response."""
        discovery = CensusDirectoryDiscovery()
        
        with patch('requests.get') as mock_get:
            mock_response = Mock()
            mock_response.content = "<html><body></body></html>".encode()
            mock_response.raise_for_status.return_value = None
            mock_get.return_value = mock_response
            
            years = discovery.get_available_years()
            # When HTML parsing finds no years, it should return empty list
            # The fallback only happens on network errors, not parsing failures
            assert len(years) == 0
    
    def test_discovery_with_malformed_html(self):
        """Test discovery with malformed HTML."""
        discovery = CensusDirectoryDiscovery()
        
        with patch('requests.get') as mock_get:
            mock_response = Mock()
            mock_response.content = "This is not HTML at all".encode()
            mock_response.raise_for_status.return_value = None
            mock_get.return_value = mock_response
            
            years = discovery.get_available_years()
            # When HTML parsing fails, it should return empty list
            # The fallback only happens on network errors, not parsing failures
            assert len(years) == 0
    
    def test_url_construction_with_none_boundary_type(self):
        """Test URL construction with None boundary type raises BoundaryDiscoveryError."""
        from siege_utilities.geo.boundary_result import BoundaryDiscoveryError
        discovery = CensusDirectoryDiscovery()

        # Mock available boundary types
        discovery.discover_boundary_types = Mock(return_value={})

        with pytest.raises(BoundaryDiscoveryError):
            discovery.construct_download_url(2020, None)
    
    def test_parameter_validation_edge_cases(self):
        """Test parameter validation with edge cases."""
        census = CensusDataSource()
        
        # Test with None values
        with pytest.raises(TypeError):
            census._validate_census_parameters(None, 'county', None)
        
        # Test with None geographic level - this should fail at the boundary type discovery
        # Mock the discovery to return empty boundary types
        census.discovery.discover_boundary_types = Mock(return_value={})
        
        with pytest.raises(ValueError):
            census._validate_census_parameters(2020, None, None)
        
        # Test with empty strings
        with pytest.raises(ValueError):
            census._validate_census_parameters(2020, '', None)
        
        with pytest.raises(ValueError):
            census._validate_census_parameters(2020, 'county', '')


if __name__ == "__main__":
    pytest.main([__file__])
