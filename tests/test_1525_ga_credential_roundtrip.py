"""Regression tests for #1525 — GA credential store/get round-trip.

On v4.0.0 (and still on develop before this fix) the Google Analytics store
helpers wrote 1Password items under one title and the getters looked them up
under another:

* ``store_ga_service_account_from_file`` writes "Google Analytics Service
  Account"; ``get_ga_service_account_credentials`` looked up the *service name*
  "google-analytics-sa", which no store helper ever creates.
* ``store_ga_credentials_from_file`` wrote "Google Analytics API - Multi-Client
  Reporter" and ``store_google_analytics_credentials`` verified via
  ``get_credential('google-analytics', ...)`` — a different title — so a
  successful store failed verification, returned False, kept the source file,
  and each retry created another duplicate item.

These tests drive the real helpers against a stateful fake ``op`` CLI (an
in-memory 1Password keyed by item title). They fail on the unfixed code and
pass after the title constants + exact-item read-back fix.
"""

from __future__ import annotations

import json
import shlex
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import siege_utilities.config.credential_manager as cm


class FakeOnePassword:
    """Minimal stateful `op` CLI: item create + item get, keyed by title."""

    def __init__(self):
        self.items: dict[str, dict[str, str]] = {}
        self.create_calls = 0

    def run(self, argv, input=None, capture_output=False, text=True,
            timeout=None, check=False):
        if not argv or argv[0] != "op":
            # Any non-op probe (e.g. `security` for Keychain) is "unavailable".
            return SimpleNamespace(returncode=1, stdout="", stderr="not found")

        if argv[1:3] == ["account", "list"]:
            return SimpleNamespace(returncode=0, stdout="account1\n", stderr="")

        if argv[1:3] == ["item", "create"]:
            title = next(a.split("=", 1)[1] for a in argv if a.startswith("--title="))
            payload = json.loads(input)
            fields = {f["label"]: f["value"] for f in payload["fields"]}
            self.items[title] = fields
            self.create_calls += 1
            return SimpleNamespace(returncode=0, stdout="created\n", stderr="")

        if argv[1:3] == ["item", "get"]:
            title = argv[3]
            field = next(a.split("=", 1)[1] for a in argv if a.startswith("--field="))
            fields = self.items.get(title)
            if fields is None or field not in fields:
                return SimpleNamespace(returncode=1, stdout="",
                                       stderr=f"item {title!r} not found")
            return SimpleNamespace(returncode=0, stdout=fields[field] + "\n", stderr="")

        return SimpleNamespace(returncode=1, stdout="", stderr=f"unhandled: {shlex.join(argv)}")


@pytest.fixture
def fake_op():
    op = FakeOnePassword()

    def runner(argv, **kwargs):
        return op.run(argv, **kwargs)

    with patch.object(cm.subprocess, "run", side_effect=runner):
        yield op


def _write_oauth_file(tmp_path):
    p = tmp_path / "client_secret.json"
    p.write_text(json.dumps({
        "installed": {
            "client_id": "cid-123.apps.googleusercontent.com",
            "client_secret": "secret-xyz",
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    }))
    return p


def _write_sa_file(tmp_path):
    p = tmp_path / "sa.json"
    p.write_text(json.dumps({
        "type": "service_account",
        "project_id": "proj-1",
        "private_key_id": "pkid-1",
        "private_key": "-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----\n",
        "client_email": "svc@proj-1.iam.gserviceaccount.com",
    }))
    return p


class TestServiceAccountRoundTrip:
    def test_store_then_get_returns_stored_fields(self, fake_op, tmp_path):
        src = _write_sa_file(tmp_path)
        assert cm.store_ga_service_account_from_file(str(src)) is True
        creds = cm.get_ga_service_account_credentials()
        assert creds["client_email"] == "svc@proj-1.iam.gserviceaccount.com"
        assert creds["project_id"] == "proj-1"
        assert creds["private_key_id"] == "pkid-1"
        assert creds["private_key"].startswith("-----BEGIN PRIVATE KEY-----")
        assert creds["type"] == "service_account"


class TestOAuthRoundTrip:
    def test_store_from_file_returns_true_with_default_args(self, fake_op, tmp_path):
        src = _write_oauth_file(tmp_path)
        # delete_file defaults True; success must be reported so the file is
        # removed and the caller is not invited to retry into a duplicate.
        assert cm.store_ga_credentials_from_file(str(src)) is True
        assert not src.exists()
        assert fake_op.create_calls == 1

    def test_no_duplicate_on_second_run_after_success(self, fake_op, tmp_path):
        src = _write_oauth_file(tmp_path)
        assert cm.store_ga_credentials_from_file(str(src)) is True
        # The file is gone, so a reasonable caller does not retry — but even a
        # fresh file goes to the SAME title, not a second "... - Multi-Client
        # Reporter" duplicate.
        src2 = _write_oauth_file(tmp_path)
        cm.store_ga_credentials_from_file(str(src2))
        assert set(fake_op.items) == {cm.GA_OAUTH_ITEM_TITLE}

    def test_get_credentials_reads_back_what_store_wrote(self, fake_op, tmp_path):
        src = _write_oauth_file(tmp_path)
        assert cm.store_ga_credentials_from_file(str(src)) is True
        client_id, client_secret = cm.get_ga_credentials()
        assert client_id == "cid-123.apps.googleusercontent.com"
        assert client_secret == "secret-xyz"


class TestTitleConstantsShared:
    def test_store_and_get_defaults_match(self):
        import inspect
        sa_store = inspect.signature(cm.store_ga_service_account_from_file)
        sa_get = inspect.signature(cm.get_ga_service_account_credentials)
        assert sa_store.parameters["item_title"].default == cm.GA_SERVICE_ACCOUNT_ITEM_TITLE
        assert sa_get.parameters["item_title"].default == cm.GA_SERVICE_ACCOUNT_ITEM_TITLE
        oauth_store = inspect.signature(cm.store_ga_credentials_from_file)
        assert oauth_store.parameters["item_title"].default == cm.GA_OAUTH_ITEM_TITLE
