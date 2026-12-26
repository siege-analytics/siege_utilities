"""Deterministic, offline unit test for GA4 DataFrame shaping (#2570).

The live-API test ``test_ga4_live_minimum_query`` (#2538 H20) is credential-gated
(``@pytest.mark.requires_api_key``) and skips in every automated lane, so
``GoogleAnalyticsConnector.get_ga4_data``'s response->DataFrame shaping had no
merge-gate coverage. This mocks the GA4 client's ``run_report`` to a fixed
response and asserts the real shaping with no network.

``get_ga4_data`` builds a ``RunReportRequest`` (with ``DateRange``/``Metric``/
``Dimension``) before calling the client. Those request-builder classes are
only defined at module scope when ``google-analytics-data`` is installed (the
module wraps the google imports in ``try/except ImportError``), which it is not
in the plain test lanes. Rather than reload the module under a patched
``sys.modules`` — which would replace the cached module and leak a Mock'd
``IncompleteReportError`` into later tests (e.g. test_2136) — we import the real
module and ``monkeypatch.setattr`` only those four builder names onto it.
monkeypatch restores them at teardown and the genuine module (including its real
``IncompleteReportError`` class) is never disturbed. Tamper-verifiable offline.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pandas as pd
import pytest

# The request-builder classes get_ga4_data constructs. MagicMock stand-ins are
# enough: get_ga4_data only passes the built request to the (mocked) client and
# sets ``request.offset`` on it between pages.
_BUILDER_NAMES = ("RunReportRequest", "DateRange", "Metric", "Dimension")


@pytest.fixture
def connector(monkeypatch):
    """A GoogleAnalyticsConnector whose request builders resolve (via monkeypatch
    stand-ins on the real module) and whose GA4 client is a Mock -- no network
    and no google-analytics-data install needed. Nothing leaks: monkeypatch
    restores the builder names and the real module object is untouched. The
    module is imported inside the fixture (not at collection time) so this file
    never caches an unmocked module for other tests."""
    import siege_utilities.analytics.google_analytics as ga_mod

    for name in _BUILDER_NAMES:
        monkeypatch.setattr(ga_mod, name, MagicMock(), raising=False)
    monkeypatch.setattr(
        ga_mod.GoogleAnalyticsConnector, "__init__", lambda self, **kw: None
    )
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
