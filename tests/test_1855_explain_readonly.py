"""#1855: an EXPLAIN that only plans is read-only, even with write tokens.

Unit coverage of the ``_explain_executes`` classifier that gates the
caller-owned commit decision. The live commit-vs-no-commit behaviour on a
caller-owned PostGIS transaction is covered in
``tests/test_1818_spatial_review_postgis.py`` (pytest.mark.postgis).
"""
import pytest

from siege_utilities.geo.spatial_transformations import (
    _explain_executes,
    _leading_word,
    _postgis_has_dml,
)


EXECUTES = [
    "EXPLAIN ANALYZE INSERT INTO places VALUES (1)",
    "explain analyze update places set n=1",
    "EXPLAIN (ANALYZE) DELETE FROM places",
    "EXPLAIN (ANALYZE true) INSERT INTO places VALUES (1)",
    "EXPLAIN (ANALYZE ON) INSERT INTO places VALUES (1)",
    "EXPLAIN (VERBOSE, ANALYZE) INSERT INTO places VALUES (1)",
    "EXPLAIN ANALYZE VERBOSE SELECT 1",
]
READ_ONLY = [
    "EXPLAIN INSERT INTO places VALUES (1)",       # plans a write, runs nothing
    "EXPLAIN SELECT * FROM places",
    "EXPLAIN (ANALYZE false) INSERT INTO places VALUES (1)",
    "EXPLAIN (ANALYZE off) UPDATE places SET n=1",
    "EXPLAIN (FORMAT json) INSERT INTO places VALUES (1)",
    "EXPLAIN VERBOSE INSERT INTO places VALUES (1)",
    "EXPLAIN SELECT analyze FROM t",               # 'analyze' is a target column, not an option
    "EXPLAIN (COSTS) SELECT 1",
]
NOT_EXPLAIN = [
    "INSERT INTO places VALUES (1)",
    "SELECT * FROM places",
    "WITH w AS (DELETE FROM places RETURNING *) SELECT * FROM w",
]


@pytest.mark.parametrize("query", EXECUTES)
def test_explain_analyze_executes(query):
    assert _explain_executes(query) is True


@pytest.mark.parametrize("query", READ_ONLY)
def test_explain_without_active_analyze_is_read_only(query):
    assert _explain_executes(query) is False


@pytest.mark.parametrize("query", NOT_EXPLAIN)
def test_non_explain_queries_are_not_flagged_as_executing(query):
    assert _explain_executes(query) is False


def test_caller_owned_commit_decision_matches_the_three_classifiers():
    """The commit gate is: non-SELECT AND has-DML AND not a read-only EXPLAIN.
    A planned EXPLAIN INSERT must be classified NOT-committed; EXPLAIN ANALYZE
    INSERT committed; a plain INSERT committed."""
    def would_commit(q):
        leading = _leading_word(q)
        read_only_explain = leading == "EXPLAIN" and not _explain_executes(q)
        return leading != "SELECT" and not read_only_explain and _postgis_has_dml(q)

    assert would_commit("EXPLAIN INSERT INTO places VALUES (1)") is False
    assert would_commit("EXPLAIN ANALYZE INSERT INTO places VALUES (1)") is True
    assert would_commit("INSERT INTO places VALUES (1)") is True
    assert would_commit("SELECT * FROM places") is False
