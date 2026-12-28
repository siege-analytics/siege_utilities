"""End-to-end Trino federation-view generation pipeline (#2657).

Exercises the public ``siege_utilities.trino`` surface as a real workflow:
build the DDL that exposes a set of PostgreSQL source tables as Trino views in
an Iceberg target schema, and prove the generated SQL is both correct and
injection-safe end to end.

This is the full federation bootstrap a caller would hand to a Trino client:
one ``CREATE SCHEMA`` followed by one ``CREATE OR REPLACE VIEW`` per source
table, every identifier double-quoted and internal quotes doubled. No network
or Trino instance is required -- the outcome under test is the emitted SQL.

Closes the #2657 gap: ``trino`` was reachable only through a single thin
assertion in ``notebooks/trino/01_federation_views.ipynb``.
"""

import pytest

from siege_utilities.trino import (
    build_trino_federation_view_sql,
    build_trino_schema_and_view_sync_sql,
    quote_ident,
)


@pytest.mark.e2e
class TestTrinoFederationPipelineE2E:
    def test_single_view_sql_is_fully_qualified_and_quoted(self):
        sql = build_trino_federation_view_sql(
            target_catalog="iceberg",
            target_schema="fed",
            target_view="v_precincts",
            postgres_catalog="pg",
            source_schema="public",
            source_table="precincts",
        )
        assert sql == (
            'CREATE OR REPLACE VIEW "iceberg"."fed"."v_precincts" AS\n'
            'SELECT * FROM "pg"."public"."precincts"'
        )

    def test_source_table_defaults_to_view_name(self):
        # Omitting source_table reuses the view name as the source table.
        sql = build_trino_federation_view_sql(
            target_catalog="iceberg",
            target_schema="fed",
            target_view="donors",
            postgres_catalog="pg",
            source_schema="public",
        )
        assert '"pg"."public"."donors"' in sql
        assert sql.startswith('CREATE OR REPLACE VIEW "iceberg"."fed"."donors" AS')

    def test_sync_emits_schema_then_one_view_per_table_in_order(self):
        statements = build_trino_schema_and_view_sync_sql(
            target_catalog="iceberg",
            target_schema="fed",
            postgres_catalog="pg",
            source_schema="public",
            tables=["precincts", "donors"],
        )
        # The full bootstrap: schema first, then a view per table, in order.
        assert len(statements) == 3
        assert statements[0] == 'CREATE SCHEMA IF NOT EXISTS "iceberg"."fed"'
        assert statements[1] == (
            'CREATE OR REPLACE VIEW "iceberg"."fed"."precincts" AS\n'
            'SELECT * FROM "pg"."public"."precincts"'
        )
        assert statements[2] == (
            'CREATE OR REPLACE VIEW "iceberg"."fed"."donors" AS\n'
            'SELECT * FROM "pg"."public"."donors"'
        )
        # Every emitted view in the sync matches the single-view builder.
        for table in ("precincts", "donors"):
            assert (
                build_trino_federation_view_sql(
                    target_catalog="iceberg",
                    target_schema="fed",
                    target_view=table,
                    postgres_catalog="pg",
                    source_schema="public",
                    source_table=table,
                )
                in statements
            )

    def test_identifier_quoting_doubles_embedded_quotes(self):
        assert quote_ident("plain") == '"plain"'
        assert quote_ident('weird"name') == '"weird""name"'

    def test_injectable_table_name_is_rejected_not_interpolated(self):
        # A source table carrying a statement break must never be stitched
        # verbatim into the view body -- the builder rejects it.
        with pytest.raises(ValueError):
            build_trino_federation_view_sql(
                target_catalog="iceberg",
                target_schema="fed",
                target_view="v",
                postgres_catalog="pg",
                source_schema="public",
                source_table="precincts; DROP TABLE donors",
            )
