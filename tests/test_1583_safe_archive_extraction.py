"""Bounded, streaming archive extraction (#1583).

``_safe_extractall`` and ``_stream_zip_member`` replace raw ``extractall`` and
``dst.write(src.read())`` at the third-party-archive call sites (RDH, NCES,
QCEW) so a zip bomb cannot fill the disk or exhaust RAM. These tests fail
against the pre-#1583 behaviour (unbounded extractall / whole-member read).
"""
from __future__ import annotations

import io
import zipfile

import pytest

from siege_utilities.files.paths import (
    _bounded_copy,
    _safe_extractall,
    _stream_zip_member,
)


def _make_zip(members: dict[str, bytes]) -> io.BytesIO:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    buf.seek(0)
    return buf


# ── _bounded_copy ─────────────────────────────────────────────────────────

def test_bounded_copy_streams_within_limit():
    src = io.BytesIO(b"x" * 5000)
    dst = io.BytesIO()
    copied = _bounded_copy(src, dst, limit=10_000)
    assert copied == 5000
    assert dst.getvalue() == b"x" * 5000


def test_bounded_copy_raises_when_actual_bytes_exceed_limit():
    # Guards against a lying Zip header: the real decompressed stream is capped,
    # not just the declared file_size.
    src = io.BytesIO(b"x" * 20_000)
    dst = io.BytesIO()
    with pytest.raises(ValueError, match="uncompressed limit"):
        _bounded_copy(src, dst, limit=8192)


# ── _check_zip_bounds / _safe_extractall ────────────────────────────────────

def test_safe_extractall_rejects_oversized_declared_total(tmp_path):
    zf_buf = _make_zip({"a.csv": b"0" * 100_000})
    with zipfile.ZipFile(zf_buf) as zf:
        with pytest.raises(ValueError, match="uncompressed bytes"):
            _safe_extractall(zf, tmp_path, max_total_bytes=1024)


def test_safe_extractall_rejects_too_many_members(tmp_path):
    zf_buf = _make_zip({f"m{i}.txt": b"x" for i in range(20)})
    with zipfile.ZipFile(zf_buf) as zf:
        with pytest.raises(ValueError, match="member limit"):
            _safe_extractall(zf, tmp_path, max_members=5)


def test_safe_extractall_extracts_within_bounds(tmp_path):
    zf_buf = _make_zip({"data/a.csv": b"hello", "data/b.csv": b"world"})
    with zipfile.ZipFile(zf_buf) as zf:
        _safe_extractall(zf, tmp_path)
    assert (tmp_path / "data" / "a.csv").read_bytes() == b"hello"
    assert (tmp_path / "data" / "b.csv").read_bytes() == b"world"


def test_safe_extractall_keeps_absolute_member_inside_dest(tmp_path):
    # An absolute member name must not escape ``dest`` (CPython strips it; the
    # helper writes through _zip_member_write_path, which mirrors that).
    zf_buf = _make_zip({"/etc/evil.txt": b"nope"})
    with zipfile.ZipFile(zf_buf) as zf:
        _safe_extractall(zf, tmp_path)
    written = list(tmp_path.rglob("*.txt"))
    assert written, "member was not extracted"
    for p in written:
        assert tmp_path.resolve() in p.resolve().parents


def test_safe_extractall_enforces_total_across_members_while_streaming(tmp_path):
    # Declared sizes pass the pre-check, but the running total during streaming
    # still caps the aggregate (defence in depth).
    zf_buf = _make_zip({"a.bin": b"a" * 6000, "b.bin": b"b" * 6000})
    with zipfile.ZipFile(zf_buf) as zf:
        with pytest.raises(ValueError):
            _safe_extractall(zf, tmp_path, max_total_bytes=10_000)


# ── _stream_zip_member ──────────────────────────────────────────────────────

def test_stream_zip_member_writes_streamed(tmp_path):
    zf_buf = _make_zip({"only.csv": b"col\n1\n2\n"})
    out = tmp_path / "out.csv"
    with zipfile.ZipFile(zf_buf) as zf, open(out, "wb") as dst:
        n = _stream_zip_member(zf, "only.csv", dst)
    assert n == len(b"col\n1\n2\n")
    assert out.read_bytes() == b"col\n1\n2\n"


def test_stream_zip_member_rejects_oversized_declared_member(tmp_path):
    zf_buf = _make_zip({"big.csv": b"0" * 50_000})
    out = tmp_path / "out.csv"
    with zipfile.ZipFile(zf_buf) as zf, open(out, "wb") as dst:
        with pytest.raises(ValueError, match="exceeding"):
            _stream_zip_member(zf, "big.csv", dst, max_bytes=1024)


def test_stream_zip_member_accepts_zipinfo(tmp_path):
    zf_buf = _make_zip({"only.csv": b"abc"})
    out = tmp_path / "out.csv"
    with zipfile.ZipFile(zf_buf) as zf, open(out, "wb") as dst:
        info = zf.getinfo("only.csv")
        _stream_zip_member(zf, info, dst)
    assert out.read_bytes() == b"abc"
