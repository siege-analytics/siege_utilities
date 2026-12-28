# #2656 fan-out plan — finalized slices, scope table, ratchet (for Hub 2)

Per Hub 2's scope decision (Dheeraj latitude): EXHAUSTIVE on logic/security
surface (T1+T2), DOCUMENTED LIGHT-SAMPLE on presentational/low-stakes (T3). Bar
per covered module: **mutation-score floor 80% AND triage every survivor**
(killed by a tamper-proven strengthened test, or labelled equivalent /
needs-heavy-lane / intentional). `mutation/selftest/selftest.sh` ships as the
harness-honesty proof. Full 101,237 census stays a $0 post-release sweep.

All counts are EXACT (`cosmic-ray init`). One slice = one spoke = one worktree
off branch `fix/2656-mutation-bootstrap`. cosmic-ray local distributor is
single-process, so N concurrent slices = N cores; **run ~6–8 at once** on the
pod's 16 cores (leave headroom for pytest's own threads + memory). Configs for
the geo/connectors/engines slices are committed in `mutation/configs/`.

## T1 — EXHAUSTIVE (geo-core + engines + connectors) = 35,195 mutants

| slice | module-path | mutants | config | notes |
|---|---|---:|---|---|
| A1 connectors | `siege_utilities/connectors` | 4,976 | group-connectors.toml | CRM redaction/security (#1846/#1920/#1431) |
| A2 engines | `siege_utilities/engines` | 2,262 | group-engines.toml | exclude spark/databricks → needs-heavy-lane |
| A3 geo-toplevel-1 | `geo/*.py` (half, incl. spatial_transformations) | ~6,778 | (set: module-path=geo + exclude subdirs, or per-file) | split further if slow |
| A4 geo-toplevel-2 | `geo/*.py` (other half) | ~6,778 | (same) | |
| A5 geo-providers | `siege_utilities/geo/providers` | 3,578 | group-geo-providers.toml | prune test set per runbook |
| A6 geo-census | `geo/census` + `geo/census_files` | 3,144 | group-geo-census.toml | |
| A7 geo-timeseries | `geo/timeseries` + `geo/temporal` | 3,064 | group-geo-timeseries.toml | |
| A8 geo-crosswalk+misc | `geo/{crosswalk,gazetteers,schemas,overlays,interpolation,plans}` | 4,616 | group-geo-crosswalk.toml + group-geo-misc.toml | merge or keep as 2 |

geo-core (non-django) = 27,957; +engines 2,262 +connectors 4,976 = **35,195**.

## T2 — EXHAUSTIVE (logic) — Hub-specified + RECOMMENDED promotions

Hub specified reporting-logic (≈7.3k) + config (≈7k). Building the **complete**
scope table (below) surfaces ~27k mutants Hub's T1/T2/T3 did not explicitly
place — and much of it is **logic-bearing**, not presentational. I will not
silently light-sample logic; I recommend promoting the logic slices to T2 and
flag them for your ruling (marked ⚠REC).

| slice | module-path | mutants | tier | config |
|---|---|---:|---|---|
| B1 reporting-engines | `siege_utilities/reporting/engines` | 7,316 | T2 (Hub) | TEMPLATE |
| B2 config | `siege_utilities/config` | 7,052 | T2 (Hub) | TEMPLATE |
| B3 reporting-builders | `siege_utilities/reporting/*.py` (top-level) | 7,883 | ⚠REC T2 (report-builder logic, not presentational) | |
| B4 analytics | `siege_utilities/analytics` | 5,689 | ⚠REC T2 (analytics logic) | |
| B5 foundational+security | `core` 1,282 + `identifiers` 678 + `files` 1,557 + `git` 1,473 | 4,990 | ⚠REC T2 (identifiers = UUID/hashing = security) | |
| B6 distributed+domain | `distributed` 1,279 + `survey` 1,381 + `reference` 1,088 + `economic` 508 + `political` 420 + `education` 220 | 4,896 | ⚠REC T2 (distributed=spark lane; domain logic) | |

T2 Hub-specified = 14,368. +⚠REC promotions (B3–B6) = 23,458 → T2 total if all
promoted = **37,826**.

## T3 — DOCUMENTED LIGHT-SAMPLE (presentational / low-stakes)

Uniform random sample (recommend 300 mutants/group, seed-fixed) + explicit
"sampled, not exhaustive" caveat in the evidence package. NOT driven to the 80%
floor; survivors noted, not necessarily fixed.

| group | module-path(s) | mutants | notes |
|---|---|---:|---|
| reporting-presentational | reporting/{examples 8997, templates 2816, hex_cartogram 1715, theming 500, analytics 310, pages 139} | 14,477 | demo/format/style code |
| geo/django | `siege_utilities/geo/django` | 9,162 | **POSTGRES lane** (django-ci on PG; sqlite masks type mismatches). Live DSN available for a targeted pass later |
| admin+dev | `admin` 288 + `development` 546 | 834 | tooling |
| small utility/domain | schema 433, data 752, hygiene 404, integrations 406, databricks 276, trino 46, conf 120, testing 447, oss_unity_catalog 306, loose(cache/runtime/exceptions/__init__) 553 | 3,743 | ⚠ some logic (schema, data) — confirm if any should be T2 |

## Complete scope table (every module — the Hub-16 verification artifact)

Sums to **101,237** (= `cosmic-ray init` over all of `siege_utilities/`):

- **T1 exhaustive:** 35,195 (geo-core 27,957 + engines 2,262 + connectors 4,976)
- **T2 exhaustive (Hub):** 14,368 (reporting-engines 7,316 + config 7,052)
- **T2 ⚠RECOMMENDED:** 23,458 (reporting-builders 7,883 + analytics 5,689 + core/identifiers/files/git 4,990 + distributed/domain 4,896)
- **T3 light-sample:** 28,216 (reporting-presentational 14,477 + geo/django 9,162 + admin/dev 834 + small utility/domain 3,743)

If all ⚠REC promoted to T2: **exhaustive = 73,021 (72%), sampled = 28,216 (28%)**.
If ⚠REC stays T3-sampled: exhaustive = 49,563 (49%), sampled = 51,674 (51%).
**Recommendation: promote the ⚠REC logic slices to T2** — exhaustive 72% / sampled
28%, where the 28% sampled is genuinely presentational/low-stakes. The gap to
100% (the full census) remains an explicit, documented $0 post-release sweep.

## Ratchet recommendation (LOCKED)

**Primary (enforceable, PR-capable) — extend the #2114 hollow-work guard, NOT a
per-PR mutation gate.** A per-PR mutation run is too slow to gate on (minutes–
hours). Instead extend `scripts/check_hollow_work.py` (already AST-detects
tautology asserts / empty bodies / ticketless markers) with the two vacuity
shapes mutation testing exposed here:
  1. **assertion-free test functions** — a `test_*` that calls library code but
     has no `assert` / `pytest.raises` / `assert_called*` / `approx`.
  2. **presence-only assertions** — `assert foo(...)` / `assert x is not None`
     as the ONLY check on a computed result (truthiness, not value).
Fast, deterministic, advisory→blocking after per-group cleanup (same rollout as
the existing guard). This is the piece that keeps covered modules from
regressing to pro-forma.

**Secondary (tracking, not a hard gate) — off-PR mutation-score baseline.** A
scheduled per-module job writes each module's score to `lint_baselines/`
(same pattern as `phase4_flake8_fingerprints.txt`); reds if a score drops below
its recorded floor (ratchet-up only). Not per-PR (too slow).

Land both as a dedicated **ratchet sub-issue (A0)** — keep them out of this
bootstrap PR so the harness lands clean. `check_symbol_test_coverage.py`
(#2114/#2417) is a *report, not a gate* (exits 0 on uncovered symbols) — not
enforcement; the guard extension is.

## Proof runs (bootstrap evidence, 3 core modules)

Sampled (uniform random) against each module's FULL relevant test set, so
survivors are TRUE survivors (missed by the whole relevant suite), except
dataframe_engine which used the fast CORE set (its survivors are candidates to
re-verify against the full set). Runs executed on the craft-agents GKE pod,
$0 marginal.

| module | sampled | killed | survived | mutation score |
|---|---:|---:|---:|---:|
| geo/spatial_transformations.py | 90 | 66 | 24 | **73.3%** |
| connectors/salesforce.py | 150 | 83 | 67 | **55.3%** |
| engines/dataframe_engine.py (CORE set) | 180 | 59 | 121 | 32.8% (candidate; re-verify on full set) |

All three surfaced real pro-forma pockets → bar-3 is finding substance gaps as
intended. salesforce's 55% (large 2023-test suite, yet half the mutants survive)
is the standout: high test COUNT, low test SUBSTANCE.

### Tamper-proven test fixes landed (this session)

**Four** fixes, each green→RED-on-mutant→green (3 salesforce + 1 geo). Beyond #1/#2:

3. **salesforce `SOQLQuery.where(is_null=…)`** — `is_null is True` guard degraded
   to `is False` undetected; the null-check branch was wholly untested. Added
   build() assertions: is_null True/False → `= null` / `!= null`
   (`tests/test_1430_soql_date_literals.py`).
4. **salesforce `_bulk_collect_results` succeeded count** — `succeeded = processed
   - failed` degraded to XOR undetected; the one existing bulk test used
   processed=1/failed=1 (succeeded 0, where `-` and `^` coincide). Added a
   processed=5/failed=2 case; the `len(success_data) != succeeded` guard turns a
   wrong count into a raise (`tests/test_1438_crm_upsert_indices_timeout.py`).

1. **connectors/salesforce.py `to_crm_contacts` metadata** — survivor: the
   metadata comprehension `... if r.get(k) is not None` degraded to `is None`
   undetected. The canonical-mapping tests only asserted which keys are
   EXCLUDED, never that a real extra value is INCLUDED. Added a positive+negative
   assertion (`tests/test_1426_crm_canonical_mapping.py`). Tamper-proven:
   mutant → metadata keeps only the null key → test RED; restore → green.
2. **geo/spatial_transformations.py `_sql_tokens` dollar-quote offset** —
   survivor: the dollar branch offset `end + len(value)` degraded to another
   arithmetic op undetected. No test asserted a dollar-quoted body is ONE lexeme
   and the lexer resumes exactly after the closing tag. Added a pure assertion
   (`tests/test_1818_r2_duckdb_and_lexer.py`). Tamper-proven: mutant swallows the
   trailing token → test RED; restore → green.

### Triage examples (survivors that are NOT killable — equivalent / heavy-lane)

Honest triage per bar 3 — not every survivor is a test gap:

- **EQUIVALENT:** `spatial_transformations.py` `_explain_executes`
  `if kind != 'word'` → `kind < 'word'`. `kind` is only ever `'word'` or
  `'symbol'`; `'symbol' < 'word'` is True and `'word' < 'word'` is False, so the
  mutant is behaviourally identical. No test can (or should) kill it.
- **EQUIVALENT (boundary):** `_bulk_poll_job` `elapsed > timeout` → `>= timeout`
  differs only at the exact `elapsed == timeout` instant (non-deterministic
  timing) — not worth a flaky test; label intentional.
- **NEEDS-HEAVY-LANE:** many `dataframe_engine.py` CORE-set survivors live in
  Spark-only code paths excluded from the fast proof set; they must be
  re-verified under the spark lane before being called true gaps.

The per-spoke workflow drives each covered module to the **80% floor** and
triages EVERY remaining survivor into one of: killed-by-tamper-proven-test /
equivalent / needs-heavy-lane / intentional. Nothing silently ignored.

## ⚠ Harness-quality finding: equivalent annotation mutants inflate survivors

Triaging salesforce's 67 survivors found **30 (45%) are mutations of the `|` in
PEP 604 type annotations** (`in_: list | None` → `list ** None`, etc.). The
module has `from __future__ import annotations`, so annotations are **stringized
and never evaluated at runtime** — these mutants are **provably EQUIVALENT** (no
behaviour change, un-killable by any test). They inflate the survivor count and
depress the score:

- salesforce raw: killed 83 / (83 + 67 survived) = **55.3%**
- salesforce excluding the 30 equivalent annotation mutants (+1 bool-identity):
  killed 83 / (83 + 36 killable) ≈ **69.7%** — the honest figure.

**Recommendation (applies to EVERY module, since `from __future__ import
annotations` is repo-wide):** filter annotation mutants before scoring — exclude
the `ReplaceBinaryOperator_BitOr_*` family on parameter/variable-annotation lines
(post-`init` work-item filter, same mechanism as `sample.py`; or a cosmic-ray
operator exclusion). Without this, every module's mutation score is understated
by its annotation density and the 80% floor is measured against noise. This is a
harness follow-up to land alongside the ratchet (A0). The three tamper-proven
fixes this session all targeted the REAL killable survivors, not the equivalents.

## GATE RESHAPE (final, Hub 2 accepted 2026-12-28)

Two risk-tier pulls INTO the gate (promote ⚠REC adopted; "tier by risk not convenience"):
- **A9 identifiers (678)** — UUID/hashing/geoid = merge/dedup/idempotency keys; a silent wrong-key is data corruption. GATE.
- **A10 config-security (1,842)** — the credential/secret/auth-URL SUBSET of config only: credential_manager.py (931), connections.py (480), models/database_connection.py (159, DSN/connection-string), models/oauth_integration.py (120, auth-URL), models/credential.py (111), models/_secret_scrub.py (36, redaction), models/_sensitivity.py (5). A mutant mangling secret handling or an auth URL is a security bug. The REST of config (plain settings/constants/registries/paths) stays BACKGROUND.

**FINAL GATE** (blocks 9.0.0 cut; floor 80% killable + triage every survivor + ratchet A0 #2675): A1 connectors 4,976 · A2 engines 2,262 · A3/A4 geo-toplevel 13,555 · A5 geo-providers 3,578 · A6 geo-census 3,144 · A7 geo-timeseries 3,064 · A8 geo-crosswalk 2,664 · geo-misc 1,952 · **A9 identifiers 678 · A10 config-security 1,842**. (geo-core A1–A8 = 35,195; +A9+A10 = 37,715 gate.)

**BACKGROUND / 9.0.x-immediate-follow** ($0 exhaustive sweep, non-gating): reporting-builders 7,883 · analytics 5,689 · core/files/git (minus identifiers) · distributed/survey/domain · config-REMAINDER · T3 presentational (reporting examples/templates/theming 14,477, geo/django 9,162 Postgres-lane, admin/dev, small utility). Ratchet A0 (#2675) lands OUT of the bootstrap PR.
