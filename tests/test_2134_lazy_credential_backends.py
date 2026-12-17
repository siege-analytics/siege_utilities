"""Regression tests for #2134.

CredentialManager must not run the 1Password/keychain CLIs at construction,
nor during a lookup that is satisfied by (or restricted to) env/file backends.
External backends are detected lazily, and an environment opt-out disables
their probing and use everywhere.
"""

import subprocess
from unittest.mock import Mock

import pytest

from siege_utilities.config import credential_manager as cm


@pytest.fixture
def forbid_cli(monkeypatch):
    """Fail the test if any subprocess (the op/security CLI) is spawned."""
    run = Mock(side_effect=AssertionError("unexpected subprocess (op/security) call"))
    monkeypatch.setattr(cm.subprocess, "run", run)
    return run


def test_construction_runs_no_subprocess(forbid_cli):
    # Default detect_backends=True must NOT probe external backends here.
    cm.CredentialManager(include_default_paths=False)
    forbid_cli.assert_not_called()


def test_env_only_lookup_runs_no_subprocess(forbid_cli, monkeypatch):
    # Default priority is ['env', '1password', 'files', 'keychain', 'prompt'].
    # A credential present in the environment is returned by 'env' before any
    # external backend is probed.
    monkeypatch.setenv("GOOGLE_ANALYTICS_PASSWORD", "sekret")
    mgr = cm.CredentialManager(include_default_paths=False)
    assert mgr.get_credential("google-analytics", "api", "password") == "sekret"
    forbid_cli.assert_not_called()


def test_external_backend_is_detected_lazily_on_access(monkeypatch):
    # With detect_backends=True, reading the external backend triggers exactly
    # one probe (lazily), and reflects its result.
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "account1\n", "")

    monkeypatch.setattr(cm.subprocess, "run", Mock(side_effect=fake_run))
    monkeypatch.setattr(cm.os.path, "exists", lambda p: False)  # no keychain

    mgr = cm.CredentialManager(include_default_paths=False)
    assert calls == []  # construction probed nothing
    assert mgr.available_backends["1password"] is True
    assert calls == [["op", "account", "list"]]  # probed exactly once, on access


def test_opt_out_disables_probing_and_use_on_every_path(forbid_cli, monkeypatch):
    monkeypatch.setenv(cm.DISABLE_EXTERNAL_BACKENDS_ENV, "1")
    # os.path.exists would otherwise gate keychain; leave it, the opt-out wins.
    mgr = cm.CredentialManager(include_default_paths=False)

    # Availability reads report False and never probe.
    assert mgr.available_backends["1password"] is False
    assert mgr.available_backends["keychain"] is False

    # A full-miss lookup that would otherwise reach 1Password/keychain still
    # spawns no CLI (prompt backend is disabled so the miss is clean).
    mgr.backend_priority = ["env", "1password", "keychain"]
    with pytest.raises(cm.CredentialNotFoundError):
        mgr.get_credential("nonexistent-service", "user", "password")
    forbid_cli.assert_not_called()


def test_detect_backends_false_still_no_probe(forbid_cli):
    mgr = cm.CredentialManager(detect_backends=False, include_default_paths=False)
    assert mgr.available_backends["1password"] is False
    assert mgr.available_backends["keychain"] is False
    forbid_cli.assert_not_called()


def test_explicit_override_is_honoured_without_probing(forbid_cli):
    # Forcing a backend on/off records the value directly and suppresses the
    # lazy probe (callers and tests can still control availability).
    mgr = cm.CredentialManager(include_default_paths=False)
    mgr.available_backends.update(keychain=True, **{"1password": True})
    assert mgr.available_backends["1password"] is True
    assert mgr.available_backends["keychain"] is True
    forbid_cli.assert_not_called()
