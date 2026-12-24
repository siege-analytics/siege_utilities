"""Live PostGIS authority and transaction regressions for PR #1818.

The ``postgis_pair`` and ``volatile_insert`` fixtures live in
``tests/conftest.py`` so other #1818 modules share them.
"""

import pytest
from pyproj import CRS
from shapely.geometry import Point

from siege_utilities.geo.spatial_transformations import PostGISConnector, SpatialQueryError

pytestmark = pytest.mark.postgis



def test_b1_postgis_resolves_esri_authority(postgis_pair):
    connector, observer, _ = postgis_pair
    with observer.cursor() as cursor:
        cursor.execute(
            "INSERT INTO spatial_ref_sys (srid, auth_name, auth_srid, srtext) "
            "VALUES (102003, 'ESRI', 102003, %s) ON CONFLICT (srid) DO NOTHING",
            [CRS("ESRI:102003").to_wkt()],
        )
    result = connector.execute_spatial_query(
        "SELECT ST_SetSRID(ST_Point(1000000,2000000),102003) AS geometry",
        crs="ESRI:102003",
    )
    assert result.crs == CRS("ESRI:102003")
    assert result.geometry.iloc[0].equals_exact(Point(1000000, 2000000), 0)



def test_b1_postgis_wraps_crs_errors(postgis_pair):
    connector, _, _ = postgis_pair
    with pytest.raises(SpatialQueryError) as raised:
        connector.execute_spatial_query(
            "SELECT ST_SetSRID(ST_Point(0,0),4326) AS geometry", crs="invalid:crs",
        )
    from pyproj.exceptions import CRSError

    assert isinstance(raised.value.__cause__, CRSError)
    assert connector.connection.get_transaction_status() == 0



def test_b3_select_does_not_commit_caller_pending_write(postgis_pair, record_property):
    connector, observer, table = postgis_pair
    with connector.connection.cursor() as cursor:
        cursor.execute(f"INSERT INTO {table} VALUES (99, ST_SetSRID(ST_Point(0,0),4326))")
    before = connector.connection.get_transaction_status()
    result = connector.execute_spatial_query(f"SELECT * FROM {table}")
    after = connector.connection.get_transaction_status()
    with observer.cursor() as cursor:
        cursor.execute(f"SELECT count(*) FROM {table}")
        visible_before_rollback = cursor.fetchone()[0]
    connector.connection.rollback()
    with observer.cursor() as cursor:
        cursor.execute(f"SELECT count(*) FROM {table}")
        visible_after_rollback = cursor.fetchone()[0]
    assert result.id.tolist() == [99]
    record_property("observer_before_caller_rollback", visible_before_rollback)
    record_property("observer_after_caller_rollback", visible_after_rollback)
    assert (visible_before_rollback, visible_after_rollback) == (0, 0)
    assert before == after



def test_b3_returning_commits_only_after_crs_validation(postgis_pair):
    connector, observer, table = postgis_pair
    with pytest.raises(SpatialQueryError):
        connector.execute_spatial_query(
            f"INSERT INTO {table} VALUES (1, ST_SetSRID(ST_Point(1,2),4326)) RETURNING *",
            crs="invalid:crs",
        )
    with observer.cursor() as cursor:
        cursor.execute(f"SELECT count(*) FROM {table}")
        assert cursor.fetchone() == (0,)
    result = connector.execute_spatial_query(
        f"INSERT INTO {table} VALUES (2, ST_SetSRID(ST_Point(1,2),4326)) RETURNING *",
        crs="EPSG:4326",
    )
    assert result.id.tolist() == [2]
    with observer.cursor() as cursor:
        cursor.execute(f"SELECT id FROM {table}")
        assert cursor.fetchall() == [(2,)]


