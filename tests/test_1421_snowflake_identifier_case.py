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

    # The first statement probes for a lower-case "events" table, to warn
    # about it; then the table is created under its stored name.
    assert "INFORMATION_SCHEMA.TABLES" in cursor.statements[0]
    assert cursor.params[0] == ("events",)
    assert cursor.statements[1:] == [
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
    # params[0] is the probe for a lower-case "events" table (it warns only).
    assert cursor.params[0] == ("events",)
    if auto_create:
        # The existence probe and the swap both use the stored name.
        assert cursor.params[1] == ("EVENTS",)
        assert f'ALTER TABLE "{staging}" SWAP WITH "EVENTS"' in cursor.statements
    else:
        assert cursor.params[1] == (staging,)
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


# --- Plain names: the documented "ValueError before any SQL" contract ---
# validate_sql_identifier's pattern ends in "$", which also matches before a
# trailing newline, and it sets no length limit.


@pytest.mark.parametrize("name", ["x" * 256, "X" * 300])
@pytest.mark.parametrize("auto_create", [True, False])
@pytest.mark.parametrize("overwrite", [True, False])
def test_overlong_plain_name_raises_before_any_sql(writes, name, auto_create, overwrite):
    cursor = RecordingCursor()
    with pytest.raises(ValueError):
        _connector(cursor).upload_dataframe(
            DF, name, database="analytics", auto_create_table=auto_create, overwrite=overwrite)
    assert cursor.statements == [] and writes == []


def test_plain_name_of_255_characters_is_still_accepted(writes):
    cursor = RecordingCursor()
    _connector(cursor).upload_dataframe(DF, "x" * 255, auto_create_table=False)
    assert writes[0]["table"] == "X" * 255


@pytest.mark.parametrize("name", ["events\n", "EVENTS\n", "Events\n"])
@pytest.mark.parametrize("auto_create", [True, False])
def test_plain_name_with_a_trailing_newline_raises_before_any_sql(writes, name, auto_create):
    cursor = RecordingCursor()
    with pytest.raises(ValueError):
        _connector(cursor).upload_dataframe(
            DF, name, database="analytics", auto_create_table=auto_create)
    assert cursor.statements == [] and writes == []


def test_table_info_for_a_name_with_a_trailing_newline_raises_before_any_sql():
    cursor = RecordingCursor()
    with pytest.raises(ValueError):
        _connector(cursor).get_table_info("events\n", database="analytics")
    assert cursor.statements == []


@pytest.mark.parametrize("schema", ["bad name", "public\n", '"a""b"'])
@pytest.mark.parametrize("method", ["upload", "table_info", "list_tables"])
def test_invalid_schema_raises_before_use_database(writes, method, schema):
    """Both names are checked first, so the session's database is not
    switched by a call that is then rejected."""
    cursor = RecordingCursor()
    conn = _connector(cursor)
    call = {
        "upload": lambda: conn.upload_dataframe(DF, "EVENTS", database="analytics", schema=schema),
        "table_info": lambda: conn.get_table_info("EVENTS", database="analytics", schema=schema),
        "list_tables": lambda: conn.list_tables(database="analytics", schema=schema),
    }[method]
    with pytest.raises(RuntimeError):
        call()
    assert cursor.statements == [] and writes == []


@pytest.mark.parametrize("field", ["database", "schema"])
def test_database_or_schema_with_a_trailing_newline_is_never_sent(writes, field):
    cursor = RecordingCursor()
    with pytest.raises(RuntimeError):
        _connector(cursor).upload_dataframe(DF, "events", **{field: "analytics\n"})
    assert not any("\n" in statement for statement in cursor.statements) and writes == []


# --- Quoted names: printable characters only, and an accurate message ---


@pytest.mark.parametrize("char", [
    "​",  # zero-width space
    "‮",  # right-to-left override
    " ",  # line separator
    " ",  # no-break space
    "﻿",  # byte-order mark
    "­",  # soft hyphen
])
def test_quoted_name_with_an_invisible_or_format_character_raises_before_any_sql(writes, char):
    cursor = RecordingCursor()
    with pytest.raises(ValueError, match="printable"):
        _connector(cursor).upload_dataframe(DF, f'"events{char}"')
    assert cursor.statements == [] and writes == []


def test_quoted_name_keeps_an_ordinary_space(writes):
    cursor = RecordingCursor()
    _connector(cursor).upload_dataframe(DF, '"my events"', auto_create_table=False)
    assert writes[0]["table"] == "my events"


@pytest.mark.parametrize("name", ['"a""b"', '""', '"a"b"', '"events', 'events"'])
def test_malformed_quoted_name_gets_a_quoted_name_message(writes, name):
    cursor = RecordingCursor()
    with pytest.raises(ValueError, match="double quotes") as raised:
        _connector(cursor).upload_dataframe(DF, name)
    assert "must match" not in str(raised.value)
    assert cursor.statements == [] and writes == []


@pytest.mark.parametrize("stored", ['a"b', "", "a​b", "x" * 256])
def test_quote_object_name_rejects_what_it_cannot_quote(stored):
    with pytest.raises(ValueError):
        sc._quote_object_name(stored)


# --- Upgrade path: a table created as a quoted lower-case name ---


def test_plain_lowercase_name_does_not_reach_a_quoted_lowercase_table(monkeypatch, caplog):
    """BREAKING: with the default auto_create_table=True the upload succeeds
    into a new upper-case table, and the old quoted lower-case table keeps its
    rows. The connector warns, naming both tables."""
    from tests.test_1837_snowflake_atomic_replace import FakeSnowflake, Table

    old_rows = [{"amount": 1}, {"amount": 2}]
    original = Table(old_rows)
    fake = FakeSnowflake({"events": original})
    monkeypatch.setattr(sc, "write_pandas", fake.write_pandas)
    conn = sc.SnowflakeConnector(account="acct", user="user")
    conn.connection = object()
    conn.cursor = fake

    with caplog.at_level("WARNING", logger=sc.__name__):
        conn.upload_dataframe(pd.DataFrame({"amount": [10]}), "events")

    assert sorted(fake.tables) == ["EVENTS", "events"]
    assert fake.tables["events"] is original and original.rows == old_rows
    assert fake.tables["EVENTS"].rows == [{"amount": 10}]
    # Exactly one WARNING, counting only this logger's WARNINGs: the
    # constructor's INFO "Initialized ..." record is also captured when the
    # connector logger runs at INFO (as it does under the CI log config), so a
    # bare len(caplog.records) is environment-dependent.
    warnings = [r for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1


@pytest.mark.parametrize("overwrite", [False, True])
@pytest.mark.parametrize("auto_create", [True, False])
def test_folded_lowercase_name_warns_when_the_lowercase_table_exists(
        writes, caplog, overwrite, auto_create):
    cursor = RecordingCursor(existing={"events", "EVENTS"})
    with caplog.at_level("WARNING", logger=sc.__name__):
        _connector(cursor).upload_dataframe(
            DF, "events", database="analytics", overwrite=overwrite,
            auto_create_table=auto_create)

    warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1
    message = warnings[0]
    # Names both objects and the two ways out.
    assert "'events'" in message and '"EVENTS"' in message
    assert '\'"events"\'' in message and "rename" in message
    # True whether or not EVENTS exists yet: it is the target, not a twin.
    assert "this upload targets" in message and "also exists" not in message
    # One probe, bound to the exact lower-case spelling, after USE DATABASE.
    probes = [i for i, s in enumerate(cursor.statements)
              if "INFORMATION_SCHEMA.TABLES" in s and cursor.params[i] == ("events",)]
    assert len(probes) == 1
    assert cursor.statements[0] == 'USE DATABASE "ANALYTICS"' and probes[0] == 1


def test_folded_lowercase_name_does_not_warn_without_a_lowercase_table(writes, caplog):
    cursor = RecordingCursor()
    with caplog.at_level("WARNING", logger=sc.__name__):
        _connector(cursor).upload_dataframe(DF, "events", auto_create_table=False)

    assert [r for r in caplog.records if r.levelname == "WARNING"] == []
    assert sum("INFORMATION_SCHEMA.TABLES" in s for s in cursor.statements) == 1
    assert writes[0]["table"] == "EVENTS"


class _ProbeFailsCursor(RecordingCursor):
    """A cursor whose bound INFORMATION_SCHEMA probe fails, as it does under
    a qmark or numeric paramstyle."""

    def execute(self, sql, params=None):
        if "INFORMATION_SCHEMA.TABLES" in sql and params is not None:
            from snowflake.connector.errors import ProgrammingError
            self.statements.append(sql)
            raise ProgrammingError("Bind variable %s not set")
        return super().execute(sql, params)


class _ProbeCursorClosedCursor(RecordingCursor):
    """A cursor whose INFORMATION_SCHEMA probe raises the SDK's
    ``InterfaceError``, as a closed cursor does."""

    def execute(self, sql, params=None):
        if "INFORMATION_SCHEMA.TABLES" in sql and params is not None:
            from snowflake.connector.errors import InterfaceError
            self.statements.append(sql)
            raise InterfaceError("Cursor is closed in execute.")
        return super().execute(sql, params)


@pytest.mark.parametrize("cursor_type, error_name", [
    (_ProbeFailsCursor, "ProgrammingError"),
    (_ProbeCursorClosedCursor, "InterfaceError"),
])
@pytest.mark.parametrize("auto_create", [True, False])
def test_failed_lowercase_table_probe_never_breaks_the_upload(
        writes, caplog, auto_create, cursor_type, error_name):
    cursor = cursor_type()
    with caplog.at_level("DEBUG", logger=sc.__name__):
        _connector(cursor).upload_dataframe(DF, "events", auto_create_table=auto_create)

    assert writes[0]["table"] == "EVENTS"
    assert [r for r in caplog.records if r.levelname == "WARNING"] == []
    assert any(r.levelname == "DEBUG" and error_name in r.getMessage()
               for r in caplog.records)


def test_lowercase_table_warning_reads_true_before_the_target_exists(writes, caplog):
    cursor = RecordingCursor(existing={"events"})
    with caplog.at_level("WARNING", logger=sc.__name__):
        _connector(cursor).upload_dataframe(DF, "events")

    warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1
    assert 'A lower-case table "events" exists' in warnings[0]
    assert 'this upload targets "EVENTS"' in warnings[0]
    assert writes[0]["table"] == "EVENTS"


class _NoFetchCursor:
    """Only ``execute``, like the hardening test's bare cursor double."""

    def __init__(self):
        self.statements = []

    def execute(self, sql, *args, **kwargs):
        self.statements.append(sql)


class _NoneFetchCursor(RecordingCursor):
    def fetchone(self):
        return None


@pytest.mark.parametrize("cursor_type", [_NoFetchCursor, _NoneFetchCursor])
def test_unreadable_lowercase_table_probe_means_no_warning(writes, caplog, cursor_type):
    cursor = cursor_type()
    with caplog.at_level("DEBUG", logger=sc.__name__):
        _connector(cursor).upload_dataframe(DF, "events")

    assert writes[0]["table"] == "EVENTS"
    assert [r for r in caplog.records if r.levelname == "WARNING"] == []
    assert any("no readable count" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("name", ["EVENTS", "E_1", "MyEvents", '"events"', "_1"])
def test_names_that_are_not_folded_from_lower_case_are_not_probed(writes, caplog, name):
    cursor = RecordingCursor(existing={"events", "e_1", "myevents"})
    with caplog.at_level("WARNING", logger=sc.__name__):
        _connector(cursor).upload_dataframe(DF, name, auto_create_table=False)

    assert [r for r in caplog.records if r.levelname == "WARNING"] == []
    assert not any("INFORMATION_SCHEMA.TABLES" in s for s in cursor.statements)


def test_lowercase_name_with_digits_and_underscores_is_probed(writes, caplog):
    cursor = RecordingCursor(existing={"e_1"})
    with caplog.at_level("WARNING", logger=sc.__name__):
        _connector(cursor).upload_dataframe(DF, "e_1", auto_create_table=False)

    assert len([r for r in caplog.records if r.levelname == "WARNING"]) == 1
    assert writes[0]["table"] == "E_1"
