"""Mutation-killers for siege_utilities.connectors.dynamics (#2669, part of #2655).

Value-asserting, tamper-proven tests for the DynamicsConnector survivors from
the A1 audit: constructor retry-floor + authority validation, _set_token expiry
math, is_connected state guard, request() status-range/retry boundaries,
upsert_records $batch aggregation (base_index, success/failure tallies,
batch-failure global-index contiguity) and to_crm metadata set-difference.

DynamicsConnector's real __init__ builds an MSAL app (needs a live tenant), so
constructor-logic tests mock msal; everything else seeds a connector via
__new__ (the pattern in test_connectors_dynamics_errors.py).
"""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pandas as pd
import pytest

pytest.importorskip("msal")

import siege_utilities.connectors.dynamics as dynmod  # noqa: E402
from siege_utilities.connectors._protocol import (  # noqa: E402
    ConnectorAuthError,
    ConnectorError,
    UpsertError,
)
from siege_utilities.connectors._contracts import UpsertResult  # noqa: E402
from siege_utilities.connectors.dynamics import DynamicsConnector  # noqa: E402
from tests.crm_connector_factories import record_test_thread_sleeps  # noqa: E402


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


class _FakeSession:
    def __init__(self):
        self.headers = {}
        self.request = None  # set by _seq_session

    def close(self):
        pass


def _new(*, authenticated=True, retry_attempts=1, retry_backoff=0.001):
    """Seed a connector via __new__ (bypass MSAL) — mirrors the error-test helper."""
    c = DynamicsConnector.__new__(DynamicsConnector)
    c._environment_url = "https://org.crm.dynamics.test"
    c._timeout = 30
    c._retry_attempts = max(1, retry_attempts)
    c._retry_backoff = retry_backoff
    c._max_retry_wait = 900.0
    c._authenticated = authenticated
    c._token_expires_at = None
    c._access_token = "test-token" if authenticated else None
    c._client_secret = "sec"
    c._username = None
    c._password = None
    c._scope = ["https://org.crm.dynamics.test/.default"]
    c._msal_app = MagicMock()
    c._session = _FakeSession()
    return c


def _construct(monkeypatch, **kw):
    """Build via the REAL __init__ with MSAL mocked (for constructor-logic tests)."""
    monkeypatch.setattr(dynmod.msal, "ConfidentialClientApplication",
                        lambda *a, **k: MagicMock(), raising=False)
    monkeypatch.setattr(dynmod.msal, "PublicClientApplication",
                        lambda *a, **k: MagicMock(), raising=False)
    defaults = dict(environment_url="https://org.crm.dynamics.test",
                    tenant_id="tid", client_id="cid", client_secret="sec")
    defaults.update(kw)
    return DynamicsConnector(**defaults)


def _seq_session(connector, responses):
    calls = {"n": 0}

    def fake_request(method, url, **kwargs):
        i = calls["n"]; calls["n"] += 1
        return responses[min(i, len(responses) - 1)]

    connector._session.request = fake_request
    return calls


# --------------------------------------------------------------------------
# SECURITY / AUTH — constructor logic (real __init__, msal mocked)
# --------------------------------------------------------------------------

@pytest.mark.parametrize("requested,expected", [(0, 1), (1, 1), (4, 4)])
def test_retry_attempts_floor_is_exactly_one(monkeypatch, requested, expected):
    assert _construct(monkeypatch, retry_attempts=requested)._retry_attempts == expected


@pytest.mark.parametrize("bad", [
    "http://login.microsoftonline.com",
    "https://login.microsoftonline.com/tenant",
    "https://login.microsoftonline.com?q=1",
    "ftp://x", "not-a-url", "",
])
def test_authority_must_be_https_origin(monkeypatch, bad):
    with pytest.raises(ValueError):
        _construct(monkeypatch, authority=bad)


def test_authority_valid_https_origin_accepted(monkeypatch):
    c = _construct(monkeypatch, authority="https://login.microsoftonline.us")
    assert c._authority_host == "https://login.microsoftonline.us"


# --------------------------------------------------------------------------
# SECURITY / AUTH — token + connection state (__new__-seeded)
# --------------------------------------------------------------------------

