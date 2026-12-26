"""Deterministic, offline output-invariant tests for geocoding (#2538).

These are the GATE for the geocoding output invariant: they mock the Nominatim
call to a fixed known value and assert the real ``get_coordinates`` output
contract, so they run with NO network and NO hypothesis — unlike the fuzz
property tests in ``test_property_geocoding.py`` whose invariant only fires on a
live network result (kept there as belt-and-suspenders). Tamper-verifiable
offline: force the geocoder to return an out-of-range coordinate and the
rejection test goes RED.
"""
import json

import pytest


class TestGetCoordinatesOutputInvariant:
    def test_valid_nominatim_response_parses_to_wgs84_coord(self, monkeypatch):
        """A well-formed Nominatim response parses to the exact (lat, lon) pair,
        inside the WGS84 domain — no network."""
        import siege_utilities.geo.geocoding as geo

        monkeypatch.setattr(
            geo, "use_nominatim_geocoder",
            lambda *a, **k: json.dumps(
                {"nominatim_lat": 30.2672, "nominatim_lng": -97.7431}
            ),
        )
        result = geo.get_coordinates("Austin, TX")
        assert result is not None
        lat, lon = result
        assert (round(lat, 4), round(lon, 4)) == (30.2672, -97.7431)
        assert -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0

    def test_out_of_range_nominatim_response_is_rejected(self, monkeypatch):
        """An out-of-range coordinate from the provider is rejected (GeocodingError),
        not returned — this is the invariant a hollow `is not None` missed. Forcing
        the geocoder out of range makes this RED iff the WGS84 guard is intact."""
        import siege_utilities.geo.geocoding as geo

        monkeypatch.setattr(
            geo, "use_nominatim_geocoder",
            lambda *a, **k: json.dumps(
                {"nominatim_lat": 1000.0, "nominatim_lng": 0.0}
            ),
        )
        with pytest.raises(geo.GeocodingError):
            geo.get_coordinates("anywhere")

    def test_no_match_returns_none(self, monkeypatch):
        """A no-match (None) from the provider is a legitimate non-error None."""
        import siege_utilities.geo.geocoding as geo

        monkeypatch.setattr(geo, "use_nominatim_geocoder", lambda *a, **k: None)
        assert geo.get_coordinates("nowhere") is None
