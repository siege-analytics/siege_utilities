import pytest

from siege_utilities.geo._geographic_crs import _geographic_polygon


def test_projected_coordinates_fail_without_declared_crs() -> None:
    geometry = {"type": "Point", "coordinates": [181.0, 0.0]}

    with pytest.raises(ValueError, match="longitude 181.0 is outside"):
        _geographic_polygon(geometry, "EPSG:4326", "calculate_area")
