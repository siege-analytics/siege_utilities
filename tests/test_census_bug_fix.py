"""
Tests for Census download function bug fix.

This test suite ensures the Census download function works correctly
after fixing the variable name mismatch bug.

NOTE: Some tests make real network calls to Census servers.
Marked as integration tests — skipped by default in pytest.ini.
"""

import pytest

pytestmark = pytest.mark.integration
from unittest.mock import patch, MagicMock
import geopandas as gpd
from shapely.geometry import Point

from siege_utilities.geo.spatial_data import get_census_boundaries


class TestCensusBugFix:
    """Test suite for Census download function bug fix."""
    
    def test_census_function_with_valid_state_fips(self):
        """Test Census function with valid state FIPS code."""
        # This is an integration test that will actually download data
        # Using Delaware (FIPS '10') as it's small and fast
        result = get_census_boundaries(
            year=2023, 
            geographic_level='county', 
            state_fips='10'
        )
        
        # Should return a GeoDataFrame
        assert result is not None, "Function should return data for valid state FIPS"
        assert isinstance(result, gpd.GeoDataFrame), "Should return GeoDataFrame"
        assert len(result) > 0, "Should contain at least one county"
        assert 'geometry' in result.columns, "Should have geometry column"
    
    def test_census_function_with_state_abbreviation(self):
        """Test Census function with state abbreviation (should work after normalization)."""
        result = get_census_boundaries(
            year=2023, 
            geographic_level='county', 
            state_fips='DE'  # Delaware abbreviation
        )
        
        assert result is not None, "Function should handle state abbreviations"
        assert isinstance(result, gpd.GeoDataFrame), "Should return GeoDataFrame"
    
    def test_census_function_with_invalid_state(self):
        """Test Census function with invalid state identifier."""
        result = get_census_boundaries(
            year=2023, 
            geographic_level='county', 
            state_fips='INVALID'
        )
        
        assert result is None, "Function should return None for invalid state"
    
    def test_census_function_without_state_fips(self):
        """Test Census function without state FIPS (national level)."""
        result = get_census_boundaries(
            year=2023, 
            geographic_level='state'  # State level doesn't require state_fips
        )
        
        assert result is not None, "Function should work without state_fips for national levels"
        assert isinstance(result, gpd.GeoDataFrame), "Should return GeoDataFrame"
        assert len(result) > 50, "Should contain all US states"
    
    @patch('siege_utilities.geo.spatial_data.CensusDataSource')
    def test_census_function_parameter_passing(self, mock_census_source):
        """Test that parameters are passed correctly to underlying functions.

        Note: For national-only types like 'county', we download the national file
        and filter post-download. So state_fips is passed as None to download.
        """
        # Mock the CensusDataSource and its methods
        mock_instance = MagicMock()
        mock_census_source.return_value = mock_instance

        # Mock a successful response with statefp column for filtering
        mock_gdf = gpd.GeoDataFrame({
            'NAME': ['Test County', 'Other County'],
            'statefp': ['06', '07'],
            'geometry': [Point(0, 0), Point(1, 1)]
        })
        mock_instance.get_geographic_boundaries.return_value = mock_gdf

        # Call the function with a state filter
        result = get_census_boundaries(
            year=2022,
            geographic_level='county',
            state_fips='06'
        )

        # For county (national-only type), state_fips should be None in the call
        # because we download national file and filter afterward
        mock_instance.get_geographic_boundaries.assert_called_once_with(
            2022,  # year
            'county',  # geographic_level
            None  # state_fips is None for national-only types
        )

        # Result should be filtered to only state '06'
        assert result is not None
        assert len(result) == 1
        assert result.iloc[0]['NAME'] == 'Test County'
        assert result.iloc[0]['statefp'] == '06'
    
    @patch('siege_utilities.geo.spatial_data.CensusDataSource')
    def test_census_function_error_handling(self, MockDS):
        """When the Census source reports no data (e.g. a year that does not
        exist), get_census_boundaries returns None per its documented contract.

        Mocks the collaborator and asserts the outcome UNCONDITIONALLY, so a
        mutation that fabricates an empty GeoDataFrame instead of propagating
        the no-data None turns this red. The previous `if result is not None`
        guard made every outcome pass (#1567)."""
        MockDS.return_value.get_geographic_boundaries.return_value = None

        result = get_census_boundaries(
            year=1800,  # year with no published TIGER boundaries
            geographic_level='county',
            state_fips='10',
        )

        MockDS.return_value.get_geographic_boundaries.assert_called_once_with(
            1800, 'county', None  # 'county' is national-only: no state_fips to source
        )
        assert result is None
    
    def test_variable_name_bug_fixed(self):
        """
        Specific test to ensure the 'state' vs 'state_fips' bug is fixed.
        
        This test ensures that the function doesn't throw a NameError
        when state_fips parameter is provided.
        """
        try:
            # This should not raise NameError: name 'state' is not defined
            result = get_census_boundaries(
                year=2023,
                geographic_level='county',
                state_fips='10'
            )
            # If we get here without exception, the NameError bug is fixed.
            # Assert the return shape so the computed result is actually checked.
            assert result is None or isinstance(result, gpd.GeoDataFrame)
        except NameError as e:
            if "name 'state' is not defined" in str(e):
                pytest.fail("NameError for 'state' variable still exists - bug not fixed")
            else:
                # Some other NameError, re-raise it
                raise
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
            # Other exceptions are okay for this specific test
            # We're only testing that the NameError is fixed
            pass


if __name__ == "__main__":
    # Run basic smoke test
    print("Running Census bug fix smoke test...")
    
    try:
        # Test the specific bug fix
        result = get_census_boundaries(
            year=2023,
            geographic_level='county',
            state_fips='10'  # Delaware
        )
        
        if result is not None:
            print(f"✅ SUCCESS: Downloaded {len(result)} counties for Delaware")
            print(f"Columns: {list(result.columns)}")
        else:
            print("⚠️  Function returned None - may be network/data issue")
            
    except NameError as e:
        if "name 'state' is not defined" in str(e):
            print("❌ FAILED: NameError for 'state' still exists")
        else:
            print(f"❌ FAILED: Different NameError: {e}")
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError) as e:
        print(f"⚠️  Other error (may be expected): {e}")
        
    print("Smoke test complete.")


