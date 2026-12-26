"""Tests for siege_utilities.geo.spatial_transformations module.

Covers SpatialDataTransformer (init, convert_format, all format converters),
PostGISConnector (with mocked DB), DuckDBConnector (with mocked duckdb),
and convenience functions.
"""

from __future__ import annotations

import csv
from pathlib import Path
from unittest.mock import MagicMock, patch

import geopandas as gpd
import pytest
from shapely.geometry import Point, Polygon

from siege_utilities.geo.spatial_transformations import SpatialQueryError


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def sample_gdf():
    """A minimal GeoDataFrame with two point geometries."""
    return gpd.GeoDataFrame(
        {"name": ["a", "b"]},
        geometry=[Point(0, 0), Point(1, 1)],
        crs="EPSG:4326",
    )


@pytest.fixture
def polygon_gdf():
    """A GeoDataFrame with polygon geometries."""
    poly = Polygon([(0, 0), (1, 0), (1, 1), (0, 1)])
    return gpd.GeoDataFrame(
        {"id": [1]},
        geometry=[poly],
        crs="EPSG:4326",
    )


@pytest.fixture
def transformer():
    """SpatialDataTransformer with mocked user config."""
    with patch(
        "siege_utilities.geo.spatial_transformations.get_user_config",
        return_value={},
    ):
        from siege_utilities.geo.spatial_transformations import SpatialDataTransformer
        return SpatialDataTransformer()


# ---------------------------------------------------------------------------
# SpatialDataTransformer.__init__
# ---------------------------------------------------------------------------

class TestSpatialDataTransformerInit:

    def test_supported_formats_present(self, transformer):
        assert "output" in transformer.supported_formats
        base_formats = {"shp", "geojson", "gpkg", "kml", "gml", "wkt", "wkb", "postgis"}
        assert base_formats.issubset(set(transformer.supported_formats["output"]))

    def test_user_config_failure_handled(self):
        """Configuration failures propagate during construction."""
        with patch(
            "siege_utilities.geo.spatial_transformations.get_user_config",
            side_effect=RuntimeError("no config"),
        ):
            from siege_utilities.geo.spatial_transformations import SpatialDataTransformer
            with pytest.raises(RuntimeError, match="no config"):
                SpatialDataTransformer()


# ---------------------------------------------------------------------------
# convert_format — routing
# ---------------------------------------------------------------------------

