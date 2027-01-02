# Mutation triage — `siege_utilities/geo/codification_summary.py` (#2731)

`AreaPortrait.headline_metrics` rounds demographic percentages to 3 places and
`build_portrait` limits `top_blocks` to a default `top_n = 10`. The existing
suite pinned `concentration` / `pct_white` / `new_construction_pct` rounding and
exercised `build_portrait` only with an explicit `top_n`, leaving the rounding
precision on `pct_black` / `pct_hispanic` / `pct_voting_age` and the `top_n`
default unasserted — so those `NumberReplacer` mutants survived.

- Covering set: `tests/test_codification_summary.py` ∪ new
  `tests/test_2731_codification_summary_killers.py`.
- Annotation-`|` equivalents removed: 0.

## Triage totals

- **killed (correctness)**: 26
- **equivalent-with-reason**: 0
- **tracked-killable / needs-heavy-lane**: 0

## Survivors by function

None — all 26 mutants killed.

Survivors addressed (all real test debt, now killed + tamper-proven RED):

| function | line | operator | bucket | reason |
|---|---|---|---|---|
| `headline_metrics` | 54 | NumberReplacer (`round(pct_black,3)`) | killed | rounding precision 3→2/4; killed by `test_demographic_rounding_is_three_places_for_all_percentages`. |
| `headline_metrics` | 55 | NumberReplacer (`round(pct_hispanic,3)`) | killed | as above. |
| `headline_metrics` | 56 | NumberReplacer (`round(pct_voting_age,3)`) | killed | as above. |
| `build_portrait` | 122 | NumberReplacer (`top_n=10`) | killed | default top-block count; killed by `test_build_portrait_default_top_n_is_ten` (12 candidate blocks, default top_n → 10). |

**TRUE killable (full-covering-set, annotation-filtered): killed 26 / survived 0 → 100.0%** (keyed `siege_utilities/geo/codification_summary.py`). No shipped wrong-result defect.
