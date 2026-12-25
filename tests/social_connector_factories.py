"""Shared test helpers for the social-connector suites (#1878).

The #1812 social-connector review rounds grew four drifted copies of a
``response`` builder across ``test_1812_cumulative_wait_budget``,
``test_1812_wait_budget_grid``, ``test_social_review_blockers`` and
``test_social_connectors_cluster``. This module holds the single canonical
version; each suite imports it instead of defining its own.

The signature is the superset of the four originals, so every existing call
site keeps working with no behaviour change:

- ``headers`` is positional-or-keyword — ``test_social_connectors_cluster``
  passed it positionally (``response(200, body, headers)``), the others by
  keyword (``headers=...``).
- ``body`` is positional-or-keyword and defaults to ``None`` → an empty JSON
  object; an explicit container (``[]``, ``{}``) is preserved verbatim.
- ``text`` is keyword-only — only ``test_social_review_blockers`` sets raw
  (non-JSON) bodies with it.
"""
import json

import requests


def response(status=200, body=None, headers=None, *, text=None):
    """Build a ``requests.Response`` with a status, JSON (or raw ``text``) body
    and optional headers, for offline connector tests."""
    result = requests.Response()
    result.status_code = status
    result._content = (
        text if text is not None else json.dumps(body if body is not None else {})
    ).encode()
    result.headers.update(headers or {})
    return result
