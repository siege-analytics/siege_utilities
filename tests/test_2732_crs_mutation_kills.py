"""Mutation-kill coverage for ``siege_utilities.geo.crs`` (#2732, part of #2655).

CRS detection and, especially, ``distance_to_decimal_degrees`` are coordinate
math: a wrong conversion, a wrong pole-clamp, or a wrong sign is a
mislocated/mis-scaled result. The audit left most of the clamp/pole/boundary
arithmetic in ``distance_to_decimal_degrees`` unasserted; these tests pin the
exact conversion, the pole behaviour, the ±180 clamps and their signs, plus the
``detect_crs`` guard and the ``reproject_geom`` default target.
"""

import math

import pytest

from siege_utilities.geo.crs import (
    detect_crs,
    distance_to_decimal_degrees,
    reproject_geom,
)


# --- distance_to_decimal_degrees: latitude bounds (line 321) ----------------

@pytest.mark.parametrize("lat", [90.0, -90.0, 0.0, 45.0])
def test_distance_accepts_valid_latitude(lat):
    distance_to_decimal_degrees(1000.0, lat)  # must not raise


@pytest.mark.parametrize("lat", [90.1, -90.1, 180.0, -91.0])
def test_distance_rejects_out_of_range_latitude(lat):
    with pytest.raises(ValueError):
        distance_to_decimal_degrees(1000.0, lat)


# --- conversion value (meters_per_degree = 111320 * cos(lat)) ---------------

def test_distance_conversion_at_equator():
    # one degree of longitude at the equator is 111_320 m
    assert distance_to_decimal_degrees(111_320.0, 0.0) == pytest.approx(1.0)


def test_distance_conversion_at_60_degrees():
    # at 60 deg, a degree of longitude is half as long (cos 60 = 0.5)
    assert distance_to_decimal_degrees(55_660.0, 60.0) == pytest.approx(1.0)
    # and a fixed distance subtends twice the longitude of the equator
    assert distance_to_decimal_degrees(111_320.0, 60.0) == pytest.approx(2.0)


# --- pole behaviour (lines 325, 329, 331) -----------------------------------

def test_distance_at_pole_zero_is_zero():
    assert distance_to_decimal_degrees(0.0, 90.0) == 0.0


def test_distance_at_pole_positive_is_plus_180():
    assert distance_to_decimal_degrees(1000.0, 90.0) == 180.0


def test_distance_at_pole_negative_is_minus_180():
    # kills the `== 0` -> `<= 0` (329), the `> 0` sign test and the USub on
    # -180.0 (331): a negative distance at the pole must be -180, not 0 or +180
    assert distance_to_decimal_degrees(-1000.0, 90.0) == -180.0


# --- hemisphere clamps (lines 335-338) --------------------------------------

def test_distance_clamps_above_180():
    # degrees = 181 -> clamp to 180.0 (kills `> 180` number + the 180.0 return)
    d = 111_320.0 * 181.0
    assert distance_to_decimal_degrees(d, 0.0) == 180.0


def test_distance_clamps_below_minus_180():
    d = -111_320.0 * 181.0
    assert distance_to_decimal_degrees(d, 0.0) == -180.0


def test_distance_just_inside_180_not_clamped():
    # degrees = 179.5 must pass through UNCLAMPED; a clamp threshold loosened to
    # `> 179` / `< -179` would wrongly clamp it to ±180 (kills the 180.0->179.0
    # NumberReplacer on the clamp thresholds, lines 335/337)
    assert distance_to_decimal_degrees(111_320.0 * 179.5, 0.0) == pytest.approx(179.5)
    assert distance_to_decimal_degrees(-111_320.0 * 179.5, 0.0) == pytest.approx(-179.5)


def test_distance_submeter_positive_at_pole_is_plus_180():
    # a sub-meter positive distance at the pole is still +180 (positive sign).
    # Kills the `> 0` sign-test NumberReplacer (`> 1`), which would flip a
    # 0 < distance < 1 case to -180 (line 331).
    assert distance_to_decimal_degrees(0.5, 90.0) == 180.0
    assert distance_to_decimal_degrees(-0.5, 90.0) == -180.0


# --- detect_crs guard (line 193) --------------------------------------------

def test_detect_crs_reads_crs_from_geodataframe():
    import geopandas as gpd
    from shapely.geometry import Point
    gdf = gpd.GeoDataFrame({"geometry": [Point(0, 0)]}, crs="EPSG:4326")
    # kills AddNot on `if crs_attr is not None` (would skip a present CRS)
    assert detect_crs(gdf) == "EPSG:4326"


def test_detect_crs_none_for_none():
    assert detect_crs(None) is None


# --- reproject_geom default target (line 216) -------------------------------

def test_reproject_geom_defaults_to_4326():
    from shapely.geometry import Point
    # source 3857 -> default dst 4326; origin stays at (0,0), and a known
    # 3857 easting maps back to a nonzero lon. Pins the default dst = 4326.
    p = Point(111319.49, 0.0)  # ~1 deg lon at equator in Web Mercator
    out = reproject_geom(p, src_crs=3857)  # dst defaults to 4326
    assert out.x == pytest.approx(1.0, abs=1e-3)
    assert out.y == pytest.approx(0.0, abs=1e-6)
