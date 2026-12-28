"""Regression tests for #1438 (remaining items) — CRM UpsertResult accuracy
and Bulk timeout.

Items 3 (Bulk success-swallow) and 4 (composite partial commit) are already
fixed on develop (#2095). This covers what's left:

  * item 1 — HubSpot per-record errors all stamped the batch's first row
    (record_index = batch_idx * BATCH_SIZE), ignoring the response ``context``
    that identifies the real failing record;
  * item 2 — Salesforce Bulk failure ``code`` was set to the full ``sf__Error``
    text, duplicating ``message`` instead of carrying the status code;
  * item 5 — ``BULK_TIMEOUT`` was a fixed module constant (not configurable)
    and a timeout raised without aborting the server-side job, so a retry
    duplicated every record.
"""
import pandas as pd
import pytest

from siege_utilities.connectors._protocol import ConnectorError
from siege_utilities.connectors.salesforce import SalesforceConnector

from tests.crm_connector_factories import connector, record_test_thread_sleeps


# --- item 1: HubSpot error maps to the real input row via context ----------

def test_hubspot_error_maps_to_input_index_via_context(monkeypatch):
    c = connector("hubspot")
    # match_field=email; the FAILING record is row index 2 (c@x.com).
    df = pd.DataFrame({"email": ["a@x.com", "b@x.com", "c@x.com"]})

    def fake_request(method, path, **kw):
        return {
            "results": [{"id": "1", "new": True}, {"id": "2", "new": False}],
            "errors": [{
                "category": "VALIDATION_ERROR",
                "message": "bad email",
                "context": {"ids": ["c@x.com"]},
            }],
        }

    monkeypatch.setattr(c, "request", fake_request)
    res = c.upsert_records("contacts", df, "email")
    assert [e.record_index for e in res.errors] == [2]


# --- item 2: Bulk failure code is the SF status code, not the full message --

def test_bulk_failure_code_is_status_not_full_message(monkeypatch):
    c = connector("salesforce")
    monkeypatch.setattr(
        c, "_bulk_get_csv_results",
        lambda path: [{"sf__Id": "", "sf__Error": "DUPLICATE_VALUE:duplicate found: Name"}],
    )
    job_info = {"state": "JobComplete", "numberRecordsProcessed": 1, "numberRecordsFailed": 1}
    res = c._bulk_collect_results("job1", job_info)
    err = res.errors[0]
    assert err.code == "DUPLICATE_VALUE"
    assert err.code != err.message
    assert "duplicate found" in err.message


# --- item 5: Bulk timeout is configurable AND aborts the job ----------------

def _sf_bulk(bulk_timeout):
    c = SalesforceConnector(
        client_id="id", client_secret="dummy-client-secret-1438",
        bulk_timeout=bulk_timeout,
    )
    c._authenticated = True
    c._access_token = "t"
    c._instance_url = "https://na1.salesforce.test"
    c._token_expires_at = None
    c._retry_attempts = 1
    c._retry_backoff = 0
    return c


def test_bulk_timeout_configurable_and_aborts_job(monkeypatch):
    c = _sf_bulk(bulk_timeout=0.01)
    calls = []
    # start=0, first elapsed=0 (poll once, non-terminal), second elapsed=100 (> timeout)
    clock = iter([0.0, 0.0, 100.0])
    monkeypatch.setattr("time.monotonic", lambda: next(clock, 100.0))
    record_test_thread_sleeps(monkeypatch)

    def fake_request(method, path, **kw):
        calls.append((method, path, kw.get("json_body")))
        if method == "GET":
            return {"state": "InProgress", "numberRecordsProcessed": 0, "numberRecordsFailed": 0}
        return {}

    monkeypatch.setattr(c, "request", fake_request)

    with pytest.raises(ConnectorError, match="timed out"):
        c._bulk_poll_job("job9", 10)

    # The server-side job must be aborted so a retry does not duplicate records.
    patches = [call for call in calls if call[0] == "PATCH"]
    assert any(
        p[2] == {"state": "Aborted"} and "job9" in p[1] for p in patches
    ), f"no PATCH state=Aborted issued; calls={calls}"


def test_bulk_timeout_defaults_when_unset():
    # Default is the module constant; unset callers keep working.
    from siege_utilities.connectors.salesforce import BULK_TIMEOUT
    c = SalesforceConnector(client_id="id", client_secret="dummy-client-secret-1438")
    assert c._bulk_timeout == BULK_TIMEOUT


def test_bulk_succeeded_count_is_processed_minus_failed(monkeypatch):
    """succeeded = processed - failed (#2656 survivor: must not degrade to XOR or
    another op). With processed=5, failed=2 the count MUST be 3 — the
    success-results length guard (len(success_data) != succeeded) turns a wrong
    succeeded into a raise, so a mutated arithmetic op is caught. The existing
    bulk test used 1/1 (succeeded 0), where '-' and '^' coincide."""
    c = connector("salesforce")

    def fake_csv(path):
        if "successfulResults" in path:
            return [
                {"sf__Id": "a", "sf__Created": "true"},
                {"sf__Id": "b", "sf__Created": "false"},
                {"sf__Id": "c", "sf__Created": "true"},
            ]
        return [
            {"sf__Id": "", "sf__Error": "ERR_ONE:first"},
            {"sf__Id": "", "sf__Error": "ERR_TWO:second"},
        ]

    monkeypatch.setattr(c, "_bulk_get_csv_results", fake_csv)
    job_info = {"state": "JobComplete", "numberRecordsProcessed": 5, "numberRecordsFailed": 2}
    res = c._bulk_collect_results("job1", job_info)  # must NOT raise
    assert res.success_count == 3
    assert len(res.created_ids) + len(res.updated_ids) == 3
    assert res.failure_count == 2
