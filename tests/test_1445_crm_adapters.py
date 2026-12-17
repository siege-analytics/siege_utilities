"""CRM adapters keep every record and parse mixed UTC offsets (#1445)."""

import math

import pandas as pd

from siege_utilities.connectors._adapters import (
    NO_STAGE_LABEL,
    pipeline_adapter,
    timeseries_adapter,
)

OPPS = pd.DataFrame({"stage": ["Won", "Lost", None, "Won"], "amount": [100, 50, 999, None]})


def _rows(frame):
    return [
        (r.stage, int(r.count), float(r.total_value),
         None if pd.isna(r.avg_value) else float(r.avg_value))
        for r in frame.itertuples()
    ]


def test_stage_less_deals_are_kept_under_an_explicit_label():
    result = pipeline_adapter(OPPS)

    assert _rows(result) == [
        (NO_STAGE_LABEL, 1, 999.0, 999.0),
        ("Won", 2, 100.0, 100.0),
        ("Lost", 1, 50.0, 50.0),
    ]
    assert result["total_value"].sum() == OPPS["amount"].sum()


def test_stage_order_emits_zero_rows_and_keeps_unlisted_stages_labelled():
    result = pipeline_adapter(OPPS, stage_order=["Prospect", "Won"])

    rows = _rows(result)
    assert rows[0][:3] == ("Prospect", 0, 0.0) and rows[0][3] is None
    assert rows[1:] == [
        ("Won", 2, 100.0, 100.0),
        (NO_STAGE_LABEL, 1, 999.0, 999.0),
        ("Lost", 1, 50.0, 50.0),
    ]
    assert result["total_value"].sum() == OPPS["amount"].sum()
    assert result["stage"].notna().all()


def test_stage_order_with_every_stage_listed_keeps_the_order():
    result = pipeline_adapter(OPPS.dropna(subset=["stage"]), stage_order=["Won", "Lost"])
    assert list(result["stage"]) == ["Won", "Lost"]


def test_empty_pipeline_keeps_its_columns():
    result = pipeline_adapter(OPPS.iloc[0:0])
    assert list(result.columns) == ["stage", "count", "total_value", "avg_value"]
    assert result.empty


def test_mixed_utc_offsets_across_a_dst_change_are_parsed():
    activity = pd.DataFrame({"timestamp": [
        "2024-03-09T10:00:00-05:00", "2024-03-11T10:00:00-04:00",
    ]})

    result = timeseries_adapter(activity)

    assert list(result["date"]) == [
        pd.Timestamp("2024-03-09", tz="UTC"),
        pd.Timestamp("2024-03-10", tz="UTC"),
        pd.Timestamp("2024-03-11", tz="UTC"),
    ]
    assert list(result["value"]) == [1, 0, 1]


def test_naive_timestamps_are_taken_as_utc_and_unparseable_ones_dropped():
    activity = pd.DataFrame({"timestamp": ["2024-01-01T12:00:00", "not a date"]})

    result = timeseries_adapter(activity)

    assert list(result["date"]) == [pd.Timestamp("2024-01-01", tz="UTC")]
    assert list(result["value"]) == [1]


def test_value_aggregation_over_mixed_offsets():
    activity = pd.DataFrame({
        "timestamp": ["2024-03-09T23:30:00-05:00", "2024-03-10T01:00:00-04:00"],
        "amount": [5.0, 7.0],
    })

    result = timeseries_adapter(activity, value_column="amount", agg="sum")

    # 04:30Z and 05:00Z on 10 March UTC fall in the same UTC day.
    assert list(result["value"]) == [12.0]
    assert not any(math.isnan(v) for v in result["value"])
