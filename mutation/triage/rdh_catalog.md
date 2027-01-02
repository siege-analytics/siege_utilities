# Mutation triage — `siege_utilities/geo/rdh_catalog.py` (#2674, part of #2655)

Redistricting Data Hub catalog: ranks and hard-filters datasets for discovery.
NOLOCK (API/file, no live DB). A wrong score weight re-orders search hits (a
wrong plan surfaces on top); a wrong hard-filter leaks a wrong-state/vintage
dataset; a wrong coverage count or cache-TTL check misreports availability.

## Triage totals (TRUE killable, full-covering-set, annotation-filtered)

- generated: **303** (annotation-`|` excluded: 0)
- raw: killed 267 / survived 36 → 88.1%
- **TRUE killable (18 provable equivalents excluded): killed 267 / survived 18 → 93.7%** (keyed `siege_utilities/geo/rdh_catalog.py`)
- buckets: killed-correctness-critical **57** (this PR) + 210 (pre-existing) · equivalent **18** · tracked-killable **18**

## Killed this PR — `tests/test_2674_rdh_catalog_mutation_kills.py` (tamper-proven RED)

| cluster | lines | what a survivor would have shipped |
|---|---|---|
| `_score_entry` exact weights (10/5/5/5/2/3) + word-match ratio | 192-211 | re-ordered search results (wrong dataset ranked top) |
| `CatalogEntry.matches` hard filters | 72-82 | wrong-state / wrong-vintage / wrong-chamber dataset leaked into results |
| `search` filter-gates-membership + sort desc + limit | 309-345 | wrong-state hit returned; unranked; limit ignored |
| `coverage_matrix` per (state,year,type) counts + formats | 362-382 | wrong availability counts |
| cache TTL boundary (fresh loads, expired refetches) + nested-parent save | 420-447 | stale cache served / save fails on a new dir |
| `DEFAULT_CACHE_TTL` == 2,592,000 (30 days) | 32 | wrong default cache lifetime |
| abstract `RDHCatalogProvider` + dataclass defaults | 149, 124, 142 | incomplete provider instantiable; wrong default score/count |

## Survivors excluded from TRUE (provable equivalents, 18)

| lines | operator(s) | reason |
|---|---|---|
| 74 | NotEq_IsNot (`self.year != str(year)` → `is not`) | year strings compared are interned; identity coincides with inequality |
| 192, 194, 196, 198 | Eq_LtE / Eq_GtE / Eq_IsNot on `entry.X == filter.X` | for the equal values actually scored, `>=`/`<=` coincide with `==` and interned-string `is not` coincides with `!=`; the `and`→`or` crash variants on 192/196/198 (None.upper()) are killed |
| 240 | RemoveDecorator (`@property` on `RDHCatalog.entries`) | property-vs-method on a read accessor; callers read `.entries`, behaviour unchanged |
| 379 | Eq_Is / Eq_GtE / Eq_LtE in the count comprehension | equal-value comparisons; order/identity variants coincide with `==` on the matched (state, year, dtype) |

## Survivors kept in TRUE denominator (18, tracked-killable)

76/362 `matches`/coverage NotEq_Lt (lexical-order boundary — a filter string sorting below the entry value) · 194 AndWithOr (`if year and …` → `or`: scores a wrong-year entry, but **search-gated** — `_score_entry` is only invoked on entries that already passed `matches()` hard-filters, so no wrong-result reaches the search path) · 286 `search` limit default · 363 coverage continue→break · 368 coverage AndWithOr (`entry.format and …`) · 420-422 `_try_load_cache` TTL arithmetic (Sub→Mod/Div/… variants that preserve the >TTL outcome for the tested clock offsets) · 421 `> TTL` → `>= TTL` (exact-age boundary) · 447 `_save_cache` metadata defaults — killable only via exact-boundary clock/lexical inputs or >50-entry fixtures; deferred, none a shipped wrong-result.

Ledger: worker_outcome 100% NORMAL (303/303); KILLED-sample re-verify single-worker 0 false-kills.