def test_set_token_expiry_uses_expires_in():
    c = _new()
    before = datetime.now(timezone.utc)
    c._set_token({"access_token": "tok", "expires_in": 1800})
    delta = (c._token_expires_at - before).total_seconds()
    assert 1790 <= delta <= 1810
    assert c._access_token == "tok" and c._authenticated is True


def test_set_token_default_expiry_3600_when_absent():
    c = _new()
    before = datetime.now(timezone.utc)
    c._set_token({"access_token": "tok"})
    delta = (c._token_expires_at - before).total_seconds()
    assert 3590 <= delta <= 3610


def test_is_connected_false_when_not_authenticated():
    c = _new(); c._authenticated = False
    assert c.is_connected() is False


def test_is_connected_false_when_no_token():
    c = _new(); c._access_token = None
    assert c.is_connected() is False


def test_is_connected_true_when_authed_with_token():
    assert _new().is_connected() is True


# --------------------------------------------------------------------------
# request(): status-range + retry-count boundaries
# --------------------------------------------------------------------------

def test_request_401_raises_auth_error():
    """401 → ConnectorAuthError (detail is redacted to the class name at the
    public edge by the #1846 boundary, so assert the branch, not the text)."""
    c = _new()
    _seq_session(c, [_FakeResp(401, json_body={"error": {"message": "token expired"}})])
    with pytest.raises(ConnectorAuthError):
        c.request("GET", "/api/data/v9.2/accounts")


def test_request_404_raises_not_found_not_auth():
    """404 is NOT an auth error — distinguishes the 401/403 branch from 404."""
    from siege_utilities.connectors._protocol import ConnectorNotFoundError
    c = _new()
    _seq_session(c, [_FakeResp(404, text="nope")])
    with pytest.raises(ConnectorNotFoundError):
        c.request("GET", "/x")


def test_request_5xx_retries_exactly_retry_attempts():
    c = _new(retry_attempts=3)
    calls = _seq_session(c, [_FakeResp(500, text="boom")])
    with pytest.raises(ConnectorError):
        c.request("GET", "/x")
    assert calls["n"] == 3


def test_request_499_not_retried_as_5xx():
    c = _new(retry_attempts=3)
    calls = _seq_session(c, [_FakeResp(499)])
    with pytest.raises(ConnectorError):
        c.request("GET", "/x")
    assert calls["n"] == 1


def test_request_200_returns_json_body():
    c = _new()
    _seq_session(c, [_FakeResp(200, json_body={"value": [1, 2]})])
    assert c.request("GET", "/x") == {"value": [1, 2]}


# --------------------------------------------------------------------------
# _batch_upsert: drive the REAL method with a crafted OData $batch multipart
# response (exercises parsing / status checks / entity-id / tallies / base_index).
# --------------------------------------------------------------------------

def _batch_response(parts, *, outer_status=200):
    """Build a multipart/mixed $batch response. parts: list of
    (content_id, status, reason, odata_entity_id, body)."""
    bb, cs = "batch_resp", "changeset_resp"
    lines = [f"--{bb}", f"Content-Type: multipart/mixed; boundary={cs}", ""]
    for cid, status, reason, eid, body in parts:
        lines += [
            f"--{cs}", "Content-Type: application/http",
            "Content-Transfer-Encoding: binary", f"Content-ID: {cid}", "",
            f"HTTP/1.1 {status} {reason}",
            *([f"OData-EntityId: {eid}"] if eid else []),
            "Content-Type: application/json", "", body or "",
        ]
    lines += [f"--{cs}--", f"--{bb}--"]

    class Resp:
        status_code = outer_status
        headers = {"Content-Type": f"multipart/mixed; boundary={bb}"}
        text = "\r\n".join(lines)
    return Resp()


def _post_returns(c, resp):
    c._session.post = lambda *a, **k: resp  # request_raw calls _session.post


def test_batch_upsert_all_success_counts_and_created_routing():
    """2 parts both 201 → success_count 2, both GUIDs in created_ids (201→created,
    not updated), zero failures. Kills the success-count tally, the 201→created
    routing, the 2xx success check, and entity-id extraction."""
    c = _new()
    _post_returns(c, _batch_response([
        ("1", 201, "Created", "https://org.crm.dynamics.test/api/data/v9.2/accounts(G1)", "{}"),
        ("2", 201, "Created", "https://org.crm.dynamics.test/api/data/v9.2/accounts(G2)", "{}"),
    ]))
    res = c._batch_upsert("accounts", [{"ext": "a"}, {"ext": "b"}], "ext", base_index=0)
    assert res.success_count == 2 and res.failure_count == 0
    assert res.created_ids == ["G1", "G2"] and res.updated_ids == []


