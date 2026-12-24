"""Regression contracts for Census dual-source retrieval (#1406)."""

import asyncio
import hashlib
from io import BytesIO
import logging
import os
from pathlib import Path
import signal
import sys
import threading
import time
from unittest.mock import Mock

import httpx
import pandas as pd
import pytest
import requests

from siege_utilities.geo.census import api as api_module
from siege_utilities.geo.census.api import CensusAPI
from siege_utilities.geo.census.dual_source import (
    AlternationPolicy, ApiSource, BulkFileSource, DualSourceCensusClient,
    Provenance, SUMMARY_FILE_BASE_URL,
)

FIXTURES = Path(__file__).parent / "data" / "summary_file"
TABLES = ("b01003", "b19013")

# The stalled transport blocks for 30s (``release.wait(30)``) while the bulk
# deadline is ~0.3s. The deadline tests below prove the fetch aborts at the
# deadline instead of awaiting the stalled transfer, so the elapsed ceiling only
# needs to sit well below 30s — not near 0.3s. A tight 1.5s ceiling flaked under
# CI load (scheduling jitter pushed a deadline-abort to ~1.71s); 10s keeps a
# large load margin yet still fails loudly if the deadline is ever swallowed and
# the full 30s transfer is awaited (#1406 flake).
_ABORTED_BEFORE_STALL_S = 10.0
URLS = tuple(
    f"{SUMMARY_FILE_BASE_URL}/2022/table-based-SF/data/1YRData/acsdt1y2022-{table}.dat"
    for table in TABLES
)
REQUEST = dict(
    variables=["B01003_001E", "B19013_001E"], year=2022, dataset="acs1",
    geography="county", state_fips="06", include_moe=False,
)
# Independent API wire fixture; the bulk path uses Census pipe-delimited files.
API_ROWS = [
    ["NAME", "B01003_001E", "B19013_001E", "state", "county"],
    ["Alameda County, California", "1628997", "122159", "06", "001"],
    ["Los Angeles County, California", "9721138", "82516", "06", "037"],
    ["San Diego County, California", "3276208", "98928", "06", "073"],
]


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(
        requests.sessions.Session, "request",
        Mock(side_effect=AssertionError("Live network is forbidden")),
    )

    async def forbidden(*args, **kwargs):
        raise AssertionError("Live network is forbidden")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbidden)


@pytest.fixture
def wire(monkeypatch):
    """Intercept only HTTP transport, leaving both source implementations real."""
    def body_for(url):
        return (FIXTURES / url.rsplit("/", 1)[1]).read_bytes()

    bulk_get = Mock(side_effect=body_for)
    api_get = Mock(return_value=API_ROWS)

    def get(url, **kwargs):
        response = requests.Response()
        response.status_code = 200
        response.url = url
        if url.startswith(SUMMARY_FILE_BASE_URL):
            response.raw = BytesIO(bulk_get(url))
        else:
            response.json = lambda: api_get(url)
        return response

    monkeypatch.setattr(requests, "get", get)
    return api_get, bulk_get


@pytest.fixture
def sources(tmp_path):
    api = CensusAPI(api_key="test-secret", cache_dir=tmp_path / "api")
    return ApiSource(api), BulkFileSource(tmp_path / "bulk")


def test_bulk_provenance_lists_both_urls_and_cache_paths(sources, wire):
    _, bulk = sources
    first, live = bulk.fetch(**REQUEST)
    second, cached = BulkFileSource(bulk.cache_dir).fetch(**REQUEST)

    assert live.location == URLS  # Ticket falsifier: neither table can disappear.
    assert cached.location == URLS
    assert live.cache_hit is False
    assert cached.cache_hit is True
    assert live.cache_paths == ()
    assert cached.cache_paths == tuple(str(bulk.cache_dir / url.rsplit("/", 1)[1]) for url in URLS)
    assert cached.url_or_path == cached.cache_paths[0]
    pd.testing.assert_frame_equal(first, second)
    assert wire[1].call_count == 2


