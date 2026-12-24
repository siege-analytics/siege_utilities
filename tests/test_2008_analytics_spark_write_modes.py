"""#2008: analytics Spark writers default to a non-destructive save mode.

FacebookBusinessConnector.save_as_spark and GoogleAnalyticsConnector.save_as_spark
hard-coded mode='overwrite', silently replacing an existing path. They now take
the same contract as the distributed Spark writers (#1838/#1839): default
'errorifexists', an explicit validated `mode`, ValueError on an unknown mode.
"""
from unittest.mock import Mock

import pytest

from siege_utilities.analytics import facebook_business, google_analytics
from siege_utilities.analytics.facebook_business import FacebookBusinessConnector
from siege_utilities.analytics.google_analytics import GoogleAnalyticsConnector


class RecordingWriter:
    def __init__(self):
        self.calls = []

    def mode(self, value):
        self.calls.append(("mode", value))
        return self

    def parquet(self, destination):
        self.calls.append(("parquet", destination))

    def modes(self):
        return [c[1] for c in self.calls if c[0] == "mode"]

    def wrote(self):
        return any(c[0] == "parquet" for c in self.calls)


def _session_with(writer):
    session = Mock()
    spark_df = Mock()
    spark_df.write = writer
    session.createDataFrame.return_value = spark_df
    return session


CASES = [
    (facebook_business, FacebookBusinessConnector),
    (google_analytics, GoogleAnalyticsConnector),
]


@pytest.mark.parametrize("module,cls", CASES, ids=["facebook", "google_analytics"])
def test_default_mode_is_errorifexists(module, cls, monkeypatch, tmp_path):
    monkeypatch.setattr(module, "SPARK_AVAILABLE", True)
    conn = cls.__new__(cls)
    writer = RecordingWriter()
    conn.save_as_spark(Mock(), str(tmp_path / "out"), spark_session=_session_with(writer))
    assert writer.modes() == ["errorifexists"]
    assert writer.wrote()


@pytest.mark.parametrize("module,cls", CASES, ids=["facebook", "google_analytics"])
def test_explicit_overwrite_is_forwarded(module, cls, monkeypatch, tmp_path):
    monkeypatch.setattr(module, "SPARK_AVAILABLE", True)
    conn = cls.__new__(cls)
    writer = RecordingWriter()
    conn.save_as_spark(Mock(), str(tmp_path / "out"), spark_session=_session_with(writer),
                       mode="overwrite")
    assert writer.modes() == ["overwrite"]


@pytest.mark.parametrize("module,cls", CASES, ids=["facebook", "google_analytics"])
def test_unknown_mode_raises_before_any_write(module, cls, monkeypatch, tmp_path):
    monkeypatch.setattr(module, "SPARK_AVAILABLE", True)
    conn = cls.__new__(cls)
    writer = RecordingWriter()
    session = _session_with(writer)
    with pytest.raises(ValueError, match="Invalid Spark write mode"):
        conn.save_as_spark(Mock(), str(tmp_path / "out"), spark_session=session, mode="clobber")
    assert not writer.wrote()
    session.createDataFrame.assert_not_called()
