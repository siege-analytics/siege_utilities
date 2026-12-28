# `mutation/` — mutation-testing harness

Test-substance audit tooling for the 9.0.0 release hardening (bar 3 of
`docs/policies/RELEASE_CUT_READY_STANDARD.md`; epic #2655, bootstrap #2656).

- **Runbook:** [`docs/testing/MUTATION_TESTING.md`](../docs/testing/MUTATION_TESTING.md)
- `requirements.txt` — pinned `cosmic-ray` (dev tool; `uv pip install -r mutation/requirements.txt`)
- `configs/` — per-target configs (`*.toml`); `group-TEMPLATE.toml` for spokes
- `run.sh` — single-session, serial: init → (sample) → exec → report
- `sample.py` — uniform random mutant sample (deterministic by seed)
- `report.py` — per-module tally, mutation score, survivor table/JSON

Session artifacts (`*.sqlite`, reports) are written to an OUTDIR you pass —
keep them out of the repo (write to a scratch/data dir, not `mutation/`).
