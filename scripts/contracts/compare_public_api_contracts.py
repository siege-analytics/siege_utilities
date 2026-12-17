#!/usr/bin/env python3
"""
Compare two public API contract manifests and enforce compatibility policy.

A signature change is reported when the runtime signatures differ, or when
both sides recorded a static (source) signature and those differ (#2087).
The static signature covers lazily exported names whose runtime object is
only the package's optional-dependency wrapper, ``(*args, **kwargs)``, in the
environment that generated the contract.

A name present on both sides is *unverified* when either side has no usable
runtime signature (an optional-dependency wrapper or an unresolved symbol)
and either side has no static signature. Unverified names fail the check at
every release impact unless listed under ``unverified_symbols`` in the
allow-list.

Allow-listed changes still pass, but every one is printed with its baseline
and candidate signatures, so a green check never hides that a signature
changed.

``signature_changes`` and ``kind_changes`` allow-list entries are PINNED and
EXPIRING (#2107): each is an object recording the exact ``baseline`` release
and the ``before``/``after`` values it permits. An entry exempts its name only
against that baseline AND only for that exact change; a different later change
to the same name is reported as unallowlisted and fails, and an entry written
for any other baseline is reported as expired and no longer applies (so entries
drop out automatically at the next release). A plain string is still accepted
(name-only, never expires) but reported as legacy. Generate pinned entries with
``--emit-pinned`` instead of writing them by hand. ``added_symbols``,
``removed_symbols`` and ``unverified_symbols`` remain flat lists of names.

An allow-list entry that matches no raw change in its category is unused:
it was written for an earlier baseline but would still exempt a later change
to that name. Unused entries are counted and listed in a WARNING line, and
the exit status is unchanged, so publishing a release does not turn every PR
red; each release PR re-prunes the allow-list (RELEASING.md). Nothing is
printed when every entry is used.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Set


@dataclass
class DiffResult:
    added_symbols: Set[str]
    removed_symbols: Set[str]
    signature_changes: Set[str]
    kind_changes: Set[str]
    unverified_symbols: Set[str] = field(default_factory=set)


def load_json(path: str) -> Dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _runtime_blind(entry: Dict[str, Any]) -> bool:
    """True when the runtime record cannot show the real signature."""
    return bool(entry.get("optional_dependency_wrapper")) or entry.get("kind") == "unresolved"


def _runtime_changed(base: Dict[str, Any], cand: Dict[str, Any]) -> bool:
    return (base.get("signature") or "") != (cand.get("signature") or "")


def _static_changed(base: Dict[str, Any], cand: Dict[str, Any]) -> bool:
    base_static, cand_static = base.get("static_signature"), cand.get("static_signature")
    return base_static is not None and cand_static is not None and base_static != cand_static


def _unverified(base: Dict[str, Any], cand: Dict[str, Any]) -> bool:
    blind = _runtime_blind(base) or _runtime_blind(cand)
    no_static = base.get("static_signature") is None or cand.get("static_signature") is None
    return blind and no_static


def diff_contracts(baseline: Dict[str, Any], candidate: Dict[str, Any]) -> DiffResult:
    base = baseline["symbols"]
    cand = candidate["symbols"]

    base_keys = set(base.keys())
    cand_keys = set(cand.keys())
    common = base_keys & cand_keys

    signature_changes = {
        name
        for name in common
        if _runtime_changed(base[name], cand[name]) or _static_changed(base[name], cand[name])
    }
    kind_changes = {
        name
        for name in common
        if (base[name].get("kind") or "") != (cand[name].get("kind") or "")
    }
    unverified_symbols = {name for name in common if _unverified(base[name], cand[name])}

    return DiffResult(
        added_symbols=cand_keys - base_keys,
        removed_symbols=base_keys - cand_keys,
        signature_changes=signature_changes,
        kind_changes=kind_changes,
        unverified_symbols=unverified_symbols,
    )


# Categories whose entries are flat symbol names (an addition/removal/unverified
# symbol is identified by name alone).
FLAT_CATEGORIES = ("added_symbols", "removed_symbols", "unverified_symbols")
# Categories whose entries are PINNED: each records the exact baseline release
# and the before/after values it permits, and expires when the baseline moves
# past it (#2107). A plain string is still accepted for back-compat (name-only,
# never expires) but reported as legacy.
PINNED_CATEGORIES = ("signature_changes", "kind_changes")
ALLOWLIST_CATEGORIES = FLAT_CATEGORIES + PINNED_CATEGORIES


def observed_signature(symbols: Dict[str, Any], name: str) -> Dict[str, Any]:
    """The runtime and static signature a pinned signature entry is matched against."""
    entry = symbols.get(name, {})
    return {"runtime": entry.get("signature"), "static": entry.get("static_signature")}


def observed_kind(symbols: Dict[str, Any], name: str) -> Any:
    return symbols.get(name, {}).get("kind")


def _observed(category: str, symbols: Dict[str, Any], name: str) -> Any:
    return observed_signature(symbols, name) if category == "signature_changes" else observed_kind(symbols, name)


@dataclass
class AllowlistOutcome:
    """How each pinned category's allow-list entries resolved against the diff."""
    applied: Dict[str, List[str]] = field(default_factory=dict)      # names exempted
    expired: Dict[str, List[str]] = field(default_factory=dict)      # entry for another baseline
    mismatched: Dict[str, List[str]] = field(default_factory=dict)   # name+baseline match, values differ
    unused: Dict[str, List[str]] = field(default_factory=dict)       # matched no raw change
    legacy: Dict[str, List[str]] = field(default_factory=dict)       # name-only (unpinned) entry applied


