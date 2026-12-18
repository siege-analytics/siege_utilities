"""Executable checks for the stdlib-only unsafe-deserialization guard (#1590).

Tamper-tests the guard BOTH ways (planted violation -> fail; clean tree ->
pass) and a self-matching check (the pattern words appearing as strings /
comments must NOT trip it — it matches AST calls, not source text).
"""

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/check_unsafe_deserialization.py"


def run_guard(package_dir):
    return subprocess.run(
        [sys.executable, "-I", str(SCRIPT), str(package_dir), "--list"],
        capture_output=True, text=True, timeout=30,
    )


def plant(root, source, name="planted.py"):
    package = root / "siege_utilities"
    package.mkdir(exist_ok=True)
    (package / name).write_text(source, encoding="utf-8")
    return package


# --- clean tree passes -------------------------------------------------------

def test_clean_tree_passes(tmp_path):
    plant(tmp_path, "import yaml\n\n\ndef f(s):\n    return yaml.safe_load(s)\n")
    result = run_guard(tmp_path / "siege_utilities")
    assert result.returncode == 0, result.stdout + result.stderr


def test_safe_siblings_not_flagged(tmp_path):
    # json.load, ast.literal_eval, obj.eval, yaml.safe_load, pickle.dumps (write)
    plant(tmp_path, (
        "import json, ast, yaml, pickle\n"
        "def f(fp, s, df, obj):\n"
        "    json.load(fp)\n"
        "    ast.literal_eval(s)\n"
        "    obj.eval('x')\n"
        "    yaml.safe_load(s)\n"
        "    return pickle.dumps(df)\n"
    ))
    result = run_guard(tmp_path / "siege_utilities")
    assert result.returncode == 0, result.stdout + result.stderr


# --- planted violations fail -------------------------------------------------

VIOLATIONS = [
    ("pickle_loads", "import pickle\ndef f(b):\n    return pickle.loads(b)\n"),
    ("pickle_alias", "import pickle as pk\ndef f(b):\n    return pk.loads(b)\n"),
    ("from_import", "from pickle import loads\ndef f(b):\n    return loads(b)\n"),
    ("joblib_load", "import joblib\ndef f(p):\n    return joblib.load(p)\n"),
    ("dill_loads", "import dill\ndef f(b):\n    return dill.loads(b)\n"),
    ("marshal_load", "import marshal\ndef f(fp):\n    return marshal.load(fp)\n"),
    ("shelve_open", "import shelve\ndef f(p):\n    return shelve.open(p)\n"),
    ("read_pickle", "import pandas as pd\ndef f(p):\n    return pd.read_pickle(p)\n"),
    ("to_pickle", "def f(df, p):\n    df.to_pickle(p)\n"),
    ("yaml_load", "import yaml\ndef f(s):\n    return yaml.load(s)\n"),
    ("yaml_unsafe", "import yaml\ndef f(s):\n    return yaml.unsafe_load(s)\n"),
    ("yaml_full", "import yaml\ndef f(s):\n    return yaml.full_load(s)\n"),
    ("bare_eval", "def f(s):\n    return eval(s)\n"),
    ("bare_exec", "def f(s):\n    exec(s)\n"),
]


@pytest.mark.parametrize("label, source", VIOLATIONS, ids=[v[0] for v in VIOLATIONS])
def test_planted_violation_fails(tmp_path, label, source):
    plant(tmp_path, source)
    result = run_guard(tmp_path / "siege_utilities")
    assert result.returncode == 1, (
        f"guard did not flag {label}: {result.stdout + result.stderr}"
    )
    assert "planted.py" in (result.stdout + result.stderr)


# --- self-match: pattern words as data must NOT trip the guard ---------------

def test_pattern_words_as_strings_not_flagged(tmp_path):
    # The sink names appear only as string literals / comments, not as calls.
    plant(tmp_path, (
        "# mentions pickle.loads, yaml.load, eval, exec, to_pickle in prose\n"
        "DOCS = 'use pickle.loads / yaml.load / eval( / df.to_pickle() carefully'\n"
        "def describe():\n"
        "    return DOCS\n"
    ))
    result = run_guard(tmp_path / "siege_utilities")
    assert result.returncode == 0, result.stdout + result.stderr


def test_guard_passes_on_the_real_package():
    # The shipped siege_utilities tree must be clean (allow-list is empty).
    result = run_guard(ROOT / "siege_utilities")
    assert result.returncode == 0, result.stdout + result.stderr