def test_partial_bulk_cache_hit_identifies_cached_table(sources, wire):
    _, bulk = sources
    bulk.fetch(**{**REQUEST, "variables": ["B01003_001E"]})
    _, provenance = bulk.fetch(**REQUEST)
    assert provenance.location == URLS
    assert provenance.cache_hit is True
    assert provenance.cache_paths == (str(bulk.cache_dir / "acsdt1y2022-b01003.dat"),)
    assert wire[1].call_count == 2


def test_api_provenance_distinguishes_live_and_parquet_cache(sources, wire):
    api, _ = sources
    _, live = api.fetch(**REQUEST)
    _, cached = api.fetch(**REQUEST)
    assert live.cache_hit is False
    assert cached.cache_hit is True
    assert live.location == cached.location
    assert "for=county:*" in live.location[0]
    assert "test-secret" not in repr(live)
    assert "test-secret" not in repr(cached)
    assert live.cache_paths == ()
    assert len(cached.cache_paths) == 1
    assert Path(cached.cache_paths[0]).is_file()
    assert wire[0].call_count == 1


@pytest.mark.parametrize("operation", ["stat", "unlink"])
def test_expired_parquet_concurrent_deletion_is_a_cache_miss(sources, wire, monkeypatch, operation):
    api, _ = sources
    api.fetch(**REQUEST)
    path, = api.api.cache_dir.glob("*.parquet")
    os.utime(path, (0, 0))
    original_exists = Path.exists
    monkeypatch.setattr(Path, "exists", lambda self: True if self == path else original_exists(self))
    original = getattr(Path, operation)
    raced = False

    def racing(self, *args, **kwargs):
        nonlocal raced
        if self == path and not raced:
            raced = True
            raise FileNotFoundError("another worker removed the expired key")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, operation, racing)
    _, provenance = api.fetch(**REQUEST)
    assert raced
    assert provenance.cache_hit is False
    assert wire[0].call_count == 2


def test_nation_returns_data_through_dual_client(sources, wire):
    api, bulk = sources
    wire[0].return_value = [
        ["NAME", "B01003_001E", "us"], ["United States", "333287557", "1"],
    ]
    request = {**REQUEST, "variables": ["B01003_001E"], "geography": "nation", "state_fips": None}
    frame, provenance = DualSourceCensusClient(api, bulk).fetch(**request)
    assert frame.to_dict("list") == {
        "GEOID": [""], "NAME": ["United States"], "B01003_001E": [333287557],
    }
    assert "for=us:1" in wire[0].call_args.args[0]
    assert provenance.source == "api"
    assert wire[1].call_count == 0


@pytest.mark.parametrize("filters", [{"state_fips": "06"}, {"county_fips": "037"}])
def test_nation_rejects_filters_before_transport(sources, wire, filters):
    with pytest.raises(ValueError, match="Nation geography does not accept state/county filters"):
        DualSourceCensusClient(*sources).fetch(**{
            **REQUEST, "geography": "nation", "state_fips": None, **filters,
        })
    assert wire[0].call_count == wire[1].call_count == 0


def test_consistent_shape_and_provenance_from_independent_wire_fixtures(sources, wire):
    api, bulk = sources
    api_frame, api_origin = DualSourceCensusClient(api, bulk).fetch(**REQUEST)
    wire[0].side_effect = requests.Timeout("force bulk fallback")
    api.api.clear_cache()
    # A fake clock is installed in the retry test; here avoid transport retries.
    api.api._make_request_with_retry = Mock(side_effect=requests.Timeout("force fallback"))
    bulk_frame, bulk_origin = DualSourceCensusClient(
        api, bulk, AlternationPolicy(max_api_attempts=1),
    ).fetch(**REQUEST)
    assert list(api_frame) == list(bulk_frame) == ["GEOID", "NAME", *REQUEST["variables"]]
    assert api_frame.shape == bulk_frame.shape == (3, 4)
    pd.testing.assert_frame_equal(api_frame.drop(columns="NAME"), bulk_frame.drop(columns="NAME"))
    assert api_frame.NAME.notna().all()
    assert bulk_frame.NAME.isna().all()
    assert api_origin.source == "api" and not api_origin.degraded
    assert bulk_origin.source == "bulk" and bulk_origin.degraded
    assert bulk_origin.location == URLS


