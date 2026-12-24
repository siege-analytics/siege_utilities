"""compute_area_weights must respect working-CRS support (#1951).

compute_area_weights measured source-target overlap only from the equal-area
(ESRI:54009) projection. A pair that shares just an edge -- zero overlap in the
working CRS -- can still produce a thin projected/densified sliver, which earned
the pair a spurious record (and, on some PROJ versions, a positive
source_fraction). The interpolation backends in #1767 already decide support
per pair in the working CRS via ``_supported_pairs``; compute_area_weights is a
separate public function that was not changed, so crosswalk output and
compute_area_weights disagreed on support.

The fix reuses ``_supported_pairs`` to filter the projected overlay, so only
working-CRS-supported pairs are recorded.

Tamper check for each test: delete the ``if (src_i, tgt_i) not in
supported_pairs: continue`` guard in ``compute_area_weights`` and these reds --
the touching pair reappears as a record.
"""

import pytest

gpd = pytest.importorskip("geopandas")
pytest.importorskip("shapely")

from shapely.geometry import Polygon, box

from siege_utilities.geo.interpolation import compute_area_weights


# A western polygon whose eastern edge is split across several latitudes and an
# adjacent eastern box sharing exactly the x=0 meridian. Their working-CRS
# intersection is a zero-area edge; only the equal-area reprojection can turn it
# into a sliver.
_WEST_TOUCH = Polygon([(-2, 0), (0, 0), (0, 1), (0, 2), (0, 3), (-2, 3)])
_EAST = box(0, 0, 2, 3)


def test_edge_touching_pair_gets_no_weight():
    source = gpd.GeoDataFrame(geometry=[_WEST_TOUCH], crs="EPSG:4326")
    target = gpd.GeoDataFrame(geometry=[_EAST], crs="EPSG:4326")

    # Precondition: zero overlap in the working CRS -- a pure edge touch.
    assert _WEST_TOUCH.intersection(_EAST).area == 0.0

    weights = compute_area_weights(source, target)
    # No working-CRS support -> no record (no spurious sliver weight).
    assert len(weights) == 0


def test_real_overlap_still_weighted_alongside_a_touch():
    # Source 0 only touches the target (meridian edge); source 1 genuinely
    # overlaps the target over x in [0, 1]. Only source 1 may be weighted.
    west_overlap = box(-1, 0, 1, 3)
    source = gpd.GeoDataFrame(geometry=[_WEST_TOUCH, west_overlap], crs="EPSG:4326")
    target = gpd.GeoDataFrame(geometry=[_EAST], crs="EPSG:4326")

    weights = compute_area_weights(source, target)

    assert len(weights) == 1
    row = weights.iloc[0]
    assert int(row["source_idx"]) == 1  # the touching source 0 is dropped
    assert int(row["target_idx"]) == 0
    # west_overlap area 6, intersection 3 -> source_fraction 0.5;
    # east area 6, intersection 3 -> target_fraction 0.5.
    assert row["source_fraction"] == pytest.approx(0.5, abs=1e-6)
    assert row["target_fraction"] == pytest.approx(0.5, abs=1e-6)


def test_genuine_full_overlap_unaffected():
    # A pair with real, non-sliver overlap must keep its weight unchanged.
    source = gpd.GeoDataFrame(geometry=[box(0, 0, 2, 2)], crs="EPSG:4326")
    target = gpd.GeoDataFrame(geometry=[box(0, 0, 1, 2)], crs="EPSG:4326")

    weights = compute_area_weights(source, target)

    assert len(weights) == 1
    row = weights.iloc[0]
    assert row["source_fraction"] == pytest.approx(0.5, abs=1e-6)
    assert row["target_fraction"] == pytest.approx(1.0, abs=1e-6)
