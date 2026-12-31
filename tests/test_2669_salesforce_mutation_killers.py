"""Mutation-killers for siege_utilities.connectors.salesforce (#2669, part of #2655).

Value-asserting tests that kill the cosmic-ray survivors surfaced by the A1
connectors mutation audit: constructor auth/endpoint/retry-floor config, the
authenticate()/is_connected() auth-state guards, request() retry-count +
HTTP-status-range boundaries, and _raw_error_detail() list/dict navigation.

Each test pins an EXACT computed value or branch outcome (not presence), so a
one-operator mutation of the guarded line flips the result and the test fails.
Security/auth-surface killers (constructor endpoint selection, auth guard,
connection-state) are grouped first per the gate's security-first priority.
"""

from __future__ import annotations

import pandas as pd
import pytest
import requests

from siege_utilities.connectors._protocol import (
    ConnectorAuthError,
    ConnectorError,
)
from siege_utilities.connectors.salesforce import (
    PRODUCTION_LOGIN_URL,
    SANDBOX_LOGIN_URL,
    SalesforceConnector,
)
from tests.crm_connector_factories import record_test_thread_sleeps


@pytest.fixture(autouse=True)
def _no_retry_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    record_test_thread_sleeps(monkeypatch)


class _FakeResp:
    def __init__(
        self,
        status_code: int,
        *,
        json_body: object = None,
        text: str = "",
        json_raises: bool = False,
        headers: dict | None = None,
    ) -> None:
        self.status_code = status_code
        self._json_body = json_body
        self.text = text
        self._json_raises = json_raises
        self.headers = headers or {}

    def json(self) -> object:
        if self._json_raises:
            raise ValueError("not json")
        return self._json_body if self._json_body is not None else {}


def _authed(retry_attempts: int = 1, retry_backoff: float = 0.001) -> SalesforceConnector:
    c = SalesforceConnector(
        client_id="id",
        client_secret="client-secret-value",
        retry_attempts=retry_attempts,
        retry_backoff=retry_backoff,
    )
    c._authenticated = True
    c._access_token = "test-token"
    c._instance_url = "https://na1.salesforce.test"
    c._token_expires_at = None
    return c


def _seq_session(connector: SalesforceConnector, responses: list[_FakeResp]) -> list[int]:
    """Make request() return the given responses in order; return a call-count box."""
    calls = {"n": 0}

    def fake_request(method, url, **kwargs):  # noqa: ANN001, ANN002, ANN003
        i = calls["n"]
        calls["n"] += 1
        return responses[min(i, len(responses) - 1)]

    connector._session.request = fake_request  # type: ignore[assignment]
    return calls  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# SECURITY / AUTH surface (gate-critical: endpoint selection, auth guards)
# ---------------------------------------------------------------------------

def test_login_url_defaults_to_production_not_sandbox() -> None:
    """Default (sandbox unset) MUST target the PRODUCTION login host.

    Kills: `sandbox: bool = False` -> True (would default to sandbox host);
    and the `SANDBOX_LOGIN_URL if sandbox else PRODUCTION_LOGIN_URL` selector
    (AddNot / Or->And would pick the wrong host or None)."""
    c = SalesforceConnector(client_id="id", client_secret="s")
    assert c._login_url == PRODUCTION_LOGIN_URL
    assert c._login_url != SANDBOX_LOGIN_URL


def test_login_url_sandbox_true_selects_sandbox_host() -> None:
    c = SalesforceConnector(client_id="id", client_secret="s", sandbox=True)
    assert c._login_url == SANDBOX_LOGIN_URL


def test_explicit_login_url_overrides_both_hosts() -> None:
    c = SalesforceConnector(
        client_id="id", client_secret="s", login_url="https://my.login.test"
    )
    assert c._login_url == "https://my.login.test"


@pytest.mark.parametrize("requested,expected", [(0, 1), (1, 1), (3, 3)])
def test_retry_attempts_floor_is_exactly_one(requested: int, expected: int) -> None:
    """`max(1, retry_attempts)` floors at 1. Kills the 1->0 and 1->2 mutants:
    with 0 the floor must still be 1; a 0-floor would allow zero attempts."""
    c = SalesforceConnector(client_id="id", client_secret="s", retry_attempts=requested)
    assert c._retry_attempts == expected


@pytest.mark.parametrize("username,password", [("u", None), (None, "p"), (None, None)])
def test_authenticate_requires_BOTH_username_and_password(username, password) -> None:
    """The username-password flow guard is `username AND password`. With `or`
    a username-only connector would wrongly ENTER the password flow. Spying
    _authenticate_password proves the guard, not a downstream raise: with only
    one credential the password flow must NOT be entered and ConnectorAuthError
    must be raised by the guard itself."""
    c = SalesforceConnector(
        client_id="id", client_secret="s", username=username, password=password
    )
    called = {"n": 0}
    c._authenticate_password = lambda: called.__setitem__("n", called["n"] + 1)  # type: ignore[assignment]
    with pytest.raises(ConnectorAuthError):
        c.authenticate()
    assert called["n"] == 0, "password flow must not be entered without BOTH creds"


