#!/usr/bin/env python3
"""Exclude provably-equivalent annotation-`|` mutants from a cosmic-ray session.

The repo uses ``from __future__ import annotations``, so type annotations are
stringized and NEVER evaluated at runtime. cosmic-ray still mutates the ``|`` in
a PEP 604 union annotation (``list | None`` → ``list ** None`` etc.) via the
``ReplaceBinaryOperator_BitOr_*`` operators — but those mutants cannot change
behaviour and are un-killable by any test. Left in, they inflate the survivor
count and understate the mutation score.

This filter is DELIBERATELY PRECISE — it drops a work item ONLY when:
  (1) its operator is a ``ReplaceBinaryOperator_BitOr_*`` mutant, AND
  (2) its exact ``|`` position (row, col) is a ``BitOr`` BinOp that the AST
      places INSIDE an annotation (function parameter / return / ``AnnAssign``),
      AND
  (3) no NON-annotation ``BitOr`` shares that position.
A real bitwise-or / set-union ``|`` in executable code is never touched. Run it
AFTER ``cosmic-ray init`` and BEFORE ``exec``; it prints the per-module excluded
count (which belongs in MUTATION_AUDIT_PLAN.md's scope table for Hub-16
transparency: raw / annotation-excluded / other-equivalents / killable).

Usage:
    python mutation/filter_annotation_mutants.py SESSION.sqlite [--repo-root .] [--dry-run]
"""
from __future__ import annotations

import argparse
import ast
import sqlite3
import sys
from collections import Counter


def _annotation_bitor_positions(source: str) -> tuple[set, set]:
    """Return (annotation_bitor_positions, nonannotation_bitor_positions).

    Positions are (lineno, col_offset) of each ``|`` BinOp operand-start as the
    AST records it; we key on the BinOp node's (lineno, col_offset)."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set(), set()

    annotation_nodes = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            a = node.args
            for arg in (*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg):
                if arg is not None and arg.annotation is not None:
                    annotation_nodes.append(arg.annotation)
            if node.returns is not None:
                annotation_nodes.append(node.returns)
        elif isinstance(node, ast.AnnAssign) and node.annotation is not None:
            annotation_nodes.append(node.annotation)

    def bitor_positions(root) -> set:
        out = set()
        for n in ast.walk(root):
            if isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitOr):
                out.add((n.lineno, n.col_offset))
        return out

    ann = set()
    for anode in annotation_nodes:
        ann |= bitor_positions(anode)
    allpos = bitor_positions(tree)
    nonann = allpos - ann
    return ann, nonann


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("session")
    ap.add_argument("--repo-root", default=".")
    ap.add_argument("--dry-run", action="store_true", help="report only; do not delete")
    args = ap.parse_args(argv)

    conn = sqlite3.connect(args.session)
    rows = conn.execute(
        "SELECT s.job_id, s.module_path, s.operator_name, s.start_pos_row, "
        "s.start_pos_col, r.test_outcome "
        "FROM mutation_specs s LEFT JOIN work_results r ON r.job_id = s.job_id"
    ).fetchall()

    # cache per-module annotation/non-annotation BitOr positions
    cache: dict[str, tuple[set, set]] = {}
    drop_ids = []
    per_module = Counter()
    anomalies = []  # annotation-BitOr that were KILLED -> NOT equivalent / flaky test
    for job_id, module_path, op, row, col, outcome in rows:
        if "ReplaceBinaryOperator_BitOr" not in (op or ""):
            continue
        if module_path not in cache:
            try:
                src = open(f"{args.repo_root}/{module_path}", encoding="utf-8").read()
            except OSError:
                cache[module_path] = (set(), set())
            else:
                cache[module_path] = _annotation_bitor_positions(src)
        ann, nonann = cache[module_path]
        pos = (row, col)
        # BinOp col_offset is the start of the LEFT operand, not the '|' token;
        # cosmic-ray's start_pos is the operator. Match by LINE when the line's
        # BitOr(s) are ALL annotation-context (no non-annotation BitOr on it).
        ann_lines = {r for r, _ in ann}
        nonann_lines = {r for r, _ in nonann}
        if not (row in ann_lines and row not in nonann_lines):
            continue
        # PRECISION GUARD: an equivalent mutant can never be legitimately killed.
        # If one carries a KILLED result it is NOT a clean equivalent (a test —
        # possibly flaky — failed on it); NEVER drop it (dropping a kill would be
        # score-gaming). Surface it as an anomaly to investigate instead.
        out = (outcome or "").upper()
        if out and out != "SURVIVED":
            anomalies.append((module_path, row, op, out))
            continue
        drop_ids.append(job_id)
        per_module[module_path] += 1

    print(f"annotation-`|` equivalent mutants identified (survived/pending): {len(drop_ids)}")
    for m, n in sorted(per_module.items()):
        print(f"  {m}: {n}")
    if anomalies:
        print(f"\n⚠ {len(anomalies)} annotation-`|` mutant(s) carry a non-survived "
              f"result — NOT excluded (investigate: non-equivalent or flaky test):")
        for m, row, op, out in anomalies:
            print(f"  {m}:{row} {op.split('/')[-1]} -> {out}")
    if not args.dry_run and drop_ids:
        for t in ("work_items", "mutation_specs", "work_results"):
            conn.executemany(f"DELETE FROM {t} WHERE job_id = ?", [(j,) for j in drop_ids])
        conn.commit()
        print(f"deleted {len(drop_ids)} work items (session now holds killable + "
              f"individually-triaged mutants only)")
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