class TestConvertFormat:

    def test_unsupported_format_raises(self, transformer, sample_gdf):
        with pytest.raises(ValueError, match="Unsupported output format"):
            transformer.convert_format(sample_gdf, "xyz123")

    # Each routing test pins the FORWARDED call, not just "a call happened":
    # the exact gdf object is passed positionally and the output_path kwarg is
    # forwarded unchanged to the correct converter. A bare assert_called_once()
    # (#2538) stayed green if convert_format dropped/garbled the gdf or kwargs;
    # these go RED on a dropped arg or a mis-route.

    def test_routes_to_shapefile(self, transformer, sample_gdf):
        with patch.object(transformer, "_convert_to_shapefile") as mock:
            transformer.convert_format(sample_gdf, "shp", output_path="/tmp/t.shp")
            mock.assert_called_once_with(sample_gdf, output_path="/tmp/t.shp")

    def test_routes_to_geojson(self, transformer, sample_gdf):
        with patch.object(transformer, "_convert_to_geojson") as mock:
            transformer.convert_format(sample_gdf, "geojson", output_path="/tmp/t.geojson")
            mock.assert_called_once_with(sample_gdf, output_path="/tmp/t.geojson")

    def test_routes_to_gpkg(self, transformer, sample_gdf):
        with patch.object(transformer, "_convert_to_geopackage") as mock:
            transformer.convert_format(sample_gdf, "gpkg", output_path="/tmp/t.gpkg")
            mock.assert_called_once_with(sample_gdf, output_path="/tmp/t.gpkg")

    def test_routes_to_kml(self, transformer, sample_gdf):
        with patch.object(transformer, "_convert_to_kml") as mock:
            transformer.convert_format(sample_gdf, "kml", output_path="/tmp/t.kml")
            mock.assert_called_once_with(sample_gdf, output_path="/tmp/t.kml")

    def test_routes_to_gml(self, transformer, sample_gdf):
        with patch.object(transformer, "_convert_to_gml") as mock:
            transformer.convert_format(sample_gdf, "gml", output_path="/tmp/t.gml")
            mock.assert_called_once_with(sample_gdf, output_path="/tmp/t.gml")

    def test_routes_to_wkt(self, transformer, sample_gdf):
        with patch.object(transformer, "_convert_to_wkt") as mock:
            transformer.convert_format(sample_gdf, "wkt", output_path="/tmp/t.wkt")
            mock.assert_called_once_with(sample_gdf, output_path="/tmp/t.wkt")

    def test_routes_to_wkb(self, transformer, sample_gdf):
        with patch.object(transformer, "_convert_to_wkb") as mock:
            transformer.convert_format(sample_gdf, "wkb", output_path="/tmp/t.wkb")
            mock.assert_called_once_with(sample_gdf, output_path="/tmp/t.wkb")

    def test_routes_to_postgis(self, transformer, sample_gdf):
        with patch.object(transformer, "_convert_to_postgis") as mock:
            transformer.convert_format(sample_gdf, "postgis", output_path="/tmp/t.sql")
            mock.assert_called_once_with(sample_gdf, output_path="/tmp/t.sql")

    def test_duckdb_unavailable_raises(self, transformer, sample_gdf):
        with patch("siege_utilities.geo.spatial_transformations.DUCKDB_AVAILABLE", False):
            with pytest.raises(ImportError):
                transformer.convert_format(sample_gdf, "duckdb")

    def test_exception_in_converter_propagates(self, transformer, sample_gdf):
        with patch.object(
            transformer, "_convert_to_shapefile", side_effect=RuntimeError("boom")
        ):
            with pytest.raises(RuntimeError, match="boom"):
                transformer.convert_format(sample_gdf, "shp")


# ---------------------------------------------------------------------------
# Individual converters (file-based, using tmp_path)
# ---------------------------------------------------------------------------

class TestShapefileConversion:

    def test_convert_to_shapefile(self, transformer, sample_gdf, tmp_path):
        out = str(tmp_path / "out.shp")
        transformer._convert_to_shapefile(sample_gdf, output_path=out)
        assert Path(out).exists()

    def test_convert_to_shapefile_roundtrip(self, transformer, sample_gdf, tmp_path):
        out = str(tmp_path / "out.shp")
        transformer._convert_to_shapefile(sample_gdf, output_path=out)
        loaded = gpd.read_file(out)
        assert len(loaded) == 2


class TestGeoJSONConversion:

    def test_convert_to_geojson(self, transformer, sample_gdf, tmp_path):
        out = str(tmp_path / "out.geojson")
        transformer._convert_to_geojson(sample_gdf, output_path=out)
        assert Path(out).exists()

    def test_geojson_roundtrip(self, transformer, sample_gdf, tmp_path):
        out = str(tmp_path / "out.geojson")
        transformer._convert_to_geojson(sample_gdf, output_path=out)
        loaded = gpd.read_file(out)
        assert len(loaded) == 2
        assert loaded.crs is not None


class TestGeoPackageConversion:

    def test_convert_to_geopackage(self, transformer, sample_gdf, tmp_path):
        out = str(tmp_path / "out.gpkg")
        transformer._convert_to_geopackage(sample_gdf, output_path=out)
        assert Path(out).exists()

    def test_geopackage_roundtrip(self, transformer, sample_gdf, tmp_path):
        out = str(tmp_path / "out.gpkg")
        transformer._convert_to_geopackage(sample_gdf, output_path=out)
        loaded = gpd.read_file(out)
        assert len(loaded) == 2


