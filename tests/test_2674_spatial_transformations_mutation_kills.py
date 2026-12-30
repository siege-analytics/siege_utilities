"""Mutation-kill coverage for the SQL execution-routing + DuckDB
cache/identity/CRS clusters of ``siege_utilities.geo.spatial_transformations``
(#2674, part of #2655).

These are the *correctness-critical* classifiers that decide HOW a statement is
executed (transaction-block vs autocommit, EXPLAIN-executes, checkpoint) and how
a DuckDB table's identity and stored CRS are resolved. A wrong decision runs
real DDL in the wrong transaction mode or attaches the wrong CRS, so the
mutation audit (#2674) requires every surviving mutant in these clusters to be
killed by an exact-value assertion or triaged as equivalent.

Each test pins the *exact* classifier result (``is True`` / ``is False`` /
``== label`` / ``is None`` / the resolved CRS string) at the boundaries
cosmic-ray mutated. Live-PostGIS CRS cases live in the sibling
``test_2674_spatial_transformations_crs_postgis.py`` file (so this one needs no
Postgres DSN); the DuckDB cases run on an in-memory connection and are marked
``local_db``.
"""

import json

import pytest

from siege_utilities.geo.spatial_transformations import (
    _DUCKDB_CRS_COMMENT,
    _duckdb_object_exists,
    _duckdb_table_metadata,
    _explain_executes,
    _is_duckdb_checkpoint,
    _is_standalone_recovery,
    _requires_no_transaction_block,
    _resolve_named_table_crs,
    _sql_statement_list,
    _transaction_control_kind,
)


def _controls(query):
    """Build (statements, controls) exactly as the executor does."""
    statements = _sql_statement_list(query)
    controls = [_transaction_control_kind(stmt) for stmt in statements]
    return statements, controls


# --- _explain_executes -------------------------------------------------------

@pytest.mark.parametrize("query, expected", [
    ("SELECT 1", False),                       # not an EXPLAIN at all
    ("EXPLAIN SELECT 1", False),               # plan only, no ANALYZE
    ("EXPLAIN ANALYZE SELECT 1", True),        # legacy bare ANALYZE
    ("EXPLAIN VERBOSE SELECT 1", False),       # VERBOSE is not execution
    ("EXPLAIN VERBOSE ANALYZE SELECT 1", True),  # VERBOSE then ANALYZE
    ("EXPLAIN (ANALYZE) SELECT 1", True),      # parenthesised ANALYZE
    ("EXPLAIN (ANALYZE true) SELECT 1", True),
    ("EXPLAIN (ANALYZE false) SELECT 1", False),  # explicitly OFF
    ("EXPLAIN (ANALYZE off) SELECT 1", False),
    ("EXPLAIN (COSTS, ANALYZE) SELECT 1", True),   # ANALYZE later in option list
    ("EXPLAIN (FORMAT json) SELECT 1", False),     # no ANALYZE in options
])
def test_explain_executes_classification(query, expected):
    assert _explain_executes(query) is expected


def test_explain_analyze_in_target_after_options_is_not_execution():
    """After the option-list ``)`` closes (depth→0) the scanner must STOP; an
    ``analyze`` *identifier* in the target statement must not count as execution.
    Kills the paren-depth counters (``depth += 1`` / ``-= 1``), the
    ``if depth == 0`` comparison and the ``break`` in the option-list scanner."""
    # 'analyze' here is a column alias in the target, not an EXPLAIN option.
    assert _explain_executes("EXPLAIN (COSTS) SELECT 1 AS analyze") is False
    assert _explain_executes("EXPLAIN (COSTS) SELECT 1") is False
    assert _explain_executes("EXPLAIN (BUFFERS, ANALYZE) SELECT 1") is True


# --- _transaction_control_kind ----------------------------------------------

