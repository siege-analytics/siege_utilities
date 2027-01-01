# Mutation triage — `siege_utilities/geo/precinct_vtd.py` (#2674, part of #2655)

Precinct↔VTD reconciliation: blends spatial overlap, name similarity and
official crosswalks into confidence-scored mappings. NOLOCK (no live DB — fuzzy
matching over in-memory providers). A wrong threshold, merge precedence, or
combined-confidence weight mismaps a precinct or mis-rates confidence.

## Triage totals (TRUE killable, full-covering-set, annotation-filtered)

- generated: **386** (annotation-`|` excluded: 0)
- raw: killed 356 / survived 30 → 92.2%
- **TRUE killable (20 provable equivalents excluded): killed 356 / survived 10 → 97.3%** (keyed `siege_utilities/geo/precinct_vtd.py`)
- buckets: killed-correctness-critical **44** (this PR) + 312 (pre-existing) · equivalent **20** · tracked-killable **10**

## Killed this PR — `tests/test_2674_precinct_vtd_mutation_kills.py` (tamper-proven RED)

| cluster | lines | what a survivor would have shipped |
|---|---|---|
| `_confidence_level` thresholds (0.85 / 0.60) + weight constants | 77-81 | wrong HIGH/MEDIUM tier; wrong 0.7/0.3 spatial/name weights |
| `reconcile_spatial` MIN_OVERLAP filter (incl. exactly 0.01) | 373 | a ≥1% overlap dropped / a <1% overlap kept |
| `reconcile_names` county-gating, best-match, 0.84 cap, <0.5 reject | 418-441 | name match without county evidence; wrong best VTD; confidence reaching HIGH |
| `reconcile_official` HIGH/1.0 | 449-460 | official crosswalk not authoritative |
| `_merge_mappings` precedence + suppression + **combined confidence** (0.7·s+0.3·n) | 485-519 | name alt not suppressed by official / ≥0.95 spatial; duplicate-spatial lower-confidence kept; wrong combined score |
| dataclass zero-defaults + `to_dict` round-to-4 | 101, 112-118, 166, 191-194 | nonzero default; wrong rounding precision |
| abstract provider contracts | 220, 245, 249 | incomplete `SpatialOverlapProvider`/`NameMatchProvider` instantiable |

## Survivors excluded from TRUE (provable equivalents, 20)

| lines | operator(s) | reason |
|---|---|---|
| 151 | Eq_LtE (`total_precincts == 0` → `<= 0`) | total is non-negative; the two coincide |
| 157 | Eq_LtE, Eq_Is (`== ConfidenceLevel.HIGH`) | enum members are singletons (identity == equality); other tiers sort lexically away from "high" so `<=` coincides |
| 352 | OrWithAnd (`not na or not nb` → `and`) | `SequenceMatcher` with either operand empty returns 0.0 regardless, so both predicates yield the same 0.0 |
| 425 | NumberReplacer (`best_sim = 0.0` init) | overwritten by the first candidate with sim ≥ 0; the `0.0`→`1.0` wrong-reject variant is killed |
| 485, 486 | NotEq_GtE/Gt/IsNot, Gt_GtE/NotEq/IsNot | enum-identity / confidence-guard backstop: for the reachable SPATIAL-vs-OFFICIAL and distinct-confidence cases these coincide with `!=`/`>` (the `<` and `==` wrong-result variants are killed) |
| 493, 495, 513 | Eq_Is, Eq_LtE, Eq_GtE (method / membership checks) | enum-singleton identity and order-variants coincide with `==` on the reachable method values |
| 505 | NumberReplacer (`m.name_similarity or 0.0`) | the `0.0` default is only used when name_similarity is falsy, which the name-mapping path never produces |

## Survivors kept in TRUE denominator (10, tracked-killable)

160 `for_precinct` Eq_Is (non-interned precinct-id identity) · 271 `add_precinct` Mul_Div · 339 `_county_candidates` / 423 `reconcile_names` continue→break (multi-item reachability) · 428 Gt_GtE (name-sim tie-break) · 431 GtE_Gt (exact-0.5 similarity boundary, brittle to hit via `SequenceMatcher`) · 560 `reconcile` Mul_Div · 613/634 `reconcile` AndWithOr · 628 `reconcile` Eq_LtE — all killable only via a fully provider-wired `reconcile()` end-to-end or an exact-boundary input; deferred as low-value, none a shipped wrong-result.

Ledger: worker_outcome 100% NORMAL (386/386); KILLED-sample re-verify single-worker 0 false-kills.
