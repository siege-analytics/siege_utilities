"""Tests for siege_utilities.analytics.facebook_business.

Mock tests pin init / auth-init / error translation. The
``requires_api_key`` smoke test hits the live Facebook Business API
when ``~/.siege-test-credentials.yaml`` has a ``facebook_business``
section.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pandas as pd
import pytest


@pytest.fixture
def _patch_fb(monkeypatch):
    from siege_utilities.analytics import facebook_business as mod

    fake_api = MagicMock()
    fake_session = MagicMock()
    fake_pkg = MagicMock()
    monkeypatch.setattr(mod, "FACEBOOK_BUSINESS_AVAILABLE", True)
    monkeypatch.setattr(mod, "FacebookAdsApi", fake_api, raising=False)
    monkeypatch.setattr(mod, "FacebookSession", fake_session, raising=False)
    monkeypatch.setattr(mod, "facebook_business", fake_pkg, raising=False)
    fake_pkg.adobjects.user.User = MagicMock()
    return {"api": fake_api, "session": fake_session, "pkg": fake_pkg}


def test_init_rejects_when_facebook_not_installed(monkeypatch):
    from siege_utilities.analytics import facebook_business as mod

    monkeypatch.setattr(mod, "FACEBOOK_BUSINESS_AVAILABLE", False)
    with pytest.raises(ImportError, match="facebook-business"):
        mod.FacebookBusinessConnector(access_token="x")


def test_init_uses_app_id_secret_when_provided(_patch_fb):
    from siege_utilities.analytics.facebook_business import FacebookBusinessConnector

    connector = FacebookBusinessConnector(
        access_token="tok", app_id="app", app_secret="sec",
    )
    _patch_fb["session"].assert_called_once_with(
        app_id="app", app_secret="sec", access_token="tok",
    )
    _patch_fb["api"].assert_called_once_with(_patch_fb["session"].return_value)
    assert connector.api is _patch_fb["api"].return_value
    _patch_fb["api"].init.assert_not_called()


def test_init_falls_back_to_token_only(_patch_fb):
    """When app_id/app_secret aren't supplied, the connector builds its own
    API session from just the access token (the supported token-only auth
    path). ``FacebookAdsApi.init`` is NOT called, so the connector does not
    install itself as the SDK's process-wide default API."""
    from siege_utilities.analytics.facebook_business import FacebookBusinessConnector

    connector = FacebookBusinessConnector(access_token="tok")
    _patch_fb["session"].assert_called_once_with(
        app_id=None, app_secret=None, access_token="tok",
    )
    _patch_fb["api"].assert_called_once_with(_patch_fb["session"].return_value)
    assert connector.api is _patch_fb["api"].return_value
    _patch_fb["api"].init.assert_not_called()


def test_get_ad_accounts_propagates_errors(_patch_fb):
    """Errors during ``me.get_ad_accounts()`` must propagate — SU-1
    forbids returning valid-shaped empty results on failure."""
    from siege_utilities.analytics.facebook_business import FacebookBusinessConnector

    user_inst = MagicMock()
    user_inst.get_ad_accounts.side_effect = RuntimeError("rate limited")
    _patch_fb["pkg"].adobjects.user.User.return_value = user_inst

    c = FacebookBusinessConnector(access_token="tok")
    with pytest.raises(RuntimeError, match="rate limited"):
        c.get_ad_accounts()


def test_get_ad_accounts_maps_sdk_records_to_dicts(_patch_fb):
    from siege_utilities.analytics.facebook_business import FacebookBusinessConnector

    fake_account = {
        "id": "act_123", "name": "Test", "account_status": 1,
        "currency": "USD", "timezone_name": "America/Chicago",
    }
    user_inst = MagicMock()
    user_inst.get_ad_accounts.return_value = [fake_account]
    _patch_fb["pkg"].adobjects.user.User.return_value = user_inst

    c = FacebookBusinessConnector(access_token="tok")
    accounts = c.get_ad_accounts()
    assert accounts == [fake_account]


