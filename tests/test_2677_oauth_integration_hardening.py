"""Mutation-hardening tests for config/models/oauth_integration.py (#2677, #2655).

Priority: the authorization-URL builder (scope + CSRF `state` + provider base
URL) and the token-refresh timing logic are security-relevant — a mutant that
drops the `state` param, widens a scope, or inverts a refresh guard must die.
Also pins field size caps, refresh_threshold bounds, and the info accessors.
"""

import pytest
import pydantic

pytestmark = pytest.mark.config

from siege_utilities.config.models.oauth_integration import (
    OAuthIntegration, OAuthProvider, OAuthScope,
)


def make_oauth(**kw) -> OAuthIntegration:
    base = dict(
        name="gcp-oauth", provider=OAuthProvider.GOOGLE, service="analytics",
        client_id="client-id-123456", client_secret="client-secret-123456",
        redirect_uri="https://example.com/callback",
    )
    base.update(kw)
    return OAuthIntegration(**base)


# ---------------------------------------------------------------------------
# authorization URL — scope, state (CSRF), provider base URL
# ---------------------------------------------------------------------------

def test_auth_url_google_base_and_fixed_params():
    url = make_oauth().get_authorization_url()
    assert url.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    assert "client_id=client-id-123456" in url
    assert "redirect_uri=https://example.com/callback" in url
    assert "response_type=code" in url


def test_auth_url_uses_requested_scopes_not_default():
    # kills L253 AddNot: with scopes set, scope must reflect them, not fall to "read".
    url = make_oauth(scopes=[OAuthScope.WRITE, OAuthScope.ADMIN]).get_authorization_url()
    assert "scope=write admin" in url


def test_auth_url_defaults_scope_to_read_when_empty():
    url = make_oauth(scopes=[]).get_authorization_url()
    assert "scope=read" in url


def test_auth_url_includes_state_only_when_given():
    # kills L262 AddNot on the `if state` guard (CSRF token must appear iff provided).
    assert "state=xyz" in make_oauth().get_authorization_url(state="xyz")
    assert "state=" not in make_oauth().get_authorization_url()


def test_auth_url_microsoft_base():
    url = make_oauth(provider=OAuthProvider.MICROSOFT).get_authorization_url()
    assert url.startswith("https://login.microsoftonline.com/common/oauth2/v2.0/authorize?")


# ---------------------------------------------------------------------------
# token refresh logic
# ---------------------------------------------------------------------------

def test_needs_refresh_false_without_expiry():
    # kills L198 or->and and L199 False->True: no expiry => never needs refresh.
    assert make_oauth(expires_at=None).needs_refresh() is False


def test_needs_refresh_false_when_auto_refresh_off():
    from datetime import datetime, timezone, timedelta
    soon = datetime.now(timezone.utc) + timedelta(seconds=10)
    assert make_oauth(expires_at=soon, auto_refresh=False).needs_refresh() is False


def test_needs_refresh_true_when_within_threshold():
    # kills L202 +->- : token expiring within refresh_threshold needs refresh.
    from datetime import datetime, timezone, timedelta
    soon = datetime.now(timezone.utc) + timedelta(seconds=30)
    assert make_oauth(expires_at=soon, refresh_threshold=300, auto_refresh=True).needs_refresh() is True


def test_needs_refresh_false_when_far_from_expiry():
    from datetime import datetime, timezone, timedelta
    far = datetime.now(timezone.utc) + timedelta(hours=5)
    assert make_oauth(expires_at=far, refresh_threshold=300, auto_refresh=True).needs_refresh() is False


