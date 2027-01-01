# Mutation triage — `siege_utilities/geo/codification_demographics.py` (#2732, part of #2655)

`compute_demographic_signature` produces address-weighted race/housing/voting
shares for a codified area — a wrong weight, denominator, or dropped block is a
wrong demographic signature (the correctness class this audit must kill).

## Triage totals (TRUE killable, full-covering-set, annotation-filtered)

- generated: **385** (annotation-`|` excluded: 0)
- raw: killed 382 / survived 3 → 99.22%
- **TRUE killable (equivalents excluded): killed 382 / survived 0 → 100.0%** (keyed `siege_utilities/geo/codification_demographics.py`)
- buckets: killed-correctness-critical **24** · equivalent **3** · needs-heavy-lane/test-debt **0**

## Survivors killed (correctness-critical) — `tests/test_2732_codification_demographics_mutation_kills.py`

| function | lines | operator(s) | resolution |
|---|---|---|---|
| `BlockDemographics` | 46, 49-54 | NumberReplacer (14) on the `0` field defaults | A block with no data defaults to 0 population/housing, not 1. Killed by constructing `BlockDemographics()` and asserting every field is 0. |
| `BlockDemographicsProvider.get_demographics` | 94 | RemoveDecorator (`@abc.abstractmethod`) | A subclass omitting `get_demographics` must not instantiate. Tamper-proven RED. |
| `compute_demographic_signature` | 155 | ReplaceContinueWithBreak | `break` would drop every block after the first missing-demographics one; killed by a missing-then-present ordering asserting `weighted_blocks == 1`. |
| `compute_demographic_signature` | 171, 174 | NumberReplacer (`> 0` -> `> 1`) | A 1-person / 1-unit block must count toward the VAP / housing rate; `> 1` drops it. Killed by pop==1 and housing_total==1 cases. |
| `compute_demographic_signature` | 188, 189 | Div -> Pow/Mod/Mul (6) | `pct_asian` / `pct_other` are weighted-share / total_addresses; killed by an input where `/` differs from `*`/`**`/`%` (total_addresses=8, nonzero shares -> 0.225 / 0.325). |

## Survivors triaged equivalent

| function | line | operator | reason |
|---|---|---|---|
| `compute_demographic_signature` | 163 | ReplaceComparisonOperator_NotEq_Gt (`pop != 0` -> `pop > 0`) | population is non-negative, so `!= 0` and `> 0` coincide on the valid domain; no input can distinguish them. |
| `compute_demographic_signature` | 171 | ReplaceComparisonOperator_Gt_NotEq (`pop > 0` -> `pop != 0`) | same — non-negative population. |
| `compute_demographic_signature` | 174 | ReplaceComparisonOperator_Gt_NotEq (`housing_total > 0` -> `!= 0`) | housing counts are non-negative. |

All 24 kills tamper-proven RED; ledger all-NORMAL; KILLED-sample re-verify single-worker 0 false-kills (#2732 certification).
