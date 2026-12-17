"""Regression tests for #2098.

The Snowflake connector's per-call database/schema override issued
``USE DATABASE`` / ``USE SCHEMA`` on the shared session and never restored the
prior context, so a later call on the same connector silently ran in the
overridden database/schema. The session is now restored afterward, on success
and on failure. Recording cursor; no network.
"""

import pytest

pytest.importorskip("snowflake.connector")

from snowflake.connector.errors import ProgrammingError  # noqa: E402

from siege_utilities.analytics import snowflake_connector as sc  # noqa: E402


class RecordingCursor:
    """Records SQL; routes fetch results by the last statement."""

    def __init__(self, raise_on=None):
        self.statements = []
        self.raise_on = raise_on
        self._last = None

    def execute(self, sql, params=None):
        self.statements.append(sql)
        self._last = sql
        if self.raise_on and self.raise_on in sql:
            raise ProgrammingError(f"boom on {sql!r}")
        return self

    def fetchone(self):
        if self._last and "COUNT(*)" in self._last:
            return (4,)
        if self._last and "INFORMATION_SCHEMA" in self._last:
            return (123, 4)
        return None

    def fetchall(self):
        if self._last and self._last.startswith("DESCRIBE"):
            return [("C1", "NUMBER", "Y")]
        if self._last == "SHOW TABLES":
            return [("db", "t1"), ("db", "t2")]
        return []

    def close(self):
        pass


def _connector(cursor):
    # A connector with configured defaults: a per-call override must be
    # undone back to these afterward.
    conn = sc.SnowflakeConnector(
        account="acct", user="user", database="homedb", schema="homesch"
    )
    conn.connection = object()
    conn.cursor = cursor
    return conn


def _after(statements, marker):
    """Statements issued after the last occurrence of `marker`."""
    idx = max(i for i, s in enumerate(statements) if marker in s)
    return statements[idx + 1:]


def test_list_tables_restores_default_context_on_success():
    cur = RecordingCursor()
    _connector(cur).list_tables(database="otherdb", schema="othersch")
    # Override applied, then the connector's default restored after SHOW TABLES.
    assert 'USE DATABASE "OTHERDB"' in cur.statements
    tail = _after(cur.statements, "SHOW TABLES")
    assert 'USE DATABASE "HOMEDB"' in tail
    assert 'USE SCHEMA "HOMESCH"' in tail


def test_list_tables_restores_default_context_on_failure():
    cur = RecordingCursor(raise_on="SHOW TABLES")
    with pytest.raises(RuntimeError):
        _connector(cur).list_tables(database="otherdb", schema="othersch")
    # Even though the query raised, the default context is restored.
    assert 'USE DATABASE "HOMEDB"' in cur.statements
    assert 'USE SCHEMA "HOMESCH"' in cur.statements


def test_get_table_info_restores_default_context():
    cur = RecordingCursor()
    _connector(cur).get_table_info("t", database="otherdb", schema="othersch")
    tail = _after(cur.statements, "DESCRIBE TABLE")
    assert 'USE DATABASE "HOMEDB"' in tail
    assert 'USE SCHEMA "HOMESCH"' in tail


def test_no_override_leaves_session_untouched():
    cur = RecordingCursor()
    _connector(cur).list_tables()
    # No override → no USE statements at all (session not disturbed).
    assert not any(s.startswith("USE ") for s in cur.statements)
