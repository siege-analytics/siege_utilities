"""#1572 — network calls carry a bounded timeout, enforced by the CI class guard.

Two parts:
- The `check_unbounded_io` class guard now flags `psycopg2.connect` without
  `connect_timeout` and `read_file`/`read_csv`/... of a remote (http) argument.
- `GADMProvider.get_boundary` downloads through a bounded request to a local
  temp file and reads that, instead of handing a remote `/vsicurl` URL to GDAL
  (which has no overall timeout).
"""
import importlib.util
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def scanner():
    spec = importlib.util.spec_from_file_location(
        "gate_check_unbounded_io_1572", REPO / "scripts" / "check_unbounded_io.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _scan(scanner, tmp_path, source):
    path = tmp_path / "fixture.py"
    path.write_text(source, encoding="utf-8")
    return {label for _, label in scanner.scan_file(path)}


# --- CI class guard: new surfaces -----------------------------------------

def test_guard_flags_psycopg2_connect_without_connect_timeout(scanner, tmp_path):
    hits = _scan(scanner, tmp_path, "import psycopg2\npsycopg2.connect(dsn)\n")
    assert any("psycopg2.connect" in h for h in hits)


def test_guard_passes_psycopg2_connect_with_connect_timeout(scanner, tmp_path):
    hits = _scan(scanner, tmp_path,
                 "import psycopg2\npsycopg2.connect(dsn, connect_timeout=30)\n")
    assert hits == set()


def test_guard_flags_remote_read_file_literal(scanner, tmp_path):
    hits = _scan(scanner, tmp_path,
                 "import geopandas as gpd\ngpd.read_file('https://x/y.geojson')\n")
    assert any("read_file" in h for h in hits)


def test_guard_flags_remote_read_csv_named(scanner, tmp_path):
    hits = _scan(scanner, tmp_path,
                 "import pandas as pd\npd.read_csv(http_source)\n")
    assert any("read_csv" in h for h in hits)


def test_guard_passes_local_read_file(scanner, tmp_path):
    hits = _scan(scanner, tmp_path,
                 "import geopandas as gpd\ngpd.read_file(local_path)\n")
    assert hits == set()


# --- GADM download-first ---------------------------------------------------

class _DummyGDF:
    empty = False


@pytest.mark.parametrize("level,expect_zip", [("country", False), ("admin1", True)])
def test_gadm_get_boundary_downloads_with_bounded_timeout(monkeypatch, level, expect_zip):
    geopandas = pytest.importorskip("geopandas")
    import siege_utilities.files.remote as remote
    from siege_utilities.geo.providers.boundary_providers import GADMProvider

    recorded = {}

    def fake_download(url, local, *args, timeout=None, **kwargs):
        recorded["url"] = url
        recorded["timeout"] = timeout
        Path(local).write_bytes(b"")  # let the flow proceed
        return str(local)

    read_targets = []
    monkeypatch.setattr(remote, "download_file", fake_download)
    monkeypatch.setattr(geopandas, "read_file",
                        lambda target, *a, **k: read_targets.append(str(target)) or _DummyGDF())

    GADMProvider().get_boundary(level=level, country_code="USA")

    # Bounded download was used, pointing at the real http URL (not /vsicurl).
    assert recorded["timeout"] is not None and recorded["timeout"] > 0
    assert recorded["url"].startswith("http")
    assert "/vsicurl/" not in recorded["url"]
    # The read happens on a LOCAL path — never the remote /vsicurl URL.
    assert "/vsicurl/" not in read_targets[0]
    assert read_targets[0].startswith("/vsizip/") == expect_zip
