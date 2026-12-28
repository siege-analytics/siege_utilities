"""Executable tamper-test for the #2675 test-substance guard (advisory checks
in scripts/check_hollow_work.py): assertion-free test functions and
presence-only-assertion test functions.

A guard is only trustworthy if it goes RED on the vacuity it targets and STAYS
GREEN on real tests. This plants both shapes plus genuine tests and asserts the
checks flag exactly the vacuous ones — nothing more, nothing less.
"""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/check_hollow_work.py"
SPEC = importlib.util.spec_from_file_location("hollow_work_guard", SCRIPT)
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)


def _plant(tmp_path: Path, body: str) -> Path:
    # the checks require a "tests" path component (is_test_path carve-out)
    d = tmp_path / "tests"
    d.mkdir()
    f = d / "test_planted.py"
    f.write_text(body, encoding="utf-8")
    return f


# --- the guard must FLAG these (go RED) ------------------------------------

def test_flags_assertion_free_test(tmp_path):
    f = _plant(tmp_path, "def test_x():\n    compute(5)\n")
    findings = guard.scan_tests_advisory(f)
    assert any("assertion-free" in x for x in findings), findings


def test_flags_presence_only_is_not_none(tmp_path):
    f = _plant(tmp_path, "def test_x():\n    assert compute(5) is not None\n")
    findings = guard.scan_tests_advisory(f)
    assert any("presence-only" in x for x in findings), findings


def test_flags_presence_only_truthiness(tmp_path):
    f = _plant(tmp_path, "def test_x():\n    assert compute(5)\n")
    findings = guard.scan_tests_advisory(f)
    assert any("presence-only" in x for x in findings), findings


# --- the guard must NOT flag these (stay GREEN) ----------------------------

def test_passes_value_assertion(tmp_path):
    f = _plant(tmp_path, "def test_x():\n    assert compute(5) == 25\n")
    assert guard.scan_tests_advisory(f) == []


def test_passes_pytest_raises(tmp_path):
    f = _plant(
        tmp_path,
        "import pytest\n"
        "def test_x():\n"
        "    with pytest.raises(ValueError):\n"
        "        compute(-1)\n",
    )
    assert guard.scan_tests_advisory(f) == []


def test_passes_assert_method_call(tmp_path):
    f = _plant(
        tmp_path,
        "def test_x(self):\n    self.assertEqual(compute(5), 25)\n",
    )
    assert guard.scan_tests_advisory(f) == []


def test_passes_mock_assert_called(tmp_path):
    f = _plant(
        tmp_path,
        "def test_x():\n    compute(5)\n    mock.assert_called_once_with(5)\n",
    )
    assert guard.scan_tests_advisory(f) == []


def test_passes_pure_setup_no_call(tmp_path):
    # no call into code and no assert = setup/placeholder, NOT a vacuous test
    f = _plant(tmp_path, "def test_x():\n    x = 1\n")
    assert guard.scan_tests_advisory(f) == []


def test_passes_mixed_presence_and_value(tmp_path):
    # a presence-only assert is fine when the test ALSO checks a value
    f = _plant(
        tmp_path,
        "def test_x():\n    assert compute(5) is not None\n    assert compute(5) == 25\n",
    )
    assert guard.scan_tests_advisory(f) == []
