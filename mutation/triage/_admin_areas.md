# Mutation triage — `siege_utilities/geo/_admin_areas.py` (#2731)

Pure constants module: `ADMIN_LEVEL_AVG_AREA_KM2` (per-admin-level average areas)
and `ADMIN_LEVEL_ALIASES` (string aliases). Only the area numbers are mutable by
cosmic-ray (`NumberReplacer`); the alias strings are untouched. These constants
drive H3/S2 resolution selection via `h3_resolution_for_admin_level` /
`s2_level_for_admin_level` (in h3_utils / s2_utils), so they are covered
*through their consumers*.

- Covering set: `tests/test_2731_admin_areas_resolution.py` (new, pins the
  admin-level→resolution contract) ∪ `tests/test_h3_utils.py` ∪ `tests/test_s2_utils.py`.
- Annotation-`|` equivalents removed: 0.

The surviving `NumberReplacer` mutants are `n±1` on each area value. An empirical
sweep (h3_resolution_for_area / s2_level_for_area at `v`, `v+1`, `v-1`) shows the
area→resolution mapping is log-space coarse: for state (196 600), county (3 000),
zcta (110) and tract (5) km², a ±1 km² change does **not** cross a resolution
bucket — the output resolution is identical — so those mutants are genuinely
equivalent. The one exception, **block_group 1.0 → 2.0, shifts the H3 resolution
8 → 7** (a real observable change that no test asserted) — tracked-killable, now
killed.

## Triage totals

- **killed (correctness)**: 4
- **equivalent-with-reason**: 8
- **tracked-killable / needs-heavy-lane**: 0

## Survivors by function

| function | line | operator | bucket | reason |
|---|---|---|---|---|
| `<module>` (block_group 1.0) | 19 | NumberReplacer →2.0 | killed | shifts H3 resolution 8→7; killed by `test_admin_level_resolution_contract[block_group-8-13]` + `test_block_group_distinct_from_coarser_and_finer_levels` (tamper-proven RED). block_group→0.0 and block (0.04) mutants raise ValueError / cross buckets → also killed. |
| `<module>` (state 196 600) | 15 | NumberReplacer ±1 | equivalent-with-reason | ±1 km² does not cross the log-space H3/S2 resolution bucket (empirically output-identical); removed from killable denominator. |
| `<module>` (county 3 000) | 16 | NumberReplacer ±1 | equivalent-with-reason | as above. |
| `<module>` (zcta 110) | 17 | NumberReplacer ±1 | equivalent-with-reason | as above. |
| `<module>` (tract 5) | 18 | NumberReplacer ±1 | equivalent-with-reason | as above. |

(Each of lines 15–18 carries two NumberReplacer mutants, +1 and −1 — 8 equivalents total.)

**TRUE killable (full-covering-set, annotation-filtered, documented-equivalents removed): killed 4 / survived 0 → 100.0%** (keyed `siege_utilities/geo/_admin_areas.py`). No shipped wrong-result defect; the coarse-midpoint docstring explicitly permits ±1 tuning.
