"""#2014: GoogleWorkspaceClient.from_account refuses a deactivated OAuth integration.

A deactivated (``is_active=False``) integration must be rejected with a named
error before any OAuth flow starts. Token EXPIRY is not the gate: an active
integration with an expired token must still reach the refresh flow.
"""
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import SecretStr

from siege_utilities.analytics.google_workspace import GoogleWorkspaceClient
from siege_utilities.config.models.google_account import (
    GoogleAccount,
    GoogleAccountType,
)
from siege_utilities.config.models.oauth_integration import (
    OAuthIntegration,
    OAuthProvider,
)
from siege_utilities.config.models.person import Person


def _integration(*, is_active: bool, expired: bool) -> OAuthIntegration:
    expires_at = datetime.now(timezone.utc) + timedelta(
        days=-1 if expired else 1
    )
    return OAuthIntegration(
        name="goog-workspace",
        provider=OAuthProvider.GOOGLE,
        service="workspace",
        client_id="client-id-1234567890",
        client_secret=SecretStr("client-secret-1234567890"),
        redirect_uri="https://app.example/callback",
        is_active=is_active,
        access_token=SecretStr("access-token-1234567890"),
        expires_at=expires_at,
    )


def _account() -> GoogleAccount:
    return GoogleAccount(
        google_account_id="ga-2014",
        email="user@example.com",
        display_name="User",
        account_type=GoogleAccountType.OAUTH,
        oauth_integration_name="goog-workspace",
        token_file=None,
    )


def _person(integration: OAuthIntegration) -> Person:
    return Person(
        person_id="p-2014", name="User", email="user@example.com",
        oauth_integrations=[integration],
    )


def test_deactivated_integration_refused_before_oauth_flow(monkeypatch):
    calls = []
    monkeypatch.setattr(
        GoogleWorkspaceClient, "from_oauth",
        classmethod(lambda cls, **kwargs: calls.append(kwargs) or "CLIENT"),
    )
    person = _person(_integration(is_active=False, expired=False))
    with pytest.raises(ValueError, match="deactivated"):
        GoogleWorkspaceClient.from_account(_account(), person=person)
    assert calls == [], "no OAuth flow should start for a deactivated integration"


def test_active_integration_with_expired_token_reaches_refresh_flow(monkeypatch):
    calls = []
    monkeypatch.setattr(
        GoogleWorkspaceClient, "from_oauth",
        classmethod(lambda cls, **kwargs: calls.append(kwargs) or "CLIENT"),
    )
    # Active but token expired: the gate must NOT block; from_oauth (which
    # performs the refresh) must be reached.
    person = _person(_integration(is_active=True, expired=True))
    result = GoogleWorkspaceClient.from_account(_account(), person=person)
    assert result == "CLIENT"
    assert len(calls) == 1
    assert calls[0]["client_id"] == "client-id-1234567890"
