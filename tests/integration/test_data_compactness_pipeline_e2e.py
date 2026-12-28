"""End-to-end districting-compactness pipeline (#2657).

Exercises the public ``siege_utilities.data`` compactness surface as a real
workflow: synthesize a two-district GeoDataFrame of known shapes, run the
batch ``compute_compactness`` report, and assert every score against the
geometric invariants of those shapes (a square's Polsby-Popper is pi/4; a
near-circle approaches 1.0; every convex shape has a convex-hull ratio of 1.0).
The single-geometry primitives are cross-checked against the batch report.

No network; skips cleanly where shapely/geopandas are unavailable (e.g. the
geo-without-GDAL leg). Closes the #2657 gap: the ``data`` compactness metrics
were reachable only implicitly -- no asserted end-to-end rig pinned their
numeric outcomes. (Synthetic row-count generation is already covered by the
Spark export pipeline E2E; this rig runs with no Spark dependency.)
"""

import math

import pytest

gpd = pytest.importorskip("geopandas")
shapely_geometry = pytest.importorskip("shapely.geometry")

from siege_utilities.data import (  # noqa: E402  (after importorskip)
    compute_compactness,
    convex_hull_ratio,
    polsby_popper,
    reock,
    schwartzberg,
)

Polygon = shapely_geometry.Polygon
Point = shapely_geometry.Point


@pytest.fixture
def two_districts():
    square = Polygon([(0, 0), (0, 1), (1, 1), (1, 0)])
    near_circle = Point(5, 5).buffer(1.0, resolution=256)
    gdf = gpd.GeoDataFrame(
        {"GEOID": ["square", "circle"]},
        geometry=[square, near_circle],
        crs="EPSG:3857",
    )
    return gdf, square, near_circle


@pytest.mark.e2e
class TestDataCompactnessPipelineE2E:
    def test_single_geometry_primitives_hit_known_invariants(self, two_districts):
        _, square, near_circle = two_districts
        # A unit square: Polsby-Popper == pi/4, Schwartzberg == its sqrt-reciprocal
        # relation, convex-hull ratio == 1 (the square is its own hull).
        assert math.isclose(polsby_popper(square), math.pi / 4, rel_tol=1e-9)
        # Schwartzberg here is the square root of Polsby-Popper for this shape.
        assert math.isclose(schwartzberg(square), math.sqrt(math.pi / 4), rel_tol=1e-9)
        assert math.isclose(convex_hull_ratio(square), 1.0, rel_tol=1e-9)
        assert math.isclose(reock(square), 2.0 / math.pi, rel_tol=1e-6)
        # A fine-resolution disc is almost maximally compact on every metric.
        assert polsby_popper(near_circle) == pytest.approx(1.0, abs=1e-3)
        assert reock(near_circle) == pytest.approx(1.0, abs=1e-2)
        assert convex_hull_ratio(near_circle) == pytest.approx(1.0, abs=1e-6)

    def test_batch_report_matches_primitives_and_orders_shapes(self, two_districts):
        gdf, square, near_circle = two_districts
        report = compute_compactness(gdf)

        assert list(report["district_id"]) == ["square", "circle"]
        assert set(report.columns) >= {
            "district_id",
            "polsby_popper",
            "reock",
            "convex_hull_ratio",
            "schwartzberg",
        }

        rows = report.set_index("district_id")
        # Batch rows agree with the single-geometry primitives.
        assert rows.loc["square", "polsby_popper"] == pytest.approx(
            polsby_popper(square), rel=1e-3
        )
        assert rows.loc["circle", "polsby_popper"] == pytest.approx(
            polsby_popper(near_circle), rel=1e-3
        )
        # The disc is strictly more compact than the square on every ratio metric.
        for metric in ("polsby_popper", "reock", "schwartzberg"):
            assert rows.loc["circle", metric] > rows.loc["square", metric]
        # Both shapes are convex -> hull ratio of 1 for each.
        assert rows.loc["square", "convex_hull_ratio"] == pytest.approx(1.0, abs=1e-6)
        assert rows.loc["circle", "convex_hull_ratio"] == pytest.approx(1.0, abs=1e-6)