def test_batch_upsert_204_routes_to_updated_not_created():
    """A 204 part (existing record updated) must route to updated_ids, not
    created_ids. Kills `result[0] == 201` → other comparisons."""
    c = _new()
    _post_returns(c, _batch_response([
        ("1", 204, "No Content", "https://org.crm.dynamics.test/api/data/v9.2/accounts(G9)", ""),
    ]))
    res = c._batch_upsert("accounts", [{"ext": "a"}], "ext", base_index=0)
    assert res.success_count == 1
    assert res.updated_ids == ["G9"] and res.created_ids == []


def test_batch_upsert_mixed_failure_rolls_back_with_base_index_offset():
    """The changeset is atomic: if ANY part is non-2xx, every record is reported
    failed. record_index must carry the base_index offset. Kills the rollback
    `failed = next(...)` detection AND `record_index = base_index + i`."""
    c = _new()
    _post_returns(c, _batch_response([
        ("1", 201, "Created", "https://org.crm.dynamics.test/api/data/v9.2/accounts(G1)", "{}"),
        ("2", 400, "Bad Request", None, '{"error":{"code":"X","message":"bad"}}'),
    ]))
    res = c._batch_upsert("accounts", [{"ext": "a"}, {"ext": "b"}], "ext", base_index=10)
    assert res.success_count == 0
    assert res.failure_count == 2
    assert [e.record_index for e in res.errors] == [10, 11]   # base_index 10 + i
    assert all("rolled back" in e.message or "failed" in e.message for e in res.errors)


def test_batch_upsert_outer_non_2xx_fails_all_with_base_index():
    """A returned non-2xx OUTER $batch status (400; request_raw retries+raises
    5xx, so a 4xx is what reaches this branch) fails every record at
    base_index + i. Kills the `status not in (200,202)` branch + record_index."""
    c = _new()
    _post_returns(c, _batch_response([], outer_status=400))
    res = c._batch_upsert("accounts", [{"ext": "a"}, {"ext": "b"}], "ext", base_index=5)
    assert res.success_count == 0 and res.failure_count == 2
    assert [e.record_index for e in res.errors] == [5, 6]


def test_batch_upsert_401_part_raises_auth_error():
    """A 401 inside the changeset → ConnectorAuthError (control-error branch)."""
    c = _new()
    _post_returns(c, _batch_response([
        ("1", 401, "Unauthorized", None, '{"error":{"message":"denied"}}'),
    ]))
    with pytest.raises(ConnectorAuthError):
        c._batch_upsert("accounts", [{"ext": "a"}], "ext", base_index=0)


# --------------------------------------------------------------------------
# upsert_records aggregation over the REAL _batch_upsert (BATCH_SIZE monkeypatched)
# --------------------------------------------------------------------------

def test_upsert_records_two_batches_aggregate_created(monkeypatch):
    """3 records at BATCH_SIZE 2 → two $batch calls; created_ids aggregate and
    success_count sums across batches. Exercises upsert_records' base_index =
    batch_idx * BATCH_SIZE and the per-batch tally accumulation."""
    monkeypatch.setattr(dynmod, "BATCH_SIZE", 2)
    c = _new()
    seq = {"n": 0}
    responses = [
        _batch_response([
            ("1", 201, "Created", "https://org.crm.dynamics.test/api/data/v9.2/accounts(A)", "{}"),
            ("2", 201, "Created", "https://org.crm.dynamics.test/api/data/v9.2/accounts(B)", "{}"),
        ]),
        _batch_response([
            ("1", 201, "Created", "https://org.crm.dynamics.test/api/data/v9.2/accounts(C)", "{}"),
        ]),
    ]

    def post(*a, **k):
        i = seq["n"]; seq["n"] += 1
        return responses[min(i, len(responses) - 1)]

    c._session.post = post
    df = pd.DataFrame([{"ext": f"E{i}"} for i in range(3)])
    res = c.upsert_records("account", df, match_field="ext")
    assert res.success_count == 3
    assert res.created_ids == ["A", "B", "C"]
    assert seq["n"] == 2   # exactly two batches


