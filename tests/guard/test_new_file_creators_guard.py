"""Executable checks for the stdlib-only new-file/dir creator guard (#1763).

Tamper proofs (two, per the gate-build discipline):
1. A NEW raw creator (unguarded `Path("x").mkdir()`) in a module under
   `siege_utilities/` makes the guard go RED (the issue's falsifier).
2. A guarded creator whose reject_* guard is REMOVED goes RED, and a stale
   allow-list entry (its listed creator deleted) goes RED -- so neither
   deleting the guard nor deleting the subject can silently green the gate.
The guard asserts creator BEHAVIOR (real AST creator calls), never a token in
its own prose: it only scans `siege_utilities/`, so its own script and the
allow-list JSON are out of scope by construction.
"""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/check_new_file_creators.py"
SPEC = importlib.util.spec_from_file_location("creator_guard", SCRIPT)
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)


def run_guard(root, allowlist):
    return subprocess.run(
        [sys.executable, "-I", str(SCRIPT), "--root", str(root),
         "--allowlist", str(allowlist), "--list"],
        capture_output=True, text=True, timeout=60,
    )


def plant(root, source, name="planted.py", subdir=""):
    package = root / "siege_utilities"
    target = package / subdir if subdir else package
    target.mkdir(parents=True, exist_ok=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (target / name).write_text(source, encoding="utf-8")


def empty_allow(tmp_path):
    path = tmp_path / "allow.json"
    path.write_text("{}", encoding="utf-8")
    return path


# -- Tamper 1: a new raw creator is flagged RED (the falsifier) ---------------

RAW_CREATORS = [
    pytest.param("from pathlib import Path\ndef f(p):\n    Path(p).mkdir()\n", id="path-mkdir"),
    pytest.param("import os\ndef f(p):\n    os.makedirs(p)\n", id="os-makedirs"),
    pytest.param("import os\ndef f(p):\n    os.mkdir(p)\n", id="os-mkdir"),
    pytest.param("def f(p):\n    open(p, 'w').close()\n", id="open-w"),
    pytest.param("def f(p):\n    open(p, mode='a').close()\n", id="open-a-kw"),
    pytest.param("from pathlib import Path\ndef f(p):\n    Path(p).write_text('x')\n", id="write-text"),
    pytest.param("from pathlib import Path\ndef f(p):\n    Path(p).touch()\n", id="touch"),
    pytest.param("import tempfile\ndef f(d):\n    tempfile.mkdtemp(dir=d)\n", id="mkdtemp"),
]


@pytest.mark.parametrize("source", RAW_CREATORS)
def test_a_new_raw_creator_is_flagged(tmp_path, source):
    plant(tmp_path, source)
    result = run_guard(tmp_path, empty_allow(tmp_path))
    assert result.returncode == 1, result.stdout
    assert "unlisted: 1" in result.stdout, result.stdout


def test_a_read_open_is_not_a_creator(tmp_path):
    plant(tmp_path, "def f(p):\n    open(p, 'r').read()\n")
    result = run_guard(tmp_path, empty_allow(tmp_path))
    assert result.returncode == 0, result.stdout
    assert "creators flagged: 0" in result.stdout, result.stdout


# -- The choke point sanctions: files/ and reject_*-guarded functions ---------

def test_a_creator_in_the_files_package_is_sanctioned(tmp_path):
    plant(tmp_path, "from pathlib import Path\ndef f(p):\n    Path(p).mkdir()\n",
          name="x.py", subdir="files")
    result = run_guard(tmp_path, empty_allow(tmp_path))
    assert result.returncode == 0, result.stdout
    assert "creators flagged: 0" in result.stdout, result.stdout


GUARDED = (
    "from pathlib import Path\n"
    "from siege_utilities.files.validation import reject_unsafe_new_directory_names\n"
    "def f(p):\n"
    "    reject_unsafe_new_directory_names(p)\n"
    "    Path(p).mkdir()\n"
)
UNGUARDED = (
    "from pathlib import Path\n"
    "def f(p):\n"
    "    Path(p).mkdir()\n"
)


def test_a_reject_guarded_creator_is_sanctioned(tmp_path):
    plant(tmp_path, GUARDED)
    result = run_guard(tmp_path, empty_allow(tmp_path))
    assert result.returncode == 0, result.stdout
    assert "creators flagged: 0" in result.stdout, result.stdout


# -- Tamper 2: removing the guard, or a stale listing, both go RED ------------

def test_removing_the_reject_guard_turns_it_red(tmp_path):
    allow = empty_allow(tmp_path)
    plant(tmp_path, GUARDED)
    assert run_guard(tmp_path, allow).returncode == 0
    # Remove the guard -> the same creator is now unguarded -> RED.
    plant(tmp_path, UNGUARDED)
    result = run_guard(tmp_path, allow)
    assert result.returncode == 1, result.stdout
    assert "unlisted: 1" in result.stdout, result.stdout


def test_a_stale_allowlist_entry_turns_it_red(tmp_path):
    # Allow-list a creator key, then remove the creator from the source: the
    # dangling entry must RED, so deleting a guarded subject cannot green it.
    plant(tmp_path, UNGUARDED)
    found = guard.scan(tmp_path)
    assert len(found) == 1
    allow = tmp_path / "allow.json"
    allow.write_text(json.dumps({found[0]["key"]: "reviewed"}), encoding="utf-8")
    assert run_guard(tmp_path, allow).returncode == 0
    plant(tmp_path, "def f():\n    return 1\n")  # creator gone
    result = run_guard(tmp_path, allow)
    assert result.returncode == 1, result.stdout
    assert "stale allow-list: 1" in result.stdout, result.stdout


def test_empty_justification_is_rejected(tmp_path):
    plant(tmp_path, UNGUARDED)
    found = guard.scan(tmp_path)
    allow = tmp_path / "allow.json"
    allow.write_text(json.dumps({found[0]["key"]: "   "}), encoding="utf-8")
    result = run_guard(tmp_path, allow)
    assert result.returncode != 0
    assert guard.ALLOWLIST_ERROR in (result.stderr + result.stdout)


# -- The real tree is clean: zero unlisted, zero stale (locks the seed) -------

def test_the_real_tree_has_zero_unlisted_and_zero_stale():
    result = subprocess.run(
        [sys.executable, "-I", str(SCRIPT)],
        capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "unlisted: 0" in result.stdout and "stale allow-list: 0" in result.stdout, result.stdout
