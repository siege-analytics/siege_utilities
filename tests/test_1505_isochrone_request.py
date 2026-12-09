"""Isochrone requests ask for the contour the caller asked for (#1505)."""

import math

import pytest

from siege_utilities.geo.isochrones import build_isochrone_request

LAT, LON = 30.27, -97.74


def test_fractional_minutes_reach_ors_as_rounded_seconds():
    req = build_isochrone_request(LAT, LON, 7.5, provider="ors")
    assert req["json"]["range"] == [450]


def test_fractional_minutes_reach_valhalla_unchanged():
    req = build_isochrone_request(LAT, LON, 7.5, provider="valhalla")
    assert req["json"]["contours"] == [{"time": 7.5}]


def test_half_a_minute_is_thirty_seconds_not_zero():
    assert build_isochrone_request(LAT, LON, 0.5, provider="ors")["json"]["range"] == [30]
    assert build_isochrone_request(LAT, LON, 0.5, provider="valhalla")["json"]["contours"] == [
        {"time": 0.5}]


@pytest.mark.parametrize("minutes", [0.001, 0.008, 0, -1, math.nan, math.inf])
@pytest.mark.parametrize("provider", ["ors", "valhalla"])
def test_minutes_that_round_to_zero_seconds_or_are_not_finite_are_rejected(minutes, provider):
    with pytest.raises(ValueError, match="travel_time_minutes"):
        build_isochrone_request(LAT, LON, minutes, provider=provider)


def test_one_second_is_the_smallest_accepted_contour():
    assert build_isochrone_request(LAT, LON, 1 / 60, provider="ors")["json"]["range"] == [1]


@pytest.mark.parametrize("profile", [
    "foot-hiking", "cycling-road", "cycling-mountain", "cycling-electric", "wheelchair", "",
])
def test_unknown_valhalla_profile_raises_instead_of_driving(profile):
    with pytest.raises(ValueError, match="Unsupported Valhalla profile"):
        build_isochrone_request(LAT, LON, 15, provider="valhalla", profile=profile)


@pytest.mark.parametrize("profile, costing", [
    ("driving-car", "auto"), ("driving-hgv", "truck"), ("cycling-regular", "bicycle"),
    ("foot-walking", "pedestrian"), ("PEDESTRIAN", "pedestrian"), (" auto ", "auto"),
])
def test_supported_valhalla_profiles_still_map(profile, costing):
    req = build_isochrone_request(LAT, LON, 15, provider="valhalla", profile=profile)
    assert req["json"]["costing"] == costing


def test_ors_extra_options_go_in_the_json_body_not_the_query_string():
    req = build_isochrone_request(
        LAT, LON, 10, provider="ors",
        extra_params={"range_type": "distance", "smoothing": 25},
    )
    assert req["params"] == {}
    assert req["json"]["range_type"] == "distance"
    assert req["json"]["smoothing"] == 25
    assert req["json"]["range"] == [600]