class FakeClock:
    def __init__(self):
        self.now = 0
        self.sleeps = []

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def test_real_api_timeout_retry_stack_reaches_bulk_with_fake_clock(sources, wire, monkeypatch):
    clock = FakeClock()
    monkeypatch.setattr(api_module, "time", clock)
    wire[0].side_effect = requests.Timeout("transport timed out")
    frame, provenance = DualSourceCensusClient(
        *sources, AlternationPolicy(max_api_attempts=2),
    ).fetch(**REQUEST)
    assert frame.shape == (3, 4)
    # ApiSource owns retries inside CensusAPI, so the client calls it once
    # whatever max_api_attempts says; CensusAPI sleeps only between attempts.
    assert wire[0].call_count == api_module.CENSUS_RETRY_ATTEMPTS
    assert clock.sleeps == [2 ** n for n in range(api_module.CENSUS_RETRY_ATTEMPTS - 1)]
    assert clock.now == sum(clock.sleeps)
    assert provenance.source == "bulk"
    assert provenance.attempts == 2 and provenance.degraded


@pytest.mark.parametrize("corruption", ["truncated", "same_size", "missing_checksum", "invalid_checksum"])
def test_bulk_cache_integrity_failure_redownloads(sources, wire, corruption):
    _, bulk = sources
    first, _ = bulk.fetch(**REQUEST)
    path = bulk.cache_dir / "acsdt1y2022-b01003.dat"
    if corruption == "truncated":
        path.write_bytes(path.read_bytes().splitlines(keepends=True)[0])
    elif corruption == "same_size":
        path.write_bytes(path.read_bytes().replace(b"9721138", b"9999999"))
    elif corruption == "invalid_checksum":
        path.with_suffix(".dat.sha256").write_bytes(b"\xff")
    else:
        for checksum in bulk.cache_dir.glob("*.sha256"):
            checksum.unlink()
    frame, provenance = BulkFileSource(bulk.cache_dir).fetch(**REQUEST)
    pd.testing.assert_frame_equal(first, frame)
    assert wire[1].call_count == (4 if corruption == "missing_checksum" else 3)
    assert provenance.location == URLS


def _seed_bulk_cache(cache_dir, *, with_sidecars):
    """Place Summary File tables in the cache as a pre-#1406 release left them."""
    cache_dir.mkdir(parents=True)
    for url in URLS:
        name = url.rsplit("/", 1)[1]
        content = (FIXTURES / name).read_bytes()
        (cache_dir / name).write_bytes(content)
        if with_sidecars:
            (cache_dir / f"{name}.sha256").write_text(
                hashlib.sha256(content).hexdigest() + "\n", encoding="ascii",
            )


def test_pre_1406_bulk_cache_without_sidecars_is_downloaded_again_once(tmp_path, wire):
    # Every bulk file cached before #1406 has no checksum sidecar, so it is not
    # trusted: the first fetch after upgrading downloads each table again and
    # writes its sidecar, and the next fetch reuses the verified cache.
    cache_dir = tmp_path / "bulk"
    _seed_bulk_cache(cache_dir, with_sidecars=False)
    _, first = BulkFileSource(cache_dir).fetch(**REQUEST)
    assert first.cache_hit is False
    assert wire[1].call_count == len(URLS)
    for url in URLS:
        name = url.rsplit("/", 1)[1]
        sidecar = (cache_dir / f"{name}.sha256").read_text(encoding="ascii").strip()
        assert sidecar == hashlib.sha256((cache_dir / name).read_bytes()).hexdigest()
    _, second = BulkFileSource(cache_dir).fetch(**REQUEST)
    assert second.cache_hit is True
    assert wire[1].call_count == len(URLS)