@pytest.mark.parametrize("operation", ["INSERT", "DELETE", "UPDATE", "MERGE"])
def test_r2_1_mutating_cte_rows_match_durable_state_after_close(postgis_pair, operation):
    connector, observer, table = postgis_pair
    with observer.cursor() as cursor:
        cursor.execute(f"INSERT INTO {table} VALUES (7, ST_SetSRID(ST_Point(1,2),4326))")
    if operation == "MERGE" and observer.server_version < 170000:
        # MERGE ... RETURNING and MERGE inside WITH need PostgreSQL 17. Before
        # 17 the same write runs without RETURNING: the connector returns the
        # rowcount, and the write is durable after success and after close.
        with connector:
            result = connector.execute_spatial_query(
                f"MERGE INTO {table} p USING (VALUES (7)) src(id) ON p.id=src.id "
                "WHEN MATCHED THEN UPDATE SET id=8"
            )
            assert result == 1
            with observer.cursor() as cursor:
                cursor.execute(f"SELECT id FROM {table} ORDER BY id")
                after_success = cursor.fetchall()
        with observer.cursor() as cursor:
            cursor.execute(f"SELECT id FROM {table} ORDER BY id")
            after_close = cursor.fetchall()
        assert after_success == after_close == [(8,)]
        return
    bodies = {
        "INSERT": f"INSERT INTO {table} VALUES (8, ST_SetSRID(ST_Point(3,4),4326)) RETURNING *",
        "DELETE": f"DELETE FROM {table} WHERE id=7 RETURNING *",
        "UPDATE": f"UPDATE {table} SET id=8 WHERE id=7 RETURNING *",
        "MERGE": f"MERGE INTO {table} p USING (VALUES (7)) src(id) ON p.id=src.id "
                 "WHEN MATCHED THEN UPDATE SET id=8 RETURNING p.*",
    }
    expected = [] if operation == "DELETE" else [(7,), (8,)] if operation == "INSERT" else [(8,)]
    with connector:
        result = connector.execute_spatial_query(f"WITH written AS ({bodies[operation]}) SELECT * FROM written")
        assert result.id.tolist() == [7 if operation == "DELETE" else 8]
        assert result.crs.to_epsg() == 4326
        with observer.cursor() as cursor:
            cursor.execute(f"SELECT id FROM {table} ORDER BY id")
            after_success = cursor.fetchall()
    with observer.cursor() as cursor:
        cursor.execute(f"SELECT id FROM {table} ORDER BY id")
        after_close = cursor.fetchall()
    assert after_success == after_close == expected


def test_r2_1_owned_volatile_select_is_durable_after_close(volatile_insert, record_property):
    connector, observer, table, query = volatile_insert
    with connector:
        result = connector.execute_spatial_query(query)
        assert result.id.tolist() == [8]
        assert result.crs.to_epsg() == 4326
        status_after_success = connector.connection.get_transaction_status()
        with observer.cursor() as cursor:
            cursor.execute(f"SELECT id FROM {table}")
            after_success = cursor.fetchall()
    with observer.cursor() as cursor:
        cursor.execute(f"SELECT id FROM {table}")
        after_close = cursor.fetchall()
    record_property("observer_after_success", after_success)
    record_property("observer_after_close", after_close)
    assert after_success == after_close == [(8,)]
    assert status_after_success == 0


def test_r2_1_owned_volatile_select_rolls_back_on_decode_error(volatile_insert):
    connector, observer, table, query = volatile_insert
    with pytest.raises(SpatialQueryError):
        connector.execute_spatial_query(query, crs="invalid:crs")
    assert connector.connection.get_transaction_status() == 0
    connector.close()
    with observer.cursor() as cursor:
        cursor.execute(f"SELECT id FROM {table}")
        assert cursor.fetchall() == []


def test_beta_caller_for_update_retains_lock_without_commit(postgis_pair):
    from unittest.mock import MagicMock
    from psycopg2.errors import LockNotAvailable
    from psycopg2.extensions import TRANSACTION_STATUS_INTRANS

    connector, observer, table = postgis_pair
    connection = connector.connection
    connector.connection = MagicMock(wraps=connection)
    with observer.cursor() as cursor:
        cursor.execute(f"INSERT INTO {table} VALUES (7, ST_SetSRID(ST_Point(1,2),4326))")
    with connection.cursor() as cursor:
        cursor.execute("BEGIN")
    result = connector.execute_spatial_query(f"SELECT * FROM {table} WHERE id=7 FOR UPDATE")
    assert result.id.tolist() == [7]
    connector.connection.commit.assert_not_called()
    connector.connection.rollback.assert_not_called()
    assert connection.get_transaction_status() == TRANSACTION_STATUS_INTRANS
    with observer.cursor() as cursor, pytest.raises(LockNotAvailable):
        cursor.execute(f"SELECT id FROM {table} WHERE id=7 FOR UPDATE NOWAIT")
    connection.commit()
    with observer.cursor() as cursor:
        cursor.execute(f"SELECT id FROM {table} WHERE id=7 FOR UPDATE NOWAIT")
        assert cursor.fetchall() == [(7,)]


