# Mutation triage — `siege_utilities/geo/place_history.py` (#2674, part of #2655)

GEOID lineage across census decades (crosswalk chaining + the Connecticut
2020↔2022 planning-region recode), combining per-step weights into terminal
allocations. Group-A LIVE-DB core: the django-providers covering test runs in
the postgis lane → audited on the shared score **flock** (PostGIS-contention-free).

## Triage totals (TRUE killable, full-covering-set, annotation-filtered)

- generated: **433** (annotation-`|` excluded: 0)
- raw: killed 397 / survived 36 → 91.7%
- **TRUE killable (21 provable equivalents excluded): killed 397 / survived 15 → 96.4%** (keyed `siege_utilities/geo/place_history.py`)
- buckets: killed-correctness-critical **16** (this PR) + 389 (pre-existing) · equivalent **21** · tracked-killable **10** · needs-heavy-lane **5**

## Killed this PR — `tests/test_2674_place_history_mutation_kills.py` (tamper-proven RED)

| cluster | lines | what a survivor would have shipped |
|---|---|---|
| `_decade_transitions` forward/reverse chain + decade spacing | 341-376, 52 | wrong decade chain; a mutated decade constant (e.g. 2010→2011) splitting/shifting the chain |
| `Lineage.is_unchanged` (single identical terminal; empty/ split → False) | 183-184 | an unchanged place reported changed, or an IndexError on an empty lineage |
| `PlaceHistoryResult.has_lineage` / `direction` (from==to → forward) | 210, 214 | lineage-present misreported; forward/reverse flipped at equal years |
| `CrosswalkRecord` defaults (weight 1.0 / IDENTICAL / reverse None) | 235 | wrong default allocation |
| `_build_lineage` weight product + min-weight prune (incl. exactly-min kept) | 482, 486 | wrong cumulative weight; a ≥min branch dropped / <min branch kept |
| terminal-weight rule (unknown reverse share → empty) | 506-518 | a published weight where the share is genuinely unknown |
| CT 2020→2022 recode placement (forward) | 405, 407 | a CT 2022-crossing lineage skipping the planning-region recode |
| abstract `CrosswalkProvider` (forward + reverse) | 248, 258 | an incomplete provider instantiable |

## Survivors excluded from TRUE (provable equivalents, 21)

| lines | operator(s) | reason |
|---|---|---|
| 184 | Eq_Is, NumberReplacer (`[0]`→`[-1]`) | only reached when `len == 1`, where `[0]` and `[-1]` are the same element and interned-GEOID identity coincides with `==` |
| 210 | Gt_NotEq (`len(steps) > 0` → `!= 0`) | step count is non-negative |
| 348, 360 | Eq_Is (`year == year` → `is`) | the compared years are small interned ints |
| 351 | Lt_LtE (`from < to` → `<=`) | the `from == to` case already returned `[]` on line 348, so the forward flag never differs |
| 353 | AddNot (`if forward:`) | the forward and else branches compute `start_decade`/`end_decade` with identical code — no behaviour change |
| 396 | LtE_Lt (`from <= to`) | at equal years the transition list is empty, so the forward flag is unobservable |
| 405 | Lt_NotEq (`min(...) < 2022`) | paired with `<= max(...)`; on the reachable domain the CT-crossing test coincides |
| 423, 443 | Eq_Is, Eq_LtE (`kind == "ct"` / `relationship == "IDENTICAL"`) | interned string literals — identity/order coincide with `==` |
| 478 | Lt_Is, Lt_LtE | prune-compare identity / `<=` on the cum-known path (the `< min` behaviour is pinned by the exactly-min test) |
| 484 | LtE_Eq (`new_weight <= 0` → `== 0`) | non-finite/≤0 step weights are already dropped on line 463, so only positive weights reach here |
| 517 | Gt_GtE, Gt_NotEq, NumberReplacer (`0`→`-1`) | terminal weights are positive products, so `> 0` / `>= 0` / `!= 0` / `> -1` coincide (the `> 1` wrong-drop variant is killed) |
| 597 | USub_Not, NumberReplacer (`errors[-1]` index) | `result.errors[-1]` is the just-appended error; the list has exactly one element on that path |

## Survivors kept in TRUE denominator (15)

| lines | operator(s) | bucket | reason |
|---|---|---|---|
| 52 | NumberReplacer (2) | tracked-killable | `CENSUS_DECADE_YEARS` endpoints (1990 / 2030) not crossed by a covering span; killable by adding spans over every boundary (deferred) |
| 409 | NumberReplacer (5) | tracked-killable | the reverse-insert CT years (`("ct", 2022, 2020)`); the reverse CT path needs a live CT reverse fixture to pin the exact step years (deferred) |
| 478 | Lt_Eq | tracked-killable | exact-min prune on the cum-unknown (missing-share) path — needs a missing-share ancestor then an exactly-min child |
| 479, 620 | ReplaceContinueWithBreak (2) | tracked-killable | loop-control reachability (prune-continue / unknown-overlay-continue) — needs a specific multi-item ordering |
| 610 | ExceptionReplacer (5) | needs-heavy-lane | the `except (ValueError, TypeError, KeyError, AttributeError, OSError)` lineage-build catch — killable only by injecting each exact fault type |

Ledger: worker_outcome 100% NORMAL (433/433), flock-serialized; KILLED-sample re-verify pending (certification step).
