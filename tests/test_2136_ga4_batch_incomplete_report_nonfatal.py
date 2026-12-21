"""#2136: one account's incomplete GA4 report must not abort the whole batch.

``get_ga4_data`` raises for an incomplete report (pagination could not return
every advertised row). ``batch_retrieve_ga_data``'s per-account handler did not
catch that ``RuntimeError``, so it propagated out of the batch: accounts already
processed had written their output files but the caller got no summary for them,
and later accounts were never processed.

The incomplete report is now a dedicated ``IncompleteReportError`` subclass of
``RuntimeError``, caught per-account, recorded in ``errors``, and the batch
continues (issue option a). This test drives three accounts with the middle one
raising the incomplete-report error, and asserts the batch returns with the
first and third accounts' results and the middle recorded as an error.

Faithful on both trees: it raises ``getattr(module, "IncompleteReportError",
RuntimeError)`` — on develop that is the bare ``RuntimeError`` the production
code raises (and the batch aborts → this test fails); after the fix it is the
new subclass (and the batch records-and-continues → this test passes).
"""

import json
from pathlib import Path

import pandas as pd

import siege_utilities.analytics.google_analytics as ga


def _profile(tmp_path, property_id):
    creds = tmp_path / f"{property_id}.json"
    creds.write_text(json.dumps({"client_id": "x", "client_secret": "y", "refresh_token": "z"}))
    return ga.create_ga_account_profile(
        "client", property_id, account_type="ga4", credentials_file=str(creds),
    )


def test_incomplete_report_for_one_account_is_recorded_and_batch_continues(tmp_path, monkeypatch):
    profiles = [_profile(tmp_path, pid) for pid in ("p1", "p2", "p3")]
    monkeypatch.setattr(ga, "list_ga_accounts_for_client", lambda *a, **kw: profiles)

    incomplete_exc = getattr(ga, "IncompleteReportError", RuntimeError)

    class FakeConnector:
        def get_ga4_data(self, property_id, start_date, end_date, metrics, dimensions=None):
            if property_id == "p2":
                raise incomplete_exc(
                    "Incomplete GA4 report: received 1 of 5 rows before an empty page."
                )
            return pd.DataFrame({"sessions": [7]})

        def save_as_pandas(self, df, path, fmt):
            Path(path).write_text("sessions\n7\n")

    monkeypatch.setattr(ga, "_connector_for_account", lambda account, creds_path: FakeConnector())

    result = ga.batch_retrieve_ga_data(
        "client", "2026-01-01", "2026-01-31", ["sessions"],
        output_directory=str(tmp_path / "output"),
    )

    # The batch returned (did not propagate the incomplete-report error).
    assert isinstance(result, dict)
    # The two healthy accounts (p1 before the failure, p3 after it) are processed.
    assert result["accounts_processed"] == 2
    assert any("ga_p1_" in f for f in result["output_files"]), result["output_files"]
    assert any("ga_p3_" in f for f in result["output_files"]), result["output_files"]
    # The incomplete account is recorded as an error, naming the account.
    assert any("ga_p2" in e and "Incomplete GA4 report" in e for e in result["errors"]), result["errors"]
    # Any error makes the batch unsuccessful.
    assert result["success"] is False


def test_incomplete_report_error_is_a_runtimeerror_subclass():
    """Existing callers that catch RuntimeError still catch the incomplete report."""
    exc = getattr(ga, "IncompleteReportError", None)
    assert exc is not None, "IncompleteReportError not defined"
    assert issubclass(exc, RuntimeError)
