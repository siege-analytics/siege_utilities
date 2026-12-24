"""Cross-engine Spark parity for ``filter`` and ``join`` (#2437).

The existing property suite exercised SparkEngine for ``groupby_agg`` only
(``test_engine_invariants_skeleton.py``); ``filter``, ``join``, ``read``,
``spatial_join`` and the grid ops carried an explicit *"Spark side belongs in
Phase 3"* / *"SparkEngine deferred"* note (see the module docstrings of
``test_filter_invariants.py`` and ``test_join_invariants.py``). Spark is the
most divergent back-end (JVM, shuffle, SQL-string conditions), so an unverified
``filter``/``join`` is where a silent cross-engine divergence is most likely to
hide. This module closes that gap for the two tabular ops.

Design mirrors the established SparkEngine groupby_agg probe:

* **Fixed representative cases, not Hypothesis.** A live ``SparkSession`` costs
  5-10 s to start; the session-scoped ``real_spark_session`` fixture amortises
  that once per run, but per-example Spark jobs would still dominate wall-clock.
  The fixed frames below are chosen to exercise the semantics that actually
  diverge: only-left / only-right / shared / duplicate keys for join, and
  positive / negative / boundary values for filter.
* **PandasEngine is the reference oracle.** Each op runs through PandasEngine
  (native boolean Series / ``merge``) and SparkEngine (SQL-string condition /
  Spark join), both normalised to a pandas row **multiset** via ``Counter``.
  Order is never asserted (INVARIANTS.md: sort order is not guaranteed); a
  duplicate row from a buggy back-end still surfaces because Counter keeps
  multiplicity.

A real divergence (e.g. a revert of the #1546 ``_x``/``_y`` suffix rename in
``SparkEngine.join``, or ``SparkEngine.filter`` ignoring its condition) turns
these red. Tamper-verified against both faults before landing.

Skips cleanly without pyspark (the fixture ``importorskip``s it), so the
core-only and geo-without-GDAL CI lanes are unaffected.
"""

from __future__ import annotations

from collections import Counter

import pytest

pd = pytest.importorskip("pandas")

from siege_utilities.engines.dataframe_engine import (  # noqa: E402
    PandasEngine,
    SparkEngine,
)

pytestmark = pytest.mark.requires_spark


def _pandas_engine():
    return PandasEngine()


# --------------------------------------------------------------------------
# filter
# --------------------------------------------------------------------------


def _filter_counter(df) -> Counter:
    return Counter((int(r.group), int(r.value)) for r in df.itertuples())


# A boundary value (0) sits on both predicates so a `>` vs `>=` or `=` vs `!=`
# slip in either engine changes the row set.
_FILTER_FRAME = pd.DataFrame(
    {
        "group": [0, 0, 1, 2, 2, 3],
        "value": [-5, 0, 10, -1, 25, 0],
    }
)


@pytest.mark.parametrize(
    ("pandas_mask", "spark_expr"),
    [
        (lambda df: df["value"] > 0, "value > 0"),
        (lambda df: df["value"] >= 0, "value >= 0"),
        # `group` is a reserved word in Spark SQL; the condition string must
        # back-tick it. PandasEngine takes the equivalent boolean Series.
        (lambda df: df["group"] == 0, "`group` = 0"),
    ],
    ids=["value_gt_0", "value_ge_0", "group_eq_0"],
)
def test_filter_spark_agrees_with_pandas(pandas_mask, spark_expr, real_spark_session):
    df = _FILTER_FRAME.copy()

    pandas_result = _pandas_engine().filter(df, pandas_mask(df))

    spark_engine = SparkEngine(spark=real_spark_session)
    sdf = real_spark_session.createDataFrame(df)
    spark_result = spark_engine.filter(sdf, spark_expr).toPandas()

    assert _filter_counter(pandas_result) == _filter_counter(spark_result), (
        f"filter({spark_expr!r}): pandas != spark\n"
        f"  pandas: {pandas_result.to_dict('records')}\n"
        f"  spark : {spark_result.to_dict('records')}"
    )


# --------------------------------------------------------------------------
# join
# --------------------------------------------------------------------------


def _cell(v):
    if pd.isna(v):
        return None
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return int(v)
    return v


def _join_counter(df) -> Counter:
    return Counter(
        (_cell(r.key), _cell(r.left_value), _cell(r.right_value))
        for r in df.itertuples()
    )


# key 1 only-left, key 2 shared (with a left-side duplicate → cross product),
# key 3 shared, key 4 only-right. This forces every `how` to produce a
# distinct row set, including NULL-padded rows on left/right/outer.
_JOIN_LEFT = pd.DataFrame({"key": [1, 2, 2, 3], "left_value": [10, 20, 21, 30]})
_JOIN_RIGHT = pd.DataFrame({"key": [2, 3, 4], "right_value": [200, 300, 400]})


@pytest.mark.parametrize("how", ["inner", "left", "right", "outer"])
def test_join_spark_agrees_with_pandas(how, real_spark_session):
    pandas_result = _pandas_engine().join(
        _JOIN_LEFT.copy(), _JOIN_RIGHT.copy(), on="key", how=how
    )

    spark_engine = SparkEngine(spark=real_spark_session)
    sleft = real_spark_session.createDataFrame(_JOIN_LEFT)
    sright = real_spark_session.createDataFrame(_JOIN_RIGHT)
    spark_result = spark_engine.join(sleft, sright, on="key", how=how).toPandas()

    assert _join_counter(pandas_result) == _join_counter(spark_result), (
        f"how={how}: pandas != spark\n"
        f"  pandas: {pandas_result.to_dict('records')}\n"
        f"  spark : {spark_result.to_dict('records')}"
    )


def test_join_spark_non_key_collision_uses_xy_suffixes(real_spark_session):
    """INVARIANTS.md #join: a non-key column present on both sides is renamed
    with pandas' ``_x`` / ``_y`` suffixes on *every* engine. SparkEngine does
    this by renaming before the join (#1546); verify the column names AND the
    row contents match PandasEngine, so a revert of the rename is caught by
    content, not just by the schema."""
    left = pd.DataFrame({"key": [1, 2], "shared": [10, 20]})
    right = pd.DataFrame({"key": [1, 2], "shared": [100, 200]})

    pandas_result = _pandas_engine().join(left.copy(), right.copy(), on="key", how="inner")

    spark_engine = SparkEngine(spark=real_spark_session)
    spark_result = spark_engine.join(
        real_spark_session.createDataFrame(left),
        real_spark_session.createDataFrame(right),
        on="key",
        how="inner",
    ).toPandas()

    assert set(pandas_result.columns) == {"key", "shared_x", "shared_y"}
    assert set(spark_result.columns) == set(pandas_result.columns), (
        f"collision suffixes diverge: pandas={sorted(pandas_result.columns)} "
        f"spark={sorted(spark_result.columns)}"
    )

    def _collision_counter(df) -> Counter:
        return Counter(
            (int(r.key), int(r.shared_x), int(r.shared_y)) for r in df.itertuples()
        )

    assert _collision_counter(pandas_result) == _collision_counter(spark_result)
