"""Regional CRM endpoints: Zoho ca/sa/cn and api_domain; Dynamics authority (#1440)."""

import logging
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from siege_utilities.connectors import dynamics
from siege_utilities.connectors.dynamics import DynamicsConnector
from siege_utilities.connectors.zoho import ZOHO_DATA_CENTERS, ZohoConnector
from tests.crm_connector_factories import response

# --- Zoho -------------------------------------------------------------------


@pytest.mark.parametrize("dc, accounts, api", [
    ("ca", "https://accounts.zohocloud.ca", "https://www.zohoapis.ca"),
    ("sa", "https://accounts.zoho.sa", "https://www.zohoapis.sa"),
    ("cn", "https://accounts.zoho.com.cn", "https://www.zohoapis.com.cn"),
])
def test_new_zoho_data_centers_construct_and_authenticate_there(dc, accounts, api):
    c = ZohoConnector(client_id="id", client_secret="dummy-client-secret-1440",
                      refresh_token="dummy-refresh-1440", data_center=dc)
    assert ZOHO_DATA_CENTERS[dc] == {"accounts_url": accounts, "api_url": api}

    c._session.post = Mock(return_value=response(
        200, {"access_token": "dummy-access-token-1440", "expires_in": 3600}))
    c.authenticate()

    assert c._session.post.call_args.args[0] == f"{accounts}/oauth/v2/token"


def _authenticated_zoho(api_domain, data_center="us"):
    c = ZohoConnector(client_id="id", client_secret="dummy-client-secret-1440",
                      refresh_token="dummy-refresh-1440", data_center=data_center)
    # A realistic-length token: the connector's log adapter suppresses every
    # message while any configured secret is shorter than its redaction floor.
    body = {"access_token": "dummy-access-token-1440", "expires_in": 3600}
    if api_domain is not None:
        body["api_domain"] = api_domain
    c._session.post = Mock(return_value=response(200, body))
    c.authenticate()
    c._session.request = Mock(return_value=response(200, {"data": []}))
    return c


def test_token_api_domain_is_used_for_api_requests():
    c = _authenticated_zoho("https://www.zohoapis.eu")
    c.request("GET", "/crm/v6/Leads")
    assert c._session.request.call_args.args[1] == "https://www.zohoapis.eu/crm/v6/Leads"


def test_without_api_domain_the_table_url_is_used():
    c = _authenticated_zoho(None, data_center="ca")
    c.request("GET", "/crm/v6/Leads")
    assert c._session.request.call_args.args[1] == "https://www.zohoapis.ca/crm/v6/Leads"


@pytest.mark.parametrize("api_domain", [
    "https://attacker.example",
    "http://www.zohoapis.eu",
    "https://www.zohoapis.eu/redirect",
    "https://www.zohoapis.eu.attacker.example",
    "https://user@www.zohoapis.eu",
    12345,
])
def test_unknown_api_domain_is_ignored_so_the_token_is_not_sent_there(caplog, api_domain):
    caplog.set_level(logging.WARNING)
    c = _authenticated_zoho(api_domain)
    c.request("GET", "/crm/v6/Leads")

    assert c._session.request.call_args.args[1] == "https://www.zohoapis.com/crm/v6/Leads"
    assert "Ignoring Zoho api_domain" in caplog.text


def test_module_docstring_no_longer_claims_five_data_centers():
    from siege_utilities.connectors import zoho
    assert "all five" not in zoho.__doc__


# --- Dynamics ---------------------------------------------------------------


@pytest.fixture
def msal_stub(monkeypatch):
    app = Mock()
    stub = SimpleNamespace(ConfidentialClientApplication=Mock(return_value=app),
                           PublicClientApplication=Mock(return_value=app))
    monkeypatch.setattr(dynamics, "MSAL_AVAILABLE", True)
    monkeypatch.setattr(dynamics, "msal", stub, raising=False)
    return stub


def _dynamics(**kwargs):
    return DynamicsConnector(
        environment_url="https://org.crm.dynamics.com", tenant_id="tenant-1440",
        client_id="client", client_secret="dummy-client-secret-1440", **kwargs,
    )


def test_dynamics_default_authority_is_the_public_cloud(msal_stub):
    _dynamics()
    assert msal_stub.ConfidentialClientApplication.call_args.kwargs["authority"] == (
        "https://login.microsoftonline.com/tenant-1440")


@pytest.mark.parametrize("authority, expected", [
    ("https://login.microsoftonline.us", "https://login.microsoftonline.us/tenant-1440"),
    ("https://login.partner.microsoftonline.cn/",
     "https://login.partner.microsoftonline.cn/tenant-1440"),
    ("https://LOGIN.MicrosoftOnline.US", "https://login.microsoftonline.us/tenant-1440"),
])
def test_dynamics_authority_selects_a_sovereign_cloud(msal_stub, authority, expected):
    _dynamics(authority=authority)
    assert msal_stub.ConfidentialClientApplication.call_args.kwargs["authority"] == expected


@pytest.mark.parametrize("authority", [
    "http://login.microsoftonline.us",
    "https://login.microsoftonline.us/tenant-1440",
    "login.microsoftonline.us",
    "",
    "https://login.microsoftonline.us?x=1",
])
def test_dynamics_rejects_an_authority_that_is_not_an_https_origin(msal_stub, authority):
    with pytest.raises(ValueError, match="authority must be an https origin"):
        _dynamics(authority=authority)
    msal_stub.ConfidentialClientApplication.assert_not_called()
