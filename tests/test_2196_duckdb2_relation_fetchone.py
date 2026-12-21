"""#2196: DuckDB 2.0 removed Relation.fetchone(); the CRS scalar lookup in
``_materialize_geometry_wkb`` must use a connection cursor, not ``con.sql(...)``.

``con.sql(...)`` returns a DuckDB Relation. On duckdb>=2.0 a Relation has no
``fetchone()`` (it keeps no result between calls), so the CRS lookup raised
``AttributeError`` the moment the duckdb upper pin was lifted to allow 2.0.
``con.execute(...).fetchone()`` is a cursor fetch and works across 1.x and >=2.0.

Two guards:
 * a functional test that drives the CRS path and asserts the per-column CRS is
   preserved (runs wherever duckdb>=1.5 is installed; on 2.0 it fails on the
   unfixed code);
 * a source guard that fails even under the pinned CI stack (duckdb<2.0) if a
   ``.sql(...).fetchone()`` on a Relation is reintroduced, so raising the pin
   can never silently bring the defect back.
"""

import re
from pathlib import Path

import pytest

import siege_utilities.engines.dataframe_engine as dfe_module

duckdb = pytest.importorskip("duckdb")
pytest.importorskip("geopandas")
from shapely.geometry import Point

from siege_utilities.engines.dataframe_engine import DuckDBEngine, _GEOMETRY_CRS_ATTR


@pytest.fixture
def typed_engine():
    if tuple(map(int, duckdb.__version__.split(".")[:2])) < (1, 5):
        pytest.skip("requires duckdb>=1.5 for CRS-qualified geometry types")
    engine = DuckDBEngine()
    engine._ensure_spatial()
    try:
        yield engine
    finally:
        engine._connection.close()


def test_crs_scalar_lookup_survives_relation_fetchone_removal(typed_engine):
    """The CRS of a qualified geometry column is read without a Relation.fetchone().

    On the unfixed code this raises AttributeError under duckdb>=2.0.
    """
    frame = typed_engine._connection.sql(
        "SELECT ST_Point(500, 1000)::GEOMETRY('EPSG:3857') AS geometry"
    )
    materialized = typed_engine._materialize_geometry_wkb(frame)
    crs_by_column = materialized.attrs[_GEOMETRY_CRS_ATTR]
    assert crs_by_column["geometry"] == "EPSG:3857"

    result = typed_engine.to_geodataframe(frame)
    assert result.crs.to_epsg() == 3857
    assert result.geometry.iloc[0].equals(Point(500, 1000))


def test_no_relation_sql_fetchone_in_dataframe_engine_source():
    """Source guard: no ``con.sql(...).fetchone()`` (Relation fetchone) remains.

    Version-independent, so it bites on the pinned CI stack (duckdb<2.0) too —
    the one place the functional test above cannot, because Relation.fetchone()
    still exists there.
    """
    source = Path(dfe_module.__file__).read_text()
    # Tolerate one level of nested parens inside .sql(...) so an inner SQL call
    # such as ST_CRS(NULL::...) does not terminate the match early. .execute(...)
    # (a cursor) and bare .fetchall() must not match.
    offending = re.findall(r"\.sql\((?:[^()]|\([^()]*\))*\)\s*\.fetchone\s*\(", source)
    assert offending == [], (
        "con.sql(...) returns a Relation; Relation.fetchone() was removed in "
        "duckdb 2.0. Use con.execute(...).fetchone() (a cursor) instead. "
        f"Found: {offending}"
    )
