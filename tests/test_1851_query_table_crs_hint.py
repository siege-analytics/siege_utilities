"""#1851: opt-in ``table=`` CRS hint on ``execute_spatial_query``.

The hint names an existing table whose stored CRS is attached to an arbitrary
query's result geometry, without parsing the SQL or inferring source tables, so
views/joins/aliases/empty results carry the source CRS. DuckDB resolves the
table-comment metadata; PostGIS resolves ``geometry_columns``/``spatial_ref_sys``
(the PostGIS cases run on the ``test-postgis`` CI lane).
"""

import geopandas as gpd
import pytest
from shapely.geometry import Point

from siege_utilities.geo.spatial_transformations import SpatialQueryError


# --------------------------------------------------------------------------
# DuckDB (table-comment metadata)
# --------------------------------------------------------------------------

def _places(duck_connector, crs="EPSG:2263"):
    gdf = gpd.GeoDataFrame(
        {"name": ["a", "b"]}, geometry=[Point(0, 0), Point(1, 1)], crs=crs
    )
    duck_connector.upload_spatial_data(gdf, "places")
    duck_connector.connection.execute("CREATE VIEW v AS SELECT * FROM places")


def test_duckdb_hint_attaches_stored_crs_over_a_view(duck_connector):
    _places(duck_connector)
    # Arbitrary SQL over a view/alias: the hint attaches the stored CRS instead
    # of the EPSG:4326 WKT assumption, without parsing the SQL.
    g = duck_connector.execute_spatial_query(
        "SELECT name, geometry_wkt FROM v", table="places"
    )
    assert g.crs.to_epsg() == 2263
    assert len(g) == 2


def test_duckdb_hint_reprojects_with_crs(duck_connector):
    _places(duck_connector)
    g = duck_connector.execute_spatial_query(
        "SELECT name, geometry_wkt FROM v", table="places", crs="EPSG:4326"
    )
    assert g.crs.to_epsg() == 4326


def test_duckdb_without_hint_is_unchanged(duck_connector):
    _places(duck_connector)
    # No hint: the 6.0.0 WKT=EPSG:4326 assumption is byte-identical to before.
    g = duck_connector.execute_spatial_query("SELECT name, geometry_wkt FROM v")
    assert g.crs.to_epsg() == 4326


def test_duckdb_hint_attaches_to_empty_result(duck_connector):
    _places(duck_connector)
    g = duck_connector.execute_spatial_query(
        "SELECT name, geometry_wkt FROM v WHERE 1=0", table="places"
    )
    assert len(g) == 0
    assert g.crs.to_epsg() == 2263


def test_duckdb_hint_missing_table_raises(duck_connector):
    _places(duck_connector)
    with pytest.raises(SpatialQueryError, match="not found"):
        duck_connector.execute_spatial_query(
            "SELECT name, geometry_wkt FROM v", table="nope"
        )


def test_duckdb_hint_absent_metadata_raises(duck_connector):
    _places(duck_connector)
    duck_connector.connection.execute(
        "CREATE TABLE nocrs AS SELECT 'a' AS name, 'POINT (0 0)' AS geometry_wkt"
    )
    with pytest.raises(SpatialQueryError, match="no stored CRS metadata"):
        duck_connector.execute_spatial_query(
            "SELECT name, geometry_wkt FROM nocrs", table="nocrs"
        )


def test_duckdb_hint_conflicting_stored_crs_raises(duck_connector):
    import json
    from siege_utilities.geo.spatial_transformations import _DUCKDB_CRS_COMMENT

    _places(duck_connector)
    literal = (_DUCKDB_CRS_COMMENT + json.dumps(["EPSG:2263", "EPSG:4326"])).replace(
        "'", "''"
    )
    duck_connector.connection.execute(f"COMMENT ON TABLE places IS '{literal}'")
    with pytest.raises(SpatialQueryError, match="conflicting stored CRSs"):
        duck_connector.execute_spatial_query(
            "SELECT name, geometry_wkt FROM v", table="places"
        )


def test_duckdb_hint_requires_a_geometry_column(duck_connector):
    _places(duck_connector)
    with pytest.raises(SpatialQueryError, match="requires the query to return a geometry"):
        duck_connector.execute_spatial_query("SELECT name FROM v", table="places")


def test_duckdb_hint_requires_a_row_returning_query(duck_connector):
    _places(duck_connector)
    with pytest.raises(SpatialQueryError, match="row-returning query"):
        duck_connector.execute_spatial_query(
            "CREATE TABLE t2 AS SELECT 1 AS id", table="places"
        )


# --------------------------------------------------------------------------
# PostGIS (geometry_columns / spatial_ref_sys) -- runs on the test-postgis lane
# --------------------------------------------------------------------------

@pytest.mark.postgis
def test_postgis_hint_attaches_declared_srid(postgis_pair):
    connector, observer, table = postgis_pair
    schema = table.split(".", 1)[0]  # '"review_..."'
    typed = f"{schema}.typed"
    with observer.cursor() as cur:
        cur.execute(f"CREATE TABLE {typed} (id integer, geom geometry(Point, 2263))")
        cur.execute(f"INSERT INTO {typed} VALUES (1, ST_SetSRID(ST_Point(1, 2), 2263))")
    # Result geometry carries SRID 0 (ST_Point has none); the hint attaches the
    # table's declared 2263 instead of leaving it crs=None.
    g = connector.execute_spatial_query(
        f"SELECT id, ST_Point(1, 2) AS geometry FROM {typed}",
        table=typed,
        geom_col="geometry",
    )
    assert g.crs is not None and g.crs.to_epsg() == 2263


@pytest.mark.postgis
def test_postgis_hint_conflicting_srid_raises(postgis_pair):
    connector, observer, table = postgis_pair
    schema = table.split(".", 1)[0]
    typed = f"{schema}.typed2"
    with observer.cursor() as cur:
        cur.execute(f"CREATE TABLE {typed} (id integer, geom geometry(Point, 2263))")
    # A one-row literal result that already carries a known, different SRID
    # (4326) must conflict with the hint table's declared 2263. (Using a literal
    # row rather than SELECT ... FROM {typed} so the result is non-empty and
    # carries a resolved SRID regardless of the table's contents.)
    with pytest.raises(SpatialQueryError, match="conflicts with the result geometry SRID"):
        connector.execute_spatial_query(
            "SELECT 1 AS id, ST_SetSRID(ST_Point(1, 2), 4326) AS geometry",
            table=typed,
            geom_col="geometry",
        )


@pytest.mark.postgis
def test_postgis_hint_missing_table_raises(postgis_pair):
    connector, observer, table = postgis_pair
    with pytest.raises(SpatialQueryError, match="not found"):
        connector.execute_spatial_query(
            "SELECT 1 AS id, ST_Point(1, 2) AS geometry",
            table="no_such_schema.no_such_table",
            geom_col="geometry",
        )
