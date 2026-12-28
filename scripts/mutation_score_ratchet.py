#!/usr/bin/env python3
"""Off-PR per-module mutation-score ratchet (#2675, part of #2655).

Consumes one or more ``report.py`` JSON outputs (produced AFTER the annotation-|
equivalents are filtered and the baseline-green gate has passed, so the score is
the honest KILLABLE score) and compares each module's score to its recorded
floor in ``lint_baselines/mutation_scores.json``.

This is NOT a per-PR gate — a full mutation run is minutes-to-hours, far too slow
to block a PR. It is a scheduled regression alarm: a module's killable score may
only go UP. It reds (exit 1) if any module regressed below its recorded floor.

  python scripts/mutation_score_ratchet.py OUTDIR/*.json            # check
  python scripts/mutation_score_ratchet.py OUTDIR/*.json --update   # ratchet floors up

``--update`` raises a module's recorded floor to the current score (never lowers
it) and adds new modules; it never writes a floor below a prior one.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BASELINE = REPO_ROOT / "lint_baselines" / "mutation_scores.json"


def _module_of(report: dict) -> str | None:
    # report.py records survivors with module_path; fall back to label.
    survivors = report.get("survivors") or []
    if survivors:
        return survivors[0].get("module_path")
    return report.get("label") or None


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("reports", nargs="+", help="report.py --json outputs")
    ap.add_argument("--update", action="store_true",
                    help="ratchet recorded floors UP to current scores (never down)")
    args = ap.parse_args(argv)

    data = json.loads(BASELINE.read_text()) if BASELINE.exists() else {"modules": {}}
    floors = data.setdefault("modules", {})

    regressed = []
    for rp in args.reports:
        report = json.loads(Path(rp).read_text())
        module = _module_of(report) or rp
        score = report.get("mutation_score")
        if score is None:
            print(f"skip {module}: no score (no scored mutants)")
            continue
        prior = floors.get(module, {}).get("killable_score")
        if prior is not None and score + 1e-9 < prior:
            regressed.append((module, prior, score))
            print(f"REGRESSION {module}: {score:.1%} < recorded floor {prior:.1%}")
        else:
            status = "new" if prior is None else ("up" if score > prior else "held")
            print(f"ok {module}: {score:.1%} (floor {('-' if prior is None else f'{prior:.1%}')}, {status})")
        if args.update and (prior is None or score > prior):
            floors[module] = {"killable_score": round(score, 4)}

    if args.update:
        BASELINE.write_text(json.dumps(data, indent=2) + "\n")
        print(f"updated {BASELINE.relative_to(REPO_ROOT)}")

    if regressed:
        print(f"\n{len(regressed)} module(s) regressed below floor — failing.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
