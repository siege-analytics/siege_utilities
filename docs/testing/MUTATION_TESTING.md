# Mutation testing (test-substance audit)

This runbook stands up the mutation-testing harness used for the 9.0.0
release-hardening **test-substance audit** (epic #2655, bootstrap #2656),
which satisfies **bar 3** of `docs/policies/RELEASE_CUT_READY_STANDARD.md`:
*unit tests audited for substance, not pro-forma.*

## Why mutation testing

Line/branch coverage proves a line *ran*; it does not prove a test would
*fail* if that line were wrong. Mutation testing closes that gap: it makes a
small, behaviour-changing edit to the source (a **mutant** — e.g. `<`→`<=`,
`and`→`or`, `return x`→`return None`) and re-runs the tests.

- **Killed** — at least one test failed. Good: the suite catches that change.
- **Survived** — every test still passed. A survivor is a real code change
  the suite does **not** catch = pro-forma coverage to fix (strengthen a test,
  or triage as intentional).

Mutation score = `killed / (killed + survived)`.

## Tool choice: cosmic-ray (not mutmut)

We evaluated **mutmut 3.x** first (the usual default). It does not fit this
repo's layout: mutmut copies the *mutated file* into a `mutants/` tree and
runs tests there, but does **not** copy the rest of the package, so sibling
imports break on the clean baseline:

```
ModuleNotFoundError: No module named 'siege_utilities.geo.crs'
```

(`spatial_transformations.py` imports `siege_utilities.geo.crs`, which mutmut
never copied). Making it work would mean copying the whole 454-module package
per run and letting mutmut's trampoline rewrite the lazy-import machinery
(`_LAZY_IMPORTS` / `__getattr__`) — fragile and slow.

**[cosmic-ray](https://cosmic-ray.readthedocs.io) mutates in place** against
the editable-installed package, so every sibling module, `conftest.py`, and
lazy-import shim resolves exactly as it does under CI. The per-module
**test-command is fully under our control**, which is essential for scoping a
module's run to the tests that actually exercise it. Pinned in
`mutation/requirements.txt` (`cosmic-ray==8.10.0`).

## Harness honesty — run this FIRST (meta-tamper)

Before trusting any mutation score, prove the engine can distinguish a caught
mutant from an uncaught one — otherwise the score is as meaningless as a CI gate
that can never go red. `mutation/selftest/selftest.sh` runs two controls over
the **same** mutants of a tiny target (`selftest/target.py`), differing only in
assertion strength:

- **A — strong test** (pins values): the engine MUST report ≥1 **KILLED**.
- **B — vacuous test** (presence-only `is not None`): the engine MUST report
  **ALL SURVIVED**.

```bash
uv run --no-sync bash mutation/selftest/selftest.sh
# control A (strong):  killed=7 survived=1 generated=8
# control B (vacuous): killed=0 survived=8 generated=8
# PASS: harness is honest (strong kills, vacuous survives).
```

It exits non-zero with a reason if the engine "kills" without a real assertion,
or can't report KILLED/SURVIVED. Same code + same mutants, score swings 87.5% →
0% purely on assertion strength. Re-run after any harness/toolchain change.

## Setup

```bash
# from the repo root, with the project venv synced (uv sync --extra all --extra dev --extra crm)
uv pip install -r mutation/requirements.txt
```

All harness commands run under the venv (`uv run --no-sync …`) so the
`python` in a config's `test-command` resolves to the venv interpreter.

## Config

One TOML per target in `mutation/configs/`. A target is a single module file
(proof modules) or a whole package subtree (`module-path` may be a directory —
used for the per-spoke group configs). Key fields:

```toml
[cosmic-ray]
module-path  = "siege_utilities/geo/spatial_transformations.py"
timeout      = 60.0          # seconds; a mutant that hangs the suite is KILLED
test-command = "python -m pytest -p no:cacheprovider --no-cov -o addopts= -x -q -m 'not integration' <the tests that exercise this module>"

[cosmic-ray.distributor]
name = "local"
```

The test-command must name **every** test file that exercises the module. If
it is scoped too narrowly, a mutant another file would have killed shows up as
a false survivor. Discover the set with
`grep -rl '<ModuleOrClassName>' tests/ --include='test_*.py'`, then prune the
tangential matches. Heavy lanes (`requires_spark`, `databricks`, `integration`)
are excluded from the proof commands to bound per-mutant wall time; mutations
living only in those code paths then surface as survivors tagged
**needs-heavy-lane** in triage (not true gaps). `-o addopts=` clears
`pytest.ini`'s coverage/`-m "not integration"` defaults; `-x` stops at the
first failing test so killed mutants return fast.

PostGIS-marked tests need the live service:
`SIEGE_TEST_POSTGIS_DSN=postgresql://autominder:autominder@127.0.0.1:32768/autominder`
(embedded via `env …` in the geo config's test-command).

## Running

Single session (one config, serial):

```bash
uv run --no-sync bash mutation/run.sh mutation/configs/<cfg>.toml OUTDIR [SAMPLE_N] [SEED]
```

### Parallelism — one worktree per concurrent worker (NOT intra-checkout)

cosmic-ray mutates the source file **in place** (apply → test → revert). Two
workers mutating the same checkout therefore clobber each other's mutations and
produce garbage — even when they target *different* files, because modules
import each other (e.g. `geo/spatial_transformations.py` and
`engines/dataframe_engine.py` import each other lazily, so a test for one
executes the other's code while it may be mutated). **Never run two cosmic-ray
workers against the same working tree.**

Safe parallelism = **separate git worktrees** (each its own checkout + its own
editable venv), one worker per worktree. This maps exactly onto the #2655
fan-out: each spoke already works in its own worktree (per the org git rules),
runs its group with `run.sh` **serially**, and the spokes run concurrently —
contamination-free because every spoke is a distinct checkout. There is no
intra-checkout shard runner by design.

`SAMPLE_N` (optional, `0` = full module) keeps a uniform random sample of
mutants (`mutation/sample.py`, deterministic by `--seed`). Sampling is for the
**bootstrap landscape only** — mutating a full module against its full suite is
~hours serially, which is exactly why the audit is partitioned into per-spoke
groups. A released module is driven to full coverage (survivors zero-or-triaged),
not sampled.

Low-level primitives if you need them:

```bash
cosmic-ray init   CONFIG.toml session.sqlite   # generate mutants (no tests run — fast; gives exact counts)
cosmic-ray exec   CONFIG.toml session.sqlite   # run the remaining work
python mutation/report.py session.sqlite [more.sqlite ...] --label NAME --json out.json
cosmic-ray dump   session.sqlite               # raw JSON (one [work_item, result] per line)
```

## Interpreting survivors + triage

`report.py` prints the tally, the mutation score, and a survivor table of
`file:line | definition | operator`. For each survivor, classify:

1. **killable** — a real gap. Strengthen/add a test so the mutant dies.
   **Tamper-prove the fix**: apply the mutation (or hand-edit the code to the
   mutant), watch the strengthened test go RED, restore, watch it pass again.
   A test fix that is not tamper-proven does not count (standard bar 3).
2. **needs-heavy-lane** — only reachable under spark/databricks/integration;
   confirm it dies in that lane, or widen the config.
3. **equivalent / intentional** — the mutant does not change observable
   behaviour (e.g. a log-message string, a redundant guard, a defensive branch
   that cannot be reached). Record an explicit triage note; do not force a test.

## Fan-out (epic #2655)

The module tree is partitioned into module groups (see `mutation/configs/`,
`group-*.toml`), one per hardening spoke (A1..An). Each spoke: run its group,
drive survivors to zero-or-triaged, land tamper-proven test fixes, report its
per-module mutation scores.

## CI ratchet

So vacuity cannot regress, a mutation-score floor is wired as a ratchet
(advisory → blocking after per-group cleanup), complementing the existing
AST-level hollow-work guard (`scripts/check_hollow_work.py`, #2114) which
catches *structural* emptiness but not a test that runs the code without
asserting its behaviour. See the epic for the agreed floor and lane.

## Killable score + the annotation-mutant filter (A0 methodology)

The repo-wide `from __future__ import annotations` makes PEP 604 union
annotations (`x: list | None`) stringized and never evaluated, so cosmic-ray's
`ReplaceBinaryOperator_BitOr_*` mutants on annotation `|` are **provably
equivalent** and un-killable. They inflate survivors and understate the score.

`mutation/filter_annotation_mutants.py` excludes them — **precisely**:
- it drops a mutant only when its `|` is a `BitOr` BinOp the **AST** places inside
  a function-parameter / return / `AnnAssign` annotation (never a real bitwise-or
  / set-union in executable code), and
- **never drops a mutant carrying a non-SURVIVED result** — an equivalent mutant
  cannot be legitimately killed, so a KILLED annotation-mutant is surfaced as an
  **anomaly** (non-equivalent, or a flaky test) and kept, not suppressed. This is
  the guard that keeps the filter from ever becoming a broad survivor-suppressor.

Run it after `init`, before `exec` (pre-exec, all pending → excluded so never
run). It prints the per-module excluded count.

**Transparency reporting (Hub-16 verification).** Every per-module report shows:
`raw survivors / annotation-|-equivalent-excluded (count) / other individually-
triaged equivalents (each with a reason) / killable survivors / killable score`.
Annotation-`|` is the ONLY blanket-equivalent class; everything else is triaged
one-by-one. Example (salesforce.py, 150-mutant sample): raw survivors 67 →
annotation-`|`-excluded 30 → killable survivors 37 → killable score 83/(83+37) ≈
**69.2%** (vs raw 55.3%). ⚠ Anomaly found: 1 annotation-`|` mutant (`instance_url`
return annotation, L412) was marked KILLED — impossible for a true equivalent →
a **flaky test** in the salesforce suite; recorded, not excluded.