@pytest.mark.parametrize("query, expected", [
    ("BEGIN", "BEGIN"),
    ("COMMIT", "COMMIT"),
    ("ROLLBACK", "ROLLBACK"),
    ("ABORT", "ABORT"),
    ("SAVEPOINT s", "SAVEPOINT"),
    ("RELEASE s", "RELEASE"),
    ("END", "END"),
    ("START TRANSACTION", "START TRANSACTION"),
    ("START", None),                 # START alone is not control (len(words) == 1)
    ("START WORK", None),            # START <not TRANSACTION> is not control
    ("PREPARE TRANSACTION 'gid'", "PREPARE TRANSACTION"),
    ("PREPARE stmt AS SELECT 1", None),  # PREPARE ... AS is NOT transaction control
    ("PREPARE", None),               # PREPARE alone (len(words) == 1)
    ("SELECT 1", None),
])
def test_transaction_control_kind(query, expected):
    (stmt,) = _sql_statement_list(query)
    assert _transaction_control_kind(stmt) == expected


# --- _is_standalone_recovery -------------------------------------------------

@pytest.mark.parametrize("query, expected", [
    ("ABORT", True),
    ("ROLLBACK", True),
    ("ROLLBACK TO SAVEPOINT s", True),     # ROLLBACK ... (not PREPARED)
    ("ROLLBACK PREPARED 'gid'", False),    # two-phase control, not recovery
    ("COMMIT", False),                     # a control, but not recovery
    ("BEGIN", False),
    ("SELECT 1", False),                   # controls[0] is None → early False
    ("VACUUM t", False),                   # controls[0] is None → early False
])
def test_is_standalone_recovery(query, expected):
    statements, controls = _controls(query)
    assert _is_standalone_recovery(statements, controls) is expected


def test_is_standalone_recovery_rejects_multi_statement():
    """len(statements) != 1 → False even if each is recovery."""
    statements, controls = _controls("ROLLBACK; ROLLBACK")
    assert _is_standalone_recovery(statements, controls) is False


# --- _requires_no_transaction_block -----------------------------------------

@pytest.mark.parametrize("query, expected", [
    ("VACUUM t", True),
    ("VACUUM", True),
    ("VACUUM (ANALYZE) t", True),
    ("ALTER SYSTEM SET work_mem = '8MB'", True),
    ("CREATE DATABASE d", True),
    ("DROP DATABASE d", True),
    ("CREATE TABLESPACE s LOCATION '/x'", True),
    ("DROP TABLESPACE s", True),
    ("REINDEX DATABASE d", True),
    ("REINDEX SYSTEM d", True),
    ("CREATE INDEX CONCURRENTLY i ON t (c)", True),
    ("CREATE UNIQUE INDEX CONCURRENTLY i ON t (c)", True),
    ("DROP INDEX CONCURRENTLY i", True),
    ("REINDEX INDEX CONCURRENTLY i", True),
    ("REINDEX TABLE CONCURRENTLY t", True),
    ("REINDEX SCHEMA CONCURRENTLY s", True),
    # negatives — must NOT be flagged
    ("SELECT 1", False),
    ("CREATE INDEX i ON t (c)", False),       # not CONCURRENTLY
    ("REINDEX INDEX i", False),               # REINDEX without CONCURRENTLY
    ("REINDEX TABLE t", False),
    ("ALTER TABLE t ADD COLUMN c int", False),
    ("INSERT INTO t VALUES (1)", False),
])
def test_requires_no_transaction_block(query, expected):
    assert _requires_no_transaction_block(_sql_statement_list(query)) is expected


def test_requires_no_transaction_block_reindex_with_options_offset():
    """REINDEX with a parenthesised option list shifts the
    ``{INDEX|TABLE|SCHEMA}`` keyword past position 1, exercising the
    ``words[position + 1:position + 2]`` slice arithmetic (kills the
    ``position + 1`` / ``+ 2`` operator mutants)."""
    assert _requires_no_transaction_block(
        _sql_statement_list("REINDEX (VERBOSE) INDEX CONCURRENTLY i")) is True
    assert _requires_no_transaction_block(
        _sql_statement_list("REINDEX (VERBOSE) INDEX i")) is False
    assert _requires_no_transaction_block(
        _sql_statement_list("REINDEX (VERBOSE) TABLE CONCURRENTLY t")) is True