def _entry_name(entry: Any) -> str:
    return entry if isinstance(entry, str) else entry.get("name", "")


def classify_pinned(
    category: str,
    raw_names: Set[str],
    entries: List[Any],
    baseline_version: Any,
    baseline_symbols: Dict[str, Any],
    candidate_symbols: Dict[str, Any],
) -> tuple[Set[str], List[str], List[str], List[str], List[str]]:
    """Resolve one pinned category's allow-list entries against the raw changes.

    Returns (exempt_names, expired, mismatched, unused, legacy). An entry exempts
    its name only when it is pinned to the current baseline AND its before/after
    match the observed change; an entry for another baseline is expired (ignored,
    so the name is checked as if unlisted); an entry whose pinned values differ
    from the observed change is mismatched (also not exempted).
    """
    exempt: Set[str] = set()
    expired: List[str] = []
    mismatched: List[str] = []
    unused: List[str] = []
    legacy: List[str] = []
    for entry in entries:
        name = _entry_name(entry)
        if isinstance(entry, str):
            # Legacy name-only entry: exempts by name regardless of baseline/values.
            if name in raw_names:
                exempt.add(name)
                legacy.append(name)
            else:
                unused.append(name)
            continue
        if entry.get("baseline") != baseline_version:
            expired.append(name)
            continue
        if name not in raw_names:
            unused.append(name)
            continue
        before = _observed(category, baseline_symbols, name)
        after = _observed(category, candidate_symbols, name)
        if entry.get("before") == before and entry.get("after") == after:
            exempt.add(name)
        else:
            mismatched.append(name)
    return exempt, sorted(expired), sorted(mismatched), sorted(unused), sorted(legacy)


def apply_allowlist(
    diff: DiffResult,
    allowlist: Dict[str, Any],
    baseline: Dict[str, Any],
    candidate: Dict[str, Any],
) -> tuple[DiffResult, AllowlistOutcome]:
    """Subtract allow-listed changes from the diff and record how entries resolved.

    Flat categories (added/removed/unverified) match by name. Pinned categories
    (signature/kind) match by name + current baseline + exact before/after, and
    expire for any other baseline (#2107).
    """
    baseline_version = baseline.get("package_version")
    base_symbols = baseline.get("symbols", {})
    cand_symbols = candidate.get("symbols", {})

    flat_ok = {c: set(allowlist.get(c, [])) for c in FLAT_CATEGORIES}
    outcome = AllowlistOutcome()
    pinned_remaining: Dict[str, Set[str]] = {}
    for category in PINNED_CATEGORIES:
        raw = getattr(diff, category)
        exempt, expired, mismatched, unused, legacy = classify_pinned(
            category, raw, allowlist.get(category, []), baseline_version,
            base_symbols, cand_symbols,
        )
        pinned_remaining[category] = raw - exempt
        if expired:
            outcome.expired[category] = expired
        if mismatched:
            outcome.mismatched[category] = mismatched
        if unused:
            outcome.unused[category] = unused
        if legacy:
            outcome.legacy[category] = legacy
        if exempt:
            outcome.applied[category] = sorted(exempt)

    # Flat categories: subtract by name, record unused.
    for category in FLAT_CATEGORIES:
        raw = getattr(diff, category)
        stale = sorted(flat_ok[category] - raw)
        if stale:
            outcome.unused[category] = stale

    filtered = DiffResult(
        added_symbols=diff.added_symbols - flat_ok["added_symbols"],
        removed_symbols=diff.removed_symbols - flat_ok["removed_symbols"],
        signature_changes=pinned_remaining["signature_changes"],
        kind_changes=pinned_remaining["kind_changes"],
        unverified_symbols=diff.unverified_symbols - flat_ok["unverified_symbols"],
    )
    return filtered, outcome


