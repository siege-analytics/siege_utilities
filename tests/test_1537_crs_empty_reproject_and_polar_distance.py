"""Regression tests for #1537 (siege_utilities/geo/crs.py).

Two defects were reported on v4.0.0:

1. ``reproject_if_needed`` returned early for an empty GeoDataFrame, leaving
   it in its source CRS while non-empty siblings were converted — so a
   ``pd.concat`` of per-partition results had mixed CRS. (Already fixed on
   the develop line; this test guards against regression.)
2. ``distance_to_decimal_degrees`` returns ``0.0`` at ``|lat| == 90`` (a 1 km
   buffer silently becomes zero) and returns values far above 180 degrees just
   below the pole (e.g. ~5146 at 89.9999), which have no geometric meaning.

These tests fail on the unfixed code and pass after the fix.
"""

from __future__ import annotations

import pytest

from siege_utilities.geo.crs import (
    distance_to_decimal_degrees,
    reproject_if_needed,
)


class TestEmptyReproject:
    def test_empty_frame_gets_target_crs(self):
        gpd = pytest.importorskip("geopandas")
        empty = gpd.GeoDataFrame({"a": []}, geometry=[], crs="EPSG:4326")
        out = reproject_if_needed(empty, "EPSG:5070")
        assert out.crs.to_epsg() == 5070

    def test_empty_frame_concat_single_crs(self):
        gpd = pytest.importorskip("geopandas")
        pd = pytest.importorskip("pandas")
        from shapely.geometry import Point

        empty = reproject_if_needed(
            gpd.GeoDataFrame({"a": []}, geometry=[], crs="EPSG:4326"), "EPSG:5070"
        )
        nonempty = reproject_if_needed(
            gpd.GeoDataFrame(
                {"a": [1]}, geometry=[Point(-97.0, 30.0)], crs="EPSG:4326"
            ),
            "EPSG:5070",
        )
        combined = pd.concat([empty, nonempty])
        combined = gpd.GeoDataFrame(combined)
        assert combined.crs.to_epsg() == 5070


class TestPolarDistance:
    def test_at_pole_is_not_zero(self):
        # v4.0.0 returned 0.0 here (a 1 km buffer degenerated to nothing).
        result = distance_to_decimal_degrees(1000, 90)
        assert result != 0.0
        assert result <= 180.0

    def test_just_below_pole_bounded_to_hemisphere(self):
        # v4.0.0 returned ~5146.9 here; a longitudinal span > 180 deg is
        # meaningless (it wraps past the antipode).
        result = distance_to_decimal_degrees(1000, 89.9999)
        assert result <= 180.0

    def test_zero_distance_stays_zero_even_at_pole(self):
        assert distance_to_decimal_degrees(0, 90) == 0.0

    def test_normal_latitude_unchanged(self):
        # Equator: 111_320 m per degree, so 111_320 m -> 1.0 deg.
        result = distance_to_decimal_degrees(111_320, 0)
        assert result == pytest.approx(1.0, rel=1e-6)

    def test_out_of_range_latitude_raises(self):
        with pytest.raises(ValueError):
            distance_to_decimal_degrees(1000, 91)