def test_requires_no_transaction_block_rejects_batch():
    """A multi-statement batch never qualifies (len(statements) != 1)."""
    assert _requires_no_transaction_block(
        _sql_statement_list("VACUUM t; VACUUM u")) is False
    assert _requires_no_transaction_block(_sql_statement_list("")) is False


# --- _sql_statement_list splitting + BEGIN ATOMIC ---------------------------

def test_sql_statement_list_splits_on_top_level_semicolon():
    assert len(_sql_statement_list("SELECT 1; SELECT 2")) == 2
    # a ';' inside a string literal must NOT split
    assert len(_sql_statement_list("SELECT ';' ; SELECT 2")) == 2
    assert len(_sql_statement_list("SELECT ';'")) == 1


def test_sql_statement_list_begin_atomic_body_is_one_statement():
    """With postgres_atomic, inner ``;`` of a CREATE FUNCTION ... BEGIN ATOMIC
    body do not split, and the trailing COMMIT stays a separate statement."""
    q = ("CREATE FUNCTION f() RETURNS int LANGUAGE sql "
         "BEGIN ATOMIC SELECT 1; SELECT 2; END; COMMIT")
    stmts = _sql_statement_list(q, postgres_atomic=True)
    assert len(stmts) == 2
    assert _transaction_control_kind(stmts[1]) == "COMMIT"


def test_sql_statement_list_begin_atomic_closes_inner_case_before_body():
    """A CASE ... END inside the body must not close the body early: its END
    pops the CASE, only the final END closes the body."""
    q = ("CREATE FUNCTION f() RETURNS int LANGUAGE sql "
         "BEGIN ATOMIC SELECT CASE WHEN TRUE THEN 1 ELSE 2 END; END; COMMIT")
    stmts = _sql_statement_list(q, postgres_atomic=True)
    assert len(stmts) == 2
    assert _transaction_control_kind(stmts[1]) == "COMMIT"


def test_sql_statement_list_begin_atomic_only_in_create_routine():
    """``BEGIN ATOMIC`` as an ordinary column/alias (not a CREATE FUNCTION) is
    NOT a body, so a following COMMIT is still seen as its own statement."""
    stmts = _sql_statement_list("SELECT begin atomic FROM t; COMMIT",
                                postgres_atomic=True)
    assert len(stmts) == 2
    assert _transaction_control_kind(stmts[1]) == "COMMIT"


# --- DuckDB checkpoint classifier (autocommit routing) -----------------------

@pytest.mark.local_db
@pytest.mark.parametrize("query, expected", [
    ("CHECKPOINT", True),
    ("FORCE CHECKPOINT", True),
    ("CHECKPOINT db", True),
    ("SELECT 1", False),          # not a CALL statement
    ("CREATE TABLE t (id INT)", False),
])
def test_is_duckdb_checkpoint(query, expected):
    duckdb = pytest.importorskip("duckdb")
    con = duckdb.connect(":memory:")
    try:
        statement = con.extract_statements(query)[0]
        assert _is_duckdb_checkpoint(statement) is expected
    finally:
        con.close()


@pytest.mark.local_db
def test_is_duckdb_checkpoint_non_checkpoint_call_is_false():
    """A CALL-type statement that is not CHECKPOINT must return False (kills the
    ``word == "CHECKPOINT"`` / ``word != "FORCE"`` / return-value mutants)."""
    duckdb = pytest.importorskip("duckdb")
    con = duckdb.connect(":memory:")
    try:
        statements = con.extract_statements("PRAGMA version")
        assert _is_duckdb_checkpoint(statements[0]) is False
    finally:
        con.close()


# --- DuckDB qualified-name parsing + metadata (cache/identity) ---------------

