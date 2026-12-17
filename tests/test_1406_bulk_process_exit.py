"""An abandoned Summary File download never holds the process (#1406).

Each case runs a child Python process that fetches from a loopback server,
then measures how long the child takes to exit after the interrupt or the
deadline Timeout surfaces. The child talks only to 127.0.0.1.
"""

import http.server
import queue
import signal
import subprocess
import sys
import textwrap
import threading
import time

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="sends SIGINT to a child process, which Windows does not support",
)

EXIT_BOUND = 2.0  # seconds from the surfaced error to process exit
SURFACE_BOUND = 15.0
CHILD = textwrap.dedent("""
    import os
    import sys

    import requests

    from siege_utilities.geo.census import dual_source

    base, cache, timeout, total, repeats = sys.argv[1:6]
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        os.environ.pop(name, None)
    os.environ["NO_PROXY"] = os.environ["no_proxy"] = "*"
    dual_source.SUMMARY_FILE_BASE_URL = base
    request = dict(
        variables=["B01003_001E"], year=2022, dataset="acs1",
        geography="county", state_fips="06", include_moe=False,
    )
    print("started", flush=True)
    for _ in range(int(repeats)):
        source = dual_source.BulkFileSource(
            cache, timeout=float(timeout), total_timeout=float(total),
        )
        try:
            source.fetch(**request)
        except KeyboardInterrupt:
            print("surfaced KeyboardInterrupt", flush=True)
            break
        except requests.exceptions.Timeout:
            print("surfaced Timeout", flush=True)
        else:
            print("surfaced data", flush=True)
""")


class _SlowBody(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length", str(10_000_000))
        self.end_headers()
        try:
            self.wfile.write(b"GEO_ID|B01003_E001\n")
            self.wfile.flush()
            while not self.server.stopping.is_set():
                if self.server.mode == "drip":
                    self.wfile.write(b"0")
                    self.wfile.flush()
                self.server.stopping.wait(0.2)
        except OSError:
            pass  # the client went away


class _Server(http.server.ThreadingHTTPServer):
    daemon_threads = True


@pytest.fixture
def slow_server():
    servers = []

    def start(mode):
        server = _Server(("127.0.0.1", 0), _SlowBody)
        server.mode = mode
        server.stopping = threading.Event()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return f"http://127.0.0.1:{server.server_address[1]}"

    yield start
    for server in servers:
        server.stopping.set()
        server.shutdown()
        server.server_close()


def _read_lines(stream, lines):
    for line in stream:
        lines.put((time.monotonic(), line.strip()))


def _run_child(tmp_path, base, *, timeout, total, repeats=1, interrupt_after=None):
    script = tmp_path / "child.py"
    script.write_text(CHILD, encoding="utf-8")
    cache = tmp_path / "cache"
    child = subprocess.Popen(
        [sys.executable, str(script), base, str(cache), str(timeout), str(total), str(repeats)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    lines = queue.Queue()
    threading.Thread(target=_read_lines, args=(child.stdout, lines), daemon=True).start()
    try:
        _, first = lines.get(timeout=60)
        assert first == "started", first
        if interrupt_after is not None:
            time.sleep(interrupt_after)
            child.send_signal(signal.SIGINT)
        surfaced = []
        for _ in range(1 if interrupt_after is not None else repeats):
            surfaced.append(lines.get(timeout=SURFACE_BOUND))
        last_surfaced_at = surfaced[-1][0]
        try:
            child.wait(timeout=EXIT_BOUND + 10)
        except subprocess.TimeoutExpired:
            pytest.fail(f"child still running {EXIT_BOUND + 10}s after {surfaced[-1][1]!r}")
        exit_delay = time.monotonic() - last_surfaced_at
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=10)
    return [line for _, line in surfaced], exit_delay, cache


@pytest.mark.parametrize("mode, timeout", [("drip", 10), ("stall", 8)])
def test_interrupt_during_bulk_download_exits_promptly(tmp_path, slow_server, mode, timeout):
    surfaced, exit_delay, cache = _run_child(
        tmp_path, slow_server(mode), timeout=timeout, total=60, interrupt_after=0.5,
    )
    assert surfaced == ["surfaced KeyboardInterrupt"]
    assert exit_delay <= EXIT_BOUND, f"exit took {exit_delay:.2f}s after the interrupt surfaced"
    assert list(cache.iterdir()) == []


@pytest.mark.parametrize("repeats", [1, 3])
def test_deadline_timeouts_do_not_hold_process_exit(tmp_path, slow_server, repeats):
    surfaced, exit_delay, cache = _run_child(
        tmp_path, slow_server("drip"), timeout=1, total=1, repeats=repeats,
    )
    assert surfaced == ["surfaced Timeout"] * repeats
    assert exit_delay <= EXIT_BOUND, f"exit took {exit_delay:.2f}s after the last Timeout"
    assert list(cache.iterdir()) == []
