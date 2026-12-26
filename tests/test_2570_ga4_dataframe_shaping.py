"""Deterministic, offline unit test for GA4 DataFrame shaping (#2570).

The live-API test ``test_ga4_live_minimum_query`` (#2538 H20) is credential-gated
(``@pytest.mark.requires_api_key``) and skips in every automated lane, so
``GoogleAnalyticsConnector.get_ga4_data``'s response→DataFrame shaping had no
merge-gate coverage. This mocks the GA4 client's ``run_report`` to a fixed
response and asserts the real shaping with no network — and, so it also runs
where ``google-analytics-data`` is not installed, it imports the connector
module under a patched ``sys.modules`` (the same approach
``test_google_analytics_connector.py`` uses) so the request-builder classes
resolve. Tamper-verifiable offline.
"""
import importlib
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

# The google client libs are optional; mock them in sys.modules so the
# connector module's top-level imports resolve (RunReportRequest, etc.).
_GOOGLE_MODULE_MOCKS = {
    "google.oauth2.credentials": MagicMock(),
    "google_auth_oauthlib.flow": MagicMock(),
    "google.auth.transport.requests": MagicMock(),
    "googleapiclient.discovery": MagicMock(),
    "google.analytics.data_v1beta": MagicMock(),
    "google.analytics.data_v1beta.types": MagicMock(),
    "google.auth.exceptions": MagicMock(),
    "google.api_core.exceptions": MagicMock(),
}


@pytest.fixture
def connector():
    """A GoogleAnalyticsConnector whose request-builder classes resolve (via the
    google-lib mocks) and whose GA4 client is a Mock — no network, no real
    google-analytics-data install needed."""
    with patch.dict("sys.modules", _GOOGLE_MODULE_MOCKS):
        import siege_utilities.analytics.google_analytics as ga_mod
        # Re-execute the module's top-level imports against the mocked google
        # packages so RunReportRequest/DateRange/Metric/Dimension are defined
        # regardless of prior (unmocked) import order.
        importlib.reload(ga_mod)
        with patch.object(ga_mod.GoogleAnalyticsConnector, "__init__",
                          lambda self, **kw: None):
            conn = ga_mod.GoogleAnalyticsConnector()
        conn.ga4_client = MagicMock()
        yield conn


def _response(dimensions, metrics, rows):
    return SimpleNamespace(
        dimension_headers=[SimpleNamespace(name=d) for d in dimensions],
        metric_headers=[SimpleNamespace(name=m) for m in metrics],
        rows=[
            SimpleNamespace(
                dimension_values=[SimpleNamespace(value=v) for v in dv],
                metric_values=[SimpleNamespace(value=v) for v in mv],
            )
            for dv, mv in rows
        ],
        row_count=len(rows),
    )


def test_get_ga4_data_shapes_rows_and_coerces_metrics(connector):
    connector.ga4_client.run_report.return_value = _response(
        dimensions=["date"], metrics=["sessions"],
        rows=[(["20260101"], ["100"]), (["20260102"], ["200"])],
    )
    df = connector.get_ga4_data(
        "123", "7daysAgo", "today", metrics=["sessions"], dimensions=["date"],
    )
    assert list(df.columns) == ["date", "sessions"]
    assert df["date"].tolist() == ["20260101", "20260102"]
    # GA4 returns strings; the metric column is coerced to numeric.
    assert df["sessions"].tolist() == [100, 200]
    assert pd.api.types.is_numeric_dtype(df["sessions"])


def test_get_ga4_data_empty_result_is_empty_frame(connector):
    connector.ga4_client.run_report.return_value = _response(
        dimensions=["date"], metrics=["sessions"], rows=[],
    )
    df = connector.get_ga4_data(
        "123", "7daysAgo", "today", metrics=["sessions"], dimensions=["date"],
    )
    assert isinstance(df, pd.DataFrame)
    assert len(df) == 0


def test_get_ga4_data_multi_metric_all_coerced(connector):
    connector.ga4_client.run_report.return_value = _response(
        dimensions=[], metrics=["sessions", "activeUsers"],
        rows=[([], ["10", "7"])],
    )
    df = connector.get_ga4_data(
        "123", "7daysAgo", "today", metrics=["sessions", "activeUsers"],
    )
    assert df["sessions"].tolist() == [10]
    assert df["activeUsers"].tolist() == [7]
    assert pd.api.types.is_numeric_dtype(df["sessions"])
    assert pd.api.types.is_numeric_dtype(df["activeUsers"])
