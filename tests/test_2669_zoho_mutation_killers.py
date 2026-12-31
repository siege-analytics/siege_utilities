"""Mutation-killers for siege_utilities.connectors.zoho (#2669, part of #2655).

Value-asserting, tamper-proven tests for ZohoConnector survivors: constructor
credential/data-center/retry-floor validation, is_connected state guard,
_known_api_domain origin validation, request() status/retry boundaries, the
upsert_records JSON-batch aggregation (base_index, success/failure tallies,
insert→created vs update→updated routing, batch-failure global index) and
to_crm metadata set-difference.

ZohoConnector constructs without network (no MSAL), so tests build it directly
and seed auth state. upsert_records drives self.request(); mocking request()
(a SEPARATE, independently-tested function) exercises upsert_records' OWN
parsing/tally/index logic — it does NOT stub the mutated code.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd
import pytest

import siege_utilities.connectors.zoho as zmod
from siege_utilities.connectors._protocol import (
    ConnectorAuthError,
    ConnectorError,
    ConnectorNotFoundError,
)
from siege_utilities.connectors.zoho import ZohoConnector, _known_api_domain
from tests.crm_connector_factories import record_test_thread_sleeps


@pytest.fixture(autouse=True)
def _no_retry_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    record_test_thread_sleeps(monkeypatch)


class _FakeResp:
    def __init__(self, status_code, *, json_body=None, text="", headers=None, json_raises=False):
        self.status_code = status_code
        self._json_body = json_body
        self.text = text
        self.headers = headers or {}
        self._json_raises = json_raises

    def json(self):
        if self._json_raises:
            raise ValueError("not json")
        return self._json_body if self._json_body is not None else {}


def _conn(**kw):
    d = dict(client_id="id", client_secret="client-secret-value", retry_attempts=1,
             retry_backoff=0.001)
    d.update(kw)
    return ZohoConnector(**d)


def _authed(**kw):
    c = _conn(**kw)
    c._authenticated = True
    c._access_token = "test-token"
    c._token_expires_at = None
    return c


def _seq_session(c, responses):
    calls = {"n": 0}

    def fake(method, url, **kwargs):
        i = calls["n"]; calls["n"] += 1
        return responses[min(i, len(responses) - 1)]

    c._session.request = fake
    return calls


# --------------------------------------------------------------------------
# SECURITY / AUTH
# --------------------------------------------------------------------------

@pytest.mark.parametrize("cid,sec", [("", "s"), ("id", ""), ("", "")])
def test_constructor_requires_client_credentials(cid, sec):
    with pytest.raises(ValueError):
        ZohoConnector(client_id=cid, client_secret=sec)


def test_constructor_rejects_unknown_data_center():
    with pytest.raises(ValueError):
        _conn(data_center="mars")


@pytest.mark.parametrize("requested,expected", [(0, 1), (1, 1), (5, 5)])
def test_retry_attempts_floor_is_exactly_one(requested, expected):
    assert _conn(retry_attempts=requested)._retry_attempts == expected


def test_is_connected_false_when_not_authenticated():
    c = _authed(); c._authenticated = False
    assert c.is_connected() is False


def test_is_connected_false_when_no_token():
    c = _authed(); c._access_token = None
    assert c.is_connected() is False


def test_is_connected_true_when_authed_with_token():
    assert _authed().is_connected() is True


@pytest.mark.parametrize("bad", [
    "http://www.zohoapis.com",            # not https
    "https://evil.example.com",           # unknown host
    "https://www.zohoapis.com:8443",      # has port
    "https://www.zohoapis.com/crm",       # has path
    "https://www.zohoapis.com?q=1",       # has query
    "not-a-url", "", 123,
])
def test_known_api_domain_rejects_bad_origins(bad):
    assert _known_api_domain(bad) is None


def test_known_api_domain_accepts_known_host_normalized():
    assert _known_api_domain("https://www.zohoapis.eu/") == "https://www.zohoapis.eu"
    assert _known_api_domain("https://www.zohoapis.com") == "https://www.zohoapis.com"


# --------------------------------------------------------------------------
# request(): status + retry boundaries
# --------------------------------------------------------------------------

def test_request_5xx_retries_exactly_retry_attempts():
    c = _authed(retry_attempts=3)
    calls = _seq_session(c, [_FakeResp(500, text="boom")])
    with pytest.raises(ConnectorError):
        c.request("GET", "/crm/v6/Contacts")
    assert calls["n"] == 3


def test_request_499_not_retried_as_5xx():
    c = _authed(retry_attempts=3)
    calls = _seq_session(c, [_FakeResp(499)])
    with pytest.raises(ConnectorError):
        c.request("GET", "/x")
    assert calls["n"] == 1


def test_request_404_raises_not_found():
    c = _authed()
    _seq_session(c, [_FakeResp(404, text="nope")])
    with pytest.raises(ConnectorNotFoundError):
        c.request("GET", "/x")


def test_request_200_returns_json_body():
    c = _authed()
    _seq_session(c, [_FakeResp(200, json_body={"data": [{"id": "1"}]})])
    assert c.request("GET", "/x") == {"data": [{"id": "1"}]}


# --------------------------------------------------------------------------
# upsert_records JSON-batch aggregation (BATCH_SIZE monkeypatched; request mocked)
# --------------------------------------------------------------------------

def _mock_request(c, per_batch):
    """Mock the connector's request() (a separate, independently-tested fn) to
    return per-batch JSON — upsert_records' OWN tally/index/routing logic runs
    for real against it."""
    calls = {"n": 0}

    def req(method, path, *, json_body=None, **k):
        i = calls["n"]; calls["n"] += 1
        outcome = per_batch[i]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome
    c.request = req
    return calls


def _ok(action, rid):
    return {"status": "success", "action": action, "details": {"id": rid}}


def _fail(msg="bad", code="INVALID"):
    return {"status": "error", "message": msg, "code": code}


def test_upsert_records_tallies_and_insert_update_routing(monkeypatch):
    """2 batches of 2 → success tally sums; action 'insert'→created,
    'update'→updated. Kills the success-count, the action routing and the
    data-iteration logic."""
    monkeypatch.setattr(zmod, "BATCH_SIZE", 2)
    c = _authed()
    _mock_request(c, [
        {"data": [_ok("insert", "c0"), _ok("insert", "c1")]},
        {"data": [_ok("update", "u2"), _ok("insert", "c3")]},
    ])
    df = pd.DataFrame([{"Email": f"e{i}"} for i in range(4)])
    res = c.upsert_records("Contacts", df, match_field="Email")
    assert res.success_count == 4 and res.failure_count == 0
    assert res.created_ids == ["c0", "c1", "c3"]
    assert res.updated_ids == ["u2"]


def test_upsert_records_per_record_failure_global_index(monkeypatch):
    """A failed record in batch1 (batch_idx 1) is reported at the GLOBAL
    record_index batch_idx * BATCH_SIZE + i. 4 rows so batch1 has i=0,1 →
    distinguishes +i from -i. Kills record_index arithmetic + failure parse."""
    monkeypatch.setattr(zmod, "BATCH_SIZE", 2)
    c = _authed()
    _mock_request(c, [
        {"data": [_ok("insert", "c0"), _ok("insert", "c1")]},
        {"data": [_fail("dup"), _fail("bad")]},
    ])
    df = pd.DataFrame([{"Email": f"e{i}"} for i in range(4)])
    res = c.upsert_records("Contacts", df, match_field="Email")
    assert res.success_count == 2 and res.failure_count == 2
    assert sorted(e.record_index for e in res.errors) == [2, 3]


def test_upsert_records_batch_exception_marks_batch_failed_global_index(monkeypatch):
    """If one batch request raises ConnectorError, only that batch's rows fail,
    at batch_idx * BATCH_SIZE + i. Kills the except-path record_index +
    `total_failure += len(batch)`."""
    monkeypatch.setattr(zmod, "BATCH_SIZE", 2)
    c = _authed()
    _mock_request(c, [
        {"data": [_ok("insert", "c0"), _ok("insert", "c1")]},
        ConnectorError("boom"),
    ])
    df = pd.DataFrame([{"Email": f"e{i}"} for i in range(4)])
    res = c.upsert_records("Contacts", df, match_field="Email")
    assert res.success_count == 2 and res.failure_count == 2
    assert [e.record_index for e in res.errors] == [2, 3]


def test_upsert_records_auth_error_propagates(monkeypatch):
    monkeypatch.setattr(zmod, "BATCH_SIZE", 2)
    c = _authed()
    _mock_request(c, [ConnectorAuthError("expired")])
    df = pd.DataFrame([{"Email": f"e{i}"} for i in range(3)])
    with pytest.raises(ConnectorAuthError):
        c.upsert_records("Contacts", df, match_field="Email")


def test_upsert_empty_dataframe_returns_zero():
    res = _authed().upsert_records("Contacts", pd.DataFrame(), match_field="Email")
    assert res.success_count == 0 and res.failure_count == 0


# --------------------------------------------------------------------------
# to_crm metadata = set difference (kills `-`→`|`/`&` leaking known fields)
# --------------------------------------------------------------------------

def test_to_crm_contacts_metadata_excludes_known_fields():
    df = pd.DataFrame([{"id": "c1", "Email": "a@b.com", "Custom_x": "v"}])
    m = _authed().to_crm_contacts(df)[0].metadata
    assert m == {"Custom_x": "v"}
    assert "Email" not in m and "id" not in m
