"""#1844: spatial_transformations DuckDB write-mode demonstrated + executed.

Non-destructive default (``if_exists='fail'``) and explicit replace, via
``SpatialDataTransformer.convert_format(gdf, 'duckdb', ...)``. DuckDB is
in-process, so this runs in the ordinary (geo) test legs — no live server.

CRS note: the spatial_transformations DuckDB conversion path does NOT record a
CRS (it stores geometry as WKT only), so a round-trip reads ``crs=None`` — a
documented gap tracked in #2036, NOT a behaviour demonstrated here. CRS
preservation is exercised on the PostGIS path in
``tests/test_1844_spatial_write_mode_postgis.py`` (test-postgis lane).
"""
import pytest

duckdb = pytest.importorskip("duckdb")
gpd = pytest.importorskip("geopandas")
shapely_geometry = pytest.importorskip("shapely.geometry")
Point = shapely_geometry.Point

from siege_utilities.geo.spatial_transformations import SpatialDataTransformer


def _gdf(n):
    return gpd.GeoDataFrame(
        {"id": list(range(n))},
        geometry=[Point(i, i) for i in range(n)],
        crs="EPSG:4326",
    )


def _row_count(db_path, table):
    with duckdb.connect(db_path) as con:
        return con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_duckdb_write_mode_fail_default_refuses_an_existing_table(tmp_path):
    db = str(tmp_path / "s.duckdb")
    t = SpatialDataTransformer()
    t.convert_format(_gdf(2), "duckdb", db_path=db, table_name="places")
    assert _row_count(db, "places") == 2
    # Default if_exists='fail' is non-destructive: a second write to the same
    # table raises rather than silently keeping or overwriting (#1818/#1586).
    with pytest.raises(ValueError, match="already exists"):
        t.convert_format(_gdf(3), "duckdb", db_path=db, table_name="places")
    assert _row_count(db, "places") == 2  # original data untouched


def test_duckdb_write_mode_replace_overwrites(tmp_path):
    db = str(tmp_path / "s.duckdb")
    t = SpatialDataTransformer()
    t.convert_format(_gdf(2), "duckdb", db_path=db, table_name="places")
    t.convert_format(
        _gdf(5), "duckdb", db_path=db, table_name="places", if_exists="replace"
    )
    assert _row_count(db, "places") == 5