def test_authenticate_enters_password_flow_when_both_present() -> None:
    """Complement: with BOTH creds the guard DOES enter the password flow
    (so the `and`->`or` mutant can't hide behind 'always raises')."""
    c = SalesforceConnector(client_id="id", client_secret="s", username="u", password="p")
    called = {"n": 0}
    c._authenticate_password = lambda: called.__setitem__("n", called["n"] + 1)  # type: ignore[assignment]
    c.authenticate()
    assert called["n"] == 1


def test_exchange_token_non200_nonjson_body_raises_auth_error() -> None:
    """A non-200 token response whose body is NOT JSON must still raise
    ConnectorAuthError (the `except ValueError` falls back to resp.text).
    Kills the except-clause mutant: if the ValueError isn't caught it would
    propagate as a bare ValueError instead of ConnectorAuthError."""
    c = SalesforceConnector(client_id="id", client_secret="s")
    c._session.post = lambda *a, **k: _FakeResp(400, json_raises=True, text="boom")  # type: ignore[assignment]
    with pytest.raises(ConnectorAuthError):
        c._exchange_token("https://login.test/token", {"grant_type": "password"})


def test_request_401_message_includes_server_detail() -> None:
    """A 401 with a server error message must surface that detail in the
    ConnectorAuthError text. Kills the `if detail`->`if not detail` mutant
    (which would drop the real detail and append ': ' when empty)."""
    c = _authed()
    _seq_session(c, [_FakeResp(401, json_body=[{"message": "session expired"}])])
    with pytest.raises(ConnectorAuthError) as ei:
        c.request("GET", "/x")
    assert "session expired" in str(ei.value)


def test_is_connected_false_when_not_authenticated() -> None:
    c = _authed()
    c._authenticated = False  # token present but not authenticated
    assert c.is_connected() is False


def test_is_connected_false_when_no_access_token() -> None:
    """Authenticated flag set but no token -> NOT connected. Kills the
    `or`->`and` mutant (which would require BOTH false to return False, so an
    authenticated-but-tokenless connector would wrongly report connected) and
    the `return False`->`return True` mutant."""
    c = _authed()
    c._access_token = None
    assert c.is_connected() is False


def test_is_connected_true_when_authenticated_with_token() -> None:
    assert _authed().is_connected() is True


# ---------------------------------------------------------------------------
# request(): retry-count + HTTP status-range boundaries
# ---------------------------------------------------------------------------

def test_retryable_5xx_retries_exactly_retry_attempts_times() -> None:
    """A persistent 500 must be attempted EXACTLY retry_attempts times then
    raise. Pins the retry loop bound (`attempt < attempts`) and the 5xx range."""
    c = _authed(retry_attempts=3)
    calls = _seq_session(c, [_FakeResp(500, text="boom")])
    with pytest.raises(ConnectorError):
        c.request("GET", "/x")
    assert calls["n"] == 3


def test_single_attempt_5xx_does_not_retry() -> None:
    c = _authed(retry_attempts=1)
    calls = _seq_session(c, [_FakeResp(500)])
    with pytest.raises(ConnectorError):
        c.request("GET", "/x")
    assert calls["n"] == 1


def test_status_500_is_server_error_599_too_but_600_is_not() -> None:
    """Boundary pins for `500 <= status < 600`. 500 and 599 are retryable 5xx
    (retried then ConnectorError); 600 falls through to the non-2xx branch
    (ConnectorError, NOT retried as 5xx)."""
    for code in (500, 599):
        c = _authed(retry_attempts=2)
        calls = _seq_session(c, [_FakeResp(code)])
        with pytest.raises(ConnectorError):
            c.request("GET", "/x")
        assert calls["n"] == 2, f"{code} should retry as 5xx"
    # 600 is not 5xx -> single attempt, immediate error
    c = _authed(retry_attempts=2)
    calls = _seq_session(c, [_FakeResp(600)])
    with pytest.raises(ConnectorError):
        c.request("GET", "/x")
    assert calls["n"] == 1, "600 must not be treated as retryable 5xx"


def test_status_499_is_not_5xx_single_attempt() -> None:
    c = _authed(retry_attempts=3)
    calls = _seq_session(c, [_FakeResp(499)])
    with pytest.raises(ConnectorError):
        c.request("GET", "/x")
    assert calls["n"] == 1, "499 must not retry as 5xx"


