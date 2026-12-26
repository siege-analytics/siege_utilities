"""#2228: the Salesforce composite-upsert path must validate interpolated
identifiers (object_type, match_field) before building the REST path.

``_composite_upsert`` interpolates both into
``/services/data/<ver>/composite/sobjects/{object_type}/{match_field}``. The
SOQL builder validates identifiers on the read path; this write sink did not.
Validation now happens before any request is issued (sibling #2227 did the same
for Dynamics).
"""
import pandas as pd
import pytest

from siege_utilities.connectors.salesforce import SalesforceConnector
from tests.crm_connector_factories import record_test_thread_sleeps


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    record_test_thread_sleeps(monkeypatch)


def _sf():
    c = SalesforceConnector(
        client_id="id", client_secret="client-secret-value",
        retry_attempts=1, retry_backoff=0.0,
    )
    c._authenticated = True
    c._access_token = "test-token"
    c._instance_url = "https://na1.salesforce.test"
    c._token_expires_at = None
    return c


DF = pd.DataFrame([{"External_Id__c": "A1", "Name": "Acme"}])

# Each would break out of the path segment if interpolated unvalidated.
INJECTION_IDENTIFIERS = [
    "Account/../../limits",
    "Account WHERE Id!=null",
    "Account;DROP",
    "Account Name",
    "../describe",
    "",
]


def _recording_request(c, monkeypatch):
    calls = []
    def fake_request(method, path, *args, **kwargs):
        calls.append((method, path))
        # Minimal success response shape for one record.
        return [{"success": True, "id": "001xx", "created": True}]
    monkeypatch.setattr(c, "request", fake_request)
    return calls


@pytest.mark.parametrize("bad", INJECTION_IDENTIFIERS)
def test_invalid_object_type_rejected_before_request(monkeypatch, bad):
    c = _sf()
    calls = _recording_request(c, monkeypatch)
    with pytest.raises(ValueError, match="Invalid CRM identifier"):
        c.upsert_records(bad, DF, "External_Id__c")
    assert calls == [], "no request may be issued for an invalid object_type"


@pytest.mark.parametrize("bad", INJECTION_IDENTIFIERS)
def test_invalid_match_field_rejected_before_request(monkeypatch, bad):
    c = _sf()
    calls = _recording_request(c, monkeypatch)
    with pytest.raises(ValueError, match="Invalid CRM identifier"):
        c.upsert_records("Account", DF, bad)
    assert calls == [], "no request may be issued for an invalid match_field"


def test_valid_identifiers_reach_the_request_with_expected_path(monkeypatch):
    c = _sf()
    calls = _recording_request(c, monkeypatch)
    result = c.upsert_records("Account", DF, "External_Id__c")
    assert result.success_count == 1
    assert calls and calls[0][0] == "PATCH"
    assert calls[0][1].endswith("/composite/sobjects/Account/External_Id__c")


def test_custom_object_and_field_suffixes_are_accepted(monkeypatch):
    c = _sf()
    calls = _recording_request(c, monkeypatch)
    c.upsert_records("My_Obj__c", DF, "External_Id__c")
    assert calls and calls[0][1].endswith("/composite/sobjects/My_Obj__c/External_Id__c")
