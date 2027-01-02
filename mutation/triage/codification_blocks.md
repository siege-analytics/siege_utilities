# Mutation triage — `siege_utilities/geo/codification_blocks.py` (#2731)

Block-assignment + spread-metric logic (`assign_blocks`, `group_by_block`,
`compute_spread`). The existing suite used inputs that did not discriminate
several mutants (centroids of 40/42 give mean 41.0 but `82 // 2` also == 41.0;
bbox of 40/42 gives 2.0 but `42 % 40` also == 2.0; every spread test had
total ≥ 2 so `if total > 0` mutated to `> 1` survived; the match/coord skip
guard and the fallback grouping key were never exercised with discriminating
shapes).

- Covering set: `tests/test_codification_blocks.py` ∪ new
  `tests/test_2731_codification_blocks_killers.py`.
- Annotation-`|` equivalents removed: 0.

## Triage totals

- **killed (correctness)**: 130
- **equivalent-with-reason**: 4
- **tracked-killable / needs-heavy-lane**: 0

## Real-debt survivors killed (tamper-proven RED)

| function | line | operator | what it breaks |
|---|---|---|---|
| `BlockGroup` | 67 | NumberReplacer | `address_count` field default (0). |
| `group_by_block` | 134 | ReplaceOrWithAnd ×3 | GEOID fallback chain `block or tract or county or "unknown"`; any `or`→`and` collapses distinct keys (incl. county-only rows) into one group → wrong aggregation. |
| `group_by_block` | 155–156 | Div→FloorDiv | centroid mean became integer floor (e.g. 40.5 → 40). |
| `assign_blocks` | 109 | ReplaceOrWithAnd ×2 | a matched result missing coordinates slips through the skip guard. |
| `assign_blocks` | 110 | ReplaceContinueWithBreak | an early skip aborts the whole loop, dropping later matches. |
| `compute_spread` | 194 | NumberReplacer (`total>0`→`>1`) | single-address area yields 0.0 concentration instead of 1.0. |
| `compute_spread` | 203–204 | Sub→Mod, NumberReplacer | bbox range became modulo / a spurious non-zero when no coordinates. |

## Equivalent survivors (removed from killable denominator)

| function | line | operator | reason |
|---|---|---|---|
| `compute_spread` | 193 | NumberReplacer (`max_pct=0.0`→`-1.0`) | initial value is immediately washed by `max(max_pct, pct)` with `pct ≥ 0`; never observable. |
| `compute_spread` | 194 | ReplaceComparisonOperator_Gt_NotEq (`total>0`→`!=0`) | `total` is a sum of address counts, always ≥ 0, so `>0`≡`!=0` over the live domain. |
| `compute_spread` | 194 | ReplaceComparisonOperator_Gt_GtE (`>0`→`>=0`) | when `total==0` the groups list is empty, so the loop body is a no-op either way. |
| `compute_spread` | 194 | NumberReplacer (`>0`→`>-1`) | `total ≥ 0` ⇒ `>-1` always true, identical to `>0` except `total==0` (empty groups, no-op). |

**TRUE killable (full-covering-set, annotation-filtered, documented-equivalents removed): killed 130 / survived 0 → 100.0%** (keyed `siege_utilities/geo/codification_blocks.py`). No shipped wrong-result defect remained unasserted.
