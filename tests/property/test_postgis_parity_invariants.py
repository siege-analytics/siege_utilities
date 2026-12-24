"""Live-PostGIS parity for ``filter`` and ``join`` (#2437).

Completes the tabular-op cross-engine parity for PostGISEngine. ``groupby_agg``
PostGIS parity already exists (``tests/test_engines_groupby_agg_nulls_postgis.py``,
#1454); this module adds the remaining two tabular ops.

PostGISEngine runs ``filter``/``join`` **driver-side** (``df.loc`` / ``df.merge``
on the pandas frame a prior ``query()`` returned), so these tests compare the
engine method against the **live PostGIS SQL** reference for the same operation
— a true engine boundary (the SQL executes in Postgres, the method in pandas).
That pins the invariant even if a future refactor pushes either op down into
SQL: the engine method must keep agreeing with what Postgres itself computes.

Pattern mirrors the existing live-PostGIS groupby parity test: frames are built
with ``VALUES`` so no tables are created in the shared test database; rows are
compared as a ``Counter`` multiset (INVARIANTS.md: sort order is not
guaranteed). ``postgis``-marked and DSN-gated, so it runs only in the live
``test-postgis`` CI lane and skips cleanly elsewhere.

Tamper-verified RED against two real faults before landing:
  * ``PostGISEngine.filter`` ignoring its condition.
  * ``PostGISEngine.join`` dropping the ``how`` semantics.
"""

from __future__ import annotations

import os
from collections import Counter

import pytest

from siege_utilities.engines.dataframe_engine import PostGISEngine

pytestmark = pytest.mark.postgis


def _engine_or_skip() -> PostGISEngine:
    dsn = os.environ.get("SIEGE_UTILITIES_TEST_PG_DSN")
    if not dsn:
        pytest.skip("Set SIEGE_UTILITIES_TEST_PG_DSN to run live PostGIS parity")
    return PostGISEngine(dsn)


def _cell(v):
    import pandas as pd

    if pd.isna(v):
        return None
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return int(v)
    return v


# --------------------------------------------------------------------------
# filter
# --------------------------------------------------------------------------

# A boundary value (0) sits in the frame so a `>` vs `>=` slip changes the set.
_FILTER_SOURCE = """
    SELECT * FROM (VALUES
        (0, -5), (0, 0), (1, 10), (2, -1), (2, 25), (3, 0)
    ) AS input_frame(grp, value)
"""


def _filter_counter(df) -> Counter:
    return Counter((_cell(r.grp), _cell(r.value)) for r in df.itertuples())


@pytest.mark.parametrize(
    ("pandas_mask", "sql_predicate"),
    [
        (lambda f: f["value"] > 0, "value > 0"),
        (lambda f: f["value"] >= 0, "value >= 0"),
        (lambda f: f["grp"] == 0, "grp = 0"),
    ],
    ids=["value_gt_0", "value_ge_0", "grp_eq_0"],
)
def test_filter_postgis_agrees_with_live_sql(pandas_mask, sql_predicate):
    backend = _engine_or_skip()
    try:
        assert (
            backend.query("SELECT PostGIS_Version() AS version")["version"].notna().all()
        )
        frame = backend.query(_FILTER_SOURCE)
        engine_result = backend.filter(frame, pandas_mask(frame))
        sql_result = backend.query(
            f"SELECT * FROM ({_FILTER_SOURCE}) AS rows WHERE {sql_predicate}"
        )
        assert _filter_counter(engine_result) == _filter_counter(sql_result), (
            f"filter({sql_predicate!r}): engine != live SQL\n"
            f"  engine: {engine_result.to_dict('records')}\n"
            f"  sql   : {sql_result.to_dict('records')}"
        )
    finally:
        backend._sql_engine.dispose()


# --------------------------------------------------------------------------
# join
# --------------------------------------------------------------------------

# key 1 only-left, key 2 shared with a left-side duplicate (→ cross product),
# key 3 shared, key 4 only-right: every `how` yields a distinct NULL-padded set.
_JOIN_LEFT = """
    SELECT * FROM (VALUES (1, 10), (2, 20), (2, 21), (3, 30))
    AS left_frame(key, left_value)
"""
_JOIN_RIGHT = """
    SELECT * FROM (VALUES (2, 200), (3, 300), (4, 400))
    AS right_frame(key, right_value)
"""
_SQL_JOIN = {
    "inner": "INNER JOIN",
    "left": "LEFT JOIN",
    "right": "RIGHT JOIN",
    "outer": "FULL OUTER JOIN",
}


def _join_counter(df) -> Counter:
    return Counter(
        (_cell(r.key), _cell(r.left_value), _cell(r.right_value))
        for r in df.itertuples()
    )


@pytest.mark.parametrize("how", ["inner", "left", "right", "outer"])
def test_join_postgis_agrees_with_live_sql(how):
    backend = _engine_or_skip()
    try:
        left = backend.query(_JOIN_LEFT)
        right = backend.query(_JOIN_RIGHT)
        engine_result = backend.join(left, right, on="key", how=how)
        # COALESCE the key so the SQL reference mirrors pandas' merged-key
        # semantics on the NULL-padded (left/right/outer) rows.
        sql_result = backend.query(
            f"SELECT COALESCE(L.key, R.key) AS key, L.left_value, R.right_value "
            f"FROM ({_JOIN_LEFT}) AS L {_SQL_JOIN[how]} ({_JOIN_RIGHT}) AS R "
            f"ON L.key = R.key"
        )
        assert _join_counter(engine_result) == _join_counter(sql_result), (
            f"how={how}: engine != live SQL\n"
            f"  engine: {engine_result.to_dict('records')}\n"
            f"  sql   : {sql_result.to_dict('records')}"
        )
    finally:
        backend._sql_engine.dispose()


def test_join_postgis_non_key_collision_uses_xy_suffixes():
    """INVARIANTS.md #join: a non-key column on both sides gets ``_x``/``_y``
    on every engine. PostGISEngine inherits pandas' default merge suffixes;
    pin it by content so a change is caught, not just by schema."""
    backend = _engine_or_skip()
    try:
        left = backend.query(
            "SELECT * FROM (VALUES (1, 10), (2, 20)) AS l(key, shared)"
        )
        right = backend.query(
            "SELECT * FROM (VALUES (1, 100), (2, 200)) AS r(key, shared)"
        )
        result = backend.join(left, right, on="key", how="inner")
        assert set(result.columns) == {"key", "shared_x", "shared_y"}, (
            f"collision suffixes diverge: {sorted(result.columns)}"
        )
        got = Counter(
            (int(r.key), int(r.shared_x), int(r.shared_y)) for r in result.itertuples()
        )
        assert got == Counter({(1, 10, 100): 1, (2, 20, 200): 1})
    finally:
        backend._sql_engine.dispose()