class TestWKTConversion:

    def test_convert_to_wkt(self, transformer, sample_gdf, tmp_path):
        out = str(tmp_path / "out.wkt")
        transformer._convert_to_wkt(sample_gdf, output_path=out)
        assert Path(out).exists()

    def test_wkt_csv_content(self, transformer, sample_gdf, tmp_path):
        out = str(tmp_path / "out.wkt")
        transformer._convert_to_wkt(sample_gdf, output_path=out)
        with open(out) as f:
            reader = csv.DictReader(f)
            rows = list(reader)
        assert len(rows) == 2
        # geometry column should be WKT strings
        assert "POINT" in rows[0]["geometry"]


class TestWKBConversion:

    def test_convert_to_wkb(self, transformer, sample_gdf, tmp_path):
        out = str(tmp_path / "out.wkb")
        transformer._convert_to_wkb(sample_gdf, output_path=out)
        assert Path(out).exists()

    def test_wkb_geoparquet_roundtrip(self, transformer, sample_gdf, tmp_path):
        # #1586/#1590: wkb now writes GeoParquet (real OGC WKB geometry, CRS
        # preserved), not a pandas pickle. Read it back with a safe reader.
        from siege_utilities.geo.spatial_transformations import read_wkb_geoparquet

        out = str(tmp_path / "out.parquet")
        transformer._convert_to_wkb(sample_gdf, output_path=out)
        loaded = read_wkb_geoparquet(out)
        assert len(loaded) == 2
        assert loaded.crs.to_epsg() == 4326
        assert loaded.geometry.iloc[0].equals(sample_gdf.geometry.iloc[0])


class TestPostGISConversion:

    def test_convert_to_postgis_sql(self, transformer, sample_gdf, tmp_path):
        out = str(tmp_path / "out.sql")
        transformer._convert_to_postgis(sample_gdf, output_path=out)
        assert Path(out).exists()

    def test_postgis_sql_content(self, transformer, sample_gdf, tmp_path):
        out = str(tmp_path / "out.sql")
        transformer._convert_to_postgis(sample_gdf, output_path=out)
        content = Path(out).read_text()
        # #1586: a loadable script now — CREATE TABLE + one INSERT per row,
        # every attribute column carried, SRID preserved.
        assert "CREATE TABLE IF NOT EXISTS spatial_table" in content
        assert "ST_GeomFromText" in content
        assert "POINT" in content
        assert "name" in content          # attribute column kept
        assert "4326" in content          # SRID preserved
        insert_lines = [l for l in content.splitlines() if l.startswith("INSERT INTO")]
        assert len(insert_lines) == 2     # one INSERT per row


class TestKMLConversion:

    def test_convert_to_kml_may_raise_if_driver_missing(self, transformer, sample_gdf, tmp_path):
        """KML driver may not be available in all GDAL builds."""
        out = str(tmp_path / "out.kml")
        try:
            transformer._convert_to_kml(sample_gdf, output_path=out)
        except (OSError, RuntimeError):
            pass  # driver not available — expected


class TestGMLConversion:

    def test_convert_to_gml(self, transformer, sample_gdf, tmp_path):
        out = str(tmp_path / "out.gml")
        transformer._convert_to_gml(sample_gdf, output_path=out)
        assert Path(out).exists()


# ---------------------------------------------------------------------------
# PostGISConnector (fully mocked — no real DB)
# ---------------------------------------------------------------------------