def pinned_entries_for(
    category: str,
    raw_names: Set[str],
    baseline_version: Any,
    baseline_symbols: Dict[str, Any],
    candidate_symbols: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Candidate pinned allow-list entries for the raw changes in a category.

    Used by ``--emit-pinned`` so entries never have to be written by hand.
    """
    return [
        {
            "name": name,
            "baseline": baseline_version,
            "before": _observed(category, baseline_symbols, name),
            "after": _observed(category, candidate_symbols, name),
        }
        for name in sorted(raw_names)
    ]


def evaluate(diff: DiffResult, release_impact: str) -> tuple[bool, list[str]]:
    """
    Evaluate diff against release impact policy.

    patch:
      - no additions, removals, signature changes, or kind changes
    minor:
      - additions allowed
      - removals/signature/kind changes disallowed
    major:
      - additions allowed
      - removals/signature/kind changes allowed only when allowlisted
        (allowlist already applied before this function)
    every impact:
      - unverified symbols (signature not observable on a side) disallowed
        unless allowlisted
    """
    errors: list[str] = []

    if release_impact == "patch":
        if diff.added_symbols:
            errors.append(f"Patch release cannot add symbols: {sorted(diff.added_symbols)}")
        if diff.removed_symbols:
            errors.append(f"Patch release cannot remove symbols: {sorted(diff.removed_symbols)}")
        if diff.signature_changes:
            errors.append(
                "Patch release cannot change signatures: "
                f"{sorted(diff.signature_changes)}"
            )
        if diff.kind_changes:
            errors.append(f"Patch release cannot change symbol kind: {sorted(diff.kind_changes)}")
    elif release_impact == "minor":
        if diff.removed_symbols:
            errors.append(f"Minor release cannot remove symbols: {sorted(diff.removed_symbols)}")
        if diff.signature_changes:
            errors.append(
                "Minor release cannot change signatures: "
                f"{sorted(diff.signature_changes)}"
            )
        if diff.kind_changes:
            errors.append(f"Minor release cannot change symbol kind: {sorted(diff.kind_changes)}")
    elif release_impact == "major":
        if diff.removed_symbols:
            errors.append(
                "Major release has unallowlisted symbol removals: "
                f"{sorted(diff.removed_symbols)}"
            )
        if diff.signature_changes:
            errors.append(
                "Major release has unallowlisted signature changes: "
                f"{sorted(diff.signature_changes)}"
            )
        if diff.kind_changes:
            errors.append(
                "Major release has unallowlisted symbol-kind changes: "
                f"{sorted(diff.kind_changes)}"
            )
    else:
        errors.append(f"Unknown release impact: {release_impact}")

    if diff.unverified_symbols:
        errors.append(
            "Signatures cannot be verified (optional-dependency wrapper or unresolved "
            "symbol, and no static signature on both sides): "
            f"{sorted(diff.unverified_symbols)}"
        )

    return len(errors) == 0, errors


def describe_environment(contract: Dict[str, Any]) -> str:
    """One line naming the environment and extras a contract was generated in."""
    env = contract.get("environment")
    if not env:
        return "not recorded (contract generated by an older generator)"
    extras = env.get("extras", {})
    return (
        f"Python {env.get('python')} ({env.get('implementation')}, {env.get('platform')}); "
        f"{extras.get('distribution')}; extras installed: {extras.get('installed') or 'none'}; "
        f"extras missing: {extras.get('missing') or 'none'}; "
        f"optional-dependency wrappers: {env.get('optional_dependency_wrappers')}; "
        f"lazy names with a static signature: {env.get('lazy_with_static_signature')}/{env.get('lazy_symbols')}"
    )


def describe_signature_change(name: str, baseline: Dict[str, Any], candidate: Dict[str, Any]) -> List[str]:
    """Lines showing how a symbol's signature changed, runtime and static."""
    base = baseline["symbols"][name]
    cand = candidate["symbols"][name]
    lines = [f"  {name}"]
    if _runtime_changed(base, cand):
        lines.append(f"    runtime: {base.get('signature')}  ->  {cand.get('signature')}")
    if _static_changed(base, cand):
        lines.append(f"    static:  {base.get('static_signature')}  ->  {cand.get('static_signature')}")
    return lines


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Compare public API contract manifests.")
    parser.add_argument("--baseline", required=True, help="Baseline contract JSON path.")
    parser.add_argument("--candidate", required=True, help="Candidate contract JSON path.")
    parser.add_argument(
        "--release-impact",
        required=True,
        choices=["patch", "minor", "major"],
        help="Release impact policy level.",
    )
    parser.add_argument(
        "--allowlist",
        default="scripts/contracts/contract_allowlist.json",
        help="Optional allowlist JSON path.",
    )
    parser.add_argument(
        "--emit-pinned",
        action="store_true",
        help="Print pinned allow-list entries for the current signature/kind changes "
             "(copy them into contract_allowlist.json) and exit without enforcing.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    baseline = load_json(args.baseline)
    candidate = load_json(args.candidate)

    raw_diff = diff_contracts(baseline, candidate)
    baseline_version = baseline.get("package_version")

    if args.emit_pinned:
        # Generate copy-paste-ready pinned entries so they never need hand-writing.
        emitted = {
            category: pinned_entries_for(
                category, getattr(raw_diff, category), baseline_version,
                baseline.get("symbols", {}), candidate.get("symbols", {}),
            )
            for category in PINNED_CATEGORIES
        }
        print(json.dumps(emitted, indent=2))
        return 0

    allowlist: Dict[str, Any] = {}
    try:
        allowlist = load_json(args.allowlist)
    except FileNotFoundError:
        allowlist = {}

    filtered_diff, outcome = apply_allowlist(raw_diff, allowlist, baseline, candidate)
    ok, errors = evaluate(filtered_diff, args.release_impact)
    allowlisted_signatures = sorted(raw_diff.signature_changes - filtered_diff.signature_changes)

    print(f"Baseline:  {baseline.get('package')}@{baseline.get('package_version')}")
    print(f"  environment: {describe_environment(baseline)}")
    print(f"Candidate: {candidate.get('package')}@{candidate.get('package_version')}")
    print(f"  environment: {describe_environment(candidate)}")
    print(f"Release impact policy: {args.release_impact}")
    # Each count is every change found; allowlisted ones pass but are counted.
    for label, attribute in (
        ("Added symbols", "added_symbols"),
        ("Removed symbols", "removed_symbols"),
        ("Signature changes", "signature_changes"),
        ("Kind changes", "kind_changes"),
        ("Unverified symbols", "unverified_symbols"),
    ):
        found = getattr(raw_diff, attribute)
        failing = getattr(filtered_diff, attribute)
        print(f"{label}: {len(found)} ({len(failing)} unallowlisted, {len(found - failing)} allowlisted)")
    if allowlisted_signatures:
        print("Allowlisted signature changes:")
        for name in allowlisted_signatures:
            for line in describe_signature_change(name, baseline, candidate):
                print(line)
    if filtered_diff.signature_changes:
        print("Unallowlisted signature changes:")
        for name in sorted(filtered_diff.signature_changes):
            for line in describe_signature_change(name, baseline, candidate):
                print(line)

    # Expired pinned entries: written for another baseline, so they no longer
    # apply (their name is checked as if unlisted). Reported, not a failure.
    expired_count = sum(len(v) for v in outcome.expired.values())
    if expired_count:
        print(f"Expired allow-list entries ({expired_count}): pinned to a baseline other "
              f"than {baseline_version!r}, so they no longer exempt their name:")
        for category, names in outcome.expired.items():
            print(f"  {category}: {names}")

    # Mismatched pinned entries: name + baseline match, but the observed change
    # differs from the pinned before/after — so the entry does NOT exempt it, and
    # the name fails below as an unallowlisted change.
    mismatched_count = sum(len(v) for v in outcome.mismatched.values())
    if mismatched_count:
        print(f"Mismatched allow-list entries ({mismatched_count}): the pinned signature/kind "
              "no longer matches the observed change, so these are NOT exempt:")
        for category, names in outcome.mismatched.items():
            print(f"  {category}: {names}")

    # Legacy name-only entries still work but are unpinned (never expire).
    legacy_count = sum(len(v) for v in outcome.legacy.values())
    if legacy_count:
        print(f"WARNING: {legacy_count} legacy name-only allow-list entries applied "
              "(unpinned; they never expire). Convert them to pinned entries with "
              "`--emit-pinned` (RELEASING.md):")
        for category, names in outcome.legacy.items():
            print(f"  {category}: {names}")

    # Unused entries warn but never change the exit status (see module docstring).
    unused_count = sum(len(names) for names in outcome.unused.values())
    if unused_count:
        print(f"WARNING: {unused_count} allow-list entries matched no change against this "
              "baseline; each would still exempt a later change to the same name. "
              "Re-prune the allow-list in the release PR (RELEASING.md):")
        for category, names in outcome.unused.items():
            print(f"  {category}: {names}")

    if ok:
        print("API contract check: PASS")
        return 0

    print("API contract check: FAIL")
    for err in errors:
        print(f"- {err}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
