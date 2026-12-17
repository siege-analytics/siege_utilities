"""#2107: API-contract allow-list entries for signature/kind changes are PINNED to
an exact baseline + before/after and EXPIRE when the baseline moves past them.

- A pinned entry exempts its name only for its baseline AND its exact change.
- The same name with a different change is NOT exempt (fails).
- An entry written for another baseline is expired (treated as unlisted).
- ``--emit-pinned`` generates entries that round-trip (so they are never hand-written).
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts" / "contracts"


@pytest.fixture(scope="module")
def compare():
    name = "compare_public_api_contracts"
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclass string-annotation resolution needs this
    spec.loader.exec_module(mod)
    return mod


def _manifest(version, sig, static=None, kind="function"):
    return {
        "package": "siege_utilities",
        "package_version": version,
        "symbols": {"f": {"kind": kind, "signature": sig, "static_signature": static or sig}},
    }


# base f(x) -> cand f(x, y=1); observed signature change on a 6.0.0 baseline.
BASE = _manifest("6.0.0", "(x)")
CAND = _manifest("6.0.0", "(x, y=1)")  # package_version on cand is irrelevant to matching


def _pin(name, baseline, before_rt, after_rt):
    return {
        "name": name, "baseline": baseline,
        "before": {"runtime": before_rt, "static": before_rt},
        "after": {"runtime": after_rt, "static": after_rt},
    }


def test_diff_sees_the_change(compare):
    assert compare.diff_contracts(BASE, CAND).signature_changes == {"f"}


def test_pinned_entry_passes_its_exact_change(compare):
    diff = compare.diff_contracts(BASE, CAND)
    allow = {"signature_changes": [_pin("f", "6.0.0", "(x)", "(x, y=1)")]}
    filtered, outcome = compare.apply_allowlist(diff, allow, BASE, CAND)
    assert filtered.signature_changes == set()           # exempted
    assert compare.evaluate(filtered, "major")[0] is True
    assert not outcome.expired and not outcome.mismatched


def test_same_name_different_change_is_not_exempt(compare):
    diff = compare.diff_contracts(BASE, CAND)
    # Pins a DIFFERENT 'after' than what actually changed.
    allow = {"signature_changes": [_pin("f", "6.0.0", "(x)", "(x, z=2)")]}
    filtered, outcome = compare.apply_allowlist(diff, allow, BASE, CAND)
    assert filtered.signature_changes == {"f"}            # still fails
    assert compare.evaluate(filtered, "major")[0] is False
    assert outcome.mismatched.get("signature_changes") == ["f"]


def test_entry_for_another_baseline_is_expired(compare):
    diff = compare.diff_contracts(BASE, CAND)
    # Correct values, but pinned to 5.0.0 while the baseline is 6.0.0.
    allow = {"signature_changes": [_pin("f", "5.0.0", "(x)", "(x, y=1)")]}
    filtered, outcome = compare.apply_allowlist(diff, allow, BASE, CAND)
    assert filtered.signature_changes == {"f"}            # not exempt -> fails
    assert compare.evaluate(filtered, "major")[0] is False
    assert outcome.expired.get("signature_changes") == ["f"]


def test_kind_change_pinned_and_expired(compare):
    base = _manifest("6.0.0", "(x)", kind="function")
    cand = _manifest("6.0.0", "(x)", kind="class")
    diff = compare.diff_contracts(base, cand)
    assert diff.kind_changes == {"f"}
    good = {"kind_changes": [{"name": "f", "baseline": "6.0.0", "before": "function", "after": "class"}]}
    assert compare.apply_allowlist(diff, good, base, cand)[0].kind_changes == set()
    stale = {"kind_changes": [{"name": "f", "baseline": "4.0.0", "before": "function", "after": "class"}]}
    filtered, outcome = compare.apply_allowlist(diff, stale, base, cand)
    assert filtered.kind_changes == {"f"} and outcome.expired.get("kind_changes") == ["f"]


def test_emit_pinned_round_trips(compare):
    diff = compare.diff_contracts(BASE, CAND)
    entries = compare.pinned_entries_for(
        "signature_changes", diff.signature_changes, BASE.get("package_version"),
        BASE["symbols"], CAND["symbols"])
    assert entries and entries[0]["baseline"] == "6.0.0"
    filtered, _ = compare.apply_allowlist(diff, {"signature_changes": entries}, BASE, CAND)
    assert filtered.signature_changes == set()           # emitted entries exempt their own change


def test_legacy_name_only_entry_still_applies_but_is_flagged(compare):
    diff = compare.diff_contracts(BASE, CAND)
    filtered, outcome = compare.apply_allowlist(diff, {"signature_changes": ["f"]}, BASE, CAND)
    assert filtered.signature_changes == set()           # back-compat: name-only still exempts
    assert outcome.legacy.get("signature_changes") == ["f"]
