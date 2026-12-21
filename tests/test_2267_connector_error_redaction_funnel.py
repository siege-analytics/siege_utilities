"""The connector error-detail redaction funnel is shared, not per-connector (#2267).

Before this, every CRM connector reimplemented ``_extract_error`` — the same
try/``resp.json()``/``_safe_upstream_detail`` wrapper copied four times, with
only the per-API body→text navigation differing. Copying the redaction wrapper
per connector is the structural drift risk the connector review named: one copy
could forget to funnel its raw detail through ``_safe_upstream_detail`` and leak
a secret-bearing upstream body.

The wrapper now lives once on ``_SecretRedactionMixin._extract_error``; only the
body→text navigation is overridable via ``_raw_error_detail``. These guards lock
that in:

1. No CRM connector re-overrides ``_extract_error`` (the redaction funnel stays
   shared and cannot be bypassed).
2. Even a connector that overrides ``_raw_error_detail`` has its raw output
   value-redacted — the funnel applies to overrides too.

Tamper test (must go RED): re-add a bespoke ``_extract_error`` to any connector
and test (1) fails; make ``_extract_error`` return ``_raw_error_detail`` without
calling ``_safe_upstream_detail`` and test (2) fails.
"""

from __future__ import annotations

import pytest

from siege_utilities.connectors._protocol import _SecretRedactionMixin
from siege_utilities.connectors.salesforce import SalesforceConnector
from siege_utilities.connectors.hubspot import HubSpotConnector
from siege_utilities.connectors.zoho import ZohoConnector
from siege_utilities.connectors.dynamics import DynamicsConnector

CRM_CONNECTORS = [
    SalesforceConnector,
    HubSpotConnector,
    ZohoConnector,
    DynamicsConnector,
]


@pytest.mark.parametrize("connector", CRM_CONNECTORS,
                         ids=lambda c: c.__name__)
def test_extract_error_funnel_is_shared(connector):
    """Every CRM connector uses the single shared _extract_error (no bespoke copy)."""
    assert connector._extract_error is _SecretRedactionMixin._extract_error, (
        f"{connector.__name__} re-overrides _extract_error — the shared "
        "redaction funnel must not be reimplemented per connector (#2267)."
    )


class _FakeResponse:
    """Minimal requests.Response stand-in for _extract_error."""

    def __init__(self, payload, text):
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is _NO_JSON:
            raise ValueError("no json")
        return self._payload


_NO_JSON = object()
_SECRET = "SUPERSECRETtoken12345"  # >= _MIN_SECRET_VALUE_LEN so it is redacted


class _ConnectorWithRawOverride(_SecretRedactionMixin):
    """A connector whose _raw_error_detail returns secret-bearing text."""

    _SECRET_ATTRS = ("token",)

    def __init__(self):
        self.token = _SECRET

    def _raw_error_detail(self, body, resp):
        # Simulate an API whose error navigation surfaces the configured secret.
        return f"upstream rejected credential {self.token}"


def test_overridden_raw_detail_is_still_redacted():
    """A _raw_error_detail override's output is value-redacted by the funnel."""
    conn = _ConnectorWithRawOverride()
    detail = conn._extract_error(_FakeResponse({"message": "ignored"}, "ignored"))
    assert detail is not None
    assert _SECRET not in detail, (
        "the shared _extract_error funnel must value-redact _raw_error_detail "
        f"output; secret leaked: {detail!r}"
    )


def test_funnel_fails_closed_without_json():
    """Non-JSON bodies still go through _safe_upstream_detail (redacted)."""
    conn = _ConnectorWithRawOverride()
    detail = conn._extract_error(_FakeResponse(_NO_JSON, f"boom {_SECRET}"))
    assert detail is None or _SECRET not in detail