def _seed_one_table(cache_dir):
    name = "acsdt1y2022-b01003.dat"
    cache_dir.mkdir(parents=True)
    content = (FIXTURES / name).read_bytes()
    (cache_dir / name).write_bytes(content)
    return name, content


def test_sidecar_path_that_is_a_directory_downloads_again_and_returns_data(tmp_path, wire, caplog):
    # An unusable sidecar is treated like a missing one. If the new sidecar
    # cannot be written either, the downloaded table is still returned and is
    # published without a sidecar, so the next fetch downloads it again.
    cache_dir = tmp_path / "bulk"
    name, _ = _seed_one_table(cache_dir)
    (cache_dir / f"{name}.sha256").mkdir()
    request = {**REQUEST, "variables": ["B01003_001E"]}
    with caplog.at_level(logging.WARNING, logger="siege_utilities.geo.census.dual_source"):
        frame, provenance = BulkFileSource(cache_dir).fetch(**request)
    assert frame["B01003_001E"].tolist() == [1628997, 9721138, 3276208]
    assert provenance.cache_hit is False
    assert wire[1].call_count == 1
    assert sorted(path.name for path in cache_dir.iterdir()) == [name, f"{name}.sha256"]
    assert (cache_dir / f"{name}.sha256").is_dir()
    assert any("Could not write checksum sidecar" in record.getMessage() for record in caplog.records)
    _, again = BulkFileSource(cache_dir).fetch(**request)
    assert again.cache_hit is False
    assert wire[1].call_count == 2


@pytest.mark.skipif(
    sys.platform == "win32" or os.geteuid() == 0,
    reason="needs POSIX permissions that bind the current user",
)
def test_unreadable_sidecar_downloads_again_and_is_replaced(tmp_path, wire):
    cache_dir = tmp_path / "bulk"
    name, content = _seed_one_table(cache_dir)
    sidecar = cache_dir / f"{name}.sha256"
    sidecar.write_text(hashlib.sha256(content).hexdigest() + "\n", encoding="ascii")
    sidecar.chmod(0)
    request = {**REQUEST, "variables": ["B01003_001E"]}
    try:
        frame, provenance = BulkFileSource(cache_dir).fetch(**request)
    finally:
        if sidecar.exists():
            sidecar.chmod(0o600)
    assert frame["B01003_001E"].tolist() == [1628997, 9721138, 3276208]
    assert provenance.cache_hit is False
    assert wire[1].call_count == 1
    assert sidecar.read_text(encoding="ascii").strip() == hashlib.sha256(content).hexdigest()
    _, again = BulkFileSource(cache_dir).fetch(**request)
    assert again.cache_hit is True
    assert wire[1].call_count == 1


