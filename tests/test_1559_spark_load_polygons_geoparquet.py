"""SparkEngine.load_polygons GeoParquet contract (#1559).

GeoParquet stores geometry as binary WKB, which every SparkEngine spatial
method (ST_GeomFromText) and to_geodataframe (parses only str) reject. The
parquet branch must convert WKB -> engine-native WKT, honour crs and
geometry_col, and reject unsupported formats.

Runs real Spark SQL with Shapely stand-ins for the two Sedona functions used
by assign_boundaries, mirroring tests/test_1463_sparkengine_nearest_rowid.py.
"""

import os

import pytest

pytestmark = pytest.mark.requires_spark


def _write_geoparquet(path, *, crs="EPSG:4326"):
    import geopandas as gpd
    from shapely.geometry import box
    gdf = gpd.GeoDataFrame(
        {"pid": [1, 2]},
        geometry=[box(0, 0, 10, 10), box(20, 20, 30, 30)],
        crs=crs,
    )
    gdf.to_parquet(path)
    return gdf


@pytest.fixture(scope="module")
def spark_engine(real_spark_session):
    pytest.importorskip("geopandas")
    pytest.importorskip("pyarrow")
    from siege_utilities.engines.dataframe_engine import SparkEngine
    return SparkEngine(real_spark_session.newSession())


def test_geoparquet_geometry_is_wkt_not_binary(spark_engine, tmp_path):
    """The loaded geometry column is WKT strings usable by to_geodataframe."""
    import geopandas as gpd

    path = os.path.join(str(tmp_path), "polys.parquet")
    _write_geoparquet(path)

    df = spark_engine.load_polygons(path)
    assert "geometry" in df.columns
    # Every geometry value is a WKT string, not WKB bytes.
    geoms = [row.geometry for row in df.select("geometry").collect()]
    assert all(isinstance(g, str) and g.startswith("POLYGON") for g in geoms), geoms

    # to_geodataframe must parse it into real polygons (fails on binary WKB).
    gdf = spark_engine.to_geodataframe(df)
    assert isinstance(gdf, gpd.GeoDataFrame)
    assert gdf.geometry.geom_type.eq("Polygon").all()


def test_geoparquet_honours_geometry_col(spark_engine, tmp_path):
    path = os.path.join(str(tmp_path), "polys2.parquet")
    _write_geoparquet(path)
    df = spark_engine.load_polygons(path, geometry_col="shape")
    assert "shape" in df.columns
    assert "geometry" not in df.columns
    vals = [row.shape for row in df.select("shape").collect()]
    assert all(isinstance(v, str) and v.startswith("POLYGON") for v in vals)


def test_geoparquet_honours_crs_reprojects(spark_engine, tmp_path):
    """load_polygons(crs=EPSG:3857) stores metre coordinates, not degrees."""
    from shapely import wkt

    path = os.path.join(str(tmp_path), "polys3.parquet")
    _write_geoparquet(path, crs="EPSG:4326")  # degrees on disk

    df = spark_engine.load_polygons(path, crs="EPSG:3857")
    first = df.select("geometry").collect()[0].geometry
    geom = wkt.loads(first)
    # EPSG:3857 metres: the 10-degree box reprojects to ~1.1e6 m, far beyond
    # any degree value, proving a reprojection happened (not a relabel).
    maxx = max(x for x, _ in geom.exterior.coords)
    assert maxx > 100000, f"expected projected metres, got {maxx}"


def test_loaded_polygons_consumed_by_a_spatial_method(spark_engine, tmp_path):
    """The loaded frame flows through a SparkEngine spatial method that wraps
    the geometry column in ST_GeomFromText.

    This is the concrete failure the issue describes: on v4.0.0 the geometry
    column was binary WKB, so ST_GeomFromText(geometry) rejected it. We use
    ``nearest`` (ST_GeomFromText applied in a projection, with Shapely
    stand-ins) rather than ``assign_boundaries`` only because Spark forbids a
    *Python* UDF in a JOIN ON clause -- Sedona's native ST_Contains has no
    such restriction, but the stand-in used for a dependency-free test does.
    If the loaded column were binary, the ST_Distance stand-in's wkt.loads
    would raise and this test would fail.
    """
    from pyspark.sql.types import DoubleType, StringType
    from shapely import wkt

    session = spark_engine._session
    session.udf.register("ST_GeomFromText", lambda v: v, StringType())

    def distance(left, right):
        if left is None or right is None:
            return None
        return wkt.loads(left).distance(wkt.loads(right))

    session.udf.register("ST_Distance", distance, DoubleType())

    path = os.path.join(str(tmp_path), "polys4.parquet")
    _write_geoparquet(path)
    polys = spark_engine.load_polygons(path)

    # A point nearest the first box (0,0,10,10) centroid.
    points = session.createDataFrame(
        [(100, "POINT (5 5)")], "point_id long, geometry string"
    )
    result = spark_engine.nearest(points, polys, k=1)
    rows = result.collect()
    assert len(rows) == 1
    # It matched a polygon (pid carried over) at distance 0 (point inside box).
    assert rows[0].pid == 1
    assert rows[0].distance == pytest.approx(0.0)


def test_unsupported_format_raises_valueerror(spark_engine, tmp_path):
    path = os.path.join(str(tmp_path), "whatever.dat")
    with pytest.raises(ValueError, match=r"Unsupported format 'geojsn'"):
        spark_engine.load_polygons(path, format="geojsn")  # typo
