"""Contract for flatten_json_column_and_join_back_to_df schema inference (#1581).

Regression for the defect where the schema was inferred from only the FIRST
sampled record (parallelize([sample_json[0][0]])). Consequences fixed here:

  * a key absent from the first record was dropped for every row;
  * a value whose type differed from the first record's was nulled under
    from_json's PERMISSIVE default;
  * the string-schema fallback was dead code (from_json rejects a STRING
    schema), so a corrupt record could never be handled as documented;
  * show_samples registered a session temp view 'json_data_view' that
    clobbered any caller view of that name.

Uses the real_spark_session fixture, which skips cleanly when pyspark is
unavailable.
"""

import pytest

from siege_utilities import flatten_json_column_and_join_back_to_df


def _col_ending(result, suffix):
    return next((c for c in result.columns if c.endswith(suffix)), None)


def test_schema_merged_across_all_sampled_records(real_spark_session):
    # The exact probe from the issue: key "b" is absent from the first record
    # and "a" is an int in record 1 but a decimal in record 2.
    df = real_spark_session.createDataFrame(
        [(1, '{"a": 1}'), (2, '{"a": 2.5, "b": "x"}')],
        ["id", "j"],
    )
    result = flatten_json_column_and_join_back_to_df(
        df, "j", show_samples=False
    )
    a_col = _col_ending(result, "a")
    b_col = _col_ending(result, "b")
    # "b" must survive even though it is missing from the first record.
    assert b_col is not None, f"key 'b' was dropped: columns={result.columns}"
    assert a_col is not None
    rows = {r["id"]: r for r in result.collect()}
    # "a" widened to double across records; row 2 is 2.5, NOT null.
    assert rows[1][a_col] == 1.0
    assert rows[2][a_col] == 2.5
    # "b" present only on row 2.
    assert rows[1][b_col] is None
    assert rows[2][b_col] == "x"


def test_key_only_in_later_record_is_not_dropped(real_spark_session):
    # First record has no optional field; a later record introduces it.
    df = real_spark_session.createDataFrame(
        [(1, '{"a": 1}'), (2, '{"a": 2, "opt": "present"}')],
        ["id", "j"],
    )
    result = flatten_json_column_and_join_back_to_df(
        df, "j", show_samples=False
    )
    opt_col = _col_ending(result, "opt")
    assert opt_col is not None, f"optional key dropped: columns={result.columns}"
    rows = {r["id"]: r for r in result.collect()}
    assert rows[2][opt_col] == "present"


def test_corrupt_record_is_nulled_not_fatal(real_spark_session):
    # A corrupt record in the sample must not abort inference; valid records
    # still parse and the corrupt row's fields are null (documented behavior).
    df = real_spark_session.createDataFrame(
        [(1, '{"a": 1}'), (2, 'not valid json at all'), (3, '{"a": 3}')],
        ["id", "j"],
    )
    result = flatten_json_column_and_join_back_to_df(
        df, "j", show_samples=False
    )
    a_col = _col_ending(result, "a")
    assert a_col is not None
    rows = {r["id"]: r for r in result.collect()}
    assert rows[1][a_col] == 1
    assert rows[2][a_col] is None  # corrupt record -> null, not a crash
    assert rows[3][a_col] == 3


def test_all_samples_corrupt_raises_valueerror(real_spark_session):
    df = real_spark_session.createDataFrame(
        [(1, 'not json'), (2, 'also not json')],
        ["id", "j"],
    )
    with pytest.raises(ValueError):
        flatten_json_column_and_join_back_to_df(df, "j", show_samples=False)


def test_show_samples_does_not_clobber_caller_temp_view(real_spark_session):
    # A caller owns a view named 'json_data_view'. Flattening with
    # show_samples=True (the default) must not replace it.
    sentinel = real_spark_session.createDataFrame([(99,)], ["marker"])
    sentinel.createOrReplaceTempView("json_data_view")
    df = real_spark_session.createDataFrame(
        [(1, '{"a": 1}'), (2, '{"a": 2.5, "b": "x"}')],
        ["id", "j"],
    )
    try:
        flatten_json_column_and_join_back_to_df(df, "j", show_samples=True)
        preserved = real_spark_session.table("json_data_view").collect()
        assert [tuple(r) for r in preserved] == [(99,)], (
            "flatten clobbered the caller's 'json_data_view' temp view"
        )
    finally:
        real_spark_session.catalog.dropTempView("json_data_view")
