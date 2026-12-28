#!/usr/bin/env python3
"""Summarize a cosmic-ray session: per-module mutation score + survivor list.

Reads a cosmic-ray session sqlite directly (schema: work_items,
mutation_specs, work_results) and emits:

  * a per-run tally: generated / killed / survived / incompetent / error /
    pending, plus the mutation score = killed / (killed + survived);
  * the survivor list with location (file:line), operator, enclosing
    definition, and the mutation diff — this is the actionable output: each
    survivor is a real code change the suite did NOT catch.

cosmic-ray records a test timeout as KILLED (a mutant that makes the suite
hang is still detected), so timeouts fold into killed; we surface the count
separately when the output text marks it.

Emits Markdown to stdout by default; ``--json PATH`` also writes a machine
-readable artifact for aggregation across module runs.

Usage:
    python mutation/report.py SESSION.sqlite [--json out.json] [--label geo]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter


def load(session: str) -> list[dict]:
    conn = sqlite3.connect(session)
    try:
        rows = conn.execute(
            """
            SELECT s.module_path, s.operator_name, s.occurrence,
                   s.start_pos_row, s.start_pos_col, s.definition_name,
                   r.worker_outcome, r.test_outcome, r.output, r.diff
            FROM mutation_specs s
            LEFT JOIN work_results r ON r.job_id = s.job_id
            """
        ).fetchall()
    finally:
        conn.close()
    cols = [
        "module_path", "operator", "occurrence", "line", "col",
        "definition", "worker_outcome", "test_outcome", "output", "diff",
    ]
    return [dict(zip(cols, row)) for row in rows]


def classify(rec: dict) -> str:
    # cosmic-ray stores StrEnum members by NAME (e.g. "KILLED"); normalize.
    wo = (rec["worker_outcome"] or "").lower() or None
    to = (rec["test_outcome"] or "").lower() or None
    if wo is None:
        return "pending"
    if to == "killed":
        return "killed"
    if to == "survived":
        return "survived"
    if to == "incompetent":
        return "incompetent"
    if wo in ("exception", "abnormal"):
        return "error"
    return "other"


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("session", nargs="+",
                    help="one or more cosmic-ray session sqlites (sharded runs "
                         "of the same module are unioned)")
    ap.add_argument("--json", dest="json_path")
    ap.add_argument("--label", default="")
    args = ap.parse_args(argv)

    recs = []
    for s in args.session:
        recs.extend(load(s))
    tally = Counter(classify(r) for r in recs)
    killed, survived = tally["killed"], tally["survived"]
    scored = killed + survived
    score = (killed / scored) if scored else None

    survivors = [r for r in recs if classify(r) == "survived"]
    survivors.sort(key=lambda r: (r["module_path"], r["line"] or 0))

    label = args.label or ",".join(args.session)
    out = {
        "label": args.label,
        "session": args.session,
        "shards": len(args.session),
        "generated": len(recs),
        "killed": killed,
        "survived": survived,
        "incompetent": tally["incompetent"],
        "error": tally["error"],
        "pending": tally["pending"],
        "mutation_score": score,
        "survivors": [
            {
                "module_path": r["module_path"],
                "line": r["line"],
                "col": r["col"],
                "operator": r["operator"],
                "definition": r["definition"],
                "diff": (r["diff"] or "").strip(),
            }
            for r in survivors
        ],
    }
    if args.json_path:
        with open(args.json_path, "w") as fh:
            json.dump(out, fh, indent=2)

    # Markdown
    print(f"## Mutation report: {label}\n")
    print(f"- generated: **{out['generated']}**")
    print(f"- killed: **{killed}**")
    print(f"- survived: **{survived}**")
    print(f"- incompetent (not scored): {out['incompetent']}")
    print(f"- error: {out['error']}")
    print(f"- pending (not yet exec'd): {out['pending']}")
    print(f"- mutation score (killed / (killed+survived)): "
          f"**{score:.1%}**" if score is not None else "- mutation score: n/a")
    print()
    if survivors:
        print(f"### Survivors ({len(survivors)})\n")
        print("| file:line | definition | operator |")
        print("|---|---|---|")
        for r in survivors:
            fp = f"{r['module_path']}:{r['line']}"
            print(f"| `{fp}` | `{r['definition']}` | {r['operator']} |")
    else:
        print("### No survivors in this run.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
