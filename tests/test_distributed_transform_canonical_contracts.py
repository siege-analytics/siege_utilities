"""Canonical root-import contracts for distributed transform helpers."""

import pytest

from siege_utilities.distributed import clean_and_reorder_bbox
from siege_utilities.distributed import pivot_summary_with_metrics


class Expr:
    def __init__(self, text):
        self.text = text

    def __getitem__(self, item):
        return Expr(f"{self.text}[{item}]")

    def cast(self, data_type):
        return Expr(f"cast({self.text} as {data_type})")

    def __repr__(self):
        return self.text


class ChainFrame:
    def __init__(self):
        self.with_columns = []

    def withColumn(self, name, expression):
        self.with_columns.append((name, repr(expression)))
        return self


def test_clean_and_reorder_bbox_builds_expected_derived_columns(monkeypatch):
    from siege_utilities.distributed import spark_utils

    monkeypatch.setattr(
        spark_utils,
        "col",
        lambda name: Expr(name),
        raising=False,
    )
    monkeypatch.setattr(
        spark_utils,
        "translate",
        lambda expr, old, new: Expr(f"translate({expr},{old},{new})"),
        raising=False,
    )
    monkeypatch.setattr(
        spark_utils,
        "split",
        lambda expr, delimiter: Expr(f"split({expr},{delimiter})"),
        raising=False,
    )
    monkeypatch.setattr(
        spark_utils,
        "array",
        lambda *exprs: Expr("array(" + ",".join(map(repr, exprs)) + ")"),
        raising=False,
    )
    frame = ChainFrame()

    result = clean_and_reorder_bbox(frame, "bbox")

    assert result is frame
    assert frame.with_columns == [
        ("bbox_cleaned", "translate(bbox,[],)"),
        ("bbox_split", "split(bbox_cleaned,,)"),
        ("bbox_min_lat", "cast(bbox_split[0] as double)"),
        ("bbox_max_lat", "cast(bbox_split[1] as double)"),
        ("bbox_min_lon", "cast(bbox_split[2] as double)"),
        ("bbox_max_lon", "cast(bbox_split[3] as double)"),
        (
            "bbox_reordered",
            "array(bbox_min_lon,bbox_min_lat,bbox_max_lon,bbox_max_lat)",
        ),
    ]


@pytest.mark.requires_spark
def test_pivot_summary_with_metrics_builds_count_percent_total_rows(real_spark_session):
    # Behavioural contract on real Spark (the previous offline stub pinned the
    # internal groupBy/equi-join call sequence, which also masked the NULL-group
    # drop fixed in #1591). region=North: 2x A, 1x B, 1x C -> total 4.
    df = real_spark_session.createDataFrame(
        [("North", "A"), ("North", "A"), ("North", "B"), ("North", "C")],
        ["region", "category"],
    )
    result = pivot_summary_with_metrics(df, "region", "category", real_spark_session)

    # Column order: group cols, then Metric, then the sorted pivot categories.
    assert result.columns == ["region", "Metric", "A", "B", "C"]

    by_metric = {r["Metric"]: r for r in result.collect()}
    assert set(by_metric) == {"Count", "Percentage (%)", "Total"}
    # Counts.
    assert (by_metric["Count"]["A"], by_metric["Count"]["B"], by_metric["Count"]["C"]) == (2.0, 1.0, 1.0)
    # Percentages against the per-group total of 4.
    assert (by_metric["Percentage (%)"]["A"], by_metric["Percentage (%)"]["B"], by_metric["Percentage (%)"]["C"]) == (50.0, 25.0, 25.0)
    # Total row repeats the group total for every category.
    assert (by_metric["Total"]["A"], by_metric["Total"]["B"], by_metric["Total"]["C"]) == (4.0, 4.0, 4.0)
    # Every row carries the group value.
    assert all(r["region"] == "North" for r in by_metric.values())
