#!/usr/bin/env bash
#
# emit_pinned_allowlist.sh — reproduce the CI "Compare API contracts" gate
# locally and print the pinned allow-list entries for a candidate tree.
#
# The CI gate (ci.yml → "api, security and build" → "Compare API contracts")
# builds the published PyPI baseline and the candidate working tree into two
# throwaway venvs, generates each one's public-API contract, and fails a major
# release on any UNALLOWLISTED public signature/kind change. When a change is
# intentional you must pin it in scripts/contracts/contract_allowlist.json.
#
# This script runs that same comparison with --emit-pinned so you get the exact
# JSON entries to paste into the allow-list, WITHOUT pushing and waiting a full
# CI cycle to discover what to add.
#
# Usage:
#   scripts/contracts/emit_pinned_allowlist.sh [CANDIDATE_DIR] [BASELINE_VERSION]
#     CANDIDATE_DIR      path to the working tree to test   (default: repo root)
#     BASELINE_VERSION   published version to diff against   (default: 8.0.0)
#
# Output: the full contract_allowlist.json body (signature_changes + kind_changes)
# for the current changes. Copy the entries your PR introduces into the real
# allow-list (keep the existing ones — the file is the union of every pinned
# change for this major line).
#
# Version note: CI pins Python 3.11.x. This script uses whatever `python3` is on
# PATH. The contract's signature strings are rendered from source annotations and
# are byte-for-byte identical between 3.11 and 3.13 for ordinary typing-module
# annotations (verified 2026-12-21: 3.13 local output reproduced CI's 3.11.18
# entries exactly for the #2074/#2266 base_branch changes). If you add an exotic
# annotation whose repr differs across versions, confirm against a real CI run.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$HERE/../.." && pwd)"
CAND="${1:-$REPO_ROOT}"
BV="${2:-8.0.0}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

GEN="$CAND/scripts/contracts/generate_public_api_contract.py"
CMP="$CAND/scripts/contracts/compare_public_api_contracts.py"

echo "[emit] baseline siege-utilities==$BV" >&2
python3 -m venv "$WORK/venv_baseline"
"$WORK/venv_baseline/bin/pip" install -q --upgrade pip >/dev/null
"$WORK/venv_baseline/bin/pip" install -q "siege-utilities==$BV" >/dev/null
"$WORK/venv_baseline/bin/python" "$GEN" --output "$WORK/baseline.json" >&2

echo "[emit] candidate $CAND" >&2
python3 -m venv "$WORK/venv_candidate"
"$WORK/venv_candidate/bin/pip" install -q --upgrade pip >/dev/null
"$WORK/venv_candidate/bin/pip" install -q -e "$CAND" >/dev/null
"$WORK/venv_candidate/bin/python" "$GEN" --output "$WORK/candidate.json" >&2

echo "[emit] pinned entries (copy the ones your PR introduces):" >&2
python3 "$CMP" \
  --baseline "$WORK/baseline.json" \
  --candidate "$WORK/candidate.json" \
  --release-impact major \
  --emit-pinned
