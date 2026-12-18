"""Regression tests for #1481 — S2 cover of antimeridian-split geometries.

s2_index_polygon / s2_region_cover built one LatLngRect from poly.bounds. For a
geometry split at the antimeridian (TIGER ships Alaska's Aleutians as a
MultiPolygon with parts on both sides of 180 deg), the bounds span -180..180, so
the coverer covered the entire latitude band (Russia, Canada, Scandinavia) —
about 8.6M level-12 cells.

The fix covers each part's own (narrow) bbox and unions the result. These tests
use a coarse level so the v4.0.0 whole-band enumeration is still runnable; they
assert the cover contains no cell whose centre sits near longitude 0.
"""

from __future__ import annotations

import pytest

s2sphere = pytest.importorskip("s2sphere")
pytest.importorskip("shapely")

from shapely.geometry import MultiPolygon, box  # noqa: E402

from siege_utilities.geo import s2_utils  # noqa: E402


# Two Aleutian-style parts straddling the antimeridian.
ALEUTIAN = MultiPolygon([
    box(172.4, 51.0, 179.99, 53.0),
    box(-179.99, 51.0, -129.9, 71.4),
])


def _centre_lng(cell_id: int) -> float:
    return s2sphere.CellId(cell_id).to_lat_lng().lng().degrees


class TestRegionCover:
    def test_no_cell_near_longitude_zero(self):
        ids = s2_utils.s2_region_cover(ALEUTIAN, max_cells=200)
        assert ids, "cover should be non-empty"
        assert all(not (-1.0 <= _centre_lng(cid) <= 1.0) for cid in ids)
        # every covered cell sits on one side of the antimeridian
        assert all(abs(_centre_lng(cid)) > 120.0 for cid in ids)


class TestIndexPolygonNoRefine:
    def test_band_not_enumerated_across_meridian(self):
        # refine=False exposes the raw bbox cover. A coarse level keeps the
        # v4.0.0 whole-band cover small enough to run.
        ids = s2_utils.s2_index_polygon(ALEUTIAN, level=6, refine=False)
        assert ids
        assert all(not (-1.0 <= _centre_lng(cid) <= 1.0) for cid in ids)


class TestSinglePartStillWorks:
    def test_normal_polygon_unaffected(self):
        single = box(172.4, 51.0, 179.99, 53.0)
        ids = s2_utils.s2_index_polygon(single, level=6, refine=False)
        assert ids
        assert all(_centre_lng(cid) > 120.0 for cid in ids)


class TestUnboundedBboxGuard:
    def test_fixed_level_refuses_globe_spanning_bbox(self):
        # A single polygon whose bbox genuinely spans the globe at a fine
        # level would enumerate millions of cells; refuse instead.
        world = box(-179.9, -89.9, 179.9, 89.9)
        with pytest.raises(ValueError, match="(?i)cell"):
            s2_utils.s2_index_polygon(world, level=14, refine=False)
