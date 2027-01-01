# Mutation triage — `siege_utilities/geo/_acs_moe.py` (#2732, part of #2655)

`usable_moe` is the single shared rule for which ACS margin-of-error values are
usable (the crosswalk processor combines MOEs; the time-series builder reports
them). A wrong answer here is a wrong statistical bound everywhere downstream —
exactly the correctness-critical class the audit must tamper-kill.

## Triage totals (TRUE killable, full-covering-set, annotation-filtered)

- generated: **7** (annotation-`|` excluded: 0)
- **TRUE killable: killed 7 / survived 0 → 100.0%** (keyed module `siege_utilities/geo/_acs_moe.py`)
- buckets: killed-correctness-critical **1** · equivalent **0** · needs-heavy-lane/test-debt **0**

## Survivor killed (correctness-critical)

| function | line | operator | bucket | resolution |
|---|---|---|---|---|
| `usable_moe` | 25 | NumberReplacer (`0` → `-1` in `moe < 0`) | killed-correctness-critical | `moe < -1` leaves a negative margin in the (-1, 0) band unmasked; a margin of error is never negative. Killed by `test_2732_acs_moe_mutation_kills.py` pinning the sign boundary (0 kept; -0.5, -1.0, and the Census jam values masked to NaN). Tamper-proven: the `< -1` mutant turns 3 assertions RED. |

The sibling `NumberReplacer` (`0` → `1`) and all five relational-operator
mutants on line 25 were already killed by the existing `test_1477` 0.5/0.6
cases; the kill-test closes the one remaining variant. No surviving mutant
implies a shipped wrong result.