@pytest.mark.parametrize("cte", [False, True])
def test_r2_1_caller_write_commits_like_develop(postgis_pair, cte, record_property):
    connector, observer, table = postgis_pair
    with connector.connection.cursor() as cursor:
        cursor.execute(f"INSERT INTO {table} VALUES (99, ST_SetSRID(ST_Point(0,0),4326))")
    query = f"INSERT INTO {table} VALUES (8, ST_SetSRID(ST_Point(3,4),4326)) RETURNING *"
    if cte:
        query = f"WITH written AS ({query}) SELECT * FROM written"
    connector.execute_spatial_query(query)
    status_after_success = connector.connection.get_transaction_status()
    with observer.cursor() as cursor:
        cursor.execute(f"SELECT id FROM {table} ORDER BY id")
        after_success = cursor.fetchall()
    connector.connection.rollback()
    with observer.cursor() as cursor:
        cursor.execute(f"SELECT id FROM {table} ORDER BY id")
        after_rollback = cursor.fetchall()
    record_property("observer_after_success", after_success)
    record_property("observer_after_caller_rollback", after_rollback)
    record_property("transaction_status_after_success", status_after_success)
    assert status_after_success == 0
    assert after_success == after_rollback == [(8,), (99,)]


@pytest.mark.parametrize("query", [
    "SELECT 'INSERT INTO places' AS note",
    'SELECT 1 AS "UPDATE" /* DELETE FROM places */',
    "WITH src AS (SELECT $tag$MERGE INTO places$tag$ AS note) SELECT * FROM src",
    'SELECT 1 AS "merge" -- INSERT INTO places\n',
    "SELECT (1) /* outer /* INSERT */ UPDATE */ AS value",
])
def test_r2_1_read_tokens_do_not_commit_pending_id_99(postgis_pair, query):
    connector, observer, table = postgis_pair
    with connector.connection.cursor() as cursor:
        cursor.execute(f"INSERT INTO {table} VALUES (99, ST_SetSRID(ST_Point(0,0),4326))")
    connector.execute_spatial_query(query)
    with observer.cursor() as cursor:
        cursor.execute(f"SELECT id FROM {table}")
        assert cursor.fetchall() == []
    connector.connection.rollback()
    with observer.cursor() as cursor:
        cursor.execute(f"SELECT id FROM {table}")
        assert cursor.fetchall() == []


def test_r2_1_failed_write_preserves_caller_pending_rows(postgis_pair):
    connector, observer, table = postgis_pair
    with connector.connection.cursor() as cursor:
        cursor.execute(f"INSERT INTO {table} VALUES (99, ST_SetSRID(ST_Point(0,0),4326))")
    with pytest.raises(SpatialQueryError):
        connector.execute_spatial_query(
            f"WITH written AS (INSERT INTO {table} VALUES (8, ST_SetSRID(ST_Point(1,2),4326)) "
            "RETURNING *) SELECT * FROM written", crs="invalid:crs",
        )
    with connector.connection.cursor() as cursor:
        cursor.execute(f"SELECT id FROM {table}")
        assert cursor.fetchall() == [(99,)]
    connector.connection.commit()
    with observer.cursor() as cursor:
        cursor.execute(f"SELECT id FROM {table}")
        assert cursor.fetchall() == [(99,)]


@pytest.mark.parametrize("keyword", [
    "INSERT", "UPDATE", "DELETE", "MERGE", "CREATE", "DROP", "ALTER",
    "TRUNCATE", "COPY", "CALL", "DO", "GRANT", "REVOKE",
])
@pytest.mark.parametrize("template", ["SELECT {word}", "SELECT ({word})", "SELECT (({word}))"])
def test_r2_1_every_write_keyword_marks_caller_cte_non_read_only(keyword, template):
    """Exercise commit classification independently of PostgreSQL grammar."""
    from unittest.mock import MagicMock

    connector = PostGISConnector.__new__(PostGISConnector)
    connector.connection = MagicMock()
    connector.connection.get_transaction_status.return_value = 2
    cursor = connector.connection.cursor.return_value
    cursor.statusmessage = "SELECT 1"
    cursor.description = [("id",)]
    cursor.fetchall.return_value = [(7,)]
    query = f"WITH src AS ({template.format(word=keyword.lower())}) SELECT * FROM src"
    result = connector.execute_spatial_query(query)
    assert result.id.tolist() == [7]
    connector.connection.commit.assert_called_once()


