# Public API contract tooling

These scripts drive the `api, security and build` → **Compare API contracts**
CI gate (`.github/workflows/ci.yml`). The gate protects the published public API:
a major release fails on any **unallowlisted** public signature or kind change.

| File | Role |
|------|------|
| `generate_public_api_contract.py` | Introspect the installed `siege_utilities` and write a contract manifest. Records the top-level public symbols **and** the public surface of each tracked subpackage (currently `siege_utilities.geo`), with their signatures. |
| `compare_public_api_contracts.py` | Diff a baseline manifest against a candidate manifest; enforce the release-impact policy, or `--emit-pinned` to print allow-list entries. |
| `contract_allowlist.json` | The **union** of every intentional, pinned public-API change for the current major line (baseline = the last published PyPI version). |
| `emit_pinned_allowlist.sh` | Reproduce the CI comparison locally and print the pinned entries to add — no push / failed-CI-cycle needed. |

## When a PR changes the public API

If your change adds/removes a public symbol's parameter, changes an annotation,
or changes a symbol's kind, the gate will fail until the change is pinned.

1. Run the local emitter against your working tree:
   ```bash
   scripts/contracts/emit_pinned_allowlist.sh
   ```
2. Copy the entry(ies) **your PR introduces** into `contract_allowlist.json`
   (under `signature_changes` or `kind_changes`). Keep the existing entries —
   the file is a cumulative union for the major line, not per-PR.
3. Do **not** hand-write the signature strings — paste them from the emitter so
   they match what the comparator computes byte-for-byte.

### Tracked subpackages

The manifest also covers the public surface of each **tracked subpackage** that
re-exports names through its own lazy registry (currently `siege_utilities.geo`;
the list is `_TRACKED_SUBPACKAGES` in `generate_public_api_contract.py`). Those
symbols appear in the manifest under `<subpackage>:<name>` keys, for example
`geo:CrosswalkUnavailable`, and go through the **same** comparator, allow-list
and release-impact policy as top-level names. So adding a name to
`siege_utilities.geo.__all__` is reported as an addition (and fails a
patch-level impact), and an allow-list entry for such a change uses the
`geo:<name>` key. Subpackages not in that list are still invisible to the gate.

### What does NOT need an entry

- **Added** public symbols (new function/class/enum member, top-level or in a
  tracked subpackage) — allowed on a minor/major release; they are not
  signature/kind changes.
- Changes to symbols that are **neither top-level nor part of a tracked
  subpackage's public surface** (a dataclass's fields, a private method),
  unless they alter a tracked symbol's recorded signature.

## Python version

CI pins Python 3.11.x. `emit_pinned_allowlist.sh` uses whatever `python3` is on
PATH. For ordinary `typing`-module annotations the rendered signature strings are
identical across 3.11–3.13 (verified 2026-12-21: local 3.13 output reproduced
CI's 3.11.18 entries byte-for-byte). If you introduce an annotation whose `repr`
is version-sensitive, confirm the pinned entry against a real CI run.

## Baseline

The baseline defaults to the last published PyPI release (currently `8.0.0`).
Override: `emit_pinned_allowlist.sh <candidate_dir> <baseline_version>`.
