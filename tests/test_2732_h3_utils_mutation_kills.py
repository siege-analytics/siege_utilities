"""Mutation-kill coverage for ``siege_utilities.geo.h3_utils`` (#2732, part of
#2655).

H3 is the geo-lite spatial-index fallback; a wrong cell, a wrong resolution, or
a dropped coordinate-range check mislocates points silently. The mutation audit
surfaced survivors in the correctness-critical clusters below; each test pins
the exact behaviour cosmic-ray mutated.

Clusters:
* resolution bounds 0..15 in ``h3_index_points`` / ``h3_index_polygon``
* the default resolution (8) of the three public entry points
* the lon/lat coordinate-range validation (±180 / ±90)
* the Polygon / MultiPolygon geom-type dispatch + unsupported-type guard
* ``_polyfill_single`` outer-ring / holes / (lat, lng) ordering
* ``h3_spatial_join`` geometry-column exclusion, empty-match shape, index reset
* ``h3_resolution_for_area`` nearest-resolution selection (a dense target sweep
  + tier-midpoint boundaries pin every area constant whose perturbation would
  change a selected resolution)

Requires h3>=4 (installed); the h3-v3 fallback branches and the h3-absent
``_require_h3`` path are triaged separately (see mutation/triage/h3_utils.md).
"""

import pandas as pd
import pytest

# h3 is absent on the "geo without GDAL" CI leg; the whole module then has
# nothing to exercise (h3_utils requires h3), so skip rather than error at
# collection.
h3 = pytest.importorskip("h3")

from siege_utilities.geo.h3_utils import (  # noqa: E402
    h3_index_points,
    h3_index_polygon,
    h3_resolution_for_area,
    h3_spatial_join,
)


# --- resolution bounds (lines 110, 163) -------------------------------------

@pytest.mark.parametrize("bad", [-1, 16, 100])
def test_index_points_rejects_out_of_range_resolution(bad):
    df = pd.DataFrame({"lat": [0.0], "lon": [0.0]})
    with pytest.raises(ValueError):
        h3_index_points(df, "lat", "lon", resolution=bad)


@pytest.mark.parametrize("ok", [0, 15])
def test_index_points_accepts_boundary_resolution(ok):
    df = pd.DataFrame({"lat": [10.0], "lon": [20.0]})
    out = h3_index_points(df, "lat", "lon", resolution=ok)
    assert h3.get_resolution(out.iloc[0]) == ok


@pytest.mark.parametrize("bad", [-1, 16])
def test_index_polygon_rejects_out_of_range_resolution(bad):
    poly = {"type": "Polygon", "coordinates": [[[0, 0], [0, 1], [1, 1], [1, 0], [0, 0]]]}
    with pytest.raises(ValueError):
        h3_index_polygon(poly, resolution=bad)


@pytest.mark.parametrize("ok", [0, 15])
def test_index_polygon_accepts_boundary_resolution(ok):
    """res 0 and 15 are valid for h3_index_polygon — kills the guard's
    `< 0` -> `<= 0` / `> 15` -> `>= 15` mutants (line 163) that would wrongly
    reject a valid boundary resolution. The polygon is sized to the resolution
    so res-15 does not enumerate billions of cells."""
    # box side ~= 2x the hex edge length at this resolution (in degrees)
    edge_deg = h3.average_hexagon_edge_length(ok, "km") / 111.0
    side = max(edge_deg * 2.0, 1e-5)
    lat0, lon0 = 40.0, -75.0
    ring = [[lon0, lat0], [lon0, lat0 + side], [lon0 + side, lat0 + side],
            [lon0 + side, lat0], [lon0, lat0]]
    cells = h3_index_polygon({"type": "Polygon", "coordinates": [ring]}, resolution=ok)
    assert isinstance(cells, set)
    if cells:
        assert all(h3.get_resolution(c) == ok for c in cells)


# --- default resolution = 8 (lines 90, 137, 225) ----------------------------

def test_index_points_default_resolution_is_8():
    df = pd.DataFrame({"lat": [40.0], "lon": [-75.0]})
    out = h3_index_points(df, "lat", "lon")  # no resolution -> default
    assert h3.get_resolution(out.iloc[0]) == 8


