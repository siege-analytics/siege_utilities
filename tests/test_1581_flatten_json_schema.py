"""#1581: flatten_json_column_and_join_back_to_df infers its schema from the whole column.

Uses the real_spark_session fixture, which skips cleanly when pyspark is unavailable.
"""

from unittest.mock import Mock

import pytest

from siege_utilities import flatten_json_column_and_join_back_to_df


def _flatten(df, **kwargs):
    return flatten_json_column_and_join_back_to_df(df, "j", show_samples=False, **kwargs)


def _rows(result, *columns):
    return [tuple(row[c] for c in columns) for row in result.orderBy("id").collect()]


def test_issue_probe_keeps_every_key_and_widens_types(real_spark_session):
    # The issue's probe: "b" appears only in row 2, and "a" is 1 then 2.5.
    df = real_spark_session.createDataFrame([(1, '{"a": 1}'), (2, '{"a": 2.5, "b": "x"}')], ["id", "j"])

    result = _flatten(df)

    assert sorted(result.columns) == ["id", "json_column_a", "json_column_b"]
    assert _rows(result, "json_column_a", "json_column_b") == [(1.0, None), (2.5, "x")]


def test_key_beyond_the_sample_is_kept(real_spark_session):
    df = real_spark_session.createDataFrame(
        [(1, '{"a": 1}'), (2, '{"a": 2}'), (3, '{"a": 3, "late": true}')], ["id", "j"],
    )

    result = _flatten(df, sample_size=1)

    assert _rows(result, "json_column_a", "json_column_late") == [(1, None), (2, None), (3, True)]


def test_mixed_number_and_string_values_are_not_nulled(real_spark_session):
    df = real_spark_session.createDataFrame([(1, '{"code": 1}'), (2, '{"code": "X1"}')], ["id", "j"])

    result = _flatten(df)

    assert _rows(result, "json_column_code") == [("1",), ("X1",)]


def test_unparseable_rows_are_counted_and_reported(real_spark_session):
    df = real_spark_session.createDataFrame(
        [(1, '{"a": 1}'), (2, '{"a": oops}'), (3, '{"a": 3}'), (4, None)], ["id", "j"],
    )
    logger = Mock()

    result = _flatten(df, logger=logger)

    assert result.columns == ["id", "json_column_a"]
    assert _rows(result, "json_column_a") == [(1,), (None,), (3,), (None,)]
    warnings = [call.args[0] for call in logger.warning.call_args_list]
    assert len(warnings) == 1
    assert "1 row" in warnings[0] and "'j'" in warnings[0]


def test_clean_column_reports_no_parse_failures(real_spark_session):
    df = real_spark_session.createDataFrame([(1, '{"a": 1}'), (2, None)], ["id", "j"])
    logger = Mock()

    _flatten(df, logger=logger)

    logger.warning.assert_not_called()


def test_all_corrupt_values_raise(real_spark_session):
    df = real_spark_session.createDataFrame([(1, "{not json}"), (2, "{also bad}")], ["id", "j"])

    with pytest.raises(ValueError, match="corrupt"):
        _flatten(df)


def test_nested_object_union_keeps_keys_from_every_row(real_spark_session):
    # #2187 NIT-2: a nested object whose keys differ per row must union — the
    # struct keeps every key seen anywhere, null where a row lacks it. #1581's
    # suite only pinned flat cases, so a future regression in the nested-object
    # union would go uncaught.
    df = real_spark_session.createDataFrame(
        [(1, '{"n": {"x": 1}}'), (2, '{"n": {"y": 2}}')], ["id", "j"],
    )

    result = _flatten(df)

    assert sorted(result.columns) == ["id", "json_column_n"]
    rows = {r["id"]: r["json_column_n"] for r in result.orderBy("id").collect()}
    assert (rows[1]["x"], rows[1]["y"]) == (1, None)
    assert (rows[2]["x"], rows[2]["y"]) == (None, 2)


def test_array_of_objects_union_keeps_keys_from_every_row(real_spark_session):
    # #2187 NIT-2: when an array of objects is exploded, the element struct must
    # union keys across rows (verified live on pyspark), not only within one row.
    df = real_spark_session.createDataFrame(
        [(1, '{"items": [{"a": 1}]}'), (2, '{"items": [{"b": 2}]}')], ["id", "j"],
    )

    result = _flatten(df, explode_arrays=True)

    assert "json_column_items" in result.columns
    rows = {r["id"]: r["json_column_items"] for r in result.orderBy("id").collect()}
    assert (rows[1]["a"], rows[1]["b"]) == (1, None)
    assert (rows[2]["a"], rows[2]["b"]) == (None, 2)


def test_no_global_temp_view_is_created_or_replaced(real_spark_session):
    caller = real_spark_session.createDataFrame([("mine",)], ["owner"])
    caller.createOrReplaceTempView("json_data_view")
    df = real_spark_session.createDataFrame([(1, '{"a": 1}')], ["id", "j"])
    try:
        flatten_json_column_and_join_back_to_df(df, "j", show_samples=True)

        assert [r["owner"] for r in real_spark_session.table("json_data_view").collect()] == ["mine"]
    finally:
        real_spark_session.catalog.dropTempView("json_data_view")