@pytest.mark.parametrize("sidecar_state", ["missing", "unreadable", "utf16"])
def test_unusable_sidecar_warns_once_naming_it_and_missing_sidecar_does_not_warn(
    tmp_path, wire, caplog, monkeypatch, sidecar_state,
):
    # A missing sidecar is the normal first-download case and stays quiet. A
    # sidecar that exists but cannot be read or decoded is logged once, naming
    # the sidecar and the error class, and the table is downloaded again.
    cache_dir = tmp_path / "bulk"
    name, content = _seed_one_table(cache_dir)
    sidecar = cache_dir / f"{name}.sha256"
    error_class = None
    if sidecar_state == "utf16":
        sidecar.write_bytes(hashlib.sha256(content).hexdigest().encode("utf-16"))
        error_class = "UnicodeDecodeError"
    elif sidecar_state == "unreadable":
        sidecar.write_text(hashlib.sha256(content).hexdigest() + "\n", encoding="ascii")
        real_read_text = Path.read_text

        def read_text(self, *args, **kwargs):
            if self == sidecar:
                raise PermissionError(13, "Permission denied", str(self))
            return real_read_text(self, *args, **kwargs)

        monkeypatch.setattr(Path, "read_text", read_text)
        error_class = "PermissionError"
    request = {**REQUEST, "variables": ["B01003_001E"]}
    with caplog.at_level(logging.DEBUG, logger="siege_utilities.geo.census.dual_source"):
        frame, provenance = BulkFileSource(cache_dir).fetch(**request)
    assert frame["B01003_001E"].tolist() == [1628997, 9721138, 3276208]
    assert provenance.cache_hit is False
    assert wire[1].call_count == 1
    warnings = [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]
    if error_class is None:
        assert warnings == []
    else:
        assert len(warnings) == 1
        assert str(sidecar) in warnings[0]
        assert f"({error_class})" in warnings[0]


@pytest.mark.parametrize("sidecar_writable", [True, False])
def test_cached_message_only_when_the_sidecar_was_written(tmp_path, wire, caplog, sidecar_writable):
    cache_dir = tmp_path / "bulk"
    name, _ = _seed_one_table(cache_dir)
    if not sidecar_writable:
        (cache_dir / f"{name}.sha256").mkdir()
    with caplog.at_level(logging.INFO, logger="siege_utilities.geo.census.dual_source"):
        BulkFileSource(cache_dir).fetch(**{**REQUEST, "variables": ["B01003_001E"]})
    messages = [record.getMessage() for record in caplog.records]
    assert any(message.startswith("Cached Summary File") for message in messages) is sidecar_writable
    assert any("Could not write checksum sidecar" in message for message in messages) is not sidecar_writable


def test_bulk_cache_with_matching_preseeded_sidecars_is_reused(tmp_path, wire):
    # A `<file>.sha256` sidecar holding the file's hex SHA-256 digest marks an
    # existing cached table as trusted, so no download happens.
    cache_dir = tmp_path / "bulk"
    _seed_bulk_cache(cache_dir, with_sidecars=True)
    _, provenance = BulkFileSource(cache_dir).fetch(**REQUEST)
    assert provenance.cache_hit is True
    assert provenance.cache_paths == tuple(
        str(cache_dir / url.rsplit("/", 1)[1]) for url in URLS
    )
    assert wire[1].call_count == 0


class _StalledBody:
    """A response body whose reads block (or drip) until the test releases it."""

    def __init__(self, release, mode):
        self.release = release
        self.mode = mode
        self.pending = [b"GEO_ID|B01003_E001\n"]
        self.drip = list(b"0500000US06037|9721138\n")

    def read(self, size=-1):
        if self.pending:
            return self.pending.pop(0)
        if self.mode == "slow_drip" and self.drip:
            time.sleep(0.05)
            return bytes([self.drip.pop(0)])
        self.release.wait(30)
        return b""

    def close(self):
        """Called by requests.Response.close()."""


@pytest.fixture
def stalled_transport(monkeypatch):
    """Patch requests.get with a transfer that stalls in headers, body or drips."""
    release = threading.Event()
    calls = []

    def install(mode):
        def get(url, **kwargs):
            calls.append(url)
            if mode == "headers":
                release.wait(30)
            response = requests.Response()
            response.status_code = 200
            response.url = url
            response.raw = _StalledBody(release, mode)
            return response

        monkeypatch.setattr(requests, "get", get)
        return calls

    yield install
    release.set()  # let abandoned worker threads finish


