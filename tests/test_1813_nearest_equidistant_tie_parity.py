"""Cross-engine equidistant-tie contract for ``nearest`` (#1813).

``SparkEngine.nearest`` returns AT MOST ``k`` rows per point: at ``k=1`` an
origin point with two exactly-equidistant targets yields ONE row (the window
``ROW_NUMBER()`` breaks the tie deterministically and truncates). GeoPandas'
``gpd.sjoin_nearest`` has no ``k`` and returns ALL equidistant nearest
matches, so the same input yields TWO rows through the Pandas engine.

This is a deliberate, documented engine difference (see the
``SparkEngine.nearest`` docstring), not a bug. These tests pin the contract so
either side changing silently is caught.

The Spark side runs real Spark SQL with Shapely stand-ins for the two Sedona
functions, mirroring ``tests/test_1463_sparkengine_nearest_rowid.py``.
"""

import pytest


# Origin at (0, 0); two targets exactly equidistant from it (distance 1).
POINTS = [(1, "POINT (0 0)")]
TARGETS = [(10, "POINT (1 0)"), (11, "POINT (-1 0)")]


# ---------------------------------------------------------------------------
# GeoPandas (Pandas engine): returns ALL equidistant ties -> 2 rows at k=1.
# ---------------------------------------------------------------------------

def test_geopandas_nearest_returns_all_equidistant_ties():
    pytest.importorskip("geopandas")
    import geopandas as gpd
    from shapely.geometry import Point

    from siege_utilities.engines.dataframe_engine import PandasEngine

    # A projected CRS is required for distance math; EPSG:3857 metres.
    pts = gpd.GeoDataFrame(
        {"point_id": [1]}, geometry=[Point(0, 0)], crs="EPSG:3857"
    )
    tgts = gpd.GeoDataFrame(
        {"target_id": [10, 11]},
        geometry=[Point(1, 0), Point(-1, 0)],
        crs="EPSG:3857",
    )

    result = PandasEngine().nearest(pts, tgts)
    # Both equidistant targets are returned for the single origin point.
    assert len(result) == 2
    assert set(result["target_id"]) == {10, 11}


# ---------------------------------------------------------------------------
# Spark engine: up-to-k truncation -> exactly 1 row at k=1, deterministically.
# ---------------------------------------------------------------------------

pytestmark_spark = pytest.mark.requires_spark


@pytest.fixture(scope="module")
def tie_engine(real_spark_session):
    pytest.importorskip("shapely")
    from pyspark.sql.types import DoubleType, StringType
    from shapely import wkt

    from siege_utilities.engines.dataframe_engine import SparkEngine

    def distance(left, right):
        if left is None or right is None:
            return None
        return wkt.loads(left).distance(wkt.loads(right))

    session = real_spark_session.newSession()
    session.udf.register("ST_GeomFromText", lambda value: value, StringType())
    session.udf.register("ST_Distance", distance, DoubleType())
    return SparkEngine(session)


@pytest.mark.requires_spark
def test_spark_nearest_truncates_equidistant_ties_to_k(tie_engine):
    session = tie_engine._session
    points = session.createDataFrame(POINTS, "point_id long, geometry string")
    targets = session.createDataFrame(TARGETS, "target_id long, geometry string")

    rows = tie_engine.nearest(points, targets, k=1).collect()

    # Exactly one row for the single origin point (the k=1 cap), unlike the
    # two rows GeoPandas returns for the same equidistant pair.
    assert len(rows) == 1
    row = rows[0]
    assert row.point_id == 1
    # The surviving match is one of the two equidistant targets, at distance 1.
    assert row.target_id in (10, 11)
    assert row.distance == pytest.approx(1.0)


@pytest.mark.requires_spark
def test_spark_nearest_tie_break_is_deterministic(tie_engine):
    """Repeated evaluations pick the same tie-broken target (stable order)."""
    session = tie_engine._session
    points = session.createDataFrame(POINTS, "point_id long, geometry string")
    targets = session.createDataFrame(TARGETS, "target_id long, geometry string")

    chosen = set()
    for _ in range(3):
        rows = tie_engine.nearest(points, targets, k=1).collect()
        assert len(rows) == 1
        chosen.add(rows[0].target_id)
    assert len(chosen) == 1, f"tie-break was not deterministic: {chosen}"
