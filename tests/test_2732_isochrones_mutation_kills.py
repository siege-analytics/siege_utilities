"""Mutation-kill coverage for ``siege_utilities.geo.isochrones`` (#2732, part
of #2655).

The large survivor cluster is the retry/back-off machinery in ``get_isochrone``
(the existing tests set ``ISOCHRONE_RETRY_BACKOFF_BASE = 0``, so they never
assert the *schedule* — every arithmetic mutation on ``BASE * (2 ** attempt)``
survived). These tests mock ``httpx`` and ``time.sleep`` and pin the exact
retry count AND the exact back-off durations, plus input validation, the
POST/GET dispatch, the provider-selection branches and the provider defaults.

Correctness clusters covered:
* ``_validate_inputs`` lat/lon/travel-time boundaries (lines 115-123)
* retry count + exponential back-off schedule + retryable status set
  (lines 47/48/53, 335, 347/348, 357/358/359, 366/371)
* ``_dispatch_request`` POST / GET / unsupported-method (lines 165, 173, 180)
* ``build_isochrone_request`` provider branch (line 236)
* truncation of the error body to 200 chars (lines 379, 387)
* provider ABC abstractness, defaults and factory (lines 485, 507, 525, 562, 612, 614)
"""

from types import SimpleNamespace

import httpx
import pytest

import siege_utilities.geo.isochrones as iso
from siege_utilities.geo.isochrones import (
    IsochroneNetworkError,
    IsochroneProvider,
    IsochroneProviderError,
    OpenRouteServiceProvider,
    ValhallaProvider,
    _dispatch_request,
    _validate_inputs,
    build_isochrone_request,
    get_isochrone,
    get_provider,
)


class _Resp:
    def __init__(self, data, status_code=200, text=None):
        self._data = data
        self.status_code = status_code
        self.text = text if text is not None else str(data)

    def raise_for_status(self):
        if self.status_code >= 400:
            req = httpx.Request("POST", "http://test.example")
            raise httpx.HTTPStatusError(str(self.status_code), request=req, response=self)

    def json(self):
        if isinstance(self._data, Exception):
            raise self._data
        return self._data


@pytest.fixture
def sleeps(monkeypatch):
    """Record back-off durations instead of sleeping. Replaces only the
    isochrones module's OWN ``time`` binding with a stand-in (leak-free per
    #1917 — never patches the shared ``time.sleep``). The module's real
    ISOCHRONE_RETRY_BACKOFF_BASE (1) is left in force so the asserted schedule
    also pins that constant."""
    calls = []
    monkeypatch.setattr(iso, "time", SimpleNamespace(sleep=lambda s: calls.append(s)))
    return calls


# --- input validation (lines 115-123) --------------------------------------

@pytest.mark.parametrize("lat, lon, tmin", [
    (90.0, 0.0, 5), (-90.0, 0.0, 5), (0.0, 180.0, 5), (0.0, -180.0, 5), (0.0, 0.0, 5),
    (0.0, 0.0, 1), (0.0, 0.0, 0.5), (0.0, 0.0, 1 / 60),  # small but >=1 second -> valid
])
def test_validate_accepts_boundaries(lat, lon, tmin):
    """Boundaries and small-but-valid travel times must be accepted. The small
    values (1, 0.5, 1/60 min) kill `<= 0` -> `<= 1` (line 119) and the
    rounds-to-<1-second `< 1` -> `< 2` (line 123) mutants that would wrongly
    reject a legal sub-minute contour."""
    _validate_inputs(lat, lon, tmin)  # must not raise


@pytest.mark.parametrize("lat, lon, tmin", [
    (90.1, 0.0, 5), (-90.1, 0.0, 5), (0.0, 180.1, 5), (0.0, -180.1, 5),
    (0.0, 0.0, 0), (0.0, 0.0, -1), (0.0, 0.0, float("nan")),
    (0.0, 0.0, float("inf")), (0.0, 0.0, 0.001),  # rounds to <1 second
])
def test_validate_rejects_out_of_range(lat, lon, tmin):
    with pytest.raises(ValueError):
        _validate_inputs(lat, lon, tmin)


# --- retry count + back-off schedule (lines 335, 347/348, 357/358, 366/371) --

def test_timeout_retries_with_exponential_backoff(sleeps, monkeypatch):
    calls = {"n": 0}

    def _post(*a, **k):
        calls["n"] += 1
        raise httpx.TimeoutException("t")

    monkeypatch.setattr("siege_utilities.geo.isochrones.httpx.post", _post)
    with pytest.raises(IsochroneNetworkError):
        get_isochrone(40.0, -75.0, 5, max_retries=4)
    assert calls["n"] == 4                      # 4 attempts
    assert sleeps == [1, 2, 4]                  # BASE*2**0,1,2 (kills arithmetic)