@pytest.mark.parametrize("stall", ["headers", "body", "slow_drip"])
def test_bulk_deadline_raises_requests_timeout_without_waiting_for_the_transfer(
    tmp_path, stalled_transport, stall,
):
    stalled_transport(stall)
    source = BulkFileSource(tmp_path, timeout=0.2, total_timeout=0.3)
    started = time.monotonic()
    with pytest.raises(requests.Timeout) as raised:
        source.fetch(**{**REQUEST, "variables": ["B01003_001E"]})
    assert time.monotonic() - started < _ABORTED_BEFORE_STALL_S
    assert type(raised.value) is not TimeoutError
    assert "Summary File" in str(raised.value)
    assert list(tmp_path.iterdir()) == []


def test_stalled_bulk_primary_falls_back_after_the_deadline(tmp_path, stalled_transport):
    stalled_transport("body")
    frame = pd.DataFrame({"GEOID": ["06037"], "NAME": ["Los Angeles"], "B01003_001E": [1]})
    secondary = Mock()
    secondary.name = "api"
    secondary.fetch.return_value = (frame, Provenance("api", None, 1, False))
    client = DualSourceCensusClient(
        BulkFileSource(tmp_path, timeout=0.2, total_timeout=0.3), secondary,
        AlternationPolicy(max_api_attempts=1),
    )
    started = time.monotonic()
    result, provenance = client.fetch(**{**REQUEST, "variables": ["B01003_001E"]})
    assert time.monotonic() - started < _ABORTED_BEFORE_STALL_S
    assert result is frame
    assert provenance.degraded and provenance.attempts == 2
    secondary.fetch.assert_called_once()


@pytest.mark.skipif(sys.platform == "win32", reason="needs POSIX SIGINT delivery")
def test_interrupt_during_stalled_bulk_download_is_not_held(tmp_path, stalled_transport, monkeypatch):
    stalled_transport("body")
    previous = signal.signal(signal.SIGINT, signal.default_int_handler)
    timer = threading.Timer(0.3, os.kill, args=(os.getpid(), signal.SIGINT))
    source = BulkFileSource(tmp_path, timeout=30, total_timeout=30)
    started = time.monotonic()
    timer.start()
    try:
        with pytest.raises(KeyboardInterrupt):
            source.fetch(**{**REQUEST, "variables": ["B01003_001E"]})
        elapsed = time.monotonic() - started
    finally:
        timer.cancel()
        signal.signal(signal.SIGINT, previous)
    assert elapsed < _ABORTED_BEFORE_STALL_S
    assert list(tmp_path.iterdir()) == []


def test_failing_partial_file_cleanup_does_not_replace_the_timeout(
    tmp_path, stalled_transport, monkeypatch,
):
    # Windows refuses to delete a file the abandoned worker still holds open.
    stalled_transport("body")
    real_unlink = Path.unlink

    def unlink(self, *args, **kwargs):
        if self.suffix == ".part":
            raise PermissionError(13, "file is in use", str(self))
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink)
    source = BulkFileSource(tmp_path, timeout=0.2, total_timeout=0.3)
    with pytest.raises(requests.Timeout, match="did not finish within"):
        source.fetch(**{**REQUEST, "variables": ["B01003_001E"]})


def test_worker_start_failure_closes_the_partial_file(tmp_path, monkeypatch):
    from siege_utilities.geo.census import dual_source as dual_source_module

    opened = []
    real_tempfile = dual_source_module.NamedTemporaryFile
    real_start = threading.Thread.start

    def tracking(*args, **kwargs):
        handle = real_tempfile(*args, **kwargs)
        opened.append(handle)
        return handle

    def start(self):
        if self.name == "census-summary-file":
            raise RuntimeError("can't start new thread")
        return real_start(self)

    monkeypatch.setattr(dual_source_module, "NamedTemporaryFile", tracking)
    monkeypatch.setattr(threading.Thread, "start", start)
    with pytest.raises(RuntimeError, match="can't start new thread"):
        BulkFileSource(tmp_path).fetch(**{**REQUEST, "variables": ["B01003_001E"]})
    assert [handle.closed for handle in opened] == [True]
    assert list(tmp_path.iterdir()) == []


