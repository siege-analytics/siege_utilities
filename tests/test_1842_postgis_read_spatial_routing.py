"""#1842: PostGISEngine.read_spatial routes SQL by statement shape, not a SELECT prefix.

A CTE (WITH ...) and other row-returning SQL must reach engine.query, and a
file path that merely starts with the letters "select" must reach
gpd.read_file. No database is needed: query and read_file are patched.
"""

import geopandas as gpd
import pytest

from siege_utilities.engines.dataframe_engine import PostGISEngine


@pytest.fixture
def routed(monkeypatch):
    calls = {"query": [], "read_file": []}

    def fake_query(self, sql, **kwargs):
        calls["query"].append(sql)
        return "query-result"

    def fake_read_file(path, **kwargs):
        calls["read_file"].append(path)
        return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")

    monkeypatch.setattr(PostGISEngine, "query", fake_query)
    monkeypatch.setattr(gpd, "read_file", fake_read_file)
    return object.__new__(PostGISEngine), calls


@pytest.mark.parametrize("sql", [
    "WITH t AS (SELECT id, geom FROM places) SELECT * FROM t",
    "with t as (select 1 as id) select * from t",
    "  \n  WITH RECURSIVE t(n) AS (SELECT 1) SELECT n FROM t",
    "-- nearest places\nWITH t AS (SELECT 1) SELECT * FROM t",
    "/* report */ SELECT * FROM places",
    "(SELECT * FROM places)",
    "select * from places",
    "SELECT * FROM places",
    "VALUES (1, 'a')",
    "INSERT INTO places (geom) VALUES (ST_Point(1, 2)) RETURNING id, geom",
], ids=["cte", "cte-lower", "cte-recursive-padded", "cte-after-comment", "select-after-block-comment",
        "parenthesized-select", "select-lower", "select", "values", "dml-returning"])
def test_sql_reaches_engine_query(routed, sql):
    engine, calls = routed

    result = engine.read_spatial(sql, geom_col="geom")

    assert result == "query-result"
    assert calls == {"query": [sql], "read_file": []}


@pytest.mark.parametrize("path", [
    "selected_counties.geojson",
    "SELECTIONS/counties.shp",
    "with_data/places.gpkg",
    "https://example.org/data/places.geojson",
    "/data/withheld.geojson",
])
def test_file_paths_reach_read_file(routed, path):
    engine, calls = routed

    engine.read_spatial(path)

    assert calls == {"query": [], "read_file": [path]}


def test_an_existing_file_named_like_sql_is_read_as_a_file(routed, tmp_path):
    # A path that exists on disk is a file even if its text starts with a SQL word.
    path = tmp_path / "with"
    path.write_text("{}")
    engine, calls = routed

    engine.read_spatial(str(path))

    assert calls == {"query": [], "read_file": [str(path)]}