def test_needs_refresh_true_at_exact_threshold_instant(monkeypatch):
    # kills L202 '>=' -> '>' : at EXACTLY utc_now()+threshold == expires_at the
    # token must be considered due for refresh (inclusive boundary).
    from datetime import datetime, timezone, timedelta
    import siege_utilities.config.models.oauth_integration as oi
    fixed = datetime(2027, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(oi, "utc_now", lambda: fixed)
    thr = 300
    exp = fixed + timedelta(seconds=thr)   # utc_now()+lead == expires_at exactly
    assert make_oauth(expires_at=exp, refresh_threshold=thr, auto_refresh=True).needs_refresh() is True


# ---------------------------------------------------------------------------
# field size caps + refresh_threshold bounds (both boundary sides)
# ---------------------------------------------------------------------------

def test_name_min_one_char_accepted():
    # kills name min_length 1->2 (single valid char accepted).
    assert make_oauth(name="a").name == "a"


def test_service_min_one_char_accepted():
    # kills service min_length 1->2.
    assert make_oauth(service="a").service == "a"


def test_name_max_length_boundary():
    assert make_oauth(name="a" * 100).name == "a" * 100
    with pytest.raises(pydantic.ValidationError):
        make_oauth(name="a" * 101)


def test_service_max_length_boundary():
    assert make_oauth(service="a" * 50).service == "a" * 50
    with pytest.raises(pydantic.ValidationError):
        make_oauth(service="a" * 51)


def test_client_id_length_bounds():
    assert make_oauth(client_id="a" * 10).client_id == "a" * 10       # min accepted
    assert make_oauth(client_id="a" * 200).client_id == "a" * 200     # max accepted
    with pytest.raises(pydantic.ValidationError):
        make_oauth(client_id="a" * 201)                               # over max


def test_client_secret_length_bounds():
    assert make_oauth(client_secret="a" * 200).client_secret.get_secret_value() == "a" * 200
    with pytest.raises(pydantic.ValidationError):
        make_oauth(client_secret="a" * 201)


@pytest.mark.parametrize("field,maxlen", [("access_token", 2000), ("refresh_token", 2000)])
def test_token_max_length_boundary(field, maxlen):
    assert getattr(make_oauth(**{field: "a" * maxlen}), field).get_secret_value() == "a" * maxlen
    with pytest.raises(pydantic.ValidationError):
        make_oauth(**{field: "a" * (maxlen + 1)})


def test_notes_max_length_boundary():
    assert make_oauth(notes="a" * 1000).notes == "a" * 1000
    with pytest.raises(pydantic.ValidationError):
        make_oauth(notes="a" * 1001)


def test_refresh_threshold_default_is_300():
    assert make_oauth().refresh_threshold == 300


def test_refresh_threshold_ge_60_boundary():
    assert make_oauth(refresh_threshold=60).refresh_threshold == 60
    with pytest.raises(pydantic.ValidationError):
        make_oauth(refresh_threshold=59)


def test_refresh_threshold_le_3600_boundary():
    assert make_oauth(refresh_threshold=3600).refresh_threshold == 3600
    with pytest.raises(pydantic.ValidationError):
        make_oauth(refresh_threshold=3601)


# ---------------------------------------------------------------------------
# validators (regex) — presence (kills RemoveDecorator)
# ---------------------------------------------------------------------------

def test_name_rejects_bad_chars():
    with pytest.raises(pydantic.ValidationError):
        make_oauth(name="bad name!")


def test_service_rejects_bad_chars():
    with pytest.raises(pydantic.ValidationError):
        make_oauth(service="bad/service")


def test_redirect_uri_must_be_http_url():
    with pytest.raises(pydantic.ValidationError):
        make_oauth(redirect_uri="not-a-url")
    with pytest.raises(pydantic.ValidationError):
        make_oauth(redirect_uri="ftp://example.com/cb")


def test_error_does_not_echo_rejected_nonsecret_input():
    # hide_input_in_errors=True must suppress the offending value; kills L291 True->False.
    bad = "bad oauth name WITH spaces!"
    try:
        make_oauth(name=bad)
    except pydantic.ValidationError as e:
        assert bad not in str(e)
    else:
        pytest.fail("expected ValidationError")


def test_client_secret_not_echoed_on_rejection():
    # hide_input_in_errors + SecretScrubModel: a rejected short secret stays masked.
    bad = "short"  # < 10 -> rejected
    try:
        make_oauth(client_secret=bad)
    except pydantic.ValidationError as e:
        assert bad not in str(e)
    else:
        pytest.fail("expected ValidationError")


# ---------------------------------------------------------------------------
# get_integration_info accessors (is-not-None flags + isoformat guards)
# ---------------------------------------------------------------------------

def test_integration_info_token_flags():
    info = make_oauth(access_token="a" * 20, refresh_token="r" * 20).get_integration_info()
    assert info["has_access_token"] is True
    assert info["has_refresh_token"] is True
    info2 = make_oauth().get_integration_info()
    assert info2["has_access_token"] is False
    assert info2["has_refresh_token"] is False


def test_integration_info_timestamps():
    from datetime import datetime, timezone
    ts = datetime(2027, 2, 2, tzinfo=timezone.utc)
    info = make_oauth(expires_at=ts, last_used=ts, last_refreshed=ts).get_integration_info()
    assert info["expires_at"] == ts.isoformat()
    assert info["last_used"] == ts.isoformat()
    assert info["last_refreshed"] == ts.isoformat()
    info2 = make_oauth().get_integration_info()
    assert info2["expires_at"] is None
    assert info2["last_used"] is None
    assert info2["last_refreshed"] is None
