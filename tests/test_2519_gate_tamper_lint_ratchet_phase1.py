"""#2519 — tamper harness for the check_lint_ratchet_phase1 gate (#2417/#2263).

Phase 1 of the lint ratchet is a git-diff + flake8 gate: it resolves a
base/head, lists the touched Python files, and runs flake8's severe-rule set
over them. #2417 split it (and its sibling check_lint_ratchet, already covered
by test_1612_ci_gate_blind_spots) out of the fixture-only audit because it
shells out to git and flake8.

Rather than stand up a real git repo + flake8 (a fragile, version-coupled
harness), these drive ``main()`` with the subprocess seam monkeypatched — the
same approach test_1612 uses for check_lint_ratchet — so the gate's decision
logic is asserted deterministically and version-robustly:

  * touched file with a clean flake8 run -> PASS (rc 0);
  * touched file with a flake8 violation -> FAIL (rc 1)  [the ratchet RED];
  * no touched files -> PASS (gate skipped);
  * flake8 not installed -> FAIL (fail-closed, not a silent skip).

Tamper check: make main() stop returning non-zero on a flake8 violation and the
violation case flips to a (wrong) PASS — the vacuity this gate must not have.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_lint_ratchet_phase1.py"
pytestmark = pytest.mark.unit


def _load():
    spec = importlib.util.spec_from_file_location("_gate_lint_phase1", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_gate = _load()


def _run_main(monkeypatch, *, changed, flake8_rc, flake8_installed=True):
    monkeypatch.setattr(sys, "argv",
                        ["check_lint_ratchet_phase1.py", "--base-sha", "a", "--head-sha", "b"])
    monkeypatch.setattr(_gate.shutil, "which",
                        lambda name: "/usr/bin/flake8" if flake8_installed else None)
    monkeypatch.setattr(_gate, "changed_python_files", lambda base, head: list(changed))

    def fake_run(cmd):
        return subprocess.CompletedProcess(cmd, flake8_rc, "x.py:1:1: F401 'os' imported but unused\n"
                                           if flake8_rc else "", "")
    monkeypatch.setattr(_gate, "run", fake_run)
    return _gate.main()


def test_clean_touched_file_passes(monkeypatch):
    assert _run_main(monkeypatch, changed=["x.py"], flake8_rc=0) == 0


def test_flake8_violation_fails(monkeypatch):
    # The ratchet RED: a touched file with a severe-rule violation must fail.
    assert _run_main(monkeypatch, changed=["x.py"], flake8_rc=1) == 1


def test_no_touched_files_is_a_pass_skip(monkeypatch):
    assert _run_main(monkeypatch, changed=[], flake8_rc=1) == 0


def test_flake8_not_installed_fails_closed(monkeypatch):
    # A missing linter must FAIL, never silently pass.
    assert _run_main(monkeypatch, changed=["x.py"], flake8_rc=0, flake8_installed=False) == 1