class TestPostGISConnector:

    def _make_connector(self, mock_conn=None):
        """Create a PostGISConnector with all external deps mocked."""
        with patch(
            "siege_utilities.geo.spatial_transformations.get_user_config"
        ) as mock_cfg:
            mock_cfg.return_value = MagicMock()
            mock_cfg.return_value.get_database_connection.return_value = (
                "postgresql://localhost/test"
            )

            with patch.dict("sys.modules", {"psycopg2": MagicMock()}):
                import sys
                mock_psycopg2 = sys.modules["psycopg2"]
                if mock_conn is None:
                    mock_conn = MagicMock()
                mock_psycopg2.connect.return_value = mock_conn

                from siege_utilities.geo.spatial_transformations import PostGISConnector
                connector = PostGISConnector.__new__(PostGISConnector)
                connector.connection_string = "postgresql://localhost/test"
                connector.psycopg2 = mock_psycopg2
                connector.connection = mock_conn
                return connector

    def test_upload_no_connection_string_raises(self, sample_gdf):
        connector = self._make_connector()
        connector.connection_string = None
        with pytest.raises(RuntimeError, match="No PostGIS connection_string"):
            connector.upload_spatial_data(sample_gdf, "test_table")

    def _mock_geoalchemy2_available(self):
        """Patch sys.modules so the upload's `import geoalchemy2` succeeds
        even when the dependency is not installed in the test environment."""
        return patch.dict("sys.modules", {"geoalchemy2": MagicMock()})

    def test_upload_calls_to_postgis_with_all_columns(self, sample_gdf):
        """Post-#516 regression: upload_spatial_data must delegate to
        gpd.GeoDataFrame.to_postgis, which writes ALL columns from the
        input GeoDataFrame -- not just geom."""
        connector = self._make_connector()
        with self._mock_geoalchemy2_available(), \
             patch("sqlalchemy.create_engine") as mock_engine_factory, \
             patch.object(type(sample_gdf), "to_postgis", create=True) as mock_to_postgis:
            mock_engine = MagicMock()
            mock_engine_factory.return_value = mock_engine

            connector.upload_spatial_data(sample_gdf, "test_table")

            mock_to_postgis.assert_called_once()
            kwargs = mock_to_postgis.call_args.kwargs
            assert kwargs["name"] == "test_table"
            assert kwargs["con"] is mock_engine.begin.return_value.__enter__.return_value
            assert kwargs["schema"] == "public"
            assert kwargs["if_exists"] == "fail"
            mock_engine.dispose.assert_called_once()

    def test_upload_geoalchemy2_missing_raises(self, sample_gdf):
        """If geoalchemy2 is not installed, upload raises ImportError."""
        connector = self._make_connector()
        with patch.dict("sys.modules", {"geoalchemy2": None}):
            import builtins
            real_import = builtins.__import__

            def fake_import(name, *args, **kw):
                if name == "geoalchemy2":
                    raise ImportError("simulated missing geoalchemy2")
                return real_import(name, *args, **kw)

            with patch("builtins.__import__", side_effect=fake_import):
                with pytest.raises(ImportError, match="geoalchemy2"):
                    connector.upload_spatial_data(sample_gdf, "test_table")

    def test_download_no_connection_raises(self):
        connector = self._make_connector()
        connector.connection = None
        with pytest.raises(SpatialQueryError, match="No PostGIS connection"):
            connector.download_spatial_data("test_table")

    def test_execute_spatial_query_no_connection_raises(self):
        connector = self._make_connector()
        connector.connection = None
        with pytest.raises(SpatialQueryError, match="No PostGIS connection"):
            connector.execute_spatial_query("SELECT 1")

    def test_create_spatial_table_single_geom_type(self, sample_gdf):
        mock_conn = MagicMock()
        connector = self._make_connector(mock_conn)
        connector._create_spatial_table("my_table", sample_gdf)
        cursor = mock_conn.cursor.return_value
        cursor.execute.assert_called_once()
        call_sql = cursor.execute.call_args[0][0]
        assert "POINT" in call_sql
        assert "my_table" in call_sql

    def test_create_spatial_table_mixed_geom_type(self):
        """Mixed geometry types should fall back to GEOMETRY."""
        mixed = gpd.GeoDataFrame(
            {"id": [1, 2]},
            geometry=[Point(0, 0), Polygon([(0, 0), (1, 0), (1, 1), (0, 1)])],
            crs="EPSG:4326",
        )
        mock_conn = MagicMock()
        connector = self._make_connector(mock_conn)
        connector._create_spatial_table("mixed_table", mixed)
        call_sql = mock_conn.cursor.return_value.execute.call_args[0][0]
        assert "GEOMETRY" in call_sql

    def test_create_spatial_table_uses_gdf_crs(self, sample_gdf):
        """SRID should come from the GeoDataFrame's CRS when available."""
        mock_conn = MagicMock()
        connector = self._make_connector(mock_conn)
        connector._create_spatial_table("crs_table", sample_gdf)
        call_sql = mock_conn.cursor.return_value.execute.call_args[0][0]
        assert "4326" in call_sql

    def test_create_spatial_table_no_crs_falls_back(self):
        """When GeoDataFrame has no CRS, fall back to settings.STORAGE_CRS."""
        no_crs_gdf = gpd.GeoDataFrame(
            {"id": [1]}, geometry=[Point(0, 0)]
        )
        no_crs_gdf.crs = None
        mock_conn = MagicMock()
        connector = self._make_connector(mock_conn)

        with patch("siege_utilities.geo.spatial_transformations.settings") as mock_settings:
            mock_settings.STORAGE_CRS = 4269
            connector._create_spatial_table("fallback_table", no_crs_gdf)
            call_sql = mock_conn.cursor.return_value.execute.call_args[0][0]
            assert "4269" in call_sql

    # -- if_exists and schema parameter tests (#326) --

    # Post-#516: upload_spatial_data delegates to gdf.to_postgis; the
    # if_exists/schema/table_name parameters are pass-through. Tests
    # below assert that the pass-through happens correctly. The actual
    # behavior of if_exists (drop on replace, raise on fail-when-exists,
    # etc) is owned by to_postgis itself; we don't re-test pandas/geopandas.

    def _patch_to_postgis(self, sample_gdf):
        """Context-manager helper that patches create_engine + to_postgis."""
        return patch("sqlalchemy.create_engine"), patch.object(
            type(sample_gdf), "to_postgis", create=True
        )

    def test_upload_default_schema_is_public(self, sample_gdf):
        connector = self._make_connector()
        with self._mock_geoalchemy2_available(), \
             patch("sqlalchemy.create_engine"), \
             patch.object(type(sample_gdf), "to_postgis", create=True) as mock_tp:
            connector.upload_spatial_data(sample_gdf, "test_table")
        assert mock_tp.call_args.kwargs["schema"] == "public"
        assert mock_tp.call_args.kwargs["name"] == "test_table"

    def test_upload_custom_schema(self, sample_gdf):
        connector = self._make_connector()
        with self._mock_geoalchemy2_available(), \
             patch("sqlalchemy.create_engine"), \
             patch.object(type(sample_gdf), "to_postgis", create=True) as mock_tp:
            connector.upload_spatial_data(sample_gdf, "test_table", schema="staging")
        assert mock_tp.call_args.kwargs["schema"] == "staging"

    def test_upload_if_exists_replace_passed_through(self, sample_gdf):
        connector = self._make_connector()
        with self._mock_geoalchemy2_available(), \
             patch("sqlalchemy.create_engine"), \
             patch.object(type(sample_gdf), "to_postgis", create=True) as mock_tp:
            connector.upload_spatial_data(sample_gdf, "test_table", if_exists="replace")
        assert mock_tp.call_args.kwargs["if_exists"] == "replace"

    def test_upload_if_exists_append_passed_through(self, sample_gdf):
        connector = self._make_connector()
        with self._mock_geoalchemy2_available(), \
             patch("sqlalchemy.create_engine"), \
             patch.object(type(sample_gdf), "to_postgis", create=True) as mock_tp:
            connector.upload_spatial_data(sample_gdf, "test_table", if_exists="append")
        assert mock_tp.call_args.kwargs["if_exists"] == "append"

    def test_upload_if_exists_fail_passed_through(self, sample_gdf):
        connector = self._make_connector()
        with self._mock_geoalchemy2_available(), \
             patch("sqlalchemy.create_engine"), \
             patch.object(type(sample_gdf), "to_postgis", create=True) as mock_tp:
            connector.upload_spatial_data(sample_gdf, "test_table", if_exists="fail")
        assert mock_tp.call_args.kwargs["if_exists"] == "fail"

    def test_upload_engine_disposed_on_to_postgis_failure(self, sample_gdf):
        """Even when to_postgis raises, the SQLAlchemy engine must be disposed."""
        connector = self._make_connector()
        with self._mock_geoalchemy2_available(), \
             patch("sqlalchemy.create_engine") as mock_engine_factory, \
             patch.object(type(sample_gdf), "to_postgis", create=True,
                          side_effect=RuntimeError("simulated db error")):
            mock_engine = MagicMock()
            mock_engine_factory.return_value = mock_engine
            with pytest.raises(SpatialQueryError):
                connector.upload_spatial_data(sample_gdf, "test_table")
        mock_engine.dispose.assert_called_once()