def test_connect_error_retries_with_backoff(sleeps, monkeypatch):
    calls = {"n": 0}

    def _post(*a, **k):
        calls["n"] += 1
        raise httpx.ConnectError("refused")

    monkeypatch.setattr("siege_utilities.geo.isochrones.httpx.post", _post)
    with pytest.raises(IsochroneNetworkError):
        get_isochrone(40.0, -75.0, 5, max_retries=4)
    assert calls["n"] == 4
    # 3 back-offs [1,2,4]; max_retries=4 so attempts-1(=3) != attempts^1(=5),
    # which kills the `attempts - 1` -> `attempts ^ 1` (Sub_BitXor) mutant.
    assert sleeps == [1, 2, 4]


@pytest.mark.parametrize("code", [429, 502, 503, 504])
def test_retryable_status_codes_retry_then_raise(sleeps, monkeypatch, code):
    calls = {"n": 0}
    monkeypatch.setattr("siege_utilities.geo.isochrones.httpx.post",
                        lambda *a, **k: (calls.__setitem__("n", calls["n"] + 1), _Resp({}, code))[1])
    with pytest.raises(IsochroneProviderError):
        get_isochrone(40.0, -75.0, 5, max_retries=4)
    assert calls["n"] == 4          # retried to exhaustion (code is retryable)
    assert sleeps == [1, 2, 4]      # max_retries=4 kills attempts-1 -> attempts^1


def test_non_retryable_status_does_not_retry(sleeps, monkeypatch):
    calls = {"n": 0}
    monkeypatch.setattr("siege_utilities.geo.isochrones.httpx.post",
                        lambda *a, **k: (calls.__setitem__("n", calls["n"] + 1), _Resp({}, 400))[1])
    with pytest.raises(IsochroneProviderError):
        get_isochrone(40.0, -75.0, 5, max_retries=3)
    assert calls["n"] == 1          # 400 not in retryable set -> single attempt
    assert sleeps == []


def test_max_retries_one_is_single_attempt(sleeps, monkeypatch):
    calls = {"n": 0}

    def _post(*a, **k):
        calls["n"] += 1
        raise httpx.TimeoutException("t")

    monkeypatch.setattr("siege_utilities.geo.isochrones.httpx.post", _post)
    with pytest.raises(IsochroneNetworkError):
        get_isochrone(40.0, -75.0, 5, max_retries=1)
    assert calls["n"] == 1          # kills max(1, max_retries) mutation
    assert sleeps == []


def test_success_after_retries_returns_data(sleeps, monkeypatch):
    seq = [_Resp({}, 503), _Resp({}, 503), _Resp({"ok": True}, 200)]
    monkeypatch.setattr("siege_utilities.geo.isochrones.httpx.post",
                        lambda *a, **k: seq.pop(0))
    out = get_isochrone(40.0, -75.0, 5, max_retries=4)
    assert out == {"ok": True}
    assert sleeps == [1, 2]         # two back-offs before the success


# --- _dispatch_request POST/GET/unsupported (lines 165, 173, 180) -----------

def test_dispatch_get_uses_httpx_get(monkeypatch):
    seen = {}
    monkeypatch.setattr("siege_utilities.geo.isochrones.httpx.get",
                        lambda url, **k: seen.update(url=url, params=k.get("params")) or _Resp({"g": 1}))
    req = {"method": "GET", "url": "http://x/iso", "headers": {}, "params": {"a": 1}, "json": {"b": 2}}
    resp = _dispatch_request(req, 30)
    assert resp.json() == {"g": 1}
    assert seen["params"] == {"a": 1, "b": 2}   # GET merges params+json


def test_dispatch_post_uses_httpx_post(monkeypatch):
    seen = {}
    monkeypatch.setattr("siege_utilities.geo.isochrones.httpx.post",
                        lambda url, **k: seen.update(url=url, json=k.get("json")) or _Resp({"p": 1}))
    req = {"method": "POST", "url": "http://x/iso", "headers": {}, "params": {}, "json": {"b": 2}}
    assert _dispatch_request(req, 30).json() == {"p": 1}
    assert seen["json"] == {"b": 2}


