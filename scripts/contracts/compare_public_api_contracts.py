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


def apply_allowlist(diff: DiffResult, allowlist: Dict[str, Any]) -> DiffResult:
    added_ok = set(allowlist.get("added_symbols", []))
    removed_ok = set(allowlist.get("removed_symbols", []))
    signature_ok = set(allowlist.get("signature_changes", []))
    kind_ok = set(allowlist.get("kind_changes", []))
    unverified_ok = set(allowlist.get("unverified_symbols", []))

    return DiffResult(
        added_symbols=diff.added_symbols - added_ok,
        removed_symbols=diff.removed_symbols - removed_ok,
        signature_changes=diff.signature_changes - signature_ok,
        kind_changes=diff.kind_changes - kind_ok,
        unverified_symbols=diff.unverified_symbols - unverified_ok,
    )


ALLOWLIST_CATEGORIES = (
    "added_symbols",
    "removed_symbols",
    "signature_changes",
    "kind_changes",
    "unverified_symbols",
)


def unused_allowlist_entries(raw_diff: DiffResult, allowlist: Dict[str, Any]) -> Dict[str, List[str]]:
    """Allow-list entries that match no raw change in their own category.

    An entry is only meaningful for the baseline it was written against; once
    the baseline moves past it, it matches nothing but would still exempt any
    later change to that name. Reported as a warning so the release PR can
    prune the list (RELEASING.md), not as a failure.
    """
    unused: Dict[str, List[str]] = {}
    for category in ALLOWLIST_CATEGORIES:
        found = getattr(raw_diff, category)
        stale = sorted(set(allowlist.get(category, [])) - found)
        if stale:
            unused[category] = stale
    return unused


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
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    baseline = load_json(args.baseline)
    candidate = load_json(args.candidate)

    allowlist: Dict[str, Any] = {}
    try:
        allowlist = load_json(args.allowlist)
    except FileNotFoundError:
        allowlist = {}

    raw_diff = diff_contracts(baseline, candidate)
    filtered_diff = apply_allowlist(raw_diff, allowlist)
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

    # Unused entries warn but never change the exit status (see module docstring).
    unused = unused_allowlist_entries(raw_diff, allowlist)
    unused_count = sum(len(names) for names in unused.values())
    if unused_count:
        print(f"WARNING: {unused_count} allow-list entries matched no change against this "
              "baseline; each would still exempt a later change to the same name. "
              "Re-prune the allow-list in the release PR (RELEASING.md):")
        for category, names in unused.items():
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
