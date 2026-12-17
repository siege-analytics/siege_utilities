"""Regression tests for #2227 (sub-item of #1699).

CRMDynamicsConnector.get_objects must validate the identifiers it interpolates
into the OData request — the entity set (when an unmapped object_type falls
through raw) and the $select columns — via the shared _validate_identifier,
rejecting expressions/clauses instead of passing them through.
"""

import pytest

pytest.importorskip("msal")  # DynamicsConnector requires msal at construction

from siege_utilities.connectors.dynamics import DynamicsConnector  # noqa: E402


def _authed_connector():
    """An authenticated connector without MSAL/network (construction bypassed)."""
    c = DynamicsConnector.__new__(DynamicsConnector)
    c._environment_url = "https://example.crm.dynamics.com"
    c._timeout = 30
    c._authenticated = True
    c._token_expires_at = None
    c._access_token = "dummy-token"
    c._client_secret = "dummy-secret"
    return c


def test_unmapped_object_type_with_illegal_chars_is_rejected():
    c = _authed_connector()
    with pytest.raises(ValueError, match="Invalid CRM identifier"):
        # Not a STANDARD_ENTITIES key -> falls through raw -> must be validated.
        c.get_objects("contacts; DROP TABLE x")


def test_illegal_select_column_is_rejected():
    c = _authed_connector()
    with pytest.raises(ValueError, match="Invalid CRM identifier"):
        c.get_objects("contacts", fields=["fullname", "1); DROP"], limit=0)


def test_legal_object_type_and_columns_pass_validation():
    c = _authed_connector()
    # limit=0 returns an empty frame after validation, so no request is made.
    df = c.get_objects(
        "contacts", fields=["fullname", "primarycontactid.fullname"], limit=0
    )
    assert list(df.columns) == ["fullname", "primarycontactid.fullname"]
