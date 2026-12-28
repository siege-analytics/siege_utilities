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

## Baseline-green enforcement (Hub-16 verification) — #2675

Every per-module score in this audit is produced only after `mutation/run.sh`
verifies the config's test-command is GREEN on unmutated source (0 errors/
failures) — the run ABORTS otherwise. This closes the worst failure mode: a
non-green baseline makes cosmic-ray mark every mutant KILLED → a vacuous ~100%
score. Verification checklist per slice: (a) baseline-green abort is in force
(run.sh), (b) annotation-| equivalents filtered (count reported), (c) score is
killable (raw→excluded→killable shown), (d) survivors each killed-by-tamper-proven
-test or individually triaged. A0 ratchet (#2675) keeps covered modules from
regressing.

## Anomaly probe: is the KILLED annotation-| a runtime-introspected exception? (verified)

Hub 2 raised the right question: a `str | None` annotation whose `|`-mutant is
KILLED is the classic signature of a RUNTIME-INTROSPECTED annotation (pydantic
field / dataclass / `typing.get_type_hints`) — where the annotation IS evaluated,
so the mutant genuinely raises and a test legitimately catches it. If so, the
blanket "annotation-| is equivalent" class would need a scoped exception.

**Verified — it is NOT introspected here.** `salesforce.py` `instance_url` is a
plain `@property -> str | None` on a non-pydantic class (`_SecretRedactionMixin`);
nothing calls `get_type_hints` on it. Applying the mutation (`-> str ^ None`) and
running the FULL salesforce suite under DETERMINISTIC order
(`-p no:randomly`): **2027 passed** — the mutant is NOT caught, i.e. it is a true
stringized-annotation equivalent. The earlier KILLED was **spurious, order-
dependent flakiness**: `pytest-randomly` IS installed, the proof test-command did
not pin order, and with `-x` a rarely-order-flaky test failed early under one
seed → cosmic-ray recorded KILLED. It did NOT reproduce in 4 subsequent random
seeds (rare). This is the concrete live reason for the A0 **`-p no:randomly`**
mandate.

**Conclusion for Hub 16:** the blanket annotation-| exclusion is SOUND here (no
runtime introspection → genuinely equivalent). The general principle still holds
and is enforced structurally: IF a future annotation-| were runtime-introspected
(pydantic model field, `get_type_hints`), its mutant would be KILLED, and the
filter's **kill-guard never excludes a non-SURVIVED mutant** — so such a case is
surfaced as an anomaly and kept, never silently suppressed. The exclusion can
therefore never become over-broad. The rare order-flaky test is a bar-3 defect
handed to the connectors spoke (fair-eagle): rare, order-dependent, salesforce
suite, reproduce with a `pytest-randomly` seed sweep under `-x`.

## A9 identifiers — COMPLETE (spoke 261228-awake-cedar, 2026-12-28, #2676)

Exhaustive, full suite. SECURITY tier (UUID5/namespace/normalizer keys = the
merge/dedup/idempotency seeds; a surviving mutant is a silent wrong-key).

**Mutant-count correction (678 → 153).** The 678 the gate-reshape quoted counted
the whole `siege_utilities/identifiers` subtree, which includes the package's own
`tests/` dir — cosmic-ray was mutating the TEST code (525 of 678). Mutating test
code measures nothing about source robustness and only inflates the denominator.
`group-identifiers.toml` now sets `excluded-modules = ["*/identifiers/tests/*"]`
and names the package suite in the test-command, so the gate scores **source
only: 153 mutants** (`__init__.py` 0, `namespaces.py` 8, `uuid_generation.py` 30,
`normalize.py` 115).

| module | mutants | killed | survived | killable survivors | killable score |
|---|---:|---:|---:|---:|---:|
| namespaces.py | 8 | 8 | 0 | 0 | **100%** |
| uuid_generation.py | 30 | 30 | 0 | 0 | **100%** |
| normalize.py | 115 | 103 | 12 (all equivalent) | 0 | **100%** |
| **group** | **153** | **141** | **12** | **0** | **100%** (raw 92.2%) |

Baseline before strengthening: 108 killed / 45 survived = 70.6%. Added
tamper-proven tests (the re-run IS the tamper-proof: cosmic-ray applies each
mutant and confirms the strengthened test goes RED) for: `normalize_name_v2`
diacritic-block edges + `_v2_is_kept` underscore-keep/high-punct-drop
(`identifiers/tests/test_1584_normalize_name_v2.py`); `normalize_phone_v1`
digit-floor + US-prefix strip and `normalize_address_v1` exact-key assembly /
unit-designator dedup / ZIP padding / city+state distinctness
(`tests/test_identifiers_contact_normalizers.py`).

### Triage — all 12 residual survivors are provably EQUIVALENT (0 killable)

- **EQUIVALENT (10× diacritic-block boundary, `normalize.py:165–169`
  `NumberReplacer` ±1 on `_V2_DIACRITIC_BLOCKS` edges):** a ±1 edge shift changes
  block membership for exactly ONE code point, and for each of these 10 that code
  point is unobservable — it either NFKD-decomposes to a different code point
  BEFORE the block check (e.g. `lo-1` of block 2 = U+1DBF → θ U+03B8; `hi+1` of
  block 2 = U+1E00 → A + U+0325 which is stripped by block 0 anyway) or it is an
  unassigned/`Sk`/`So`/`Po` code point that `_v2_is_kept` drops regardless of the
  strip step. Proven by exhaustive single-code-point check. The 10 KILLABLE edge
  mutants (the other direction, where the boundary code point IS an NFKD-stable
  category-M mark) are killed by the new boundary tests.
- **EQUIVALENT (2× `normalize.py:300` `Eq_Is`, `token is "unit"` and
  `street_tokens[position-1] is "unit"`):** every street token is produced by
  `_STREET_ABBREVIATIONS.get(token, token)`, and `"unit"` is itself a key whose
  value is the module-level interned literal `"unit"`, so any `"unit"` token IS
  that interned object — `is` and `==` are indistinguishable for all reachable
  inputs. (A fresh user-typed `"unit"` slice is not interned, but `.get()` maps it
  to the interned value before the comparison.) Not killable without unreachable
  state; label intentional.
