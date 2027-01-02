"""Mutation-kill coverage for _geographic_crs coordinate-range validation (#2731).

`_check_coordinate` / `_validate_geographic` reject coordinates outside
[-180,180] lon and [-90,90] lat. A mutated limit or comparison silently ACCEPTS
an out-of-range coordinate (bad data reaches H3/S2) or REJECTS a valid one — a
correctness defect. These tests pin the bounds on both code paths: the
shapely `.bounds` path and the GeoJSON-dict coordinate walk, including
Feature / FeatureCollection unwrapping.
"""
from __future__ import annotations

import pytest
from shapely.geometry import LineString, Point

from siege_utilities.geo._geographic_crs import _check_coordinate, _validate_geographic


# ---- _check_coordinate: both range ends ------------------------------------
@pytest.mark.parametrize("value", [180.0, -180.0, 0.0, 179.9, -179.9])
def test_check_coordinate_accepts_in_range(value) -> None:
    _check_coordinate(value, 180, "longitude", "f")  # no raise


@pytest.mark.parametrize("value", [180.5, -180.5, 200.0, -200.0])
def test_check_coordinate_rejects_out_of_range(value) -> None:
    # -180.5 kills the `~limit` (USub->Invert) mutant, which would accept it.
    with pytest.raises(ValueError):
        _check_coordinate(value, 180, "longitude", "f")


# ---- bounds path (shapely geometry) ----------------------------------------
def test_validate_bounds_accepts_edge() -> None:
    _validate_geographic(Point(180.0, 90.0), "f")  # exact edge ok


@pytest.mark.parametrize("geom", [
    # DISTINCT min/max so each of minx/maxx/miny/maxy is isolated — a limit
    # mutated on only one side (e.g. maxx 180->181) must still be caught.
    LineString([(0.0, 0.0), (180.5, 0.0)]),    # maxx out, minx in
    LineString([(-180.5, 0.0), (0.0, 0.0)]),   # minx out, maxx in
    LineString([(0.0, 0.0), (0.0, 90.5)]),     # maxy out, miny in
    LineString([(0.0, -90.5), (0.0, 0.0)]),    # miny out, maxy in
])
def test_validate_bounds_rejects_out_of_range(geom) -> None:
    # Kills the per-bound limit NumberReplacers (180->181, 90->91).
    with pytest.raises(ValueError):
        _validate_geographic(geom, "f")


# ---- GeoJSON-dict coordinate walk ------------------------------------------
def test_validate_geojson_accepts_valid_lon_near_edge() -> None:
    # 179.5 lon must pass; the leaf limit mutated 180->179 would reject it.
    _validate_geographic({"type": "Point", "coordinates": [179.5, 0.0]}, "f")


@pytest.mark.parametrize("coords", [[181.0, 0.0], [0.0, 90.5], [-181.0, 0.0]])
def test_validate_geojson_rejects_out_of_range(coords) -> None:
    with pytest.raises(ValueError):
        _validate_geographic({"type": "Point", "coordinates": coords}, "f")


def test_validate_geojson_accepts_valid_lat_near_edge() -> None:
    # 89.5 lat must pass; the leaf limit mutated 90->89 would reject it.
    _validate_geographic({"type": "Point", "coordinates": [0.0, 89.5]}, "f")


def test_validate_feature_and_featurecollection_recurse() -> None:
    bad_point = {"type": "Point", "coordinates": [181.0, 0.0]}
    with pytest.raises(ValueError):
        _validate_geographic({"type": "Feature", "geometry": bad_point}, "f")
    with pytest.raises(ValueError):
        _validate_geographic({"type": "FeatureCollection",
                              "features": [{"type": "Feature", "geometry": bad_point}]}, "f")


def test_validate_nested_multipoint_checks_all_rings() -> None:
    geom = {"type": "MultiPoint", "coordinates": [[0.0, 0.0], [181.0, 0.0]]}
    with pytest.raises(ValueError):
        _validate_geographic(geom, "f")


def test_validate_empty_coordinates_are_skipped_not_crashed() -> None:
    # Empty coordinate lists must be SKIPPED (len == 0 -> continue). A mutated
    # guard (`< 0` / `== -1`) would fall through to coordinates[0] and raise
    # IndexError instead of validating cleanly.
    _validate_geographic({"type": "MultiPoint", "coordinates": []}, "f")  # no raise


def test_validate_empty_ring_before_bad_coord_still_rejects() -> None:
    # LIFO walk pops the empty list first; `continue`->`break` would abandon the
    # remaining bad coordinate and wrongly accept it.
    geom = {"type": "MultiPoint", "coordinates": [[181.0, 0.0], []]}
    with pytest.raises(ValueError):
        _validate_geographic(geom, "f")
