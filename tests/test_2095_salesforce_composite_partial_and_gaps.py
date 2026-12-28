"""#2095: Salesforce composite upsert must not lose completed batches on a
mid-run error, plus the four smaller connector gaps the issue enumerates.

(b) lead  — a composite upsert whose batch k raises keeps batches 0..k-1 by
            attaching a partial UpsertResult and rows_sent to the exception.
(a)       — an encoding failure on a retried method (GET/PUT/DELETE) fails once
            (no retry) and surfaces as ConnectorError.
(c)       — soql() flattens dotted relationship fields and unions columns across
            records (a field absent from the first record is not dropped).
(d)       — HubSpot mapping: a blank numeric property does not raise, a missing
            record id is "" (not "None"/"nan"), and a contact's
            associatedcompanyid maps to account_id.
(e)       — Salesforce LIMIT 0 (via soql / get_objects) and the Dynamics
            FetchXML empty result have pinned shapes.
"""

import numpy as np
import pandas as pd
import pytest
import requests

from siege_utilities.connectors._protocol import (
    ConnectorAuthError,
    ConnectorError,
    ConnectorRateLimitError,
    UpsertResult,
)
from siege_utilities.connectors.salesforce import SalesforceConnector
from siege_utilities.connectors.hubspot import HubSpotConnector
from siege_utilities.connectors.dynamics import DynamicsConnector
from tests.crm_connector_factories import record_test_thread_sleeps


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    record_test_thread_sleeps(monkeypatch)


def _sf(retry_attempts=3):
    c = SalesforceConnector(
        client_id="id", client_secret="client-secret-value",
        retry_attempts=retry_attempts, retry_backoff=0.0,
    )
    c._authenticated = True
    c._access_token = "test-token"
    c._instance_url = "https://na1.salesforce.test"
    c._token_expires_at = None
    return c


# --- (b) composite partial-batch preservation ------------------------------

@pytest.mark.parametrize("failure", [
    ConnectorAuthError("session expired"),
    ConnectorRateLimitError("rate limit", retry_after=1.0),
    ConnectorError("transport error after retries"),
], ids=["auth", "ratelimit", "transport"])
def test_composite_mid_run_failure_keeps_completed_batches(monkeypatch, failure):
    c = _sf()
    calls = []

    def fake_composite(object_type, batch, match_field, *, base_index=0):
        calls.append(base_index)
        if base_index == 0:
            return UpsertResult(
                success_count=len(batch), failure_count=0,
                created_ids=[f"id{base_index + i}" for i in range(len(batch))],
                redact=c._redact_field,
            )
        raise failure

    monkeypatch.setattr(c, "_composite_upsert", fake_composite)
    df = pd.DataFrame({"Ext__c": [f"k{i}" for i in range(30)], "Name": [f"n{i}" for i in range(30)]})

    # No raise: the completed batch survives and the unsent rows are reported.
    result = c.upsert_records("Account", df, "Ext__c")

    # Batch 1 (base_index 0) ran, batch 2 (base_index 25) raised and stopped it.
    assert calls == [0, 25]
    # Completed batch 1 (25 rows) is preserved, not discarded.
    assert result.success_count == 25
    assert result.created_ids == [f"id{i}" for i in range(25)]
    # The unsent rows (the failing 5-row batch 2) are reported as failures.
    assert result.failure_count == 5
    assert len(result.errors) == 5
    assert [e.record_index for e in result.errors] == list(range(25, 30))
    assert all("batch not sent" in e.message for e in result.errors)
    # failure_count > 0 -> not ok (SU-1), so the caller must inspect errors.
    assert not result.ok


def test_composite_first_batch_failure_reports_all_rows_failed(monkeypatch):
    c = _sf()

    def fake_composite(object_type, batch, match_field, *, base_index=0):
        raise ConnectorRateLimitError("429", retry_after=1.0)

    monkeypatch.setattr(c, "_composite_upsert", fake_composite)
    df = pd.DataFrame({"Ext__c": [f"k{i}" for i in range(10)]})
    result = c.upsert_records("Account", df, "Ext__c")
    assert result.success_count == 0
    assert result.created_ids == []
    assert result.failure_count == 10
    assert len(result.errors) == 10


def test_composite_no_failure_still_returns_success(monkeypatch):
    """Regression: the try/except does not change the all-batches-succeed path."""
    c = _sf()

    def fake_composite(object_type, batch, match_field, *, base_index=0):
        return UpsertResult(
            success_count=len(batch), failure_count=0,
            created_ids=[f"id{base_index + i}" for i in range(len(batch))],
            redact=c._redact_field,
        )

    monkeypatch.setattr(c, "_composite_upsert", fake_composite)
    df = pd.DataFrame({"Ext__c": [f"k{i}" for i in range(30)]})
    result = c.upsert_records("Account", df, "Ext__c")
    assert result.ok
    assert result.success_count == 30
    assert result.failure_count == 0
    assert len(result.created_ids) == 30


# --- (a) encoding failure on a retried method fails once -------------------

@pytest.mark.parametrize("method", ["GET", "PUT", "DELETE"])
def test_encoding_failure_on_retried_method_is_one_attempt(monkeypatch, method):
    c = _sf(retry_attempts=3)
    calls = []

    def boom(*args, **kwargs):
        calls.append(1)
        raise requests.exceptions.InvalidJSONError("cannot encode body")

    monkeypatch.setattr(c._session, "request", boom)
    with pytest.raises(ConnectorError) as excinfo:
        c.request(method, "/services/data/v60.0/sobjects/Account", json_body={"x": 1})
    assert len(calls) == 1, f"{method}: encoding failure must not be retried"
    assert "encoding failed" in str(excinfo.value).lower()


