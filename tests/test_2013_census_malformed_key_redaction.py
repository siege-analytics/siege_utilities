"""#2013: a malformed Census API key must not leak through error paths.

``_build_url`` appends ``&key=<api_key>`` unencoded, so a requests exception's
URL carries the key verbatim. A malformed or pasted key containing quotes, a
leading/inner space or tab, ``&``, ``#``, ``<>``, or a ``Bearer `` prefix made
``redact_url_secrets`` stop at the first delimiter and leak the tail into the
raised ``CensusAPIError``/``CensusServerError``. The connector now redacts the
configured key as a whole value, whatever characters it contains.

All keys are synthetic.
"""

import logging
import traceback
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import requests

from siege_utilities.geo.census import api as census_api
from siege_utilities.geo.census.api import CensusAPI
from siege_utilities.geo.census_api_client import CensusAPIError

LOGGER = "siege_utilities.geo.census.api"

# A 40-char synthetic key with an embedded marker, wrapped in each delimiter the
# name-based URL scan stops at. The marker must never survive redaction.
MARKER = "SYNTH2013MARKER"
BASE_KEY = MARKER + "aaaaaaaaaaaaaaaaaaaaaaaa0"  # >= 40 chars
MALFORMED_KEYS = [
    f'"{BASE_KEY}"',          # surrounding quotes
    f"{BASE_KEY} trailing",   # inner space
    f" {BASE_KEY}",           # leading space
    f"\t{BASE_KEY}",          # leading tab
    f"{BASE_KEY}&evil=1",     # ampersand (new param)
    f"{BASE_KEY}#frag",       # fragment
    f"{BASE_KEY}<tag>",       # angle brackets
    f"Bearer {BASE_KEY}",     # Bearer prefix
]


@pytest.fixture
def make_client(tmp_path):
    def _make(api_key):
        with patch.object(CensusAPI, "_resolve_api_key", return_value=api_key):
            return CensusAPI(cache_dir=tmp_path)
    return _make


def _install(monkeypatch, raiser):
    monkeypatch.setattr(census_api.requests, "get", raiser)
    # Replace the module's own ``time`` binding, not the shared
    # ``census_api.time.sleep`` (#1917); api.py uses ``time`` only for sleep.
    monkeypatch.setattr(census_api, "time", SimpleNamespace(sleep=lambda seconds: None))


def _surfaces(exc, caplog):
    tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    return str(exc) + repr(exc) + repr(exc.args) + tb + caplog.text


@pytest.mark.parametrize("key", MALFORMED_KEYS)
@pytest.mark.parametrize("path", ["connection-error", "server-error-503", "client-error-400"])
def test_malformed_key_absent_from_all_error_surfaces(key, path, make_client, monkeypatch, caplog):
    client = make_client(key)
    url = client._build_url(["B01001_001E"], 2022, "acs5", "state", None, None)
    assert key in url  # the raw key really is in the URL that requests sees

    if path == "connection-error":
        def raiser(u, timeout=None, **kw):
            raise requests.exceptions.ConnectionError(
                f"HTTPSConnectionPool(host='api.census.gov', port=443): "
                f"Max retries exceeded with url: {u} (connection refused)"
            )
    else:
        status = 503 if path == "server-error-503" else 400
        reason = "Service Unavailable" if status == 503 else "Bad Request"

        def raiser(u, timeout=None, **kw):
            resp = requests.Response()
            resp.status_code = status
            resp.reason = reason
            resp.url = u
            resp._content = b"error"
            resp.request = requests.Request("GET", u).prepare()
            return resp

    _install(monkeypatch, raiser)
    caplog.set_level(logging.DEBUG, logger=LOGGER)

    with pytest.raises(CensusAPIError) as caught:
        client._make_request_with_retry(url)

    surfaces = _surfaces(caught.value, caplog)
    assert MARKER not in surfaces, f"{path}: key marker leaked for key={key!r}"
    assert BASE_KEY not in surfaces