@pytest.mark.parametrize("query", [
    "SELECT delete_flag, updated_at, merge_id FROM selection",
    'SELECT "INSERT", "UPDATE", "DELETE" FROM "select"',
    "SELECT 'INSERT UPDATE DELETE MERGE CREATE DROP ALTER TRUNCATE COPY CALL DO GRANT REVOKE'",
    "SELECT $$INSERT UPDATE DELETE MERGE CREATE DROP ALTER TRUNCATE COPY CALL DO GRANT REVOKE$$",
    "SELECT $tag$INSERT DROP UPDATE$tag$ /* CREATE /* DELETE */ ALTER */ -- CALL DO\n",
    "SELECT E'escaped\\\' UPDATE', 'doubled'' DELETE', update$flag, deleteé",
])
def test_r2_1_literals_comments_and_identifier_substrings_do_not_commit(query):
    from unittest.mock import MagicMock

    connector = PostGISConnector.__new__(PostGISConnector)
    connector.connection = MagicMock()
    connector.connection.get_parameter_status.return_value = "on"
    connector.connection.get_transaction_status.return_value = 2
    cursor = connector.connection.cursor.return_value
    cursor.statusmessage = "SELECT 1"
    cursor.description = [("id",)]
    cursor.fetchall.return_value = [(7,)]
    assert connector.execute_spatial_query(query).id.tolist() == [7]
    connector.connection.commit.assert_not_called()
    connector.connection.rollback.assert_not_called()


@pytest.mark.parametrize("query", ["SELECT 7 AS id", "SHOW server_version", "EXPLAIN SELECT 7"])
def test_r2_1_owned_success_commits_without_classification(query, monkeypatch):
    from unittest.mock import MagicMock
    import siege_utilities.geo.spatial_transformations as module

    connector = PostGISConnector.__new__(PostGISConnector)
    connector.connection = MagicMock()
    connector.connection.get_transaction_status.return_value = 0
    # IDLE + autocommit=False is the connector-owned case that finalizes with
    # connection.commit() (#1818 R4b). A default MagicMock .autocommit is truthy,
    # which would select the SQL-finalizer autocommit path instead.
    connector.connection.autocommit = False
    cursor = connector.connection.cursor.return_value
    cursor.statusmessage = query.split()[0] + " 1"
    cursor.description = [("id",)]
    cursor.fetchall.return_value = [(7,)]
    classifier = MagicMock(side_effect=AssertionError("Owned statements must not be classified"))
    monkeypatch.setattr(module, "_postgis_has_dml", classifier)
    assert connector.execute_spatial_query(query).id.tolist() == [7]
    connector.connection.commit.assert_called_once()
    connector.connection.rollback.assert_not_called()
    classifier.assert_not_called()


def test_r2_1_constructor_records_connection_ownership(monkeypatch):
    from unittest.mock import MagicMock
    import psycopg2
    import siege_utilities.geo.spatial_transformations as module

    connection = MagicMock()
    connect = MagicMock(return_value=connection)
    monkeypatch.setattr(module, "get_user_config", lambda: None)
    monkeypatch.setattr(psycopg2, "connect", connect)
    connector = PostGISConnector("dbname=test")
    assert connector.connection is connection
    connect.assert_called_once_with("dbname=test", connect_timeout=30)


@pytest.mark.parametrize("crs", [None, "EPSG:4326"])
def test_beta_postgis_native_srid_or_requested_crs(postgis_pair, crs):
    connector, _, _ = postgis_pair
    result = connector.execute_spatial_query(
        "SELECT ST_SetSRID(ST_Point(1000000,2000000),3857) AS geometry", crs=crs,
    )
    assert result.crs.to_epsg() == (4326 if crs else 3857)
    if crs is None:
        assert result.geometry.iloc[0].equals_exact(Point(1000000, 2000000), 0)


def test_beta_postgis_table_read_preserves_stored_crs(postgis_pair):
    connector, observer, table = postgis_pair
    with observer.cursor() as cursor:
        cursor.execute(f"INSERT INTO {table} VALUES (7, ST_SetSRID(ST_Point(1000000,2000000),3857))")
    result = connector.download_spatial_data(table.replace('"', ''), geom_col="geometry")
    assert result.crs.to_epsg() == 3857
    assert result.geometry.iloc[0].equals_exact(Point(1000000, 2000000), 0)