# --- (c) soql() dotted relationship fields + column union ------------------

def test_soql_flattens_dotted_relationship_and_unions_columns(monkeypatch):
    c = _sf()
    records = [
        {"attributes": {"type": "Contact"}, "Id": "1", "Name": "A",
         "Account": {"attributes": {"type": "Account"}, "Name": "Acme"}},
        {"attributes": {"type": "Contact"}, "Id": "2", "Name": "B",
         "Account": {"attributes": {"type": "Account"}, "Name": "Beta"},
         "Extra": "x"},  # a field absent from the first record
    ]
    monkeypatch.setattr(c, "_query_all", lambda q: records)
    df = c.soql("SELECT Id, Name, Account.Name, Extra FROM Contact")

    # Dotted relationship field is a flat column with the selected value.
    assert "Account.Name" in df.columns
    assert df["Account.Name"].tolist() == ["Acme", "Beta"]
    # The nested relationship object is not left as a raw column.
    assert "Account" not in df.columns
    # attributes metadata dropped.
    assert "attributes" not in df.columns
    # Column present only in a later record is unioned, not dropped.
    assert "Extra" in df.columns
    assert df["Extra"].tolist()[1] == "x"
    assert pd.isna(df["Extra"].tolist()[0])


# --- (e) LIMIT 0 / empty-result shapes -------------------------------------

def test_soql_limit_zero_returns_empty_frame(monkeypatch):
    c = _sf()
    monkeypatch.setattr(c, "_query_all", lambda q: [])
    df = c.soql("SELECT Id FROM Contact LIMIT 0")
    assert df.empty
    assert list(df.columns) == []


def test_get_objects_empty_keeps_selected_columns(monkeypatch):
    c = _sf()
    monkeypatch.setattr(c, "_query_all", lambda q: [])
    df = c.get_objects("Contact", fields=["Id", "Name"])
    assert df.empty
    assert list(df.columns) == ["Id", "Name"]


def _dynamics():
    c = DynamicsConnector.__new__(DynamicsConnector)
    c._environment_url = "https://example.crm.dynamics.com"
    c._timeout = 30
    c._retry_attempts = 1
    c._retry_backoff = 0.0
    c._authenticated = True
    c._token_expires_at = None
    c._access_token = "tok"
    c._client_secret = "secret"
    return c


def test_dynamics_fetch_xml_empty_result_shape(monkeypatch):
    c = _dynamics()
    monkeypatch.setattr(c, "request", lambda *a, **k: {"value": []})
    df = c.fetch_xml("accounts", '<fetch><entity name="account"/></fetch>')
    assert df.empty
    assert list(df.columns) == []


# --- (d) HubSpot mapping edges ---------------------------------------------

def _hs():
    return HubSpotConnector.__new__(HubSpotConnector)


def test_hubspot_account_blank_numeric_does_not_raise():
    df = pd.DataFrame([{"id": "7", "properties": {
        "name": "Acme", "annualrevenue": "", "numberofemployees": ""}}])
    accounts = _hs().to_crm_accounts(df)
    assert accounts[0].revenue is None
    assert accounts[0].employee_count is None
    assert accounts[0].id == "7"


def test_hubspot_opportunity_blank_numeric_does_not_raise():
    df = pd.DataFrame([{"id": "9", "properties": {
        "dealname": "Deal", "amount": "", "hs_deal_stage_probability": ""}}])
    opps = _hs().to_crm_opportunities(df)
    assert opps[0].amount is None
    assert opps[0].probability is None


def test_hubspot_missing_record_id_is_empty_string_not_none_text():
    df = pd.DataFrame([{"id": np.nan, "properties": {"name": "NoId"}}])
    accounts = _hs().to_crm_accounts(df)
    assert accounts[0].id == ""
    assert accounts[0].source_id == ""


def test_hubspot_contact_account_id_maps_from_associatedcompanyid():
    df = pd.DataFrame([{"id": "3", "properties": {
        "firstname": "Jo", "associatedcompanyid": "555"}}])
    contacts = _hs().to_crm_contacts(df)
    assert contacts[0].account_id == "555"
    # And it is not duplicated into metadata.
    assert "associatedcompanyid" not in contacts[0].metadata


def test_hubspot_contact_without_company_has_none_account_id():
    df = pd.DataFrame([{"id": "4", "properties": {"firstname": "Al"}}])
    contacts = _hs().to_crm_contacts(df)
    assert contacts[0].account_id is None


def test_composite_upsert_failed_record_without_errors_yields_fallback_error(monkeypatch):
    """A failed composite record carrying NO error details must still produce a
    fallback UpsertError (#2656 survivor: the `if not err_list:` guard degraded
    to `if err_list:` dropped the failure silently). Prior tests only exercised
    failures that HAD error details."""
    c = _sf()
    monkeypatch.setattr(c, "request", lambda *a, **k: [{"success": False}])
    res = c._composite_upsert("Contact", [{"Email": "a@x.com"}], "Email")
    assert res.failure_count == 1
    assert len(res.errors) == 1
    assert "failed without error details" in res.errors[0].message.lower()
