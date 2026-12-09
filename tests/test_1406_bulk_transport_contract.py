"""Summary File downloads keep the requests transport contract (#1406).

These tests talk only to a loopback server on 127.0.0.1, with proxies
disabled, so they need no network access.
"""

import http.server
from pathlib import Path
import shutil
import ssl
import subprocess
import threading

import pytest
import requests

from siege_utilities.geo.census import dual_source

FIXTURE = Path(__file__).parent / "data" / "summary_file" / "acsdt1y2022-b01003.dat"
REQUEST = dict(
    variables=["B01003_001E"], year=2022, dataset="acs1",
    geography="county", state_fips="06", include_moe=False,
)
CA_VARIABLES = ("REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "SSL_CERT_FILE", "SSL_CERT_DIR")
PROXY_VARIABLES = (
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy",
)
CERT_CONFIG = """\
[req]
distinguished_name = dn
x509_extensions = v3
prompt = no

[dn]
CN = localhost

[v3]
subjectAltName = DNS:localhost,IP:127.0.0.1
basicConstraints = critical,CA:TRUE
"""


class _Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        status = self.server.status
        body = FIXTURE.read_bytes() if status == 200 else b"Summary File request failed"
        self.server.hits.append(self.path)
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _LoopbackServer(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        """A refused TLS handshake is an expected outcome in one test."""


@pytest.fixture
def loopback_env(monkeypatch):
    for name in CA_VARIABLES + PROXY_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_PROXY", "*")
    monkeypatch.setenv("no_proxy", "*")


@pytest.fixture
def serve(monkeypatch, loopback_env):
    servers = []

    def start(*, status=200, certificate=None):
        server = _LoopbackServer(("127.0.0.1", 0), _Handler)
        server.status = status
        server.hits = []
        scheme = "http"
        if certificate is not None:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(*certificate)
            server.socket = context.wrap_socket(server.socket, server_side=True)
            scheme = "https"
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        monkeypatch.setattr(
            dual_source, "SUMMARY_FILE_BASE_URL",
            f"{scheme}://127.0.0.1:{server.server_address[1]}",
        )
        return server

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


@pytest.fixture
def private_ca(tmp_path):
    """A throwaway self-signed CA for localhost, made for this test only."""
    openssl = shutil.which("openssl")
    if openssl is None:
        pytest.skip("openssl is required to make a throwaway certificate")
    config = tmp_path / "req.cnf"
    config.write_text(CERT_CONFIG, encoding="ascii")
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
         "-config", str(config), "-keyout", str(key), "-out", str(cert)],
        check=True, capture_output=True, timeout=30,
    )
    return cert, key


@pytest.mark.parametrize("variable", ["REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"])
def test_bulk_download_honours_ca_bundle_variable(
    tmp_path, serve, private_ca, monkeypatch, variable,
):
    server = serve(certificate=private_ca)
    monkeypatch.setenv(variable, str(private_ca[0]))
    frame, provenance = dual_source.BulkFileSource(
        tmp_path / "bulk", timeout=5, total_timeout=10,
    ).fetch(**REQUEST)
    assert len(frame) == 3
    assert provenance.source == "bulk"
    assert len(server.hits) == 1


def test_bulk_download_from_untrusted_ca_raises_requests_ssl_error(tmp_path, serve, private_ca):
    serve(certificate=private_ca)
    with pytest.raises(requests.exceptions.SSLError):
        dual_source.BulkFileSource(tmp_path / "bulk", timeout=5, total_timeout=10).fetch(**REQUEST)
    assert not (tmp_path / "bulk" / "acsdt1y2022-b01003.dat").exists()


@pytest.mark.parametrize("status", [404, 500])
def test_bulk_http_error_keeps_its_response(tmp_path, serve, status):
    server = serve(status=status)
    with pytest.raises(requests.HTTPError) as raised:
        dual_source.BulkFileSource(tmp_path / "bulk", timeout=5, total_timeout=10).fetch(**REQUEST)
    assert raised.value.response is not None
    assert raised.value.response.status_code == status
    assert len(server.hits) == 1