def test_dispatch_unsupported_method_raises():
    req = {"method": "DELETE", "url": "http://x", "headers": {}, "params": {}, "json": {}}
    with pytest.raises(ValueError):
        _dispatch_request(req, 30)


# --- build_isochrone_request provider branch (line 236) ---------------------

def test_build_request_ors_vs_valhalla_differ():
    ors = build_isochrone_request(40.0, -75.0, 5, provider="ors")
    val = build_isochrone_request(40.0, -75.0, 5, provider="valhalla")
    assert ors["provider"] == "openrouteservice"
    assert ors["url"].endswith("/v2/isochrones/driving-car")
    assert ors["json"]["range"] == [300]             # 5 min -> 300 s
    assert val["provider"] == "valhalla"
    assert val["url"].endswith("/isochrone")
    assert val["json"]["contours"] == [{"time": 5.0}]


# --- error-body truncation to 200 chars (lines 379, 387) --------------------

def test_http_error_body_truncated_to_200(monkeypatch):
    body = "E" * 500
    monkeypatch.setattr("siege_utilities.geo.isochrones.httpx.post",
                        lambda *a, **k: _Resp({}, 500, text=body))
    with pytest.raises(IsochroneProviderError) as exc:
        get_isochrone(40.0, -75.0, 5, max_retries=1)
    # message embeds response.text[:200] -> exactly 200 E's, not 201/199/500
    assert "E" * 200 in str(exc.value)
    assert "E" * 201 not in str(exc.value)


def test_non_json_body_truncated_to_200(monkeypatch):
    """The non-JSON-response error also truncates response.text to 200 chars
    (line 387)."""
    body = "Z" * 500

    class _BadJson:
        status_code = 200
        text = body

        def raise_for_status(self):
            pass

        def json(self):
            raise ValueError("not json")

    monkeypatch.setattr("siege_utilities.geo.isochrones.httpx.post", lambda *a, **k: _BadJson())
    with pytest.raises(IsochroneProviderError) as exc:
        get_isochrone(40.0, -75.0, 5, max_retries=1)
    assert "Z" * 200 in str(exc.value)
    assert "Z" * 201 not in str(exc.value)


def test_generic_request_error_raises_immediately(sleeps, monkeypatch):
    """A generic httpx.RequestError (not Timeout/Connect) is not retried — it
    raises IsochroneNetworkError on the first attempt. Kills the ExceptionReplacer
    on the `except httpx.RequestError` clause (line 360)."""
    calls = {"n": 0}

    def _post(*a, **k):
        calls["n"] += 1
        raise httpx.RequestError("protocol error")

    monkeypatch.setattr("siege_utilities.geo.isochrones.httpx.post", _post)
    with pytest.raises(IsochroneNetworkError):
        get_isochrone(40.0, -75.0, 5, max_retries=4)
    assert calls["n"] == 1          # no retry for a non-transient request error
    assert sleeps == []


def test_timeout_seconds_default_is_30(monkeypatch):
    """The default timeout_seconds (30) is passed through to httpx (line 290)."""
    seen = {}
    monkeypatch.setattr("siege_utilities.geo.isochrones.httpx.post",
                        lambda url, **k: seen.update(timeout=k.get("timeout")) or _Resp({"ok": 1}))
    get_isochrone(40.0, -75.0, 5)  # no timeout_seconds arg -> default
    assert seen["timeout"] == 30


# --- provider classes (lines 485, 507, 525, 562, 612, 614) ------------------

def test_provider_is_abstract():
    class _Incomplete(IsochroneProvider):
        pass

    with pytest.raises(TypeError):
        _Incomplete()


def test_ors_provider_defaults():
    p = OpenRouteServiceProvider()
    assert p.timeout_seconds == 30
    assert p.max_retries == iso.ISOCHRONE_DEFAULT_RETRIES == 3


def test_valhalla_provider_defaults():
    p = ValhallaProvider()
    assert p.timeout_seconds == 30
    assert p.max_retries == 3


def test_ors_validate_config_requires_key_on_hosted():
    assert OpenRouteServiceProvider().validate_config() is False          # hosted, no key
    assert OpenRouteServiceProvider(api_key="k").validate_config() is True
    assert OpenRouteServiceProvider(base_url="http://self").validate_config() is True


def test_get_provider_selects_concrete_type():
    assert isinstance(get_provider("ors"), OpenRouteServiceProvider)
    assert isinstance(get_provider("openrouteservice"), OpenRouteServiceProvider)
    assert isinstance(get_provider("valhalla"), ValhallaProvider)
    with pytest.raises(ValueError):
        get_provider("nope")
