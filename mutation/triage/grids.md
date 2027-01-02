# Mutation triage — `siege_utilities/geo/grids.py` (#2731)

The grid-indexing façade (`infer_grid`, `index_points`, `index_polygon`) — it
dispatches H3 vs S2 and picks the DEFAULT resolution / level and the
single-level vs region-cover coverage mode. A wrong default resolution silently
indexes at the wrong cell size; a wrong coverage-mode routing returns the wrong
structure. All such correctness-critical survivors were killed.

- Covering set: `tests/property/test_grid_invariants.py` ∪
  `tests/test_1487_grid_falsy_zero_and_s2_area.py` ∪
  `tests/test_2015_geographic_crs_range_check.py` ∪
  `tests/test_2017_grids_as_signed.py` ∪ `tests/test_grids.py` ∪
  `tests/test_grids_engine_integration.py` ∪ new `tests/test_2731_grids_killers.py`.
- Annotation-`|` equivalents removed: 0.
- New kills (tamper-proven RED): default S2 level (12) and H3 resolution (8) on
  `index_points`/`index_polygon`; region-cover defaults (min_level 0, max_level
  30, max_cells 100); `min_level`-alone region-cover routing (`or`→`and`);
  `refine` default True; keyword-only `grid`/`resolution`/`level` markers.

**TRUE killable (full-covering-set, annotation-filtered, documented-equivalents
removed): killed 99 / survived 2 → 98.0%** (keyed `siege_utilities/geo/grids.py`).
Above the 80% floor. No shipped wrong-result defect.

## Triage totals

- **equivalent**: 9
- **needs-heavy-lane**: 0
- **tracked-killable**: 2

## Survivors

| function | line | operator | bucket | reason |
|---|---|---|---|---|
| `infer_grid` | 72 | ReplaceComparisonOperator_Eq_LtE | equivalent | `grid` is restricted to {"h3","s2"}; `==`≡`<=` over that 2-value domain (same branch) |
| `infer_grid` | 72 | ReplaceComparisonOperator_Eq_Is | equivalent | interned string literal — `is`≡`==` |
| `infer_grid` | 73 | ReplaceComparisonOperator_IsNot_Is | tracked-killable | `is not None`→`is None` only changes the *offenders* list inside the ValueError message text; the raise itself is unchanged (gated by `has_s2`). Killable by asserting the exact offender names in the message (deferred, cosmetic) |
| `infer_grid` | 78 | ReplaceComparisonOperator_Eq_GtE | equivalent | `grid`∈{"h3","s2"}; `==`≡`>=` over that domain |
| `infer_grid` | 78 | ReplaceComparisonOperator_Eq_Is | equivalent | interned string literal — `is`≡`==` |
| `infer_grid` | 79 | ReplaceComparisonOperator_IsNot_Is | tracked-killable | offenders-message only (as line 73); raise unchanged (deferred, cosmetic) |
| `infer_grid` | 93 | AddNot | equivalent | `if has_h3: return "h3"` vs the fallthrough `return "h3"` — both branches return "h3", so negating the guard is unobservable |
| `index_points` | 134 | ReplaceComparisonOperator_Eq_LtE | equivalent | `chosen`∈{"h3","s2"}; `==`≡`<=` (h3 branch vs s2 else) |
| `index_points` | 134 | ReplaceComparisonOperator_Eq_Is | equivalent | interned string literal — `is`≡`==` |
| `index_polygon` | 206 | ReplaceComparisonOperator_Eq_LtE | equivalent | `chosen`∈{"h3","s2"}; `==`≡`<=` |
| `index_polygon` | 206 | ReplaceComparisonOperator_Eq_Is | equivalent | interned string literal — `is`≡`==` |