def test_beta_postgis_unknown_srid_returns_crs_none(postgis_pair, caplog):
    # #1843 superseded the old EPSG:4326 "develop fallback": SRID 0 (unknown)
    # geometries now stay unlabelled (crs=None) rather than being relabelled
    # with a default CRS, so unknown coordinates are never silently mislabelled.
    connector, _, _ = postgis_pair
    with caplog.at_level("WARNING"):
        result = connector.execute_spatial_query("SELECT ST_Point(1,2) AS geometry")
    assert result.crs is None
    assert "SRID 0 (unknown CRS)" in caplog.text


def test_beta_select_prefixed_write_token_alias_does_not_commit(postgis_pair):
    # Characterization (#1818 R2, Design A): a SELECT-prefixed statement is never
    # committed on a caller-owned transaction, even when a write token such as
    # "merge" appears only as a column alias. Design A routes caller-transaction
    # finalization on the SELECT prefix, not a write-token classifier, so the
    # caller's pending INSERT stays invisible to an observer until the caller
    # itself commits. (The classifier-precision question is tracked as a
    # follow-up; see the PR body.)
    connector, observer, table = postgis_pair
    with connector.connection.cursor() as cursor:
        cursor.execute(f"INSERT INTO {table} VALUES (99, ST_SetSRID(ST_Point(0,0),4326))")
    assert connector.execute_spatial_query("SELECT 1 AS merge")["merge"].tolist() == [1]
    with observer.cursor() as cursor:
        cursor.execute(f"SELECT id FROM {table}")
        assert cursor.fetchall() == []
    connector.connection.commit()
    with observer.cursor() as cursor:
        cursor.execute(f"SELECT id FROM {table}")
        assert cursor.fetchall() == [(99,)]


# -- #1818 round-3 explicit item tests (red-first on 4c355a60) ---------------


def test_r4a_invalid_crs_raises_before_executing(postgis_pair):
    # R4(a): a bad crs= raises before executing, with zero side effects; develop
    # silently ignored crs on writes.
    connector, observer, table = postgis_pair
    with pytest.raises(SpatialQueryError, match="Invalid output CRS"):
        connector.execute_spatial_query(
            f"INSERT INTO {table} VALUES (7, ST_SetSRID(ST_Point(0,0),4326))",
            crs="NOT_A_CRS_zzz",
        )
    with observer.cursor() as cursor:
        cursor.execute(f"SELECT count(*) FROM {table}")
        assert cursor.fetchone()[0] == 0


def test_r5_inerror_is_caller_owned_until_standalone_recovery(postgis_pair):
    # R5: a failed (INERROR) transaction is caller-owned. A non-recovery
    # statement is refused before executing and the status stays INERROR; a
    # standalone ROLLBACK TO SAVEPOINT recovers (returns -1) and the caller's
    # pending write survives its own COMMIT.
    from psycopg2.extensions import (
        TRANSACTION_STATUS_INERROR,
        TRANSACTION_STATUS_INTRANS,
    )

    connector, observer, table = postgis_pair
    conn = connector.connection
    with conn.cursor() as cursor:
        cursor.execute(f"INSERT INTO {table} VALUES (99, ST_SetSRID(ST_Point(0,0),4326))")
        cursor.execute("SAVEPOINT cp")
        with pytest.raises(Exception):
            cursor.execute("SELECT * FROM no_such_table_zzz")
    assert conn.get_transaction_status() == TRANSACTION_STATUS_INERROR
    with pytest.raises(SpatialQueryError, match="failed transaction"):
        connector.execute_spatial_query("SELECT 1")
    assert conn.get_transaction_status() == TRANSACTION_STATUS_INERROR
    assert connector.execute_spatial_query("ROLLBACK TO SAVEPOINT cp") == -1
    assert conn.get_transaction_status() == TRANSACTION_STATUS_INTRANS
    conn.commit()
    with observer.cursor() as cursor:
        cursor.execute(f"SELECT id FROM {table}")
        assert cursor.fetchall() == [(99,)]


def test_r6_standalone_commit_commits_caller_pending(postgis_pair):
    # R6: a standalone COMMIT runs directly (no savepoint wrapper), returns -1,
    # and commits the caller's pending write (develop parity).
    connector, observer, table = postgis_pair
    with connector.connection.cursor() as cursor:
        cursor.execute(f"INSERT INTO {table} VALUES (99, ST_SetSRID(ST_Point(0,0),4326))")
    assert connector.execute_spatial_query("COMMIT") == -1
    with observer.cursor() as cursor:
        cursor.execute(f"SELECT id FROM {table}")
        assert cursor.fetchall() == [(99,)]


