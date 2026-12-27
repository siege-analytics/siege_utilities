"""#2519 — tamper harness for the check_notebook_capability_coverage gate.

(#2417/#2263.) The capability-coverage gate reconciles every top-level
``siege_utilities`` package against the notebook-capability inventory: each
package must have a coverage entry with a valid status, and demonstrated
packages must cite real governed notebooks. #2417 split it out (notebook tier).

These drive its real detection logic by injecting an uncovered top-level
package and asserting ``main(--check)`` flips RED, while the real tree is GREEN.

Tamper check: if the gate stops flagging a package with no coverage entry, the
missing-entry case goes from RED back to a wrong PASS.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_notebook_capability_coverage.py"
pytestmark = pytest.mark.unit


def _load():
    spec = importlib.util.spec_from_file_location("_gate_nb_capability", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_gate = _load()


def _main_check(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["check_notebook_capability_coverage.py", "--check"])
    return _gate.main()


def test_real_tree_passes(monkeypatch):
    # The committed inventory covers every top-level package, so the gate passes.
    assert _main_check(monkeypatch) == 0


def test_uncovered_top_level_package_fails(monkeypatch):
    # Introduce a top-level package with no coverage entry; the gate's real
    # missing-entry detection must flag it.
    real = _gate._top_level_packages()
    monkeypatch.setattr(_gate, "_top_level_packages", lambda: real | {"__ghost_pkg__"})
    report = _gate.build_report()
    assert "__ghost_pkg__" in report["missing_entries"]
    assert report["failures"]
    assert _main_check(monkeypatch) == 1


def test_coverage_entry_without_a_package_fails(monkeypatch):
    # The inverse: an inventory entry with no matching top-level package.
    real = _gate._top_level_packages()
    monkeypatch.setattr(_gate, "_top_level_packages", lambda: real - {next(iter(real))})
    report = _gate.build_report()
    assert report["extra_entries"]
    assert _main_check(monkeypatch) == 1
