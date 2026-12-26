"""#2519 — tamper harness for the check_wheel_contents gate (part of #2417/#2263).

The wheel-contents gate needs a built wheel, so #2417 split it out. These drive
its pure entrypoint ``check_wheel(wheel, required)`` against crafted zips: a
clean wheel is GREEN (no problems) and each distinct violation it is supposed to
catch makes it RED. ``required`` is passed in, so the fixtures are self-contained
and version-robust (they do not depend on the real tree's data globs). A final
test builds the real wheel and asserts the gate passes it, so the gate is proven
non-vacuous end to end.

Tamper check: delete any one problem branch in ``check_wheel`` and the matching
``_red`` case below goes from RED to (wrongly) GREEN.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_wheel_contents.py"
pytestmark = pytest.mark.unit


def _load():
    spec = importlib.util.spec_from_file_location("_gate_wheel_contents", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_gate = _load()
PKG = _gate.PACKAGE  # "siege_utilities"
_REQUIRED = {f"{PKG}/py.typed"}


def _make_wheel(path: Path, members: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return path


def _clean_members() -> dict[str, bytes]:
    return {
        f"{PKG}/__init__.py": b"# pkg\n",
        f"{PKG}/py.typed": b"",
        f"{PKG}-9.0.0.dist-info/METADATA": b"Metadata-Version: 2.1\nName: siege-utilities\n",
        f"{PKG}-9.0.0.dist-info/RECORD": b"",
    }


def _problems(tmp_path: Path, members: dict[str, bytes]) -> list[str]:
    wheel = _make_wheel(tmp_path / "w.whl", members)
    return _gate.check_wheel(wheel, _REQUIRED)


def test_clean_wheel_is_green(tmp_path):
    assert _problems(tmp_path, _clean_members()) == []


def test_missing_required_data_file_is_red(tmp_path):
    members = _clean_members()
    del members[f"{PKG}/py.typed"]
    problems = _problems(tmp_path, members)
    assert any("data files referenced by the code but absent" in p for p in problems), problems


def test_unexpected_top_level_entry_is_red(tmp_path):
    members = _clean_members()
    members["rogue/thing.py"] = b"x = 1\n"
    problems = _problems(tmp_path, members)
    assert any("unexpected top-level" in p for p in problems), problems


def test_bytecode_member_is_red(tmp_path):
    members = _clean_members()
    members[f"{PKG}/__pycache__/x.cpython-311.pyc"] = b"\x00"
    problems = _problems(tmp_path, members)
    assert any("bytecode" in p for p in problems), problems


def test_missing_top_level_package_is_red(tmp_path):
    members = {
        "siege_utilities-9.0.0.dist-info/METADATA": b"Name: siege-utilities\n",
    }
    problems = _problems(tmp_path, members)
    assert any("missing" in p for p in problems), problems


def test_wrong_dist_info_count_is_red(tmp_path):
    members = _clean_members()
    members["siege_utilities-9.0.1.dist-info/METADATA"] = b"Name: x\n"  # a second dist-info
    problems = _problems(tmp_path, members)
    assert any("dist-info" in p for p in problems), problems


def test_whitespace_member_name_is_red(tmp_path):
    members = _clean_members()
    members[f"{PKG}/a b.py"] = b"x = 1\n"
    problems = _problems(tmp_path, members)
    assert any("whitespace" in p for p in problems), problems


@pytest.mark.slow
def test_real_built_wheel_passes_the_gate(tmp_path):
    """Non-vacuous anchor: a freshly built wheel passes the gate end to end."""
    import shutil

    out = tmp_path / "dist"
    if shutil.which("uv"):
        cmd = ["uv", "build", "--wheel", "--out-dir", str(out), str(ROOT)]
    else:
        cmd = [sys.executable, "-m", "build", "--wheel", "--outdir", str(out), str(ROOT)]
    build = subprocess.run(cmd, capture_output=True, text=True)
    if build.returncode != 0:
        pytest.skip(f"wheel build unavailable in this env: {build.stderr[-300:]}")
    wheels = list(out.glob("*.whl"))
    assert len(wheels) == 1, wheels
    result = subprocess.run(
        [sys.executable, "-I", str(SCRIPT), str(wheels[0])],
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
