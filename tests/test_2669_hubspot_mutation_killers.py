"""Mutation-killers for siege_utilities.connectors.hubspot (#2669, part of #2655).

Value-asserting, tamper-proven tests for HubSpotConnector survivors: constructor
credential/retry-floor validation, is_connected state guard, request()
status/retry boundaries, and the upsert_records Batch-API aggregation — including
the #1438 context-based record_index resolution (an error's context.ids map back
to the REAL failing row's global index, not the batch's first row).

upsert_records drives self.request(); mocking request() (a separate,
independently-tested fn) exercises upsert_records' OWN tally/index/routing logic.
"""

from __future__ import annotations

import pandas as pd
import pytest

import siege_utilities.connectors.hubspot as hmod
from siege_utilities.connectors._protocol import (
    ConnectorAuthError,
    ConnectorError,
    ConnectorNotFoundError,
)
from siege_utilities.connectors.hubspot import HubSpotConnector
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


def _authed(retry_attempts=1, retry_backoff=0.001):
    c = HubSpotConnector(access_token="tok", retry_attempts=retry_attempts,
                         retry_backoff=retry_backoff)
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

def test_constructor_requires_token_or_client_credentials():
    with pytest.raises(ValueError):
        HubSpotConnector()


@pytest.mark.parametrize("requested,expected", [(0, 1), (1, 1), (5, 5)])
def test_retry_attempts_floor_is_exactly_one(requested, expected):
    assert HubSpotConnector(access_token="tok", retry_attempts=requested)._retry_attempts == expected


def test_is_connected_false_when_not_authenticated():
    c = _authed(); c._authenticated = False
    assert c.is_connected() is False


def test_is_connected_false_when_no_token():
    c = _authed(); c._access_token = None
    assert c.is_connected() is False


def test_is_connected_true_when_authed_with_token():
    assert _authed().is_connected() is True


def test_validate_token_resets_authenticated_on_failure():
    """_validate_token sets authenticated then makes a test call; a failure
    must RESET authenticated to False (not leave it True)."""
    c = _authed(); c._authenticated = False
    _seq_session(c, [_FakeResp(401, json_body={"message": "bad token"})])
    with pytest.raises(ConnectorAuthError):
        c._validate_token()
    assert c._authenticated is False


# --------------------------------------------------------------------------
# request(): status + retry boundaries
# --------------------------------------------------------------------------

def test_request_5xx_retries_exactly_retry_attempts():
    c = _authed(retry_attempts=3)
    calls = _seq_session(c, [_FakeResp(500, text="boom")])
    with pytest.raises(ConnectorError):
        c.request("GET", "/crm/v3/objects/contacts")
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


def test_request_204_returns_empty_dict():
    c = _authed()
    _seq_session(c, [_FakeResp(204, json_body={"ignore": 1})])
    assert c.request("DELETE", "/x") == {}


def test_request_200_returns_json_body():
    c = _authed()
    _seq_session(c, [_FakeResp(200, json_body={"results": [1]})])
    assert c.request("GET", "/x") == {"results": [1]}


# --------------------------------------------------------------------------
# upsert_records Batch-API aggregation (BATCH_SIZE monkeypatched; request mocked)
# --------------------------------------------------------------------------

def _mock_request(c, per_batch):
    calls = {"n": 0}

    def req(method, path, *, json_body=None, **k):
        i = calls["n"]; calls["n"] += 1
        outcome = per_batch[i]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome
    c.request = req
    return calls


def test_upsert_records_success_tally_and_new_routing(monkeypatch):
    """total_success = sum of results; `new`→created, else→updated. 2 batches."""
    monkeypatch.setattr(hmod, "BATCH_SIZE", 2)
    c = _authed()
    _mock_request(c, [
        {"results": [{"id": "c0", "new": True}, {"id": "c1", "new": True}], "errors": []},
        {"results": [{"id": "u2", "new": False}], "errors": []},
    ])
    df = pd.DataFrame([{"email": f"E{i}"} for i in range(3)])
    res = c.upsert_records("contacts", df, match_field="email")
    assert res.success_count == 3 and res.failure_count == 0
    assert res.created_ids == ["c0", "c1"] and res.updated_ids == ["u2"]


def test_upsert_records_error_context_maps_to_real_row_global_index(monkeypatch):
    """#1438: an error's context.ids resolve the failing record to its REAL
    global index via index_by_id (batch_idx*BATCH_SIZE+i), NOT the batch's
    first row. 4 rows → batch1 holds global indices 2,3; an error for E3 must
    yield record_index 3."""
    monkeypatch.setattr(hmod, "BATCH_SIZE", 2)
    c = _authed()
    _mock_request(c, [
        {"results": [{"id": "c0", "new": True}, {"id": "c1", "new": True}], "errors": []},
        {"results": [], "errors": [
            {"category": "VALIDATION", "message": "bad", "context": {"ids": ["E3"]}},
        ]},
    ])
    df = pd.DataFrame([{"email": f"E{i}"} for i in range(4)])
    res = c.upsert_records("contacts", df, match_field="email")
    assert res.success_count == 2 and res.failure_count == 1
    assert res.errors[0].record_index == 3    # E3 is global row 3, not 2


def test_upsert_records_batch_exception_marks_batch_failed_global_index(monkeypatch):
    monkeypatch.setattr(hmod, "BATCH_SIZE", 2)
    c = _authed()
    _mock_request(c, [
        {"results": [{"id": "c0", "new": True}, {"id": "c1", "new": True}], "errors": []},
        ConnectorError("boom"),
    ])
    df = pd.DataFrame([{"email": f"E{i}"} for i in range(4)])
    res = c.upsert_records("contacts", df, match_field="email")
    assert res.success_count == 2 and res.failure_count == 2
    assert [e.record_index for e in res.errors] == [2, 3]


def test_upsert_records_auth_error_propagates(monkeypatch):
    monkeypatch.setattr(hmod, "BATCH_SIZE", 2)
    c = _authed()
    _mock_request(c, [ConnectorAuthError("expired")])
    df = pd.DataFrame([{"email": f"E{i}"} for i in range(3)])
    with pytest.raises(ConnectorAuthError):
        c.upsert_records("contacts", df, match_field="email")


def test_upsert_empty_dataframe_returns_zero():
    res = _authed().upsert_records("contacts", pd.DataFrame(), match_field="email")
    assert res.success_count == 0 and res.failure_count == 0
