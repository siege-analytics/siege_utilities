"""Regression tests for #1591 — spark_utils summary helpers give wrong results.

Four independent correctness defects (one clean tamper target each):

  1. pivot_summary_with_metrics drops NULL groups — it joins the per-group
     pivot to the per-group total with a plain equi-join, and NULL = NULL is
     false, so any group whose grouping value is NULL vanishes.
  2. pivot_summary_table_for_bools crashes on empty input — SUM over zero rows
     is NULL, and float(None) raises TypeError.
  3. tabulate_null_vs_not_null groups by the very column it counts, so instead
     of one overall null/not-null tally it emits one row per distinct value
     (each trivially 0 nulls or all-nulls).
  4. sanitise_dataframe_column_names creates duplicate names — two columns that
     normalize to the same string collide silently.

Uses the shared real_spark_session fixture (skips when pyspark is absent).
"""
import pytest

from siege_utilities.distributed.spark_utils import (
    pivot_summary_with_metrics,
    pivot_summary_table_for_bools,
    tabulate_null_vs_not_null,
    sanitise_dataframe_column_names,
)

pytestmark = pytest.mark.requires_spark


# --- defect 3: overall null/not-null tally, not per-value --------------------

def test_tabulate_null_vs_not_null_is_one_overall_tally(real_spark_session):
    df = real_spark_session.createDataFrame(
        [("a",), ("a",), (None,), ("b",)], ["cat"]
    )
    result = tabulate_null_vs_not_null(df, "cat").collect()
    # ONE row summarising the whole column: 1 null, 3 not-null — not one row
    # per distinct value of `cat`.
    assert len(result) == 1
    row = result[0]
    assert row["cat_null_count"] == 1
    assert row["cat_not_null_count"] == 3


# --- defect 4: sanitised column names must be unique ------------------------

def test_sanitise_column_names_are_unique(real_spark_session):
    df = real_spark_session.createDataFrame(
        [(1, 2)], ["Store Name", "store/name"]  # both normalize to store_name
    )
    out = sanitise_dataframe_column_names(df)
    cols = list(out.columns)
    assert len(cols) == len(set(cols)), f"duplicate sanitised columns: {cols}"
    # The row is still selectable by each (now-distinct) name.
    assert out.count() == 1


# --- defect 2: empty input does not crash -----------------------------------

def test_pivot_summary_table_for_bools_empty_input(real_spark_session):
    from pyspark.sql.types import StructType, StructField, BooleanType
    schema = StructType([StructField("flag", BooleanType(), True)])
    empty = real_spark_session.createDataFrame([], schema)
    # Must not raise; Count for an empty frame is 0.
    result = pivot_summary_table_for_bools(empty, ["flag"], real_spark_session)
    by_metric = {r["Metric"]: r for r in result.collect()}
    assert by_metric["Count"]["flag"] == 0.0
    assert by_metric["Total"]["flag"] == 0.0


# --- defect 1: NULL groups are preserved ------------------------------------

def test_pivot_summary_with_metrics_keeps_null_group(real_spark_session):
    df = real_spark_session.createDataFrame(
        [("x", "a"), (None, "b"), (None, "a")], ["grp", "cat"]
    )
    rows = pivot_summary_with_metrics(df, "grp", "cat", real_spark_session).collect()
    groups_with_count = {
        r["grp"] for r in rows if r["Metric"] == "Count"
    }
    # The NULL group must appear, not be silently dropped by the join.
    assert None in groups_with_count
    assert "x" in groups_with_count
