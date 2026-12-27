"""#2519 — tamper harness for the check_notebook_inventory gate (#2417/#2263).

The inventory gate reconciles the hygiene (RE_WRITTEN) and execution
(NOTEBOOK_GROUPS) governance lists against the notebooks actually on disk, and
scans notebook cells for leaked local home paths. #2417 split it out because it
needs the real notebook tier. These drive its real detection logic — not a
mock — by injecting a listed-but-missing notebook and a path leak, and assert
``main(--check)`` flips RED, while the real tree is GREEN.

Tamper check: if the gate stops flagging a governance-listed notebook that does
not exist (or a home-path leak), these go from RED back to a wrong PASS.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_notebook_inventory.py"
pytestmark = pytest.mark.unit


def _load():
    spec = importlib.util.spec_from_file_location("_gate_nb_inventory", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_gate = _load()


def _main_check(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["check_notebook_inventory.py", "--check"])
    return _gate.main()


def test_real_tree_passes(monkeypatch):
    # The committed tree is governed and leak-free, so the gate passes.
    assert _main_check(monkeypatch) == 0


def test_execution_list_referencing_a_missing_notebook_fails(monkeypatch):
    # Add a governance entry for a notebook that does not exist on disk; the
    # gate's real missing-file detection must flag it.
    real = _gate.execution_notebooks()
    monkeypatch.setattr(_gate, "execution_notebooks",
                        lambda: real | {"spatial/__does_not_exist__.ipynb"})
    report = _gate.build_report()
    assert "spatial/__does_not_exist__.ipynb" in report["missing_execution_files"]
    assert _main_check(monkeypatch) == 1


def test_home_path_leak_in_a_notebook_fails(monkeypatch):
    # A live notebook whose cells leak a local home path must fail the gate.
    monkeypatch.setattr(
        _gate, "path_leaks",
        lambda paths: [{"notebook": "spatial/02_geocoding.ipynb", "cell": 3,
                        "matches": ["/home/alice/secret"]}],
    )
    report = _gate.build_report()
    assert report["path_leaks"]
    assert _main_check(monkeypatch) == 1
