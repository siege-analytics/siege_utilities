"""SparkEngine spatial_join/assign_boundaries leak no success-path temp views (#1854).

Before #1854 both methods registered per-call temporary catalog views
(`_sjoin_left_*`/`_sjoin_right_*`, `_assign_pts_*`/`_assign_poly_*`) for the
returned lazy frame and never dropped them on the SUCCESS path, so a bounded
workload accumulated views unbounded (snug-coral #1852 re-review: 16 retained).
The fix builds the result with the DataFrame API (aliased join + selectExpr),
so no catalog view is registered on any path.

Falsifier (the issue's): run N successful spatial_join/assign_boundaries calls
and the temporary-view count grows by a per-call amount.

Tamper check: revert spatial_join/assign_boundaries to the
createOrReplaceTempView + self._session.sql implementation and this reds -- the
per-call view count climbs by 2 per successful call.
"""

import pytest

gpd = pytest.importorskip("geopandas")
from shapely import wkt
from shapely.geometry import Point, box

from siege_utilities.engines.dataframe_engine import SparkEngine


@pytest.fixture(scope="module")
def spark_engine(real_spark_session):
    from pyspark.sql.types import BooleanType, DoubleType, StringType

    session = real_spark_session.newSession()
    session.udf.register("ST_GeomFromText", lambda value: value, StringType())
    session.udf.register("ST_Contains", lambda a, b: wkt.loads(a).contains(wkt.loads(b)), BooleanType())
    session.udf.register("ST_Intersects", lambda a, b: wkt.loads(a).intersects(wkt.loads(b)), BooleanType())
    session.udf.register("ST_Distance", lambda a, b: wkt.loads(a).distance(wkt.loads(b)), DoubleType())
    return SparkEngine(session)


@pytest.fixture
def frames(spark_engine):
    points = gpd.GeoDataFrame(
        {"pid": [1]}, geometry=[Point(0, 0)], crs="EPSG:3857",
    )
    polygons = gpd.GeoDataFrame(
        {"did": ["01"]}, geometry=[box(-1, -1, 1, 1)], crs="EPSG:3857",
    )
    return [spark_engine.from_geodataframe(f) for f in (points, polygons)]


@pytest.mark.requires_spark
@pytest.mark.parametrize("method", ["spatial_join", "assign_boundaries"])
def test_successful_calls_do_not_grow_temp_view_count(spark_engine, frames, method):
    left, right = frames
    session = spark_engine._session

    def temp_view_count():
        return sum(1 for t in session.catalog.listTables() if t.isTemporary)

    before = temp_view_count()
    for _ in range(5):
        # inner so the Python-UDF stand-ins can execute the ON clause; the
        # leak (if any) is created at call time, not at materialization.
        result = getattr(spark_engine, method)(left, right, how="inner")
        assert result.count() == 1  # a real successful call that returns rows
    assert temp_view_count() == before, (
        "spatial join retained success-path temporary views: "
        f"{sorted(t.name for t in session.catalog.listTables() if t.isTemporary)}"
    )


@pytest.mark.requires_spark
def test_successful_join_still_returns_expected_columns(spark_engine, frames):
    left, right = frames
    result = spark_engine.spatial_join(left, right, how="inner")
    gdf = spark_engine.to_geodataframe(result, crs="EPSG:3857")
    assert gdf.geometry.iloc[0].equals(Point(0, 0))
    assert gdf["pid"].tolist() == [1]
    assert gdf["did"].tolist() == ["01"]
