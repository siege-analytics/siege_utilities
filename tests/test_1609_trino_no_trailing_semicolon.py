"""Regression test for #1609.

The Trino federation builders terminated statements with ``;``. Trino's
statement grammar is ``singleStatement: statement EOF`` — only the interactive
CLI strips a trailing semicolon; the client/REST protocol (trino Python client,
JDBC, SQLAlchemy, Airflow TrinoOperator) rejects it with ``mismatched input
';'``. The builders must return statements with no terminator.
"""

from siege_utilities.trino.federation import (
    build_trino_federation_view_sql,
    build_trino_schema_and_view_sync_sql,
)


def test_view_sql_has_no_trailing_semicolon():
    sql = build_trino_federation_view_sql(
        target_catalog="iceberg",
        target_schema="analytics",
        target_view="persons",
        postgres_catalog="postgresql",
        source_schema="public",
    )
    assert not sql.rstrip().endswith(";")
    assert sql.startswith("CREATE OR REPLACE VIEW")  # still a real statement


def test_sync_statements_have_no_trailing_semicolon():
    statements = build_trino_schema_and_view_sync_sql(
        target_catalog="iceberg",
        target_schema="analytics",
        postgres_catalog="postgresql",
        source_schema="public",
        tables=["persons", "households"],
    )
    assert statements  # schema + one view per table
    for stmt in statements:
        assert not stmt.rstrip().endswith(";"), stmt