def test_r6_standalone_rollback_discards_caller_pending(postgis_pair):
    connector, observer, table = postgis_pair
    with connector.connection.cursor() as cursor:
        cursor.execute(f"INSERT INTO {table} VALUES (99, ST_SetSRID(ST_Point(0,0),4326))")
    assert connector.execute_spatial_query("ROLLBACK") == -1
    with observer.cursor() as cursor:
        cursor.execute(f"SELECT id FROM {table}")
        assert cursor.fetchall() == []


def test_r6_standalone_begin_on_idle_opens_transaction(postgis_pair):
    # R6: BEGIN on an idle connection is a disclosed behavior change -- it runs
    # directly, returns -1, and leaves the connection INTRANS.
    from psycopg2.extensions import TRANSACTION_STATUS_INTRANS

    connector, _observer, _table = postgis_pair
    assert connector.execute_spatial_query("BEGIN") == -1
    assert connector.connection.get_transaction_status() == TRANSACTION_STATUS_INTRANS
    connector.connection.rollback()


def test_r6_mixed_control_batch_rejected_with_zero_side_effects(postgis_pair):
    # R6: a batch that mixes a transaction-control statement with other
    # statements is rejected before any execution; nothing is written.
    connector, observer, table = postgis_pair
    with pytest.raises(SpatialQueryError, match="transaction-control"):
        connector.execute_spatial_query(
            f"INSERT INTO {table} VALUES (8, ST_SetSRID(ST_Point(0,0),4326)); "
            f"COMMIT; SELECT 'x'"
        )
    with observer.cursor() as cursor:
        cursor.execute(f"SELECT count(*) FROM {table}")
        assert cursor.fetchone()[0] == 0


def test_r6_plain_prepare_as_takes_the_normal_path(postgis_pair):
    # R6: PREPARE name AS ... is not transaction control; it takes the normal
    # path and reports a rowcount rather than being rejected or bypassed.
    connector, _observer, _table = postgis_pair
    assert connector.execute_spatial_query("PREPARE q AS SELECT 1") == -1
    connector.connection.rollback()


def test_r7_merge_without_returning_writes_durable_state(postgis_pair):
    # R7: a PG16-runnable MERGE write without RETURNING reports a rowcount and
    # its effect is durable (observed on a separate connection).
    connector, observer, table = postgis_pair
    if observer.server_version < 150000:
        pytest.skip("MERGE requires PostgreSQL 15+")
    with observer.cursor() as cursor:
        cursor.execute(f"INSERT INTO {table} VALUES (1, ST_SetSRID(ST_Point(0,0),4326))")
    result = connector.execute_spatial_query(
        f"MERGE INTO {table} t USING (SELECT 1 AS sid) s ON t.id = s.sid "
        f"WHEN MATCHED THEN UPDATE SET id = 42"
    )
    assert isinstance(result, int) and result >= 0
    connector.connection.commit()
    with observer.cursor() as cursor:
        cursor.execute(f"SELECT id FROM {table} ORDER BY id")
        assert cursor.fetchall() == [(42,)]


def test_1855_explain_without_analyze_does_not_commit_caller_write(postgis_pair):
    """A plain EXPLAIN only plans its target; it carries INSERT tokens but runs
    nothing, so it must NOT commit the caller's pending write (#1855)."""
    connector, observer, table = postgis_pair
    with connector.connection.cursor() as cursor:
        cursor.execute(f"INSERT INTO {table} VALUES (99, ST_SetSRID(ST_Point(0,0),4326))")
    connector.execute_spatial_query(
        f"EXPLAIN INSERT INTO {table} VALUES (8, ST_SetSRID(ST_Point(3,4),4326))"
    )
    with observer.cursor() as cursor:
        cursor.execute(f"SELECT id FROM {table}")
        assert cursor.fetchall() == []   # read-only EXPLAIN committed nothing
    connector.connection.rollback()


def test_1855_explain_analyze_runs_and_commits_the_write(postgis_pair):
    """EXPLAIN ANALYZE actually executes its target, so the write runs and is
    committed like any other caller-owned write (#1855)."""
    connector, observer, table = postgis_pair
    connector.execute_spatial_query(
        f"EXPLAIN ANALYZE INSERT INTO {table} VALUES (8, ST_SetSRID(ST_Point(3,4),4326))"
    )
    with observer.cursor() as cursor:
        cursor.execute(f"SELECT id FROM {table}")
        assert cursor.fetchall() == [(8,)]   # executed and committed
    connector.connection.rollback()