# ---------------------------------------------------------------------------
# DuckDBConnector (mocked — no real duckdb dependency required)
# ---------------------------------------------------------------------------

class TestDuckDBConnector:

    def _make_connector(self, *, duckdb_available=True):
        """Create a DuckDBConnector with mocked dependencies."""
        with patch(
            "siege_utilities.geo.spatial_transformations.get_user_config",
            return_value={},
        ), patch(
            "siege_utilities.geo.spatial_transformations.DUCKDB_AVAILABLE",
            duckdb_available,
        ):
            if not duckdb_available:
                from siege_utilities.geo.spatial_transformations import DuckDBConnector
                with pytest.raises(ImportError):
                    DuckDBConnector()
                return None

            from siege_utilities.geo.spatial_transformations import DuckDBConnector
            connector = DuckDBConnector.__new__(DuckDBConnector)
            connector.user_config = {}
            connector.db_path = ":memory:"
            connector.connection = None
            return connector

    def test_init_raises_when_duckdb_unavailable(self):
        # _make_connector internally asserts ImportError is raised via pytest.raises
        result = self._make_connector(duckdb_available=False)
        assert result is None

    def test_connect_success(self):
        connector = self._make_connector()
        mock_duckdb = MagicMock()
        import siege_utilities.geo.spatial_transformations as st_mod
        with patch.object(st_mod, "duckdb", mock_duckdb, create=True):
            connector.connect()
            # Pin the real wiring (#2538): connection is exactly what
            # duckdb.connect returned, called once with the connector's
            # db_path — a bare `is not None` passed for any MagicMock.
            assert connector.connection is mock_duckdb.connect.return_value
            mock_duckdb.connect.assert_called_once_with(connector.db_path)

    def test_connect_failure(self):
        connector = self._make_connector()
        mock_duckdb = MagicMock()
        mock_duckdb.connect.side_effect = RuntimeError("fail")
        import siege_utilities.geo.spatial_transformations as st_mod
        with patch.object(st_mod, "duckdb", mock_duckdb, create=True):
            with pytest.raises(RuntimeError, match="Failed to connect"):
                connector.connect()

    def test_upload_no_connection_calls_connect(self, sample_gdf):
        connector = self._make_connector()
        connector.connection = None
        mock_conn = MagicMock()
        mock_conn.execute.return_value.fetchone.return_value = (None,)
        # DuckDB 2.0 compatibility drains metadata probes with fetchall() (#1862).
        mock_conn.execute.return_value.fetchall.return_value = [(None,)]
        mock_duckdb = MagicMock()
        mock_duckdb.connect.return_value = mock_conn
        real_duckdb = pytest.importorskip("duckdb")
        mock_duckdb.tokenize = real_duckdb.tokenize
        mock_duckdb.token_type = real_duckdb.token_type
        import siege_utilities.geo.spatial_transformations as st_mod
        with patch.object(st_mod, "duckdb", mock_duckdb, create=True):
            connector.upload_spatial_data(sample_gdf, "test_table")
            assert connector.connection is not None

    def test_upload_replace_drops_table(self, sample_gdf):
        connector = self._make_connector()
        mock_conn = MagicMock()
        mock_conn.execute.return_value.fetchone.return_value = (None,)
        # DuckDB 2.0 compatibility drains metadata probes with fetchall() (#1862).
        mock_conn.execute.return_value.fetchall.return_value = [(None,)]
        connector.connection = mock_conn
        connector.upload_spatial_data(sample_gdf, "test_table", if_exists="replace")
        calls = [str(c) for c in mock_conn.execute.call_args_list]
        assert any("DROP TABLE" in c for c in calls)

    def test_upload_no_replace_skips_drop(self, sample_gdf):
        connector = self._make_connector()
        mock_conn = MagicMock()
        mock_conn.execute.return_value.fetchone.return_value = (None,)
        # DuckDB 2.0 compatibility drains metadata probes with fetchall() (#1862).
        mock_conn.execute.return_value.fetchall.return_value = [(None,)]
        connector.connection = mock_conn
        connector.upload_spatial_data(sample_gdf, "test_table", if_exists="append")
        calls = [str(c) for c in mock_conn.execute.call_args_list]
        assert not any("DROP TABLE" in c for c in calls)

    def test_download_no_connection_tries_connect_and_fails(self):
        connector = self._make_connector()
        connector.connection = None
        mock_duckdb = MagicMock()
        mock_duckdb.connect.side_effect = RuntimeError("fail")
        import siege_utilities.geo.spatial_transformations as st_mod
        with patch.object(st_mod, "duckdb", mock_duckdb, create=True):
            with pytest.raises(RuntimeError, match="Failed to connect"):
                connector.download_spatial_data("tbl")

    def test_execute_spatial_query_no_connection_tries_connect_and_fails(self):
        connector = self._make_connector()
        connector.connection = None
        mock_duckdb = MagicMock()
        mock_duckdb.connect.side_effect = RuntimeError("fail")
        import siege_utilities.geo.spatial_transformations as st_mod
        with patch.object(st_mod, "duckdb", mock_duckdb, create=True):
            with pytest.raises(RuntimeError, match="Failed to connect"):
                connector.execute_spatial_query("SELECT 1")


