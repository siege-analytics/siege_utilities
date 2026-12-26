"""Property tests for geocoding — SU-1 invariants.

These tests verify that geocoding functions handle arbitrary inputs
without crashing and that outputs satisfy domain invariants.
"""

import pytest

hypothesis = pytest.importorskip("hypothesis")
from hypothesis import given, settings, HealthCheck
import hypothesis.strategies as st


# Valid WGS84 coordinate ranges
latitudes = st.floats(min_value=-90, max_value=90, allow_nan=False, allow_infinity=False)
longitudes = st.floats(min_value=-180, max_value=180, allow_nan=False, allow_infinity=False)


def _assert_valid_coordinate(result):
    """Any non-None get_coordinates result is a (lat, lon) pair inside the
    WGS84 domain (#2538). None (no match / offline) trivially passes, so this
    stays a crash-fuzz test offline but pins the domain invariant whenever the
    geocoder returns a point."""
    if result is None:
        return
    lat, lon = result
    assert -90.0 <= lat <= 90.0, lat
    assert -180.0 <= lon <= 180.0, lon


class TestGetCoordinatesProperties:
    """Property tests for get_coordinates."""

    @given(st.text(max_size=200))
    @settings(suppress_health_check=[HealthCheck.too_slow], max_examples=50, deadline=None)
    def test_never_crashes_on_arbitrary_input(self, address):
        """get_coordinates must not raise unexpected exceptions on any string."""
        from siege_utilities.geo.geocoding import get_coordinates, GeocodingError

        try:
            result = get_coordinates(address)
        except (ValueError, TypeError, KeyError, AttributeError, GeocodingError):
            # GeocodingError is the documented typed failure (network/service
            # error, e.g. a 400 on a malformed query) -- graceful, not a crash.
            result = None
        _assert_valid_coordinate(result)

    @given(latitudes, longitudes)
    @settings(max_examples=30, deadline=None)
    def test_coordinate_string_does_not_crash(self, lat, lon):
        """Coordinate-like strings should not crash, and any returned point is
        a valid WGS84 coordinate (#2538)."""
        from siege_utilities.geo.geocoding import get_coordinates, GeocodingError

        try:
            result = get_coordinates(f"{lat}, {lon}")
        except (ValueError, TypeError, KeyError, AttributeError, GeocodingError):
            # GeocodingError is the documented typed failure (network/service
            # error, e.g. a 400 on a malformed query) -- graceful, not a crash.
            result = None
        _assert_valid_coordinate(result)


class TestNominatimGeocoderProperties:
    """Property tests for use_nominatim_geocoder."""

    @given(st.text(min_size=1, max_size=100))
    @settings(suppress_health_check=[HealthCheck.too_slow], max_examples=30, deadline=None)
    def test_never_crashes_on_arbitrary_query(self, query):
        """use_nominatim_geocoder must not raise unexpected exceptions."""
        from siege_utilities.geo.geocoding import use_nominatim_geocoder, GeocodingError

        try:
            result = use_nominatim_geocoder(query)
        except (ValueError, TypeError, KeyError, AttributeError, GeocodingError):
            # GeocodingError is the documented typed failure (network/service
            # error, e.g. a 400 on a malformed query) -- graceful, not a crash.
            result = None
        # Any non-None return must be a valid JSON document (#2538), not an
        # arbitrary string — the function's documented contract.
        if result is not None:
            import json
            assert isinstance(json.loads(result), (dict, list))
