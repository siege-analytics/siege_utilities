"""#1884: upload_dataframe must request Parquet logical types from write_pandas.

``write_pandas`` writes ``datetime64`` columns as raw Parquet integers unless
``use_logical_type=True`` is passed, so timestamps load into
``TIMESTAMP_NTZ``/``TIMESTAMP_TZ`` as out-of-range dates. Both upload call
sites now pass the keyword when the installed SDK accepts it (detected from the
signature), and warn on an older SDK when the frame has datetime columns.

The fake records the keyword arguments it is called with; no Snowflake account
or real SDK is involved. Both tests fail on v4.0.0 (the keyword is absent there).
"""
import logging
from unittest.mock import MagicMock

import pytest

pd = pytest.importorskip("pandas")

from siege_utilities.analytics import snowflake_connector as sc


class _RecordingWritePandas:
    """A fake write_pandas whose accepted keywords mirror a chosen SDK."""

    def __init__(self, *, supports_logical_type):
        self.calls = []
        if supports_logical_type:
            def write_pandas(conn, df, table_name, *, auto_create_table, overwrite,
                             table_type="", use_logical_type=None, **kwargs):
                self.calls.append({"table": table_name, "use_logical_type": use_logical_type})
                return True, 1, len(df), None
        else:
            # Old SDK: no use_logical_type parameter and no **kwargs catch-all,
            # so passing the keyword would raise TypeError.
            def write_pandas(conn, df, table_name, *, auto_create_table, overwrite,
                             table_type=""):
                self.calls.append({"table": table_name, "use_logical_type": "ABSENT"})
                return True, 1, len(df), None
        self.write_pandas = write_pandas


@pytest.fixture
def df_with_datetime():
    return pd.DataFrame({
        "ts_naive": pd.to_datetime(["2026-01-01 00:00:00", "2026-06-01 12:30:00"]),
        "ts_tz": pd.to_datetime(["2026-01-01 00:00:00", "2026-06-01 12:30:00"]).tz_localize("UTC"),
        "amount": [1, 2],
    })


def _connector(monkeypatch, fake):
    # Works without snowflake-connector-python installed (e.g. the geo-without-
    # GDAL CI job): the SDK is faked and write_pandas is patched with
    # raising=False, since the module symbol is absent when the SDK is missing.
    # "EVENTS" is already stored-form (upper case), so upload_dataframe reaches
    # write_pandas directly once auto_create_table is off; no real SQL runs.
    monkeypatch.setattr(sc, "SNOWFLAKE_AVAILABLE", True)
    monkeypatch.setattr(sc, "snowflake", MagicMock(), raising=False)
    monkeypatch.setattr(sc, "write_pandas", fake.write_pandas, raising=False)
    conn = sc.SnowflakeConnector(account="acct", user="user")
    conn.connection = object()
    return conn


def test_new_sdk_receives_use_logical_type_true(monkeypatch, df_with_datetime):
    fake = _RecordingWritePandas(supports_logical_type=True)
    conn = _connector(monkeypatch, fake)

    conn.upload_dataframe(df_with_datetime, "EVENTS", overwrite=False, auto_create_table=False)

    assert fake.calls, "write_pandas was never called"
    assert all(call["use_logical_type"] is True for call in fake.calls), fake.calls


def test_old_sdk_does_not_pass_keyword_but_warns(monkeypatch, df_with_datetime, caplog):
    fake = _RecordingWritePandas(supports_logical_type=False)
    conn = _connector(monkeypatch, fake)

    caplog.set_level(logging.WARNING, logger="siege_utilities.analytics.snowflake_connector")
    # Must not raise TypeError despite the old signature.
    conn.upload_dataframe(df_with_datetime, "EVENTS", overwrite=False, auto_create_table=False)

    assert fake.calls and all(c["use_logical_type"] == "ABSENT" for c in fake.calls)
    assert "use_logical_type" in caplog.text
    assert "ts_naive" in caplog.text and "ts_tz" in caplog.text


def test_old_sdk_without_datetime_columns_is_silent(monkeypatch, caplog):
    fake = _RecordingWritePandas(supports_logical_type=False)
    df = pd.DataFrame({"amount": [1, 2], "label": ["a", "b"]})
    conn = _connector(monkeypatch, fake)

    caplog.set_level(logging.WARNING, logger="siege_utilities.analytics.snowflake_connector")
    conn.upload_dataframe(df, "EVENTS", overwrite=False, auto_create_table=False)

    assert fake.calls
    assert "use_logical_type" not in caplog.text