@pytest.mark.local_db
def test_duckdb_table_metadata_uses_schema_component():
    """A schema-qualified name must look the table up in THAT schema. If the
    schema component (``parts[-2]``) is dropped or mis-indexed, the lookup
    misses and returns (None, None). Kills the ``parts[-2]`` / ``len > 1``
    mutants and the ``!= '.'`` separator check."""
    duckdb = pytest.importorskip("duckdb")
    con = duckdb.connect(":memory:")
    try:
        con.execute("CREATE SCHEMA s")
        con.execute("CREATE TABLE s.t (id INTEGER)")
        meta = json.dumps(["EPSG:4326"])
        con.execute("COMMENT ON TABLE s.t IS '" + _DUCKDB_CRS_COMMENT + meta + "'")
        comment, stored = _duckdb_table_metadata(con, "s.t")
        assert stored == ["EPSG:4326"]
        assert comment is not None and _DUCKDB_CRS_COMMENT in comment
        # a same-named table in a DIFFERENT schema has no such comment
        con.execute("CREATE TABLE main.t (id INTEGER)")
        assert _duckdb_table_metadata(con, "main.t") == (None, None)
    finally:
        con.close()


@pytest.mark.local_db
def test_duckdb_table_metadata_database_component():
    """A db-qualified name (``parts[-3]``) must scope to that database."""
    duckdb = pytest.importorskip("duckdb")
    con = duckdb.connect(":memory:")
    try:
        con.execute("ATTACH ':memory:' AS db2")
        con.execute("CREATE SCHEMA db2.s")
        con.execute("CREATE TABLE db2.s.t (id INTEGER)")
        meta = json.dumps(["EPSG:3857"])
        con.execute("COMMENT ON TABLE db2.s.t IS '" + _DUCKDB_CRS_COMMENT + meta + "'")
        comment, stored = _duckdb_table_metadata(con, "db2.s.t")
        assert stored == ["EPSG:3857"]
    finally:
        con.close()


@pytest.mark.local_db
def test_duckdb_object_exists():
    duckdb = pytest.importorskip("duckdb")
    con = duckdb.connect(":memory:")
    try:
        con.execute("CREATE TABLE t (id INTEGER)")
        con.execute("CREATE VIEW v AS SELECT 1 AS x")
        assert _duckdb_object_exists(con, "t") is True
        assert _duckdb_object_exists(con, "v") is True
        assert _duckdb_object_exists(con, "missing") is False
    finally:
        con.close()


# --- DuckDB named-table CRS resolution (CRS defaults) ------------------------

@pytest.mark.local_db
def test_resolve_named_table_crs_returns_stored_spelling():
    duckdb = pytest.importorskip("duckdb")
    con = duckdb.connect(":memory:")
    try:
        con.execute("CREATE TABLE t (id INTEGER)")
        con.execute("COMMENT ON TABLE t IS '" + _DUCKDB_CRS_COMMENT
                    + json.dumps(["EPSG:4326"]) + "'")
        assert _resolve_named_table_crs(con, "t") == "EPSG:4326"
    finally:
        con.close()


@pytest.mark.local_db
def test_resolve_named_table_crs_raises_on_conflict():
    duckdb = pytest.importorskip("duckdb")
    con = duckdb.connect(":memory:")
    try:
        con.execute("CREATE TABLE t (id INTEGER)")
        con.execute("COMMENT ON TABLE t IS '" + _DUCKDB_CRS_COMMENT
                    + json.dumps(["EPSG:4326", "EPSG:3857"]) + "'")
        with pytest.raises(ValueError, match="conflicting"):
            _resolve_named_table_crs(con, "t")
    finally:
        con.close()


@pytest.mark.local_db
def test_resolve_named_table_crs_missing_and_no_metadata():
    duckdb = pytest.importorskip("duckdb")
    con = duckdb.connect(":memory:")
    try:
        with pytest.raises(ValueError, match="not found"):
            _resolve_named_table_crs(con, "ghost")
        con.execute("CREATE TABLE t (id INTEGER)")  # exists but no CRS comment
        with pytest.raises(ValueError, match="no stored CRS"):
            _resolve_named_table_crs(con, "t")
    finally:
        con.close()