@pytest.fixture
def chunked_trickle(monkeypatch):
    """A body that yields a small chunk every 0.1 s, forever, at the chunk level."""
    produced = []

    def get(url, **kwargs):
        response = requests.Response()
        response.status_code = 200
        response.url = url
        response.raw = BytesIO(b"")

        def iter_content(chunk_size=1, decode_unicode=False):
            yield b"GEO_ID|B01003_E001\n"
            while True:
                time.sleep(0.1)
                produced.append(time.monotonic())
                yield b"0" * 10

        response.iter_content = iter_content
        return response

    monkeypatch.setattr(requests, "get", get)
    return produced


def test_in_worker_deadline_stops_a_chunked_trickle(tmp_path, chunked_trickle):
    # The caller's own wait here is 5.3 s; the worker's per-chunk deadline
    # check must end the transfer at about total_timeout instead.
    source = BulkFileSource(tmp_path, timeout=5, total_timeout=0.3)
    started = time.monotonic()
    with pytest.raises(requests.Timeout, match="total download timeout after 0.3s"):
        source.fetch(**{**REQUEST, "variables": ["B01003_001E"]})
    assert time.monotonic() - started < 2
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="needs POSIX SIGINT delivery")
def test_abandoned_worker_stops_at_its_next_chunk(tmp_path, chunked_trickle):
    previous = signal.signal(signal.SIGINT, signal.default_int_handler)
    timer = threading.Timer(0.3, os.kill, args=(os.getpid(), signal.SIGINT))
    source = BulkFileSource(tmp_path, timeout=30, total_timeout=30)
    timer.start()
    try:
        with pytest.raises(KeyboardInterrupt):
            source.fetch(**{**REQUEST, "variables": ["B01003_001E"]})
    finally:
        timer.cancel()
        signal.signal(signal.SIGINT, previous)
    time.sleep(0.5)  # several chunk intervals
    workers = [t for t in threading.enumerate() if t.name == "census-summary-file"]
    consumed = len(chunked_trickle)
    time.sleep(0.5)
    assert workers == []
    assert len(chunked_trickle) == consumed
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("value", [0, -1, float("inf"), float("nan")])
def test_bulk_total_timeout_requires_finite_positive_value(value):
    with pytest.raises(ValueError, match="total_timeout must be finite and positive"):
        BulkFileSource(total_timeout=value)


def _serve_body(monkeypatch, body, content_length):
    def get(url, **kwargs):
        response = requests.Response()
        response.status_code = 200
        response.url = url
        response.headers["Content-Length"] = content_length
        response.raw = BytesIO(body)
        return response

    monkeypatch.setattr(requests, "get", get)


def test_content_length_mismatch_never_publishes_cache(tmp_path, monkeypatch):
    body = b"GEO_ID|B01003_E001\n0500000US06037|1\n"
    _serve_body(monkeypatch, body, str(len(body) + 10))
    with pytest.raises(OSError, match="Incomplete Summary File"):
        BulkFileSource(tmp_path).fetch(**{**REQUEST, "variables": ["B01003_001E"]})
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("content_length", ["12abc", "", "3.5", "٣"])
def test_non_integer_content_length_is_treated_as_unknown(tmp_path, monkeypatch, content_length):
    body = b"GEO_ID|B01003_E001\n0500000US06037|1\n"
    _serve_body(monkeypatch, body, content_length)
    frame, provenance = BulkFileSource(tmp_path).fetch(**{**REQUEST, "variables": ["B01003_001E"]})
    assert frame["B01003_001E"].tolist() == [1]
    assert provenance.cache_hit is False
    assert (tmp_path / "acsdt1y2022-b01003.dat.sha256").is_file()


