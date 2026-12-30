"""Live-PostGIS CRS-resolution mutation kills for
``siege_utilities.geo.spatial_transformations._resolve_postgis_table_crs``
(#2674, part of #2655).

``_resolve_postgis_table_crs`` reads a registered PostGIS table's declared SRID
from ``geometry_columns`` and maps it through ``spatial_ref_sys`` to an
``auth_name:auth_srid`` label — the CRS attached to a named-table read. A wrong
SRID→CRS decision silently mislabels geometry, so every surviving mutant in it
(the ``geom_col`` match, the SRID set, the ``len(srids) > 1`` ambiguity guard,
the ``srid == 0`` reject and the authority formatting) is pinned here with
exact assertions against typed geometry tables of known SRIDs.

Marked ``postgis``: runs only in the live PostGIS lane with
``SIEGE_TEST_POSTGIS_DSN`` set.
"""

import os
from uuid import uuid4

import pytest

from siege_utilities.geo.spatial_transformations import _resolve_postgis_table_crs


@pytest.fixture
def pg_crs_schema():
    """A disposable PostGIS schema with typed geometry tables of known SRIDs."""
    psycopg2 = pytest.importorskip("psycopg2")
    dsn = (os.environ.get("SIEGE_TEST_POSTGIS_DSN")
           or os.environ.get("SIEGE_UTILITIES_TEST_PG_DSN"))
    if not dsn:
        pytest.skip("Set SIEGE_TEST_POSTGIS_DSN to a disposable PostGIS database")
    conn = psycopg2.connect(dsn, connect_timeout=30)
    conn.autocommit = True
    schema = "mut2674_" + uuid4().hex
    with conn.cursor() as cur:
        cur.execute(f'CREATE SCHEMA "{schema}"')
        cur.execute(f'CREATE TABLE "{schema}".pts (id int, geom geometry(Point,4326))')
        cur.execute(f'CREATE TABLE "{schema}".nosrid (id int, geom geometry(Point,0))')
        cur.execute(
            f'CREATE TABLE "{schema}".two (id int, '
            f'g1 geometry(Point,4326), g2 geometry(Point,3857))')
    try:
        yield conn, schema
    finally:
        with conn.cursor() as cur:
            cur.execute(f'DROP SCHEMA "{schema}" CASCADE')
        conn.close()


@pytest.mark.postgis
def test_resolve_postgis_table_crs_maps_srid_to_authority(pg_crs_schema):
    conn, schema = pg_crs_schema
    assert _resolve_postgis_table_crs(conn, f'"{schema}".pts', "geom") == "EPSG:4326"


@pytest.mark.postgis
def test_resolve_postgis_table_crs_rejects_srid_zero(pg_crs_schema):
    conn, schema = pg_crs_schema
    with pytest.raises(ValueError, match="SRID 0"):
        _resolve_postgis_table_crs(conn, f'"{schema}".nosrid', "geom")


@pytest.mark.postgis
def test_resolve_postgis_table_crs_geom_col_selects_among_many(pg_crs_schema):
    conn, schema = pg_crs_schema
    # selecting one geometry column by name yields that column's CRS ...
    assert _resolve_postgis_table_crs(conn, f'"{schema}".two', "g1") == "EPSG:4326"
    assert _resolve_postgis_table_crs(conn, f'"{schema}".two', "g2") == "EPSG:3857"
    # ... while a non-matching geom_col falls back to all rows and raises on
    # differing SRIDs (ambiguous), exercising the len(srids) > 1 guard.
    with pytest.raises(ValueError, match="differing SRIDs"):
        _resolve_postgis_table_crs(conn, f'"{schema}".two', "nonexistent_col")


@pytest.mark.postgis
def test_resolve_postgis_table_crs_missing_table(pg_crs_schema):
    conn, schema = pg_crs_schema
    with pytest.raises(ValueError, match="not found"):
        _resolve_postgis_table_crs(conn, f'"{schema}".ghost', "geom")
