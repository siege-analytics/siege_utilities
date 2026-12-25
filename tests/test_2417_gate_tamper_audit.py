"""#2417 full-repo gate-tamper audit: prove every scripts/check_*.py gate is
fail-capable (not vacuous).

Follow-up to #2390, which tamper-proved only the 9.0 fix-wave subset. This
module adds durable RED-both-ways tamper tests for the remaining gates that
had no return-code/scan-result tamper test. For each gate:
  * a planted VIOLATION makes the gate report a failure (RED), and
  * the CLEAN equivalent reports success (GREEN),
so neither a broken guarded thing nor an absent subject can silently green it.
Gates are driven against tmp fixtures via their importable scan entrypoints or
a `--root`/cwd fixture, never against the real tree (that is the job of each
gate's own real-tree assertion elsewhere).

Gates already covered by a dedicated guard test (atomic_writes,
exception_contracts/broad_except, credential_urls, new_file_creators,
secret_literals, secret_repr, secure_writes, unsafe_deserialization, sql_fstring)
are not duplicated here; this file closes the remaining gaps.

#2417 AUDIT MATRIX (26 scripts/check_*.py, develop @ 9f8ce70d)
------------------------------------------------------------
Already tamper-covered by an existing guard/review test (10): atomic_writes,
  broad_except, credential_urls, exception_contracts, new_file_creators,
  secret_literals, secret_repr, secure_writes, unsafe_deserialization,
  sql_fstring (tests/test_1563_sql_fstring_guard.py).
Unit tamper-tested here, RED both ways (4): subprocess_safety,
  test_file_hygiene, hollow_work, unbounded_io.
Manually tamper-verified fail-capable (3): error_path_coverage (ADVISORY,
  continue-on-error; planted raise-without-test -> FAIL), no_stub_docstrings
  (planted "Description needed" -> FAIL, clean -> PASS), test_litter (planted
  untracked dir -> FAIL via snapshot/compare in a tmp git repo).

FINDINGS (flagged, not silently passed):
1. check_unbounded_io (ADVISORY) false-positived at
   siege_utilities/testing/runner.py:129 (communicate() in an
   `except TimeoutExpired:` kill-drain path). FIXED here: the scanner carves out
   communicate()/wait() inside a (subprocess.)TimeoutExpired handler; `.`
   --exclude-tests is now clean. (The separate `tests` leg still advisory-flags
   a pre-existing subprocess.run without timeout in a connector test — left as a
   real advisory finding, out of this gate-hardening scope.)
2. check_symbol_test_coverage is a REPORT, not a gate: it exits 0 even with 18
   uncovered/undocumented symbols and is NOT invoked in ci.yml. Relabeled
   honestly in its docstring here; covering the 18 + promoting it to a gate is
   tracked in #2520 (do not hard-wire before the 18 are covered).
3. check_social_review_fidelity CRASHED (ValueError in Path.relative_to at
   line 45) when an installed siege_utilities copy exists in site-packages
   (standalone-run edge). FIXED here (dotted-name path fallback when __file__
   is outside ROOT) -- a defensive robustness fix. NOT wired into ci.yml: its
   audit() behaviour is ALREADY enforced in CI by
   tests/test_1812_fidelity_oracle.py::test_unmutated_audit_is_green (loads the
   script by path and runs the real audit against the current modules), so it
   is correctly local-only per #1986 and tests/test_1986_ci_audit.py enforces
   that. (Earlier "certifies nothing" was wrong -- the pytest oracle enforces
   it; wiring the script too would be a redundant, meta-gate-forbidden step.)
   Fail-capability confirmed: mutating the social_media_reports "unavailable"
   sentinel turns the audit RED, reverting -> GREEN.

DEFERRED to #2519 — need a git-diff / notebook / wheel / targeted-symbol
harness, not cheaply unit-driven (7): imports (curated public-symbol
dependency set), lazy_imports (PEP-562 registry), lint_ratchet +
lint_ratchet_phase1 (git base/head diff + flake8 + lint_baselines),
notebook_inventory + notebook_capability_coverage (notebook fixture set,
CI-only tier), wheel_contents (needs a built wheel). No silent cap: 19/26
tamper-proven or verified here, 7 explicitly tracked in #2519.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def _load(script_name: str):
    """Import a scripts/check_*.py module by path (they are not a package)."""
    path = SCRIPTS / script_name
    spec = importlib.util.spec_from_file_location(f"_gate_{script_name[:-3]}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# check_subprocess_safety.py  (scan_file import; flags shell/exec sinks)
# ---------------------------------------------------------------------------

_subproc = _load("check_subprocess_safety.py")

FORBIDDEN_SOURCES = [
    pytest.param('import os\ndef f():\n    os.system("ls")\n', id="os-system"),
    pytest.param('import os\ndef f():\n    os.popen("ls")\n', id="os-popen"),
    pytest.param(
        'import subprocess\ndef f():\n    subprocess.run("ls", shell=True)\n',
        id="shell-true",
    ),
    pytest.param(
        'import subprocess\ndef f():\n    subprocess.getoutput("ls")\n',
        id="getoutput",
    ),
]


@pytest.mark.parametrize("source", FORBIDDEN_SOURCES)
def test_subprocess_safety_flags_shell_sinks(tmp_path, source):
    bad = tmp_path / "bad.py"
    bad.write_text(source, encoding="utf-8")
    assert _subproc.scan_file(bad), "forbidden subprocess sink was not flagged (vacuous gate)"


def test_subprocess_safety_passes_argv_execution():
    # Guarded-thing CORRECT: argv execution with shell literal-False is clean.
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        ok = Path(d) / "ok.py"
        ok.write_text(
            'import subprocess\ndef f():\n    subprocess.run(["ls"], shell=False)\n',
            encoding="utf-8",
        )
        assert _subproc.scan_file(ok) == [], "clean argv execution was wrongly flagged"


def test_subprocess_safety_real_tree_clean():
    proc = subprocess.run(
        [sys.executable, "-I", str(SCRIPTS / "check_subprocess_safety.py")],
        capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


# ---------------------------------------------------------------------------
# check_test_file_hygiene.py  (cwd-driven; no-git rglob fallback)
# ---------------------------------------------------------------------------

def _run_hygiene(cwd: Path) -> subprocess.CompletedProcess:
    # Not a git repo -> tracked_files() falls back to cwd-relative rglob.
    return subprocess.run(
        [sys.executable, "-I", str(SCRIPTS / "check_test_file_hygiene.py")],
        cwd=str(cwd), capture_output=True, text=True, timeout=60,
    )


def test_test_file_hygiene_flags_root_level_test_file(tmp_path):
    # Violation: a test_*.py at the repo root instead of under tests/.
    (tmp_path / "test_rogue.py").write_text("def test_x():\n    assert True\n", encoding="utf-8")
    result = _run_hygiene(tmp_path)
    assert result.returncode == 1, result.stdout
    assert "must live under tests/" in result.stdout, result.stdout


def test_test_file_hygiene_flags_adhoc_copy(tmp_path):
    # Violation: an ad-hoc/duplicate copy pattern (trailing numeric copy).
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_feature 2.py").write_text("def test_x():\n    assert True\n", encoding="utf-8")
    result = _run_hygiene(tmp_path)
    assert result.returncode == 1, result.stdout


def test_test_file_hygiene_passes_canonical_layout(tmp_path):
    # Guarded-thing CORRECT: a properly-placed, properly-named test is clean.
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_feature.py").write_text("def test_x():\n    assert True\n", encoding="utf-8")
    result = _run_hygiene(tmp_path)
    assert result.returncode == 0, result.stdout
    assert "PASS" in result.stdout, result.stdout


# ---------------------------------------------------------------------------
# check_hollow_work.py  (scan_file import; TODO-without-ticket, tautology, etc.)
# ---------------------------------------------------------------------------

_hollow = _load("check_hollow_work.py")


def test_hollow_work_flags_todo_without_ticket(tmp_path):
    bad = tmp_path / "mod.py"  # non-test path -> treated as production
    bad.write_text("def f():\n    # TODO: refactor this later\n    return 1\n", encoding="utf-8")
    assert _hollow.scan_file(bad), "TODO-without-ticket not flagged (vacuous gate)"


def test_hollow_work_passes_todo_with_ticket_ref(tmp_path):
    # Guarded-thing CORRECT: a TODO carrying a ticket ref is sanctioned.
    ok = tmp_path / "mod.py"
    ok.write_text("def f():\n    # TODO(#1234): refactor this later\n    return 1\n", encoding="utf-8")
    assert _hollow.scan_file(ok) == [], "TODO with ticket-ref wrongly flagged"


def test_hollow_work_passes_clean_file(tmp_path):
    ok = tmp_path / "mod.py"
    ok.write_text('"""Real module."""\n\n\ndef f(x):\n    return x + 1\n', encoding="utf-8")
    assert _hollow.scan_file(ok) == [], "clean production file wrongly flagged"


# ---------------------------------------------------------------------------
# check_unbounded_io.py  (scan_file import; no-timeout network / unbounded read)
# ---------------------------------------------------------------------------

_ubio = _load("check_unbounded_io.py")

UNBOUNDED_SOURCES = [
    pytest.param("import requests\ndef f(u):\n    return requests.get(u).text\n", id="requests-no-timeout"),
    pytest.param("from urllib.request import urlopen\ndef f(u):\n    return urlopen(u).read()\n", id="urlopen"),
]


@pytest.mark.parametrize("source", UNBOUNDED_SOURCES)
def test_unbounded_io_flags_unbounded_sinks(tmp_path, source):
    bad = tmp_path / "mod.py"
    bad.write_text(source, encoding="utf-8")
    assert list(_ubio.scan_file(bad)), "unbounded IO sink not flagged (vacuous gate)"


def test_unbounded_io_passes_clean_file(tmp_path):
    ok = tmp_path / "mod.py"
    ok.write_text("def f(x):\n    return x + 1\n", encoding="utf-8")
    assert list(_ubio.scan_file(ok)) == [], "clean file wrongly flagged"


# #2417 finding #3 FIXED: check_unbounded_io previously false-positived on a
# `communicate()` inside `except subprocess.TimeoutExpired:` (the correct
# no-timeout drain after process.kill(); testing/runner.py:129). The scanner
# now carves that out precisely -- these tests pin both the carve-out and that
# it does NOT over-apply.

def test_unbounded_io_skips_communicate_in_timeout_except(tmp_path):
    ok = tmp_path / "mod.py"
    ok.write_text(
        "import subprocess\n"
        "def f():\n"
        "    p = subprocess.Popen(['x'])\n"
        "    try:\n"
        "        return p.communicate(timeout=5)\n"
        "    except subprocess.TimeoutExpired:\n"
        "        p.kill()\n"
        "        return p.communicate()\n",
        encoding="utf-8",
    )
    assert list(_ubio.scan_file(ok)) == [], "kill-drain communicate wrongly flagged"


def test_unbounded_io_still_flags_plain_communicate(tmp_path):
    # Carve-out must NOT over-apply: a bare Popen.communicate() with no timeout
    # (not in a TimeoutExpired handler) is still a violation.
    bad = tmp_path / "mod.py"
    bad.write_text(
        "import subprocess\n"
        "def f():\n"
        "    p = subprocess.Popen(['x'])\n"
        "    return p.communicate()\n",
        encoding="utf-8",
    )
    assert list(_ubio.scan_file(bad)), "plain no-timeout communicate not flagged (carve-out too broad)"


def test_unbounded_io_still_flags_communicate_in_other_except(tmp_path):
    bad = tmp_path / "mod.py"
    bad.write_text(
        "import subprocess\n"
        "def f():\n"
        "    p = subprocess.Popen(['x'])\n"
        "    try:\n"
        "        pass\n"
        "    except ValueError:\n"
        "        return p.communicate()\n",
        encoding="utf-8",
    )
    assert list(_ubio.scan_file(bad)), "communicate in a non-TimeoutExpired handler must still flag"


def test_unbounded_io_real_tree_clean_source_root():
    # After the finding #3 fix, the source tree is clean. Scan siege_utilities/
    # (the published library) rather than `.` -- scanning the repo root would
    # also rglob .venv/build and blow the timeout on CI.
    proc = subprocess.run(
        [sys.executable, "-I", str(SCRIPTS / "check_unbounded_io.py"), "siege_utilities", "--exclude-tests"],
        cwd=str(ROOT), capture_output=True, text=True, timeout=300,
    )
    assert proc.returncode == 0, proc.stdout[-2000:] + proc.stderr[-2000:]