@pytest.mark.requires_api_key
def test_facebook_live_get_ad_accounts(api_credentials):
    pytest.importorskip("facebook_business")
    from siege_utilities.analytics.facebook_business import FacebookBusinessConnector

    creds = api_credentials.get("facebook_business")
    if not creds:
        pytest.skip("no 'facebook_business:' section in credentials file")

    c = FacebookBusinessConnector(
        access_token=creds["access_token"],
        app_id=creds.get("app_id"),
        app_secret=creds.get("app_secret"),
    )
    accounts = c.get_ad_accounts()
    assert isinstance(accounts, list)


def test_get_page_insights_keys_by_metric_name_across_every_date(_patch_fb, monkeypatch):
    """Each response insight carries its own metric name and a values list with
    one entry per date. The mapper must key each value by that insight's name
    and emit one row per date, never collapsing to values[0] or copying one
    metric's values into another (still-dune repro)."""
    from siege_utilities.analytics import facebook_business as mod

    fake_page = MagicMock()
    fake_page.get_insights.return_value = [
        {"name": "page_views_total", "values": [
            {"end_time": "2026-01-01", "value": 100},
            {"end_time": "2026-01-02", "value": 200},
        ]},
        {"name": "page_follows", "values": [
            {"end_time": "2026-01-01", "value": 7},
            {"end_time": "2026-01-02", "value": 8},
        ]},
    ]
    monkeypatch.setattr(mod, "Page", lambda *a, **k: fake_page, raising=False)

    conn = mod.FacebookBusinessConnector(access_token="tok")
    df = conn.get_page_insights(
        "page-1", "2026-01-01", "2026-01-02",
        metrics=["page_views_total", "page_follows"],
    )

    # period=day values are labelled with the measured day, one day before
    # the end-of-period marker (#1435).
    assert list(df["date"]) == ["2025-12-31", "2026-01-01"]
    assert list(df["page_views_total"]) == [100, 200]
    assert list(df["page_follows"]) == [7, 8]


def test_get_page_insights_missing_value_stays_unavailable(_patch_fb, monkeypatch):
    """A daily entry without ``value`` is unavailable (NaN), never 0."""
    from siege_utilities.analytics import facebook_business as mod

    fake_page = MagicMock()
    fake_page.get_insights.return_value = [
        {"name": "page_follows", "values": [
            {"end_time": "2026-01-01", "value": 0},
            {"end_time": "2026-01-02"},
        ]},
    ]
    monkeypatch.setattr(mod, "Page", lambda *a, **k: fake_page, raising=False)

    df = mod.FacebookBusinessConnector(access_token="tok").get_page_insights(
        "page-1", "2026-01-01", "2026-01-02", metrics=["page_follows"],
    )

    assert df.loc[0, "page_follows"] == 0
    # The missing value is stored as NaN (float('nan')), never None.
    assert pd.isna(df.loc[1, "page_follows"])


def test_get_page_insights_rejects_insight_without_metric_name(_patch_fb, monkeypatch):
    """Values that cannot be attributed to a metric raise instead of being dropped."""
    from siege_utilities.analytics import facebook_business as mod

    fake_page = MagicMock()
    fake_page.get_insights.return_value = [
        {"name": "page_follows", "values": [{"end_time": "2026-01-01", "value": 7}]},
        {"values": [{"end_time": "2026-01-01", "value": 9}]},
    ]
    monkeypatch.setattr(mod, "Page", lambda *a, **k: fake_page, raising=False)

    with pytest.raises(ValueError, match="without a metric name"):
        mod.FacebookBusinessConnector(access_token="tok").get_page_insights(
            "page-1", "2026-01-01", "2026-01-01", metrics=["page_follows"],
        )


def test_adobjects_user_submodule_imported_so_get_ad_accounts_resolves():
    # #1918 item 5: get_ad_accounts references facebook_business.adobjects.user.User,
    # a submodule the SDK does NOT bind transitively (adaccount/page/business
    # import User only inside methods). Importing the connector module must bind
    # it, or the call raises AttributeError. Verified in a clean subprocess (no
    # network): importing ONLY our module must leave adobjects.user in sys.modules
    # and the User attribute resolvable.
    pytest.importorskip("facebook_business")
    import subprocess
    import sys
    code = (
        "import siege_utilities.analytics.facebook_business as m\n"
        "import sys\n"
        "assert 'facebook_business.adobjects.user' in sys.modules, "
        "'connector did not import adobjects.user'\n"
        "assert m.facebook_business.adobjects.user.User is not None\n"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
