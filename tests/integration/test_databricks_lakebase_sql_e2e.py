"""End-to-end Databricks Lakebase federation-SQL pipeline (#2657).

Exercises the pure, runtime-free builders in ``siege_utilities.databricks`` as
one real workflow: assemble the connection plumbing (JDBC URL, ``.pgpass``
entry, ``psql`` command) and the Unity Catalog foreign-table federation DDL
that exposes a PostgreSQL schema's tables inside a Databricks catalog, then
prove the emitted artifacts are exactly correct and mutually consistent.

These builders need no Databricks workspace, SDK, or Spark session, so the rig
runs in the standard unit lane. Closes the #2657 gap: ``databricks`` was
reachable only through a zero-assertion smoke notebook
(``notebooks/engines/03_databricks_geo.ipynb``).
"""

import pytest

from siege_utilities.databricks import (
    build_databricks_run_url,
    build_foreign_table_sql,
    build_jdbc_url,
    build_lakebase_psql_command,
    build_pgpass_entry,
    build_schema_and_table_sync_sql,
    parse_conninfo,
)


@pytest.mark.e2e
class TestDatabricksLakebaseSQLE2E:
    def test_connection_plumbing_round_trips_through_parse(self):
        jdbc = build_jdbc_url("db.example.com", "elect", 5432)
        assert jdbc == "jdbc:postgresql://db.example.com:5432/elect"
        # The port defaults to 5432 when omitted.
        assert build_jdbc_url("db.example.com", "elect") == jdbc

        assert build_pgpass_entry("db.example.com", 5432, "elect", "svc", "s3cr3t") == (
            "db.example.com:5432:elect:svc:s3cr3t"
        )

        psql = build_lakebase_psql_command("db.example.com", "svc", "elect")
        assert psql == "psql 'host=db.example.com user=svc dbname=elect port=5432 sslmode=require'"

        # The conninfo embedded in the psql command parses back to its parts.
        conninfo = psql[psql.index("'") + 1 : psql.rindex("'")]
        parsed = parse_conninfo(conninfo)
        assert parsed["host"] == "db.example.com"
        assert parsed["user"] == "svc"
        assert parsed["dbname"] == "elect"
        assert parsed["port"] == "5432"
        assert parsed["sslmode"] == "require"

    def test_foreign_table_ddl_is_backtick_quoted_and_qualified(self):
        sql = build_foreign_table_sql(
            catalog="main",
            schema="fed",
            table="v_precincts",
            connection_name="pg_conn",
            source_schema="public",
            source_table="precincts",
        )
        assert sql == (
            "CREATE FOREIGN TABLE IF NOT EXISTS `main`.`fed`.`v_precincts`\n"
            "USING CONNECTION `pg_conn`\n"
            "OPTIONS (table 'public.precincts');"
        )
        # Omitting source_table reuses the target table name as the source.
        reused = build_foreign_table_sql(
            catalog="main",
            schema="fed",
            table="donors",
            connection_name="pg_conn",
            source_schema="public",
        )
        assert "OPTIONS (table 'public.donors');" in reused

    def test_sync_emits_schema_then_one_foreign_table_per_source(self):
        statements = build_schema_and_table_sync_sql(
            catalog="main",
            schema="fed",
            connection_name="pg_conn",
            source_schema="public",
            tables=["precincts", "donors"],
        )
        assert len(statements) == 3
        assert statements[0] == "CREATE SCHEMA IF NOT EXISTS `main`.`fed`;"
        # Each subsequent statement matches the single foreign-table builder.
        for table, stmt in zip(("precincts", "donors"), statements[1:]):
            assert stmt == build_foreign_table_sql(
                catalog="main",
                schema="fed",
                table=table,
                connection_name="pg_conn",
                source_schema="public",
                source_table=table,
            )

    def test_run_url_targets_workspace_and_run(self):
        url = build_databricks_run_url(
            "https://x.cloud.databricks.com", "123456", "99"
        )
        assert url == "https://x.cloud.databricks.com/jobs/runs/99?o=123456"
