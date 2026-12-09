"""Regression tests for #1421: Snowflake object names resolve like unquoted SQL.

Since 4.0.0 the connector wrapped every database, schema and table name in
double quotes with its case kept, so ``database="analytics"`` asked Snowflake
for a case-sensitive ``"analytics"`` and missed an object created unquoted,
which Snowflake stores as ``ANALYTICS``. A plain name written all in lower
case or all in upper case now resolves to its upper-case stored form, as an
unquoted name does. A mixed-case name keeps its case. A name passed with its
own double quotes (``'"events"'``) is used exactly, which reaches an object
created as a quoted lower-case name. DataFrame column labels are not affected
(#2052).

These tests use a recording cursor; they do not talk to Snowflake.
"""

import pandas as pd
import pytest

pytest.importorskip("snowflake.connector")

from siege_utilities.analytics import snowflake_connector as sc  # noqa: E402


class RecordingCursor:
    """Record SQL; the INFORMATION_SCHEMA probe reports the given tables."""

    def __init__(self, existing=()):
        self.statements = []
        self.params = []
        self.existing = set(existing)
        self._result = None

    def execute(self, sql, params=None):
        self.statements.append(sql)
        self.params.append(params)
        if "INFORMATION_SCHEMA.TABLES" in sql and "COUNT(*)" in sql:
            self._result = (int(params[0] in self.existing),)
        elif "INFORMATION_SCHEMA.TABLES" in sql:
            self._result = (123, 4)
        elif sql.startswith("SELECT COUNT(*) FROM"):
            self._result = (4,)
        return self

    def fetchone(self):
        return self._result

    def fetchall(self):
        return []

    def close(self):
        pass


@pytest.fixture
def writes(monkeypatch):
    calls = []

    def fake_write_pandas(conn, df, table_name, **kwargs):
        calls.append({"table": table_name, "columns": list(df.columns), **kwargs})
        return True, 1, len(df), None

    monkeypatch.setattr(sc, "write_pandas", fake_write_pandas)
    return calls


def _connector(cursor):
    conn = sc.SnowflakeConnector(account="acct", user="user")
    conn.connection = object()
    conn.cursor = cursor
    return conn


DF = pd.DataFrame({"amount": [1, 2]})


def test_lowercase_database_resolves_against_uppercase_object(writes):
    """The #1421 failure: lower-case names must reach objects created unquoted."""
    cursor = RecordingCursor()
    _connector(cursor).upload_dataframe(
        DF, "events", database="analytics", schema="public", auto_create_table=False)

    assert cursor.statements[:2] == ['USE DATABASE "ANALYTICS"', 'USE SCHEMA "PUBLIC"']
    assert [call["table"] for call in writes] == ["EVENTS"]


def test_upload_auto_create_uses_the_stored_table_name_and_keeps_column_case(writes):
    cursor = RecordingCursor()
    _connector(cursor).upload_dataframe(DF, "events")

    assert cursor.statements == [
        'CREATE TABLE IF NOT EXISTS "EVENTS" ("amount" NUMBER(38,0))']
    assert writes[0]["table"] == "EVENTS"
    assert writes[0]["columns"] == ["amount"]


def test_get_table_info_resolves_lowercase_names():
    cursor = RecordingCursor()
    info = _connector(cursor).get_table_info("events", database="analytics", schema="public")

    assert cursor.statements[:4] == [
        'USE DATABASE "ANALYTICS"', 'USE SCHEMA "PUBLIC"',
        'DESCRIBE TABLE "EVENTS"', 'SELECT COUNT(*) FROM "EVENTS"']
    assert cursor.params[4] == ("EVENTS",)
    assert info["name"] == "events" and info["row_count"] == 4


def test_list_tables_resolves_lowercase_names():
    cursor = RecordingCursor()
    _connector(cursor).list_tables(database="analytics", schema="public")

    assert cursor.statements == [
        'USE DATABASE "ANALYTICS"', 'USE SCHEMA "PUBLIC"', "SHOW TABLES"]


@pytest.mark.parametrize("auto_create", [True, False], ids=["swap", "insert_overwrite"])
def test_overwrite_resolves_the_target_and_names_staging_from_it(writes, auto_create):
    cursor = RecordingCursor(existing={"EVENTS"})
    _connector(cursor).upload_dataframe(
        DF, "events", auto_create_table=auto_create, overwrite=True)

    [staging] = {call["table"] for call in writes}
    assert staging.startswith("EVENTS_SU_STAGE_")
    if auto_create:
        # The existence probe and the swap both use the stored name.
        assert cursor.params[0] == ("EVENTS",)
        assert f'ALTER TABLE "{staging}" SWAP WITH "EVENTS"' in cursor.statements
    else:
        assert cursor.params[0] == (staging,)
        assert (f'INSERT OVERWRITE INTO "EVENTS" ("amount") SELECT "amount" '
                f'FROM "{staging}"') in cursor.statements


@pytest.mark.parametrize("name, stored", [
    ("EVENTS", "EVENTS"),
    ("events", "EVENTS"),
    ("Events_2026", "Events_2026"),
    ("MyTable", "MyTable"),
    ("order", "ORDER"),
    ('"events"', "events"),
    ('"My Table"', "My Table"),
])
def test_stored_table_names(writes, name, stored):
    cursor = RecordingCursor()
    _connector(cursor).upload_dataframe(DF, name, auto_create_table=False)

    assert writes[0]["table"] == stored


@pytest.mark.parametrize("auto_create", [True, False], ids=["swap", "insert_overwrite"])
def test_overwrite_of_a_quoted_name_stages_beside_it_in_the_same_case(writes, auto_create):
    cursor = RecordingCursor(existing={"my events"})
    _connector(cursor).upload_dataframe(
        DF, '"my events"', auto_create_table=auto_create, overwrite=True)

    [staging] = {call["table"] for call in writes}
    assert staging.startswith("my events_SU_STAGE_")
    if auto_create:
        assert f'ALTER TABLE "{staging}" SWAP WITH "my events"' in cursor.statements
    else:
        assert any(s.startswith('INSERT OVERWRITE INTO "my events" ')
                   for s in cursor.statements)
    assert f'DROP TABLE IF EXISTS "{staging}"' in cursor.statements


def test_delimited_name_reaches_a_lowercase_quoted_object():
    """Migration path for objects created as quoted lower-case names in 4.0.0
    to 7.0.0, including those this connector's auto-create made."""
    cursor = RecordingCursor()
    _connector(cursor).get_table_info('"events"', database='"analytics"')

    assert cursor.statements[:2] == ['USE DATABASE "analytics"', 'DESCRIBE TABLE "events"']
    assert cursor.params[3] == ("events",)


@pytest.mark.parametrize("name", [
    '"x"; DROP TABLE y; --"',
    '"a"b"',
    '"a""b"',
    '""',
    '"events',
    'events"',
    '"line\nbreak"',
    '"' + "x" * 256 + '"',
    "bad; DROP TABLE users;--",
    "public.events",
    "",
])
def test_invalid_table_names_raise_before_any_sql(writes, name):
    cursor = RecordingCursor()
    with pytest.raises(ValueError):
        _connector(cursor).upload_dataframe(DF, name)
    assert cursor.statements == [] and writes == []


@pytest.mark.parametrize("name", ['"x"; DROP TABLE y; --"', '"a""b"', "bad name"])
def test_invalid_database_names_raise_before_use(writes, name):
    cursor = RecordingCursor()
    with pytest.raises(RuntimeError):
        _connector(cursor).upload_dataframe(DF, "events", database=name)
    assert cursor.statements == [] and writes == []
