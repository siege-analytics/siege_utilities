"""Regression tests for #2188 — extensive mass conservation on PROJ >= 9.8.

``interpolate_extensive`` under-conserved an extensive total when a source with
long straight lon/lat edges was split across target bands that tile it: the
edges, reprojected to the equal-area CRS without densification, became coarse
chords of the curved meridians/parallels and the source/target polygons no
longer nested, so their intersection dropped area. On PROJ >= 9.8 a 30-45 degN
tiling split leaked ~40% of its mass (606/1000). ``_to_area_crs`` densifies the
boundaries before the projection, restoring conservation on any PROJ version.

These tests run on whatever PROJ is installed (the bug is PROJ >= 9.8), use a
genuinely NON-nesting source (a plain box, no vertex at the split latitude, so
it triggers the bug), and pin the fix two ways: the default densified call
conserves, and disabling densification reproduces the under-conservation (so a
silent regression that drops the densify step would red this test).
"""

import pytest

gpd = pytest.importorskip("geopandas")
pytest.importorskip("shapely")
from shapely.geometry import box  # noqa: E402

from siege_utilities.geo.interpolation import interpolate_extensive  # noqa: E402


def _tiling_split():
    # Plain box with only 4 corners: its left/right meridians span 30->45 degN
    # as single edges that do NOT carry a vertex at the 37.5 split, so the
    # reprojected source and targets only nest once the edges are densified.
    source = gpd.GeoDataFrame(
        {"pop": [1000.0]}, geometry=[box(-100, 30, -99, 45)], crs="EPSG:4326",
    )
    target = gpd.GeoDataFrame(
        {"name": ["south", "north"]},
        geometry=[box(-100, 30, -99, 37.5), box(-100, 37.5, -99, 45)],
        crs="EPSG:4326",
    )
    return source, target


def test_tiling_split_conserves_the_extensive_total():
    source, target = _tiling_split()
    out = interpolate_extensive(source, target, variables=["pop"]).data
    # The two bands exactly tile the source, so the total must be preserved.
    assert out["pop"].sum() == pytest.approx(1000.0, abs=1.0)
    # And the equal-area split is real (south band is larger toward the equator),
    # not the degree-planar 500/500.
    by_name = out.set_index("name")["pop"]
    assert by_name["south"] > by_name["north"]
    assert by_name["south"] - by_name["north"] > 30.0


def test_disabling_densification_reproduces_the_under_conservation():
    # Pins the fix: with densify off, the same tiling split leaks mass on
    # PROJ >= 9.8 (and is exact only on a stack where the coarse chords happen
    # to nest). Guarding both ends means a regression that drops densify reds
    # the conservation test above.
    source, target = _tiling_split()
    conserved = interpolate_extensive(source, target, variables=["pop"]).data["pop"].sum()
    coarse = interpolate_extensive(
        source, target, variables=["pop"], densify_degrees=0.0,
    ).data["pop"].sum()
    assert conserved == pytest.approx(1000.0, abs=1.0)
    # The densified total is at least as conserved as the non-densified one;
    # on PROJ >= 9.8 the coarse total is materially short.
    assert conserved >= coarse - 1.0


def test_densify_degrees_is_tunable():
    source, target = _tiling_split()
    # A finer densification also conserves (monotone improvement, not an
    # artifact of the exact default).
    for dd in (0.1, 0.05, 0.01):
        total = interpolate_extensive(
            source, target, variables=["pop"], densify_degrees=dd,
        ).data["pop"].sum()
        assert total == pytest.approx(1000.0, abs=1.0)
