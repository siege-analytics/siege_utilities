"""Compactness metrics are correct across the antimeridian (#1954).

The geographic path took a wrapped-planar centroid in EPSG:4326, so a district
straddling +/-180 (parts at 179 and -179) got a centre near longitude 0 and
was projected into a local AEQD on the wrong side of the globe -- corrupting
Polsby-Popper, Reock and Schwartzberg. The fix takes an antimeridian-safe
centroid (unwrap negative longitudes before averaging, then normalise).

Truth model: a metric is shape-only and longitude-invariant at a fixed
latitude, so an antimeridian-crossing district must score the same (within
1e-3) as the identical shape translated away from +/-180. Before the fix the
crossing shape scored very differently; after it, they agree to ~1e-14.

Tamper check: restore the plain `transform(to_geographic.transform, geom)
.centroid` in `_reproject_geometry` and the crossing-vs-twin assertions red.
"""

import pytest

pytest.importorskip("geopandas")
pytest.importorskip("pyproj")
from shapely.geometry import MultiPolygon, Point, Polygon
from shapely.ops import transform

from siege_utilities.geo.providers.redistricting_data_hub import (
    _antimeridian_safe_centre,
    _compactness_scores,
    polsby_popper,
    reock,
    schwartzberg,
)

_WGS84 = "EPSG:4326"
_METRICS = {"polsby_popper": polsby_popper, "reock": reock, "schwartzberg": schwartzberg}


def _normalise_lon(geom):
    return transform(lambda x, y, z=None: (((x + 180.0) % 360.0) - 180.0, y), geom)


def _two_disks(centre_lon):
    """Two 0.3-degree disks 1 degree apart, centred on *centre_lon*, with
    longitudes normalised into [-180, 180] -- so centre_lon=180 yields a real
    antimeridian crossing (disks at 179.5 and -179.5), not a blob past 180."""
    disks = MultiPolygon(
        [Point(centre_lon - 0.5, 0.0).buffer(0.3), Point(centre_lon + 0.5, 0.0).buffer(0.3)]
    )
    return _normalise_lon(disks)


def _single_box(centre_lon):
    box = Polygon([
        (centre_lon - 0.5, -0.3), (centre_lon + 0.5, -0.3),
        (centre_lon + 0.5, 0.3), (centre_lon - 0.5, 0.3),
    ])
    return _normalise_lon(box)


@pytest.mark.parametrize("shape", ["multipolygon", "single"])
@pytest.mark.parametrize("metric_name", list(_METRICS))
def test_crossing_matches_translated_twin_scalar(shape, metric_name):
    # Crossing district (centred on longitude 180) vs the identical shape at
    # longitude 0; same latitude => geometrically identical, so equal scores.
    if shape == "multipolygon":
        crossing, twin = _two_disks(180.0), _two_disks(0.0)
    else:
        crossing, twin = _single_box(180.0), _single_box(0.0)
    assert crossing.bounds[2] - crossing.bounds[0] > 180.0  # actually crosses

    metric = _METRICS[metric_name]
    crossing_score = metric(crossing, source_crs=_WGS84)
    twin_score = metric(twin, source_crs=_WGS84)
    assert crossing_score == pytest.approx(twin_score, abs=1e-3)
    assert 0.0 < crossing_score <= 1.0 + 1e-9


def test_two_disk_polsby_popper_near_planar_truth():
    # Two separated equal disks have planar Polsby-Popper ~0.5 regardless of
    # where on the globe they sit; the crossing case must hit it too (#1954).
    crossing = _two_disks(180.0)
    assert polsby_popper(crossing, source_crs=_WGS84) == pytest.approx(0.5, abs=1e-3)


def test_crossing_compute_path_matches_scalar_and_twin():
    # The batch/compute path (_compactness_scores) must agree with the scalar
    # path and be antimeridian-safe for all three AEQD metrics.
    crossing, twin = _two_disks(180.0), _two_disks(0.0)
    scores_cross = _compactness_scores(crossing, _WGS84)
    scores_twin = _compactness_scores(twin, _WGS84)
    for name, metric in _METRICS.items():
        assert scores_cross[name] == pytest.approx(metric(crossing, source_crs=_WGS84), abs=1e-9)
        assert scores_cross[name] == pytest.approx(scores_twin[name], abs=1e-3)


def test_ordinary_district_centre_is_plain_centroid_unchanged():
    # A normal district spans < 180 degrees, so the safe centre is exactly the
    # plain centroid -- ordinary geographic results are unchanged by the fix.
    ordinary = _two_disks(-96.0)  # mid-CONUS longitude
    plain = ordinary.centroid
    lon, lat = _antimeridian_safe_centre(ordinary)
    assert (lon, lat) == pytest.approx((plain.x, plain.y), abs=1e-12)


def test_projected_antimeridian_still_scored_correctly():
    # Projected input is handled by the separate projected branch (unchanged);
    # a projected-CRS district near the antimeridian still scores a sane value.
    # UTM zone 60N covers ~174E..180E.
    box = Polygon([(500000, 0), (560000, 0), (560000, 60000), (500000, 60000)])
    score = polsby_popper(box, source_crs="EPSG:32660")
    assert 0.0 < score <= 1.0 + 1e-9