def test_index_polygon_default_resolution_is_8():
    poly = {"type": "Polygon",
            "coordinates": [[[-75.0, 40.0], [-75.0, 40.1], [-74.9, 40.1], [-74.9, 40.0], [-75.0, 40.0]]]}
    cells = h3_index_polygon(poly)  # default res
    assert cells
    assert all(h3.get_resolution(c) == 8 for c in cells)


# --- coordinate-range validation (lines 123, 124) ---------------------------

@pytest.mark.parametrize("lat, lon", [(0.0, 181.0), (0.0, -181.0), (91.0, 0.0), (-91.0, 0.0)])
def test_index_points_rejects_out_of_range_coordinates(lat, lon):
    df = pd.DataFrame({"lat": [lat], "lon": [lon]})
    with pytest.raises(ValueError):
        h3_index_points(df, "lat", "lon", resolution=8)


@pytest.mark.parametrize("lat, lon", [(89.9, 179.9), (-89.9, -179.9)])
def test_index_points_accepts_near_boundary_coordinates(lat, lon):
    """Just-inside coordinates are valid — kills a threshold tightened below ±180/±90."""
    df = pd.DataFrame({"lat": [lat], "lon": [lon]})
    out = h3_index_points(df, "lat", "lon", resolution=5)
    assert h3.get_resolution(out.iloc[0]) == 5


# --- geom-type dispatch + unsupported guard (lines 172, 174) ----------------

def test_polygon_and_multipolygon_dispatch_differ_and_cover():
    square = [[-75.0, 40.0], [-75.0, 40.2], [-74.8, 40.2], [-74.8, 40.0], [-75.0, 40.0]]
    far = [[10.0, 10.0], [10.0, 10.2], [10.2, 10.2], [10.2, 10.0], [10.0, 10.0]]
    poly = {"type": "Polygon", "coordinates": [square]}
    multi = {"type": "MultiPolygon", "coordinates": [[square], [far]]}
    poly_cells = h3_index_polygon(poly, resolution=7)
    multi_cells = h3_index_polygon(multi, resolution=7)
    assert poly_cells
    # MultiPolygon must cover the union of both parts -> strict superset of the single square.
    assert poly_cells < multi_cells


def test_unsupported_geom_type_raises_type_error():
    bad = {"type": "LineString", "coordinates": [[0, 0], [1, 1]]}
    with pytest.raises(TypeError):
        h3_index_polygon(bad, resolution=7)


# --- _polyfill_single outer/holes/(lat,lng) ordering (lines 207, 208, 211) --

def test_polygon_with_hole_excludes_hole_cells():
    """Outer ring [0] filled, hole ring [1:] subtracted. Kills the outer-index
    NumberReplacer (207), the holes-slice bound (208) and the (lat,lng) swap (211)."""
    outer = [[-75.0, 40.0], [-75.0, 41.0], [-74.0, 41.0], [-74.0, 40.0], [-75.0, 40.0]]
    hole = [[-74.8, 40.2], [-74.8, 40.8], [-74.2, 40.8], [-74.2, 40.2], [-74.8, 40.2]]
    solid = h3_index_polygon({"type": "Polygon", "coordinates": [outer]}, resolution=6)
    holed = h3_index_polygon({"type": "Polygon", "coordinates": [outer, hole]}, resolution=6)
    assert holed, "holed polygon must still yield the ring of cells"
    assert holed < solid, "the hole must remove interior cells"
    # (lat, lng) ordering: the cells must actually sit in the polygon's lon/lat box.
    for c in solid:
        lat, lng = h3.cell_to_latlng(c)
        assert -75.5 < lng < -73.5 and 39.5 < lat < 41.5


# --- h3_spatial_join (lines 281, 296, 298, 300, 311) ------------------------

