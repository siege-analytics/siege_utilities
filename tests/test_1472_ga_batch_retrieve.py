"""Offline regressions for #1472 (GA batch retrieval).

Every Google SDK entry point is replaced by a test double at import time, and
all credentials are fixture values written to ``tmp_path``. No network calls.
"""

import importlib.util
import inspect
import json
import logging
import sys
import warnings
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock

import pandas as pd
import pytest

OOB_URI = "urn:ietf:wg:oauth:2.0:oob"
SCOPES = ["https://www.googleapis.com/auth/analytics.readonly"]


@pytest.fixture
def ga(monkeypatch):
    """Load an isolated copy of the module so SDK doubles do not leak."""
    # Keep output assertions independent of optional parquet engines; the
    # batch still writes through save_as_pandas and atomic_write_path.
    monkeypatch.setattr(pd.DataFrame, "to_parquet", pd.DataFrame.to_csv)

    class GoogleAuthError(Exception):
        pass

    class RefreshError(GoogleAuthError):
        pass

    class GoogleAPICallError(Exception):
        pass

    credentials = MagicMock(expired=False, refresh_token="fixture-refresh-token")
    credentials.to_json.return_value = json.dumps({
        "client_id": "fixture-client", "client_secret": "fixture-secret",
        "refresh_token": "fixture-refresh-token",
    })
    oauth = MagicMock()
    oauth.from_authorized_user_file.return_value = credentials
    service = MagicMock()

    def load_service_key(filename, scopes):
        data = json.loads(Path(filename).read_text())
        if not {"client_email", "token_uri"} <= data.keys():
            raise ValueError("Service account info missing fields client_email, token_uri")
        return credentials

    service.from_service_account_file.side_effect = load_service_key
    response = SimpleNamespace(
        dimension_headers=[], metric_headers=[SimpleNamespace(name="sessions")],
        rows=[SimpleNamespace(
            dimension_values=[], metric_values=[SimpleNamespace(value="7")],
        )],
    )
    data_client = MagicMock()
    data_client.return_value.run_report.return_value = response
    flow = MagicMock()
    flow.from_client_config.return_value.run_local_server.return_value = credentials
    build = MagicMock()
    modules = {}

    def sdk_module(name, **attributes):
        if name not in modules:
            module = ModuleType(name)
            module.__path__ = []
            modules[name] = module
            if "." in name:
                parent, child = name.rsplit(".", 1)
                setattr(sdk_module(parent), child, module)
        modules[name].__dict__.update(attributes)
        return modules[name]

    sdk_module("google.oauth2.credentials", Credentials=oauth)
    sdk_module("google.oauth2.service_account", Credentials=service)
    sdk_module("google_auth_oauthlib.flow", InstalledAppFlow=flow)
    sdk_module("google.auth.transport.requests", Request=MagicMock())
    sdk_module("google.auth.exceptions", GoogleAuthError=GoogleAuthError, RefreshError=RefreshError)
    sdk_module("google.api_core.exceptions", GoogleAPICallError=GoogleAPICallError)
    sdk_module("googleapiclient.discovery", build=build)
    sdk_module("google.analytics.data_v1beta", BetaAnalyticsDataClient=data_client)
    sdk_module("google.analytics.data_v1beta.types", **{
        name: SimpleNamespace for name in ("RunReportRequest", "DateRange", "Metric", "Dimension")
    })
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)

    source = Path(__file__).resolve().parents[1] / "siege_utilities/analytics/google_analytics.py"
    spec = importlib.util.spec_from_file_location("siege_utilities.analytics._ga_1472", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return SimpleNamespace(
        module=module, oauth=oauth, service=service, credentials=credentials,
        flow=flow, build=build, data_client=data_client, response=response,
        GoogleAuthError=GoogleAuthError, RefreshError=RefreshError,
    )


def _write_credentials(tmp_path, name, kind):
    """Write a fixture credential file: a service-account key or an OAuth token."""
    if kind == "service-account":
        data = {
            "type": "service_account", "client_email": f"{name}@example.test",
            "token_uri": "https://oauth2.googleapis.com/token", "private_key": "fixture-key",
        }
    else:
        # The token written by authenticate() carries no "type" key.
        data = {"client_id": "fixture-client", "client_secret": "fixture-secret",
                "refresh_token": "fixture-refresh-token"}
    path = tmp_path / f"{name}.json"
    path.write_text(json.dumps(data))
    return path


def _profile(ga, tmp_path, property_id="123", kind="service-account",
             account_type="ga4", credential_kind=None):
    path = _write_credentials(tmp_path, property_id, kind)
    extra = {} if credential_kind is None else {"credential_kind": credential_kind}
    return ga.module.create_ga_account_profile(
        "client", property_id, account_type=account_type,
        credentials_file=str(path), **extra,
    )


def _use_profiles(ga, monkeypatch, profiles):
    monkeypatch.setattr(ga.module, "list_ga_accounts_for_client", lambda *a, **kw: profiles)


def _batch(ga, tmp_path, **kwargs):
    return ga.module.batch_retrieve_ga_data(
        "client", "2026-01-01", "2026-01-31", ["sessions"],
        output_directory=str(tmp_path / "output"), **kwargs,
    )


# --- 1. Credential kind -----------------------------------------------------

def test_oauth_token_profile_is_inferred_and_uses_authorized_user_credentials(
    ga, tmp_path, monkeypatch,
):
    """The documented token-file workflow returns data (no credential_kind given)."""
    token = _write_credentials(tmp_path, "ga_token", "oauth-token")
    profile = ga.module.create_ga_account_profile("client", "123", credentials_file=str(token))
    _use_profiles(ga, monkeypatch, [profile])

    result = _batch(ga, tmp_path)

    assert result["success"], result["errors"]
    assert result["accounts_processed"] == 1
    assert profile.get("credential_kind") is None
    ga.oauth.from_authorized_user_file.assert_called_once_with(str(token), SCOPES)
    ga.service.from_service_account_file.assert_not_called()
    assert pd.read_csv(result["output_files"][0])["sessions"].tolist() == [7]


def test_service_account_key_is_inferred_from_its_type(ga, tmp_path, monkeypatch):
    """Existing service-account profiles keep working without credential_kind."""
    profile = _profile(ga, tmp_path, kind="service-account")
    _use_profiles(ga, monkeypatch, [profile])

    result = _batch(ga, tmp_path)

    assert result["success"], result["errors"]
    ga.service.from_service_account_file.assert_called_once()
    ga.oauth.from_authorized_user_file.assert_not_called()


@pytest.mark.parametrize(
    ("credential_kind", "file_kind", "used", "unused"),
    [
        ("oauth-token", "oauth-token", "oauth", "service"),
        ("service-account", "service-account", "service", "oauth"),
    ],
)
def test_explicit_credential_kind_is_recorded_and_used(
    ga, tmp_path, credential_kind, file_kind, used, unused,
):
    profile = _profile(ga, tmp_path, kind=file_kind, credential_kind=credential_kind)
    config = str(tmp_path / "config")
    ga.module.save_ga_account_profile(profile, config_directory=config)
    assert ga.module.load_ga_account_profile("ga_123", config)["credential_kind"] == credential_kind

    result = _batch(ga, tmp_path, config_directory=config)

    assert result["success"], result["errors"]
    loader = {"oauth": ga.oauth.from_authorized_user_file,
              "service": ga.service.from_service_account_file}
    loader[used].assert_called_once()
    loader[unused].assert_not_called()


def test_invalid_credential_kind_is_rejected_at_creation(ga, tmp_path):
    path = _write_credentials(tmp_path, "123", "service-account")
    with pytest.raises(ValueError, match="credential_kind"):
        ga.module.create_ga_account_profile(
            "client", "123", credentials_file=str(path), credential_kind="api-key",
        )


def test_saved_profile_with_invalid_kind_or_malformed_json_is_a_per_account_error(
    ga, tmp_path, monkeypatch,
):
    bad_kind = _profile(ga, tmp_path, "1")
    bad_kind["credential_kind"] = "api-key"
    malformed = _profile(ga, tmp_path, "2")
    Path(malformed["credentials_file"]).write_text("{not json")
    good = _profile(ga, tmp_path, "3")
    _use_profiles(ga, monkeypatch, [bad_kind, malformed, good])

    result = _batch(ga, tmp_path)

    assert result["success"] is False
    assert result["accounts_processed"] == 1
    assert len(result["errors"]) == 2
    assert "ga_1" in result["errors"][0] and "credential_kind" in result["errors"][0]
    assert "ga_2" in result["errors"][1]
    assert [Path(p).name for p in result["output_files"]] == ["ga_3_2026-01-01_2026-01-31.parquet"]


@pytest.mark.parametrize("content", ["[]", '"x"', "42", "null"])
@pytest.mark.parametrize("credential_kind", [None, "oauth-token", "service-account"])
def test_saved_profile_with_non_object_json_is_a_per_account_error(
    ga, tmp_path, monkeypatch, content, credential_kind,
):
    # Like google-auth, the loader doubles read the file and call .keys().
    def load_token(filename, scopes):
        json.loads(Path(filename).read_text()).keys()
        return ga.credentials

    ga.oauth.from_authorized_user_file.side_effect = load_token
    lookup = MagicMock(side_effect=AssertionError("no 1Password fallback"))
    monkeypatch.setattr(ga.module, "get_google_service_account_from_1password", lookup, raising=False)
    before, after = _profile(ga, tmp_path, "1"), _profile(ga, tmp_path, "3")
    bad = _profile(ga, tmp_path, "2", credential_kind=credential_kind)
    Path(bad["credentials_file"]).write_text(content)
    _use_profiles(ga, monkeypatch, [before, bad, after])

    result = _batch(ga, tmp_path)

    assert result["success"] is False
    assert result["accounts_processed"] == 2
    assert result["errors"] == [
        "Error processing account ga_2: credential file must contain a JSON object, got "
        + type(json.loads(content)).__name__
    ]
    assert [Path(p).name for p in result["output_files"]] == [
        f"ga_{i}_2026-01-01_2026-01-31.parquet" for i in (1, 3)
    ]
    lookup.assert_not_called()


def test_empty_service_account_key_is_a_per_account_error_without_1password_fallback(
    ga, tmp_path, monkeypatch,
):
    """An explicit service-account profile whose key file is an empty object
    fails closed for that account and never falls back to the default
    1Password item (#2137). Before the fix, ``{}`` was falsy and the connector
    looked up the default 1Password service-account item instead."""
    lookup = MagicMock(side_effect=AssertionError("no 1Password fallback"))
    monkeypatch.setattr(ga.module, "get_google_service_account_from_1password", lookup, raising=False)
    before = _profile(ga, tmp_path, "1")
    empty = _profile(ga, tmp_path, "2", credential_kind="service-account")
    Path(empty["credentials_file"]).write_text("{}")
    after = _profile(ga, tmp_path, "3")
    _use_profiles(ga, monkeypatch, [before, empty, after])

    result = _batch(ga, tmp_path)

    assert result["success"] is False
    assert result["accounts_processed"] == 2
    assert len(result["errors"]) == 1
    assert "ga_2" in result["errors"][0]
    lookup.assert_not_called()
    assert [Path(p).name for p in result["output_files"]] == [
        f"ga_{i}_2026-01-01_2026-01-31.parquet" for i in (1, 3)
    ]


def test_connector_empty_service_account_data_fails_closed_without_1password(ga, monkeypatch):
    """Direct callers also fail closed: an empty mapping raises and never
    reaches 1Password (#2137)."""
    lookup = MagicMock(side_effect=AssertionError("no 1Password fallback"))
    monkeypatch.setattr(ga.module, "get_google_service_account_from_1password", lookup, raising=False)
    with pytest.raises(ValueError):
        ga.module.GoogleAnalyticsConnector(
            auth_method="service_account", service_account_data={},
        )
    lookup.assert_not_called()


def test_connector_none_service_account_data_still_uses_1password(ga, monkeypatch):
    """``None`` (genuinely not provided) still looks up the default 1Password
    item — the fix narrows only the empty/incomplete-mapping case (#2137)."""
    import siege_utilities.config as cfg
    sa = {
        "type": "service_account", "client_email": "x@example.test",
        "token_uri": "https://oauth2.googleapis.com/token", "private_key": "k",
    }
    lookup = MagicMock(return_value=sa)
    # __init__ resolves the lookup via ``from ..config import ...``, so patch
    # the real target on siege_utilities.config, not the standalone ga.module.
    monkeypatch.setattr(cfg, "get_google_service_account_from_1password", lookup, raising=False)
    conn = ga.module.GoogleAnalyticsConnector(
        auth_method="service_account", service_account_data=None,
    )
    lookup.assert_called_once()
    assert conn.service_account_data == sa


# --- 2. account_type "both" -------------------------------------------------

def test_both_is_retrieved_as_ga4_with_a_sunset_warning(ga, tmp_path, monkeypatch, caplog):
    # Pin the module's own logger so the assertion holds in any test order.
    monkeypatch.setattr(ga.module.logger, "disabled", False)
    caplog.set_level(logging.WARNING, logger=ga.module.logger.name)
    profile = _profile(ga, tmp_path, account_type="both")
    _use_profiles(ga, monkeypatch, [profile])
    result = _batch(ga, tmp_path)

    assert result["success"], result["errors"]
    assert result["accounts_processed"] == 1
    ga.data_client.return_value.run_report.assert_called_once()
    warned = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert any("Universal Analytics" in m and "GA4" in m for m in warned), warned


# --- 3. Universal Analytics -------------------------------------------------

def test_ua_profile_and_get_ua_data_raise_a_sunset_error(ga):
    with pytest.raises(NotImplementedError, match=r"Universal Analytics.*July 2024") as profile_error:
        ga.module.create_ga_account_profile("client", "123", account_type="ua")
    assert "support.google.com/analytics/answer/11583528" in str(profile_error.value)

    connector = ga.module.GoogleAnalyticsConnector()
    with pytest.raises(NotImplementedError, match=r"Universal Analytics.*July 2024"):
        connector.get_ua_data("123", "2026-01-01", "2026-01-31", ["ga:sessions"])
    assert "Universal Analytics" not in ga.module.__doc__.split("\n\n")[1]


def test_saved_ua_profile_is_a_per_account_error_before_authentication(ga, tmp_path, monkeypatch):
    ua = _profile(ga, tmp_path, "1")
    ua["account_type"] = "ua"
    good = _profile(ga, tmp_path, "2")
    _use_profiles(ga, monkeypatch, [ua, good])

    result = _batch(ga, tmp_path)

    assert result["success"] is False
    assert result["accounts_processed"] == 1
    assert len(result["errors"]) == 1
    assert "ga_1" in result["errors"][0] and "Universal Analytics" in result["errors"][0]
    ga.service.from_service_account_file.assert_called_once()  # only the GA4 account


@pytest.mark.parametrize("kind", ["oauth-token", "service-account"])
def test_authentication_no_longer_builds_the_retired_v3_client(ga, tmp_path, monkeypatch, kind):
    _use_profiles(ga, monkeypatch, [_profile(ga, tmp_path, kind=kind)])
    assert _batch(ga, tmp_path)["success"]
    ga.build.assert_not_called()


# --- 4. Auth errors are isolated per account --------------------------------

@pytest.mark.parametrize("error_type", ["GoogleAuthError", "RefreshError"])
@pytest.mark.parametrize("failure_stage", ["authentication", "report"])
def test_auth_error_keeps_results_before_and_after_the_bad_account(
    ga, tmp_path, monkeypatch, error_type, failure_stage,
):
    profiles = [_profile(ga, tmp_path, str(i)) for i in range(3)]
    _use_profiles(ga, monkeypatch, profiles)
    error = getattr(ga, error_type)("fixture credential rejected")
    if failure_stage == "authentication":
        ga.service.from_service_account_file.side_effect = [ga.credentials, error, ga.credentials]
    else:
        ga.data_client.return_value.run_report.side_effect = [ga.response, error, ga.response]

    result = _batch(ga, tmp_path)

    assert result["success"] is False
    assert result["accounts_processed"] == 2
    assert result["total_rows"] == 2
    assert len(result["errors"]) == 1
    assert "ga_1" in result["errors"][0] and "fixture credential rejected" in result["errors"][0]
    assert [Path(p).name for p in result["output_files"]] == [
        f"ga_{i}_2026-01-01_2026-01-31.parquet" for i in (0, 2)
    ]


def test_oauth_refresh_error_is_a_per_account_error(ga, tmp_path, monkeypatch):
    expired = MagicMock(expired=True, refresh_token="fixture-refresh-token")
    expired.refresh.side_effect = ga.RefreshError("fixture token expired")
    ga.oauth.from_authorized_user_file.side_effect = [expired, ga.credentials]
    profiles = [_profile(ga, tmp_path, str(i), kind="oauth-token") for i in range(2)]
    _use_profiles(ga, monkeypatch, profiles)

    result = _batch(ga, tmp_path)

    assert result["success"] is False
    assert result["accounts_processed"] == 1
    assert "ga_0" in result["errors"][0] and "fixture token expired" in result["errors"][0]


# --- 5. config_directory ----------------------------------------------------

def test_batch_finds_profiles_in_a_custom_config_directory(ga, tmp_path):
    config = str(tmp_path / "client-config")
    ga.module.save_ga_account_profile(_profile(ga, tmp_path), config_directory=config)

    assert _batch(ga, tmp_path)["accounts_processed"] == 0  # not in the default location
    result = _batch(ga, tmp_path, config_directory=config)

    assert result["success"], result
    assert result["accounts_processed"] == 1
    assert result["total_rows"] == 1


# --- 6. OAuth redirect_uri --------------------------------------------------

def test_redirect_uri_defaults_to_none_and_uses_the_loopback_flow(ga, tmp_path):
    for factory in (ga.module.GoogleAnalyticsConnector, ga.module.create_ga_connector_with_oauth2):
        assert inspect.signature(factory).parameters["redirect_uri"].default is None

    connector = ga.module.create_ga_connector_with_oauth2("client", "secret")
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        connector.authenticate(str(tmp_path / "new-token.json"))

    config = ga.flow.from_client_config.call_args.args[0]
    assert config["installed"]["redirect_uris"] == ["http://localhost"]
    ga.flow.from_client_config.return_value.run_local_server.assert_called_once_with(port=0)
    saved = json.loads((tmp_path / "new-token.json").read_text())
    assert saved["refresh_token"] == "fixture-refresh-token"


@pytest.mark.parametrize("factory_name", ["GoogleAnalyticsConnector", "create_ga_connector_with_oauth2"])
def test_explicit_oob_redirect_uri_warns_and_is_ignored(ga, tmp_path, factory_name):
    factory = getattr(ga.module, factory_name)
    with pytest.warns(DeprecationWarning, match="out-of-band"):
        connector = factory("client", "secret", redirect_uri=OOB_URI)
    assert connector.redirect_uri is None

    connector.authenticate(str(tmp_path / "token.json"))
    config = ga.flow.from_client_config.call_args.args[0]
    assert config["installed"]["redirect_uris"] == ["http://localhost"]


def test_custom_redirect_uri_is_still_passed_through(ga, tmp_path):
    connector = ga.module.create_ga_connector_with_oauth2(
        "client", "secret", redirect_uri="http://localhost:8765",
    )
    connector.authenticate(str(tmp_path / "token.json"))
    config = ga.flow.from_client_config.call_args.args[0]
    assert config["installed"]["redirect_uris"] == ["http://localhost:8765"]
