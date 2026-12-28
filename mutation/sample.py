#!/usr/bin/env python3
"""Reduce a cosmic-ray session to a uniform random sample of N mutations.

Mutation testing a single large module against the full relevant test
suite is prohibitively slow to run to completion in one sitting (a
2000-line module generates ~2000 mutants; each surviving mutant pays the
full test-suite wall time). For the 9.0.0 bootstrap landscape (#2656) we
run an *unbiased random sample* per module so the kill-rate estimate and
the survivor locations are representative of the whole module rather than
biased toward the top of the file (cosmic-ray execs work items in file
order).

This script deletes all but ``N`` randomly chosen work items from a
freshly-``init``-ed session, in place. Run it BEFORE ``cosmic-ray exec``.
It is a no-op (keeps everything) when N >= the number of work items.

Determinism: pass ``--seed`` for a reproducible sample.

Usage:
    python mutation/sample.py SESSION.sqlite --n 150 --seed 2656
"""
from __future__ import annotations

import argparse
import random
import sqlite3
import sys


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("session", help="cosmic-ray session sqlite (modified in place)")
    ap.add_argument("--n", type=int, required=True, help="number of mutations to keep")
    ap.add_argument("--seed", type=int, default=2656, help="RNG seed for a reproducible sample")
    args = ap.parse_args(argv)

    conn = sqlite3.connect(args.session)
    try:
        job_ids = [r[0] for r in conn.execute("SELECT job_id FROM work_items")]
        total = len(job_ids)
        if args.n >= total:
            print(f"sample: keeping all {total} work items (N={args.n} >= total)")
            return 0
        rng = random.Random(args.seed)
        keep = set(rng.sample(job_ids, args.n))
        drop = [jid for jid in job_ids if jid not in keep]
        # Guard: never exec-contaminate — clear any stale results too.
        conn.executemany("DELETE FROM work_items WHERE job_id = ?", [(j,) for j in drop])
        conn.executemany("DELETE FROM mutation_specs WHERE job_id = ?", [(j,) for j in drop])
        conn.executemany("DELETE FROM work_results WHERE job_id = ?", [(j,) for j in drop])
        conn.commit()
        kept = conn.execute("SELECT COUNT(*) FROM work_items").fetchone()[0]
        print(f"sample: kept {kept}/{total} work items (seed={args.seed})")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
