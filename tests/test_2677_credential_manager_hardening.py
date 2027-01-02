"""Mutation-hardening tests for config/credential_manager.py (#2677, part of #2655).

Priority (task security focus): secret redaction (`_redact`), secret retrieval
(`_get_from_1password`, `_get_from_keychain`, the `get_field` private-key
transform), and the backend-selection logic in `get_credential`. External-CLI
paths are exercised by forcing the backend available and mocking
``subprocess.run`` (the pattern the existing suite uses), so no live `op`/
`security` binary is required.
"""

import json
import os
import subprocess
from unittest.mock import patch, MagicMock

import pytest

from siege_utilities.config import credential_manager as cm
from siege_utilities.config.credential_manager import (
    CredentialManager, CredentialNotFoundError, _redact, _op_edit_refusal_reason,
    _get_default_manager, get_google_service_account_from_1password,
    get_google_oauth_from_1password,
)


def mgr(**kw):
    base = dict(detect_backends=False, include_default_paths=False, create_default_paths=False)
    base.update(kw)
    return CredentialManager(**base)


# ---------------------------------------------------------------------------
# _redact — truncation boundary (max_len default + > vs >=)
# ---------------------------------------------------------------------------

# Use short space-separated runs so the token-redaction regex (32+ char runs)
# does NOT fire — these pin the TRUNCATION boundary in isolation.
def test_redact_no_truncation_at_exactly_max_len():
    # exactly 300 non-secret chars: '>' keeps it; '>=' (mutant) would truncate.
    s = "a " * 150          # 300 chars, no run >= 32 chars
    assert len(s) == 300
    out = _redact(s)
    assert out == s
    assert "truncated" not in out


def test_redact_truncates_above_max_len():
    out = _redact("a " * 150 + "a")   # 301 chars
    assert out.endswith("...[truncated]")
    assert len(out) == 300 + len("...[truncated]")


def test_redact_custom_max_len_boundary():
    s50 = "a " * 25                    # 50 chars
    assert _redact(s50, max_len=50) == s50
    assert _redact(s50 + "a", max_len=50).endswith("...[truncated]")


def test_redact_masks_token_like_value():
    out = _redact("Authorization: Bearer " + "A1b2C3d4" * 6)
    assert "[REDACTED]" in out


# ---------------------------------------------------------------------------
# _op_edit_refusal_reason — empty id must be refused (kills or->and on L198)
# ---------------------------------------------------------------------------

def _safe_item(**over):
    item = {"category": "API_CREDENTIAL", "id": "abc", "fields": []}
    item.update(over)
    return item


def test_op_refusal_safe_item_ok():
    assert _op_edit_refusal_reason(_safe_item()) is None


def test_op_refusal_empty_id():
    assert _op_edit_refusal_reason(_safe_item(id="")) is not None


def test_op_refusal_missing_id():
    item = {"category": "API_CREDENTIAL", "fields": []}
    assert _op_edit_refusal_reason(item) is not None


def test_op_refusal_login_category():
    assert _op_edit_refusal_reason(_safe_item(category="LOGIN")) is not None


# ---------------------------------------------------------------------------
# _get_default_manager — vault default + key composition
# ---------------------------------------------------------------------------

def test_default_manager_vault_defaults_to_private():
    cm._default_managers.clear()
    m = _get_default_manager(vault=None, account=None)
    assert m.default_vault == "Private"   # kills `vault or "Private"` -> `and`


def test_default_manager_uses_given_vault_and_account():
    cm._default_managers.clear()
    m = _get_default_manager(vault="Team", account="acct")
    assert m.default_vault == "Team"      # kills key[0]->key[1]/key[-1]
    assert m.default_account == "acct"


# ---------------------------------------------------------------------------
# _extract_from_file — json vs text + service->scalar password branch
# ---------------------------------------------------------------------------

def test_extract_from_json_direct_field(tmp_path):
    f = tmp_path / "github_password.json"
    f.write_text(json.dumps({"password": "pw-123"}))
    assert mgr()._extract_from_file(f, "github", "password") == "pw-123"


def test_extract_from_text_file(tmp_path):
    f = tmp_path / "github_password.txt"
    f.write_text("  plain-token\n")
    assert mgr()._extract_from_file(f, "github", "password") == "plain-token"


