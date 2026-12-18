"""Regression tests for #1586 — convert_format output defects.

- postgis: emitted geom-only `INSERT INTO spatial_table (geom)` with SRID 0,
  dropping every attribute column and ignoring table_name.
- wkb: wrote a pandas pickle (not WKB), CRS dropped.
- duckdb: `CREATE TABLE IF NOT EXISTS` silently no-op'd on an existing table
  yet reported success.

These fail on the pre-fix code and pass after.
"""

from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import pytest
from shapely.geometry import Point

from siege_utilities.geo.spatial_transformations import (
    SpatialDataTransformer,
    convert_spatial_format,
    read_wkb_geoparquet,
)


@pytest.fixture
def gdf():
    return gpd.GeoDataFrame(
        {"GEOID": ["01001"], "name": ["Autauga"]},
        geometry=[Point(-86.6, 32.5)],
        crs="EPSG:4269",
    )


@pytest.fixture
def transformer():
    return SpatialDataTransformer.__new__(SpatialDataTransformer)


class TestPostGIS:
    def test_sql_carries_columns_and_srid_and_table(self, transformer, gdf, tmp_path):
        out = str(tmp_path / "x.sql")
        transformer._convert_to_postgis(gdf, output_path=out, table_name="counties")
        sql = Path(out).read_text()
        assert "CREATE TABLE IF NOT EXISTS counties" in sql
        assert "GEOID" in sql and "name" in sql          # attribute columns kept
        assert "'01001'" in sql and "'Autauga'" in sql    # attribute VALUES kept
        assert "ST_GeomFromText('POINT (-86.6 32.5)', 4269)" in sql  # SRID preserved
        assert "spatial_table" not in sql                 # table_name honoured

    def test_default_table_name_is_spatial_table(self, transformer, gdf, tmp_path):
        out = str(tmp_path / "x.sql")
        transformer._convert_to_postgis(gdf, output_path=out)
        assert "INSERT INTO spatial_table" in Path(out).read_text()

    def test_table_name_is_identifier_validated(self, transformer, gdf, tmp_path):
        with pytest.raises(Exception):
            transformer._convert_to_postgis(
                gdf, output_path=str(tmp_path / "x.sql"),
                table_name="t; DROP TABLE users;--",
            )


class TestWKBGeoParquet:
    def test_roundtrip_is_real_geoparquet_with_crs(self, gdf, tmp_path):
        out = str(tmp_path / "x.parquet")
        convert_spatial_format(gdf, "wkb", output_path=out)
        loaded = read_wkb_geoparquet(out)
        assert loaded.crs.to_epsg() == 4269                      # CRS preserved
        assert loaded.geometry.iloc[0].equals(gdf.geometry.iloc[0])
        assert list(loaded["GEOID"]) == ["01001"]

    def test_not_a_pickle(self, gdf, tmp_path):
        import pandas as pd
        out = str(tmp_path / "x.parquet")
        convert_spatial_format(gdf, "wkb", output_path=out)
        with pytest.raises(Exception):
            pd.read_pickle(out)   # it is parquet, not a pickle


class TestDuckDBIfExists:
    @pytest.fixture(autouse=True)
    def _require_duckdb(self):
        # duckdb is absent in the geo-without-GDAL CI env (and this pod); skip
        # rather than fail on the import.
        pytest.importorskip("duckdb")

    def test_fail_on_existing_table_does_not_falsely_succeed(self, transformer, gdf, tmp_path):
        db = str(tmp_path / "x.duckdb")
        transformer._convert_to_duckdb(gdf, db_path=db, table_name="t")
        with pytest.raises(ValueError, match="already exists"):
            transformer._convert_to_duckdb(gdf, db_path=db, table_name="t")

    def test_replace_overwrites(self, transformer, gdf, tmp_path):
        import duckdb
        db = str(tmp_path / "x.duckdb")
        transformer._convert_to_duckdb(gdf, db_path=db, table_name="t")
        transformer._convert_to_duckdb(gdf, db_path=db, table_name="t", if_exists="replace")
        with duckdb.connect(db) as con:
            n = con.execute("SELECT count(*) FROM t").fetchone()[0]
        assert n == 1  # replaced, not doubled

    def test_append_adds_rows(self, transformer, gdf, tmp_path):
        import duckdb
        db = str(tmp_path / "x.duckdb")
        transformer._convert_to_duckdb(gdf, db_path=db, table_name="t")
        transformer._convert_to_duckdb(gdf, db_path=db, table_name="t", if_exists="append")
        with duckdb.connect(db) as con:
            n = con.execute("SELECT count(*) FROM t").fetchone()[0]
        assert n == 2


class TestWKTCRSSidecar:
    def test_wkt_writes_crs_sidecar(self, transformer, gdf, tmp_path):
        out = str(tmp_path / "x.wkt")
        transformer._convert_to_wkt(gdf, output_path=out)
        sidecar = Path(out + ".crs")
        assert sidecar.exists()
        assert "4269" in sidecar.read_text() or "NAD83" in sidecar.read_text()
