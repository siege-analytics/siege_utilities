"""RDH ZIP extraction must be atomic and cache-aware (#1925).

An interrupted extractall must not leave a partial directory that the next
call treats as complete, and a cache hit must not re-extract (rewrite members
in place) where a concurrent reader could observe a half-written member.
"""

import zipfile
from pathlib import Path

import pytest

from siege_utilities.geo.providers import redistricting_data_hub as rdh
from siege_utilities.geo.providers.redistricting_data_hub import RDHClient


def _make_zip(path: Path, members: dict[str, bytes]) -> None:
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)


@pytest.fixture
def client(tmp_path):
    with RDHClient(username="u", password="p", cache_dir=tmp_path) as c:
        yield c


def _zip(tmp_path, stem="precincts", members=None):
    members = members or {"precincts.shp": b"SHP", "precincts.dbf": b"DBF"}
    zp = tmp_path / f"{stem}.zip"
    _make_zip(zp, members)
    return zp


def test_first_extraction_publishes_complete_dir_with_marker(client, tmp_path):
    zp = _zip(tmp_path)
    out = client._extract_zip(zp, tmp_path)
    assert out == tmp_path / "precincts"
    assert (out / "precincts.shp").read_bytes() == b"SHP"
    assert (out / "precincts.dbf").read_bytes() == b"DBF"
    assert (out / rdh.RDHClient._EXTRACT_MARKER).is_file()
    # No leftover temp directories.
    assert not list(tmp_path.glob("precincts.*.part"))
    assert not list(tmp_path.glob("precincts.*.old"))


def test_interrupted_first_extraction_leaves_no_partial_dir(client, tmp_path, monkeypatch):
    zp = _zip(tmp_path)

    def _boom(zf, dest, **kw):
        # Simulate an interrupt partway (a member may already be on disk in the
        # temp dir, but the final dir must never appear).
        Path(dest, "precincts.shp").write_bytes(b"SHP")
        raise OSError("disk full")

    monkeypatch.setattr(rdh, "_safe_extractall", _boom)
    with pytest.raises(OSError):
        client._extract_zip(zp, tmp_path)
    # The final directory was never published.
    assert not (tmp_path / "precincts").exists()
    assert not list(tmp_path.glob("precincts.*.part"))
    assert not list(tmp_path.glob("precincts.*.old"))


def test_cache_hit_does_not_reextract(client, tmp_path, monkeypatch):
    zp = _zip(tmp_path)
    client._extract_zip(zp, tmp_path)  # first, real extraction

    calls = []
    real = rdh._safe_extractall

    def _spy(zf, dest, **kw):
        calls.append(dest)
        return real(zf, dest, **kw)

    monkeypatch.setattr(rdh, "_safe_extractall", _spy)
    out = client._extract_zip(zp, tmp_path)  # marker matches -> no extraction
    assert out == tmp_path / "precincts"
    assert calls == [], "cache hit must not re-extract"


def test_interrupted_reextraction_keeps_previous_complete_dir(client, tmp_path, monkeypatch):
    zp = _zip(tmp_path)
    out = client._extract_zip(zp, tmp_path)  # complete extraction
    # Invalidate the marker so the next call must re-extract.
    (out / rdh.RDHClient._EXTRACT_MARKER).unlink()

    def _boom(zf, dest, **kw):
        raise OSError("interrupted")

    monkeypatch.setattr(rdh, "_safe_extractall", _boom)
    with pytest.raises(OSError):
        client._extract_zip(zp, tmp_path)
    # The previous complete extraction is still intact.
    assert (tmp_path / "precincts" / "precincts.shp").read_bytes() == b"SHP"
    assert (tmp_path / "precincts" / "precincts.dbf").read_bytes() == b"DBF"
    assert not list(tmp_path.glob("precincts.*.part"))
    assert not list(tmp_path.glob("precincts.*.old"))


def test_stale_marker_triggers_reextraction(client, tmp_path):
    zp = _zip(tmp_path)
    out = client._extract_zip(zp, tmp_path)
    marker = out / rdh.RDHClient._EXTRACT_MARKER
    # A marker from a different archive (wrong fingerprint) must not count.
    marker.write_text('{"size": 1, "mtime_ns": 1}')
    # Rewrite the archive with new content, then re-extract.
    _make_zip(zp, {"precincts.shp": b"NEWSHP", "precincts.dbf": b"DBF"})
    out2 = client._extract_zip(zp, tmp_path)
    assert (out2 / "precincts.shp").read_bytes() == b"NEWSHP"