def _polys_gdf():
    import geopandas as gpd
    from shapely.geometry import Polygon
    a = Polygon([(-75.0, 40.0), (-75.0, 40.5), (-74.5, 40.5), (-74.5, 40.0)])
    b = Polygon([(-74.5, 40.0), (-74.5, 40.5), (-74.0, 40.5), (-74.0, 40.0)])
    # "area" sorts BEFORE "geometry"; "region" AFTER -> a `col > "geometry"`
    # mutant of the exclusion predicate would drop "area" but keep "region".
    return gpd.GeoDataFrame(
        {"area": [10, 20], "region": ["A", "B"], "geometry": [a, b]}, crs="EPSG:4326"
    )


def test_spatial_join_matches_and_excludes_only_geometry_column():
    pts = pd.DataFrame({"lat": [40.25, 40.25], "lon": [-74.75, -74.25], "pid": [1, 2]})
    out = h3_spatial_join(pts, _polys_gdf(), "lat", "lon", resolution=8, polygon_id_col="region")
    assert "geometry" not in out.columns            # geometry dropped
    # every NON-geometry attribute kept, incl. one sorting before "geometry"
    # (kills `col != "geometry"` -> `col > "geometry"` / `is not`, lines 281)
    assert "region" in out.columns and "area" in out.columns
    assert set(out["region"]) == {"A", "B"}
    assert set(out["area"]) == {10, 20}
    # reset_index(drop=True): no leftover "index"/"level_0" column, clean RangeIndex
    assert "index" not in out.columns and "level_0" not in out.columns  # kills 311
    assert list(out.index) == list(range(len(out)))


def test_spatial_join_empty_match_has_no_internal_columns():
    # points far from every polygon -> no match
    pts = pd.DataFrame({"lat": [0.0], "lon": [0.0], "pid": [1]})
    out = h3_spatial_join(pts, _polys_gdf(), "lat", "lon", resolution=8, polygon_id_col="region")
    assert out.empty
    assert "_h3_index" not in out.columns            # kills inplace drop True->False (300)
    assert "_poly_id" not in out.columns
    # every non-geometry attribute column present (kills extra-col loop/guard 296/298,
    # incl. `col != "geometry"` -> `col > "geometry"` which would drop "area")
    assert "region" in out.columns and "area" in out.columns
    assert "geometry" not in out.columns


# --- h3_resolution_for_area selection sweep (lines 67-75 area constants) -----

# (target_km2, expected_resolution) computed from the correct reference table;
# any area-constant perturbation that moves a selection boundary flips one row.
_SWEEP = [
    (1e-06, 15), (3e-06, 14), (1e-05, 14), (1.8e-05, 13), (0.0001, 13),
    (0.000178, 12), (0.001, 11), (0.005623, 11), (0.01, 10), (0.031623, 10),
    (0.056234, 9), (0.1, 9), (0.316228, 8), (1.0, 8), (1.778279, 8),
    (3.162278, 7), (10.0, 7), (17.782794, 6), (56.234133, 6), (100.0, 5),
    (562.341325, 5), (1000.0, 4), (3162.27766, 4), (5623.413252, 3),
    (31622.776602, 3), (56234.132519, 2), (177827.941004, 2),
    (316227.766017, 1), (1000000.0, 1), (1778279.410039, 0), (3162277.660168, 0),
]


@pytest.mark.parametrize("target, expected", _SWEEP)
def test_resolution_for_area_selection(target, expected):
    assert h3_resolution_for_area(target) == expected


# tier-midpoint boundaries: just above the geometric mean picks the coarser
# (lower) res, just below picks the finer (higher) res.
_MIDS = [
    (1630068.18, 0, 1), (230066.78, 1, 2), (32798.97, 2, 3), (4684.09, 3, 4),
    (669.12, 4, 5), (95.59, 5, 6), (13.655, 6, 7), (1.9503, 7, 8),
    (0.27818, 8, 9), (0.039686, 9, 10),
]


@pytest.mark.parametrize("gm, res_above, res_below", _MIDS)
def test_resolution_for_area_tier_midpoints(gm, res_above, res_below):
    assert h3_resolution_for_area(gm * 1.02) == res_above
    assert h3_resolution_for_area(gm * 0.98) == res_below


def test_resolution_for_area_rejects_nonpositive():
    for bad in (0, -1.0, -100.0):
        with pytest.raises(ValueError):
            h3_resolution_for_area(bad)