def test_status_204_returns_empty_dict() -> None:
    """Kills 204->203/205: only 204 short-circuits to {}."""
    c = _authed()
    _seq_session(c, [_FakeResp(204, json_body={"should": "ignore"})])
    assert c.request("DELETE", "/x") == {}


def test_status_203_is_success_and_returns_json_body() -> None:
    """203 is in 2xx success range (not the 204 special-case) -> body returned.
    Distinguishes 204==204 from the 203/205 mutants."""
    c = _authed()
    _seq_session(c, [_FakeResp(203, json_body={"ok": 1})])
    assert c.request("GET", "/x") == {"ok": 1}


def test_status_200_returns_json_body() -> None:
    c = _authed()
    _seq_session(c, [_FakeResp(200, json_body={"id": "001"})])
    assert c.request("GET", "/x") == {"id": "001"}


def test_status_299_is_success_300_is_error() -> None:
    """Boundary pins for `200 <= status < 300`."""
    c = _authed()
    _seq_session(c, [_FakeResp(299, json_body={"edge": True})])
    assert c.request("GET", "/x") == {"edge": True}
    c2 = _authed()
    _seq_session(c2, [_FakeResp(300, text="moved")])
    with pytest.raises(ConnectorError):
        c2.request("GET", "/x")


# ---------------------------------------------------------------------------
# _raw_error_detail(): list/dict body navigation
# ---------------------------------------------------------------------------

def test_raw_error_detail_takes_FIRST_list_message() -> None:
    """Salesforce returns a LIST of errors; the FIRST message is surfaced.
    Kills body[0]->body[-1]: a multi-element list with distinct messages
    must yield the first."""
    c = _authed()
    body = [{"message": "first-err"}, {"message": "second-err"}]
    assert c._raw_error_detail(body, _FakeResp(400)) == "first-err"


def test_raw_error_detail_dict_message() -> None:
    """Kills `isinstance(body, dict)`->`not isinstance`: a dict body must use
    its 'message' key."""
    c = _authed()
    assert c._raw_error_detail({"message": "dict-err"}, _FakeResp(400)) == "dict-err"


# ---------------------------------------------------------------------------
# _composite_upsert_all / _composite_upsert: batch indexing, tallies, progress
# (COMPOSITE_BATCH_SIZE=25; 30 rows -> 2 batches of 25 + 5)
# ---------------------------------------------------------------------------

def _ok(created: bool, rid: str = "001x") -> dict:
    return {"success": True, "id": rid, "created": created}


def _fail(msg: str = "bad") -> dict:
    return {"success": False, "errors": [{"message": msg, "statusCode": "X", "fields": []}]}


def test_composite_multibatch_counts_global_indices_and_progress() -> None:
    """A 30-row upsert runs two composite batches (25 + 5). Pins:
    - per-batch base_index = batch_idx * COMPOSITE_BATCH_SIZE (error record_index
      of batch-2 failures must be the GLOBAL 28/29, not local 3/4);
    - success/failure tallies aggregated across batches;
    - created vs updated routing;
    - progress_callback processed = min((batch_idx+1)*25, total) -> (25, 30)."""
    c = _authed()
    df = pd.DataFrame([{"Ext__c": f"E{i}", "Name": f"N{i}"} for i in range(30)])
    batch1 = [_ok(created=True, rid=f"c{i}") for i in range(25)]
    batch2 = [_ok(created=False, rid="u0"), _ok(created=False, rid="u1"),
              _ok(created=False, rid="u2"), _fail("err-a"), _fail("err-b")]
    _seq_session(c, [_FakeResp(200, json_body=batch1), _FakeResp(200, json_body=batch2)])
    progress: list[tuple] = []
    res = c.upsert_records(
        "Account", df, match_field="Ext__c",
        progress_callback=lambda status, p, t: progress.append((status, p, t)),
    )
    assert res.success_count == 28
    assert res.failure_count == 2
    assert len(res.created_ids) == 25
    assert len(res.updated_ids) == 3
    assert sorted(e.record_index for e in res.errors) == [28, 29]
    assert progress == [("processing", 25, 30), ("processing", 30, 30)]


def test_composite_midrun_failure_marks_unsent_rows_failed_contiguously() -> None:
    """If batch 2 aborts (ConnectorError), the 25 written rows are kept and the
    5 unsent rows are returned as failures with CONTIGUOUS global record_index
    25..29. Pins base `index = batch_idx*25`, `index += 1`, the `total_failure
    += 1` tally and the `batches[batch_idx:]` unsent slice."""
    c = _authed(retry_attempts=1)
    df = pd.DataFrame([{"Ext__c": f"E{i}", "Name": f"N{i}"} for i in range(30)])
    batch1 = [_ok(created=True, rid=f"c{i}") for i in range(25)]
    # batch 2 -> HTTP 500 with retry_attempts=1 -> request() raises ConnectorError
    _seq_session(c, [_FakeResp(200, json_body=batch1), _FakeResp(500, text="down")])
    res = c.upsert_records("Account", df, match_field="Ext__c")
    assert res.success_count == 25
    assert res.failure_count == 5
    assert [e.record_index for e in res.errors] == [25, 26, 27, 28, 29]
    assert all("batch not sent" in e.message for e in res.errors)