def test_extract_service_scalar_password(tmp_path):
    # service maps to a scalar; only field=='password' returns it, else None.
    f = tmp_path / "svc.json"
    f.write_text(json.dumps({"github": "scalar-secret"}))
    assert mgr()._extract_from_file(f, "github", "password") == "scalar-secret"
    assert mgr()._extract_from_file(f, "github", "client_id") is None


# ---------------------------------------------------------------------------
# _setup_credential_paths / __init__ defaults
# ---------------------------------------------------------------------------

def test_default_paths_included_and_created(tmp_path, monkeypatch):
    monkeypatch.setattr(cm.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.chdir(tmp_path)
    m = CredentialManager(detect_backends=False, include_default_paths=True, create_default_paths=True)
    assert any(p.name == "credentials" for p in m.credential_paths)
    assert (tmp_path / ".siege_utilities" / "credentials").exists()


def test_no_default_paths_when_disabled(tmp_path):
    m = CredentialManager(detect_backends=False, include_default_paths=False)
    assert m.credential_paths == []


# ---------------------------------------------------------------------------
# get_credential — backend dispatch, skip-unavailable, continue, miss-raises
# ---------------------------------------------------------------------------

def test_get_credential_from_env(monkeypatch):
    monkeypatch.setenv("GITHUB_PASSWORD", "env-pw")
    m = mgr(backend_priority=["env"])
    assert m.get_credential("github", "u", "password") == "env-pw"


def test_get_credential_from_files(tmp_path):
    (tmp_path / "github").mkdir()
    (tmp_path / "github" / "password.txt").write_text("file-pw")
    m = CredentialManager(backend_priority=["files"], detect_backends=False,
                          include_default_paths=False, credential_paths=[tmp_path])
    assert m.get_credential("github", "u", "password") == "file-pw"


def test_get_credential_tries_next_backend_then_raises(monkeypatch):
    # env has nothing; files has nothing -> CredentialNotFoundError with both attempts.
    monkeypatch.delenv("GITHUB_PASSWORD", raising=False)
    m = mgr(backend_priority=["env", "files"])
    with pytest.raises(CredentialNotFoundError) as ei:
        m.get_credential("github", "u", "password")
    backends = [b for b, _ in ei.value.attempts]
    assert backends == ["env", "files"]   # kills continue->break (both tried)


def test_get_credential_skips_unavailable_backend():
    m = mgr(backend_priority=["1password", "env"])
    m.available_backends["1password"] = False
    m.available_backends["env"] = False
    with pytest.raises(CredentialNotFoundError) as ei:
        m.get_credential("svc", "u", "password")
    outcomes = dict(ei.value.attempts)
    assert "not available" in outcomes["1password"]


# ---------------------------------------------------------------------------
# CredentialNotFoundError message (attempts vs none)
# ---------------------------------------------------------------------------

def test_credential_not_found_lists_attempts():
    e = CredentialNotFoundError("svc", "password", [("env", "no credential found")])
    assert "env" in str(e) and "no credential found" in str(e)


def test_credential_not_found_no_backends():
    e = CredentialNotFoundError("svc", "password", [])
    assert "no backends configured" in str(e)


# ---------------------------------------------------------------------------
# _get_from_1password — success strips, nonzero raises (secret retrieval)
# ---------------------------------------------------------------------------

def test_get_from_1password_success_returns_value():
    m = mgr()
    with patch.object(cm.subprocess, "run",
                      return_value=MagicMock(returncode=0, stdout="  secret-val \n", stderr="")):
        assert m._get_from_1password("item", "password") == "secret-val"


def test_get_from_1password_nonzero_raises():
    m = mgr()
    with patch.object(cm.subprocess, "run",
                      return_value=MagicMock(returncode=1, stdout="", stderr="boom")):
        with pytest.raises(RuntimeError):
            m._get_from_1password("item", "password")


# ---------------------------------------------------------------------------
# _get_from_keychain — exit 0 / 44 / other (secret retrieval)
# ---------------------------------------------------------------------------

def test_get_from_keychain_success():
    m = mgr()
    with patch.object(cm.subprocess, "run",
                      return_value=MagicMock(returncode=0, stdout="kc-secret\n", stderr="")):
        assert m._get_from_keychain("svc", "user", "password") == "kc-secret"


def test_get_from_keychain_not_found_returns_none():
    m = mgr()
    with patch.object(cm.subprocess, "run",
                      return_value=MagicMock(returncode=44, stdout="", stderr="")):
        assert m._get_from_keychain("svc", "user", "password") is None


def test_get_from_keychain_other_error_raises():
    m = mgr()
    with patch.object(cm.subprocess, "run",
                      return_value=MagicMock(returncode=1, stdout="", stderr="err")):
        with pytest.raises(RuntimeError):
            m._get_from_keychain("svc", "user", "password")


def test_get_from_keychain_non_password_field_returns_none():
    m = mgr()
    # must NOT touch the keychain for non-password fields
    with patch.object(cm.subprocess, "run", side_effect=AssertionError("should not run")):
        assert m._get_from_keychain("svc", "user", "client_id") is None


# ---------------------------------------------------------------------------
# get_field private-key transform (kills L1475 == 'private_key' branch)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# wave-2: pin subprocess call kwargs + dispatch/extract edges (security set)
# ---------------------------------------------------------------------------

def test_get_from_1password_subprocess_kwargs_pinned():
    # kills L621 capture_output/text True->False + timeout 60->59/61 (a MagicMock
    # ignores kwargs, so only asserting the CALL shape catches these).
    m = mgr()
    with patch.object(cm.subprocess, "run",
                      return_value=MagicMock(returncode=0, stdout="v\n", stderr="")) as run:
        m._get_from_1password("item", "password")
    kw = run.call_args.kwargs
    assert kw["capture_output"] is True and kw["text"] is True and kw["timeout"] == 60


def test_get_from_1password_nonzero_error_redacts_and_caps_stderr():
    # L627: the error message redacts + truncates stderr at max_len=200; a long
    # secret-ish stderr must be masked/capped, not echoed whole.
    m = mgr()
    leak = "tok_" + "A1b2C3d4" * 40  # long token-like, >200 chars
    with patch.object(cm.subprocess, "run",
                      return_value=MagicMock(returncode=1, stdout="", stderr=leak)):
        with pytest.raises(RuntimeError) as ei:
            m._get_from_1password("item", "password")
    assert leak not in str(ei.value)


def test_get_from_keychain_subprocess_kwargs_pinned():
    # kills L651 capture_output/text True->False + timeout 60->59/61.
    m = mgr()
    with patch.object(cm.subprocess, "run",
                      return_value=MagicMock(returncode=0, stdout="s\n", stderr="")) as run:
        m._get_from_keychain("svc", "user", "password")
    kw = run.call_args.kwargs
    assert kw["capture_output"] is True and kw["text"] is True and kw["timeout"] == 60


def test_get_from_keychain_error_includes_stderr():
    # kills L660 or->and: the error must surface stderr (not stdout) when present.
    m = mgr()
    with patch.object(cm.subprocess, "run",
                      return_value=MagicMock(returncode=1, stdout="OUT", stderr="ERRTEXT")):
        with pytest.raises(RuntimeError) as ei:
            m._get_from_keychain("svc", "user", "password")
    assert "ERRTEXT" in str(ei.value)


def test_get_from_keychain_unknown_error_code_raises():
    # kills L655 `returncode == 44` -> `>= 44`: an UNKNOWN keychain error (>44) must
    # RAISE (not return None), else the caller silently falls through to a
    # less-trusted backend (SU-1). exit 44 = genuine not-found (None); 45 = error.
    m = mgr()
    with patch.object(cm.subprocess, "run",
                      return_value=MagicMock(returncode=45, stdout="", stderr="boom")):
        with pytest.raises(RuntimeError):
            m._get_from_keychain("svc", "user", "password")


def test_ga_credentials_require_BOTH_fields_from_1password():
    # kills L1033 `client_id and client_secret` -> `or`: a partial result (client_id
    # present, client_secret empty) must NOT be returned as a credential pair.
    m = mgr()
    with patch.object(m, "_get_from_1password", side_effect=lambda item, field, **kw: "cid" if field == "client_id" else ""):
        # with only client_id, the 1P shortcut must NOT fire; falls through to
        # get_credential which (no backends in test env) raises CredentialNotFoundError.
        with pytest.raises(CredentialNotFoundError):
            m.get_google_analytics_credentials("Item Title")


def test_extract_from_file_csv_read_as_text(tmp_path):
    # kills L542 suffix == '.json' -> '<=' (a '.csv' must be read as TEXT, not json-parsed).
    f = tmp_path / "github_password.csv"
    f.write_text("plain-csv-token")
    assert mgr()._extract_from_file(f, "github", "password") == "plain-csv-token"


def test_extract_service_scalar_nonpassword_field_is_none(tmp_path):
    # kills L556 field == 'password' -> '>='/'is' (field 'token' must NOT return the scalar).
    f = tmp_path / "svc.json"
    f.write_text(json.dumps({"github": "scalar-secret"}))
    assert mgr()._extract_from_file(f, "github", "token") is None


def test_get_from_files_scans_past_missing_path(tmp_path):
    # kills L528 continue->break: a missing first search path must not stop the scan.
    missing = tmp_path / "nope"
    real = tmp_path / "real"
    (real / "github").mkdir(parents=True)
    (real / "github" / "password.txt").write_text("found-pw")
    m = CredentialManager(backend_priority=["files"], detect_backends=False,
                          include_default_paths=False, credential_paths=[missing, real])
    assert m.get_credential("github", "u", "password") == "found-pw"


def test_get_credential_unknown_backend_not_attempted_as_available():
    # kills L480 get(backend, False) -> get(backend, True): an unknown backend name
    # must be treated as UNavailable, not silently dispatched.
    m = mgr(backend_priority=["bogus"])
    with pytest.raises(CredentialNotFoundError) as ei:
        m.get_credential("svc", "u", "password")
    reason = dict(ei.value.attempts)["bogus"]
    assert "not available" in reason


def test_get_credential_unknown_then_real_backend_both_tried():
    # kills L496 continue->break on the unknown-backend path (scan must continue).
    monkey = mgr(backend_priority=["bogus", "env"])
    monkey.available_backends["bogus"] = True   # force "available" so it reaches dispatch->unknown
    import os as _os
    _os.environ.pop("SVC_PASSWORD", None)
    with pytest.raises(CredentialNotFoundError) as ei:
        monkey.get_credential("svc", "u", "password")
    backends = [b for b, _ in ei.value.attempts]
    assert "bogus" in backends and "env" in backends


def test_service_account_private_key_transformed_only_for_private_key():
    # project_id returned verbatim; private_key gets quote-strip + \n unescape.
    def fake_run(cmd, **kw):
        field = next(a.split("=", 1)[1] for a in cmd if a.startswith("--field="))
        # client_id (< 'private_key') and private_key_id (> 'private_key') carry
        # quote/newline content so that an Eq->LtE/GtE mutant (which would widen the
        # transform to neighbouring fields) is caught: ONLY private_key is transformed.
        values = {
            "project_id": "proj-1",
            "private_key_id": '"kid\\nX"',
            "private_key": '"-----BEGIN-----\\nABC\\n-----END-----"',
            "client_email": "sa@proj.iam",
            "client_id": '"cid\\nY"',
        }
        return MagicMock(returncode=0, stdout=values[field] + "\n", stderr="")

    with patch.object(cm.subprocess, "run", side_effect=fake_run) as run:
        sa = get_google_service_account_from_1password("Item Title")
    # kills get_field L1472 kwargs: secret retrieval must capture text output and
    # check=True (a nonzero `op` must raise, not yield an empty secret).
    kw = run.call_args.kwargs
    assert kw["capture_output"] is True and kw["text"] is True and kw["check"] is True and kw["timeout"] == 60
    assert sa["project_id"] == "proj-1"                       # not transformed
    assert sa["private_key"] == "-----BEGIN-----\nABC\n-----END-----"  # quotes + \n handled
    assert "\\n" not in sa["private_key"]
    # neighbouring fields must stay VERBATIM (kills field_name == 'private_key' -> <= / >=)
    assert sa["client_id"] == '"cid\\nY"'
    assert sa["private_key_id"] == '"kid\\nX"'


def test_oauth_get_field_returns_none_on_nonzero_exit():
    # get_google_oauth_from_1password.get_field: `if returncode == 0: return stdout`
    # else None; kills L1532 '== 0' -> '>= 0' (which would return stdout on failure,
    # making the missing-field guard think the field is present).
    with patch.object(cm.subprocess, "run",
                      return_value=MagicMock(returncode=1, stdout="LEAKED", stderr="x")):
        with pytest.raises(ValueError):   # missing client_id/client_secret
            get_google_oauth_from_1password("Item Title")