# ---------------------------------------------------------------------------
# Convenience functions
# ---------------------------------------------------------------------------

class TestConvenienceFunctions:

    def test_convert_spatial_format_delegates(self, sample_gdf, tmp_path):
        out = str(tmp_path / "out.geojson")
        with patch(
            "siege_utilities.geo.spatial_transformations.get_user_config",
            return_value={},
        ):
            from siege_utilities.geo.spatial_transformations import convert_spatial_format
            # convert_spatial_format returns None and raises on failure (#967);
            # success is verified by the output file. Previously asserted True.
            convert_spatial_format(sample_gdf, "geojson", output_path=out)
        assert Path(out).exists()

    def test_upload_to_duckdb_unavailable_raises(self, sample_gdf):
        # writing-code:8 / SU-1: with DuckDB unavailable, the optional-dependency
        # path raises a clear ImportError naming the install command, rather than
        # returning False. Previously asserted `is False`.
        with patch(
            "siege_utilities.geo.spatial_transformations.DUCKDB_AVAILABLE", False
        ):
            from siege_utilities.geo.spatial_transformations import upload_to_duckdb
            with pytest.raises(ImportError):
                upload_to_duckdb(sample_gdf, "tbl")

    def test_download_from_duckdb_unavailable_raises(self):
        with patch(
            "siege_utilities.geo.spatial_transformations.DUCKDB_AVAILABLE", False
        ):
            from siege_utilities.geo.spatial_transformations import download_from_duckdb
            with pytest.raises(ImportError):
                download_from_duckdb("tbl")

    def test_execute_duckdb_query_unavailable_raises(self):
        with patch(
            "siege_utilities.geo.spatial_transformations.DUCKDB_AVAILABLE", False
        ):
            from siege_utilities.geo.spatial_transformations import execute_duckdb_query
            with pytest.raises(ImportError):
                execute_duckdb_query("SELECT 1")


# ---------------------------------------------------------------------------
# Module-level constants
# ---------------------------------------------------------------------------

class TestModuleExports:

    def test_all_exports_present(self):
        from siege_utilities.geo.spatial_transformations import __all__

        expected = {
            "SpatialQueryError",
            "SpatialDataTransformer",
            "PostGISConnector",
            "DuckDBConnector",
            "convert_spatial_format",
            "read_wkb_geoparquet",
            "upload_to_postgis",
            "download_from_postgis",
            "execute_postgis_query",
            "upload_to_duckdb",
            "download_from_duckdb",
            "execute_duckdb_query",
            "DUCKDB_AVAILABLE",
        }
        assert expected == set(__all__)

    def test_duckdb_available_is_bool(self):
        from siege_utilities.geo.spatial_transformations import DUCKDB_AVAILABLE
        assert isinstance(DUCKDB_AVAILABLE, bool)