def test_composite_single_batch_base_index_is_zero() -> None:
    """A single sub-25 batch keeps base_index 0: a 3-row set with the middle
    row failing yields error record_index == 1 (0-based, batch_idx 0)."""
    c = _authed()
    df = pd.DataFrame([{"Ext__c": f"E{i}"} for i in range(3)])
    body = [_ok(created=True, rid="a"), _fail("mid"), _ok(created=True, rid="b")]
    _seq_session(c, [_FakeResp(200, json_body=body)])
    res = c.upsert_records("Account", df, match_field="Ext__c")
    assert res.success_count == 2
    assert res.failure_count == 1
    assert [e.record_index for e in res.errors] == [1]


def test_upsert_empty_dataframe_returns_zero_result() -> None:
    c = _authed()
    res = c.upsert_records("Account", pd.DataFrame(), match_field="Ext__c")
    assert res.success_count == 0 and res.failure_count == 0


# ---------------------------------------------------------------------------
# Batch 3: remaining WRONG-RESULT arithmetic/logic (Hub bucket: kill, don't park)
# ---------------------------------------------------------------------------

def _fail_no_errors() -> dict:
    """A composite failure result carrying NO error details (exercises the
    `if not err_list` fallback branch of _composite_upsert, L1346)."""
    return {"success": False, "errors": []}


def test_composite_failure_without_error_details_uses_global_index() -> None:
    """A failed composite row with an EMPTY errors list still records the
    correct GLOBAL record_index and the sentinel message. Kills the L1346
    fallback `record_index = base_index + i` arithmetic (untested branch:
    every other composite test supplies an errors list and hits L1339)."""
    c = _authed()
    df = pd.DataFrame([{"Ext__c": f"E{i}"} for i in range(27)])  # 2 batches: 25 + 2
    batch1 = [_ok(created=True, rid=f"c{i}") for i in range(25)]
    batch2 = [_ok(created=True, rid="z"), _fail_no_errors()]      # i=1 in batch2 fails, no details
    _seq_session(c, [_FakeResp(200, json_body=batch1), _FakeResp(200, json_body=batch2)])
    res = c.upsert_records("Account", df, match_field="Ext__c")
    assert res.failure_count == 1
    assert [e.record_index for e in res.errors] == [26]            # base_index 25 + i 1
    assert res.errors[0].message == "Record failed without error details"


def test_to_crm_contacts_metadata_excludes_known_fields() -> None:
    """metadata must be ONLY the non-standard columns (set difference), never
    the known Contact fields. Kills `set(r.keys()) - {known}` -> `|`/`&` (which
    would leak a present known field such as Email into metadata)."""
    df = pd.DataFrame([{
        "Id": "003x", "Email": "a@b.com", "FirstName": "Ann", "Custom__c": "xyz",
    }])
    contact = _authed().to_crm_contacts(df)[0]
    assert contact.metadata == {"Custom__c": "xyz"}
    assert "Email" not in contact.metadata
    assert "FirstName" not in contact.metadata


def test_to_crm_accounts_metadata_excludes_known_fields() -> None:
    df = pd.DataFrame([{"Id": "001x", "Name": "Acme", "Region__c": "West"}])
    acct = _authed().to_crm_accounts(df)[0]
    assert acct.metadata == {"Region__c": "West"}
    assert "Name" not in acct.metadata


def test_soql_literal_bool_renders_true_false_not_inverted() -> None:
    """Kills the `'true' if value else 'false'` -> `if not value` inversion."""
    from siege_utilities.connectors.salesforce import _soql_literal
    assert _soql_literal(True) == "true"
    assert _soql_literal(False) == "false"


def test_where_eq_bool_renders_correct_literal() -> None:
    """where(eq=True/False) must render the matching bool literal (exercises
    the eq path's _soql_literal and the _soql_condition bool branch)."""
    from siege_utilities.connectors.salesforce import SOQLQuery
    q_true = SOQLQuery().select("Id").from_("Account").where("IsActive", eq=True).build()
    q_false = SOQLQuery().select("Id").from_("Account").where("IsActive", eq=False).build()
    assert "IsActive = true" in q_true
    assert "IsActive = false" in q_false
