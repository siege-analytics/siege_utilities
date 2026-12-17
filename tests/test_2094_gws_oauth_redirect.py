"""Regression tests for #2094.

``GoogleWorkspaceClient.from_oauth`` defaulted ``redirect_uri`` to the retired
OAuth out-of-band URI and placed it in the client config. Desktop auth now uses
a localhost loopback redirect. This mirrors the #1472 fix in
``google_analytics.py``: default ``None``, an explicit OOB URI warns and is
ignored, other values pass through. The Google SDK is mocked; no network.
"""

import inspect
import warnings
from unittest.mock import MagicMock

import pytest

import siege_utilities.analytics.google_workspace as gws

OOB_URI = "urn:ietf:wg:oauth:2.0:oob"


@pytest.fixture
def mocked_sdk(monkeypatch):
    monkeypatch.setattr(gws, "_GOOGLE_AVAILABLE", True)
    flow = MagicMock()
    flow.from_client_config.return_value.run_local_server.return_value = MagicMock(
        name="creds"
    )
    monkeypatch.setattr(gws, "InstalledAppFlow", flow, raising=False)
    monkeypatch.setattr(gws, "Credentials", MagicMock(), raising=False)
    monkeypatch.setattr(gws, "Request", MagicMock(), raising=False)
    return flow


def _redirect_uris(flow):
    config = flow.from_client_config.call_args.args[0]
    return config["installed"]["redirect_uris"]


def test_default_redirect_uri_is_none():
    sig = inspect.signature(gws.GoogleWorkspaceClient.from_oauth)
    assert sig.parameters["redirect_uri"].default is None


def test_default_uses_loopback_without_warning(mocked_sdk):
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        gws.GoogleWorkspaceClient.from_oauth("client", "secret")
    assert _redirect_uris(mocked_sdk) == ["http://localhost"]
    mocked_sdk.from_client_config.return_value.run_local_server.assert_called_once_with(
        port=0
    )


def test_explicit_oob_warns_and_is_ignored(mocked_sdk):
    with pytest.warns(DeprecationWarning, match="out-of-band"):
        gws.GoogleWorkspaceClient.from_oauth("client", "secret", redirect_uri=OOB_URI)
    assert _redirect_uris(mocked_sdk) == ["http://localhost"]


def test_custom_redirect_uri_passes_through(mocked_sdk):
    gws.GoogleWorkspaceClient.from_oauth(
        "client", "secret", redirect_uri="http://localhost:8765"
    )
    assert _redirect_uris(mocked_sdk) == ["http://localhost:8765"]