def _batch_ok2(a="A", b="B"):
    return _batch_response([
        ("1", 201, "Created", f"https://org.crm.dynamics.test/api/data/v9.2/accounts({a})", "{}"),
        ("2", 201, "Created", f"https://org.crm.dynamics.test/api/data/v9.2/accounts({b})", "{}"),
    ])


def test_upsert_records_failed_batch_reports_global_indices(monkeypatch):
    """If one batch's $batch request fails (5xx → request_raw retries+raises
    ConnectorError), only THAT batch's rows are reported failed, at the GLOBAL
    record_index batch_idx * BATCH_SIZE + i. 4 rows (batch0 ok, batch1 fails)
    so the failing batch has i=0,1 → distinguishes +i from -i. Kills
    upsert_records L658 base offset + `total_failure += len(batch)`."""
    monkeypatch.setattr(dynmod, "BATCH_SIZE", 2)
    c = _new(retry_attempts=1)
    bad = _FakeResp(500, text="server down")
    seq = {"n": 0}

    def post(*a, **k):
        i = seq["n"]; seq["n"] += 1
        return _batch_ok2() if i == 0 else bad

    c._session.post = post
    df = pd.DataFrame([{"ext": f"E{i}"} for i in range(4)])  # batch0=2 ok, batch1=2 fail
    res = c.upsert_records("account", df, match_field="ext")
    assert res.success_count == 2
    assert res.failure_count == 2
    assert [e.record_index for e in res.errors] == [2, 3]   # batch_idx 1*2 + {0,1}


def test_upsert_records_mixed_fail_batch_carries_base_index(monkeypatch):
    """batch1 returns a 400 part (atomic rollback → _batch_upsert RETURNS errors,
    not raises), so upsert_records passes base_index = batch_idx * BATCH_SIZE to
    _batch_upsert and the errors carry global record_index [2,3]. Kills L638
    (the base_index argument) distinctly from the exception path."""
    monkeypatch.setattr(dynmod, "BATCH_SIZE", 2)
    c = _new()
    fail_batch = _batch_response([
        ("1", 201, "Created", "https://org.crm.dynamics.test/api/data/v9.2/accounts(X)", "{}"),
        ("2", 400, "Bad Request", None, '{"error":{"code":"E","message":"bad"}}'),
    ])
    seq = {"n": 0}

    def post(*a, **k):
        i = seq["n"]; seq["n"] += 1
        return _batch_ok2() if i == 0 else fail_batch

    c._session.post = post
    df = pd.DataFrame([{"ext": f"E{i}"} for i in range(4)])
    res = c.upsert_records("account", df, match_field="ext")
    assert res.success_count == 2        # batch0
    assert [e.record_index for e in res.errors] == [2, 3]   # base_index 1*2 + {0,1}


def test_upsert_empty_dataframe_returns_zero():
    res = _new().upsert_records("account", pd.DataFrame(), match_field="ext")
    assert res.success_count == 0 and res.failure_count == 0


# --------------------------------------------------------------------------
# to_crm_* metadata = set difference (kills `-`→`|`/`&` leaking known fields)
# --------------------------------------------------------------------------

def test_to_crm_contacts_metadata_excludes_known_fields():
    df = pd.DataFrame([{"contactid": "c1", "emailaddress1": "a@b.com", "custom_x": "v"}])
    m = _new().to_crm_contacts(df)[0].metadata
    assert m == {"custom_x": "v"}
    assert "emailaddress1" not in m and "contactid" not in m


def test_to_crm_accounts_metadata_excludes_known_fields():
    df = pd.DataFrame([{"accountid": "a1", "name": "Acme", "region_x": "W"}])
    m = _new().to_crm_accounts(df)[0].metadata
    assert m == {"region_x": "W"}
    assert "name" not in m


def test_to_crm_opportunities_metadata_excludes_known_fields():
    df = pd.DataFrame([{"opportunityid": "o1", "name": "Deal", "note_x": "hot"}])
    m = _new().to_crm_opportunities(df)[0].metadata
    assert m == {"note_x": "hot"}
    assert "name" not in m
