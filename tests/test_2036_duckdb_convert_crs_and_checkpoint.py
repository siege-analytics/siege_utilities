"""#2036 spatial-connector follow-ups (from the #1818 review).

Item 1: ``convert_spatial_format(..., 'duckdb')`` must store the source CRS in
the table comment so a CRS-aware read (``DuckDBConnector.download_spatial_data``)
reads it back with the stored CRS instead of ``None``.

Item 2: a DuckDB ``CHECKPOINT`` is a non-row maintenance call and must return an
affected-row count of ``-1`` like the other non-row statements, not an empty
frame — while a genuinely row-returning ``CALL`` (e.g. ``pragma_version()``) is
left alone.
"""

import geopandas as gpd
import pytest
from shapely.geometry import Point

pytest.importorskip("duckdb")

from siege_utilities.geo.spatial_transformations import (  # noqa: E402
    DuckDBConnector,
    convert_spatial_format,
)


def _gdf(crs):
    return gpd.GeoDataFrame(
        {"name": ["a", "b"]}, geometry=[Point(0, 0), Point(1, 1)], crs=crs
    )


def _reader(db_path):
    conn = DuckDBConnector(db_path)
    conn.connect()
    return conn


def test_convert_to_duckdb_stores_crs_for_readback(tmp_path):
    db = str(tmp_path / "convert.duckdb")
    convert_spatial_format(_gdf("EPSG:4326"), "duckdb", db_path=db, table_name="places")

    conn = _reader(db)
    try:
        back = conn.download_spatial_data("places")
    finally:
        conn.close()
    assert back.crs is not None
    assert back.crs.to_epsg() == 4326
    assert back.geometry.iloc[0].equals(Point(0, 0))


def test_convert_to_duckdb_non_4326_crs_roundtrips(tmp_path):
    db = str(tmp_path / "convert5070.duckdb")
    convert_spatial_format(_gdf("EPSG:5070"), "duckdb", db_path=db, table_name="places")

    conn = _reader(db)
    try:
        back = conn.download_spatial_data("places")
    finally:
        conn.close()
    assert back.crs is not None and back.crs.to_epsg() == 5070


def test_convert_to_duckdb_crs_none_reads_back_none(tmp_path):
    db = str(tmp_path / "convert_none.duckdb")
    convert_spatial_format(_gdf(None), "duckdb", db_path=db, table_name="places")

    conn = _reader(db)
    try:
        back = conn.download_spatial_data("places")
    finally:
        conn.close()
    assert back.crs is None  # explicitly recorded unknown, still readable


def test_convert_to_duckdb_append_keeps_single_crs(tmp_path):
    db = str(tmp_path / "convert_append.duckdb")
    convert_spatial_format(_gdf("EPSG:4326"), "duckdb", db_path=db, table_name="places")
    convert_spatial_format(
        _gdf("EPSG:4326"), "duckdb", db_path=db, table_name="places", if_exists="append"
    )

    conn = _reader(db)
    try:
        back = conn.download_spatial_data("places")
    finally:
        conn.close()
    # Same CRS appended once -> read-back is unambiguous, not a CRS conflict.
    assert back.crs is not None and back.crs.to_epsg() == 4326
    assert len(back) == 4


def test_checkpoint_returns_minus_one(tmp_path):
    db = str(tmp_path / "ckpt.duckdb")
    conn = _reader(db)
    try:
        conn.execute_spatial_query("CREATE TABLE t (a INTEGER)")
        conn.execute_spatial_query("INSERT INTO t VALUES (1)")
        assert conn.execute_spatial_query("CHECKPOINT") == -1
        assert conn.execute_spatial_query("FORCE CHECKPOINT") == -1
    finally:
        conn.close()


def test_row_returning_call_is_not_treated_as_checkpoint(tmp_path):
    """A genuinely row-returning CALL must still return rows, not -1."""
    db = str(tmp_path / "pragma.duckdb")
    conn = _reader(db)
    try:
        result = conn.execute_spatial_query("CALL pragma_version()")
    finally:
        conn.close()
    assert isinstance(result, gpd.GeoDataFrame)
    assert len(result) == 1
    assert result is not None and result.shape[0] == 1
