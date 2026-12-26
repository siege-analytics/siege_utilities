"""Regression tests for #1487.

Two defects, both confirmed on v4.0.0:

1. The grid dispatch wrappers used ``resolution or 8`` / ``level or 12``,
   so an explicit ``resolution=0`` (H3) or ``level=0`` (S2) — both valid,
   continent-scale cells — were silently replaced with 8 / 12.
2. ``S2_LEVEL_AREA_KM2`` overstated every level >= 2 by ~1.14x, because the
   literal table did not follow ``4*pi*R^2 / (6*4^L)``. Summing
   ``count * area`` at any level then exceeded Earth's surface by ~14%.

These tests fail on v4.0.0 and pass after the fix.
"""

from __future__ import annotations

import pytest

from siege_utilities.geo import grids
from siege_utilities.geo.s2_utils import S2_LEVEL_AREA_KM2

# Earth surface area (km^2) with the S2/H3 radius convention R = 6371.0088 km.
EARTH_SURFACE_KM2 = 510_064_472.0


class TestFalsyZeroResolution:
    """Level/resolution 0 must be forwarded, not defaulted away."""

    def test_index_points_resolution_zero_forwards_zero(self, monkeypatch):
        captured = {}

        def fake_h3(df, lat, lon, resolution):
            captured["resolution"] = resolution
            return "ok"

        monkeypatch.setattr("siege_utilities.geo.h3_utils.h3_index_points", fake_h3)
        grids.index_points(object(), "lat", "lon", resolution=0)
        assert captured["resolution"] == 0

    def test_index_points_level_zero_forwards_zero(self, monkeypatch):
        captured = {}

        def fake_s2(df, lat, lon, level, **kwargs):
            captured["level"] = level
            return "ok"

        monkeypatch.setattr("siege_utilities.geo.s2_utils.s2_index_points", fake_s2)
        grids.index_points(object(), "lat", "lon", level=0)
        assert captured["level"] == 0

    def test_index_polygon_resolution_zero_forwards_zero(self, monkeypatch):
        captured = {}

        def fake_h3(geometry, resolution):
            captured["resolution"] = resolution
            return set()

        monkeypatch.setattr("siege_utilities.geo.h3_utils.h3_index_polygon", fake_h3)
        grids.index_polygon(object(), grid="h3", resolution=0)
        assert captured["resolution"] == 0

    def test_index_polygon_level_zero_forwards_zero(self, monkeypatch):
        captured = {}

        def fake_s2(geometry, level, refine=True, as_signed=False):
            captured["level"] = level
            return set()

        monkeypatch.setattr("siege_utilities.geo.s2_utils.s2_index_polygon", fake_s2)
        grids.index_polygon(object(), grid="s2", level=0)
        assert captured["level"] == 0

    def test_default_still_applies_when_unspecified(self, monkeypatch):
        captured = {}

        def fake_h3(df, lat, lon, resolution):
            captured["resolution"] = resolution
            return "ok"

        monkeypatch.setattr("siege_utilities.geo.h3_utils.h3_index_points", fake_h3)
        grids.index_points(object(), "lat", "lon", grid="h3")
        assert captured["resolution"] == 8


class TestS2AreaTable:
    """The table must partition the sphere: sum(count * area) == surface."""

    def test_level12_cell_count_matches_earth_surface(self):
        total = S2_LEVEL_AREA_KM2[12] * 6 * 4 ** 12
        assert abs(total - EARTH_SURFACE_KM2) / EARTH_SURFACE_KM2 < 0.01

    @pytest.mark.parametrize("level", list(range(0, 28)))
    def test_every_level_partitions_the_sphere(self, level):
        total = S2_LEVEL_AREA_KM2[level] * 6 * 4 ** level
        assert abs(total - EARTH_SURFACE_KM2) / EARTH_SURFACE_KM2 < 0.01

    def test_level2_is_not_inflated(self):
        # v4.0.0 had 6_073_647.27 here (1.14x too large).
        assert S2_LEVEL_AREA_KM2[2] == pytest.approx(5_313_188.26, rel=1e-6)