def test_sync_bulk_fetch_works_inside_running_event_loop(sources, wire):
    async def caller():
        return sources[1].fetch(**REQUEST)

    frame, provenance = asyncio.run(caller())
    assert frame.shape == (3, 4)
    assert provenance.location == URLS


def test_django_cache_provenance_is_per_return(tmp_path, wire):
    from django.core.cache import cache

    api = CensusAPI(api_key="test-secret", cache_backend="django")
    key = api._generate_cache_key(REQUEST["variables"], 2022, "acs1", "county", "06", None)
    cache.delete(f"census_api:{key}")
    try:
        source = ApiSource(api)
        live_frame, live = source.fetch(**REQUEST)
        _, cached = source.fetch(**REQUEST)
        assert live.cache_hit is False
        assert live_frame.attrs["census_source"]["cache_hit"] is False
        assert cached.cache_hit is True
        assert cached.cache_paths == (f"django:census_api:{key}",)
        assert live.location == cached.location
        assert wire[0].call_count == 1
    finally:
        cache.delete(f"census_api:{key}")


# A synthetic 40-character key and the malformed shapes of test_1996: a quoted,
# padded or prefixed key slips past URL redaction, so provenance must never be
# built from a URL that contains the key.
KEY_CORE = "6c1e2d3f4a5b69788796a5b4c3d2e1f0a9b8c7d6"
_KEY_A, _KEY_B = KEY_CORE[:20], KEY_CORE[20:]
MALFORMED_KEYS = {
    "plain": KEY_CORE,
    "double_quoted": f'"{KEY_CORE}"',
    "single_quoted": f"'{KEY_CORE}'",
    "leading_space": f" {KEY_CORE}",
    "trailing_newline": f"{KEY_CORE}\n",
    "inner_space": f"{_KEY_A} {_KEY_B}",
    "angle_brackets": f"<{KEY_CORE}>",
    "key_equals_prefix": f"key={KEY_CORE}",
    "inner_ampersand": f"{_KEY_A}&{_KEY_B}",
    "inner_hash": f"{_KEY_A}#{_KEY_B}",
    "inner_percent": f"{_KEY_A}%{_KEY_B}",
    "inner_question_mark": f"{_KEY_A}?{_KEY_B}",
    "parenthesised": f"({KEY_CORE})",
    "bearer_prefix": f"Bearer {KEY_CORE}",
}


def _key_fragments(text):
    """Every run of 8 or more consecutive key characters found in text."""
    return [KEY_CORE[i:i + 8] for i in range(len(KEY_CORE) - 7) if KEY_CORE[i:i + 8] in text]


@pytest.mark.parametrize("path", ["live", "cache_hit"])
@pytest.mark.parametrize("shape", list(MALFORMED_KEYS))
def test_api_provenance_never_carries_any_part_of_the_api_key(tmp_path, wire, shape, path):
    cache_dir = tmp_path / "api"
    if path == "cache_hit":
        # Warm the cache with a well-formed key; the cache key ignores the key.
        ApiSource(CensusAPI(api_key=KEY_CORE, cache_dir=cache_dir)).fetch(**REQUEST)
    api = CensusAPI(api_key=MALFORMED_KEYS[shape], cache_dir=cache_dir)
    frame, provenance = ApiSource(api).fetch(**REQUEST)
    assert provenance.cache_hit is (path == "cache_hit")
    assert wire[0].call_count == 1
    saved = tmp_path / "saved.parquet"
    frame.to_parquet(saved)
    surfaces = {
        "attrs": repr(frame.attrs),
        "provenance": repr(provenance),
        "parquet": saved.read_bytes().decode("latin-1"),
    }
    leaks = {name: _key_fragments(text) for name, text in surfaces.items()}
    assert {name: found for name, found in leaks.items() if found} == {}
    assert provenance.location == frame.attrs["census_source"]["location"]
    assert all(location.endswith("&key=[REDACTED]") for location in provenance.location)
