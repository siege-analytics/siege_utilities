# Mutation triage — `siege_utilities/geo/h3_utils.py` (#2732, part of #2655)

H3 hexagonal spatial-index utilities (geo-lite fallback). A wrong cell, wrong
resolution, or dropped coordinate check silently mislocates points — the
correctness class the audit must kill. h3>=4 is installed, so the v4 path is
exercised; the v3-fallback branches run in a separate (heavy) lane.

## Triage totals (TRUE killable, full-covering-set, annotation-filtered)

- generated: **214** (annotation-`|` excluded: 0)
- raw: killed 179 / survived 35 → 83.6%
- **TRUE killable (30 provable equivalents excluded): killed 179 / survived 5 → 97.3%** (keyed `siege_utilities/geo/h3_utils.py`)
- buckets: killed-correctness-critical **42** (this PR) + 137 (pre-existing covering set) · equivalent **30** · needs-heavy-lane **3** · tracked-killable **2**

## Killed this PR — `tests/test_2732_h3_utils_mutation_kills.py` (tamper-proven RED)

| cluster | lines | what a survivor would have shipped |
|---|---|---|
| resolution bounds (valid-boundary accept) | 110, 163 | `< 0`→`<= 0` / `> 15`→`>= 15` wrongly reject a valid res 0 / 15 |
| default resolution = 8 | 90, 137 | wrong default hex granularity |
| lon/lat coordinate validation ±180/±90 | 123, 124 | out-of-range or transposed coordinate passed to the backend, mislocated |
| Polygon/MultiPolygon dispatch + unsupported guard | 172, 174, 181 | MultiPolygon under-covered; unsupported type not rejected |
| `_polyfill_single` outer/holes/(lat,lng) | 207, 208, 211 | wrong ring used, holes not subtracted, lat/lng swapped |
| `h3_spatial_join` geometry-exclusion / empty-shape / index | 281, 296, 300, 311 | a data column sorting before "geometry" dropped; leftover `_h3_index`/`index` columns |
| `h3_resolution_for_area` selection sweep | area table (res 6-8) | a constant perturbation that shifts a selected resolution |

## Survivors excluded from TRUE (provable equivalents, 30)

| lines | operator(s) | reason |
|---|---|---|
| 32 | AddNot | `if _H3_V4:` guards only a debug-log line; both branches log, no behaviour change |
| 67-73 | NumberReplacer (14) | `_H3_RESOLUTION_AREA_KM2` constants res 0-6 are ≥5.16 km²; a ±1 perturbation shifts `log10(area)` by <1e-3, far less than the ~0.85 log-gap between tiers, so no target's nearest-neighbour resolution changes. The table is documented "intentionally rough — within an order of magnitude". (res 7/8 constants, where ±1 *is* significant, are killed by the selection sweep.) |
| 163 | NumberReplacer (2), ReplaceOrWithAnd | the explicit 0..15 guard is defence-in-depth; h3's `polygon_to_cells` raises `H3ResDomainError` (a `ValueError`) for the same out-of-range resolutions, so mutating the guard bound to an already-rejected value still raises `ValueError` |
| 172, 174 | Eq_Is, Eq_GtE, Eq_LtE (4) | string-comparison operator variants that coincide with `==` for the actual geom-type values ("Polygon"/"MultiPolygon") |
| 208 | Gt_GtE, Gt_NotEq, NumberReplacer | `len(coordinates) > 1` → `>= 1`/`!= 1`/`> 0` all yield `holes=[]` for a ring-only polygon (where `[1:]` is already empty) and the same holes otherwise |
| 281, 296 | NotEq_IsNot | `col != "geometry"` → `col is not "geometry"`; the interned "geometry" column name makes identity coincide with inequality |
| 424 | NumberReplacer (2) | `best_res = 0` initial value is overwritten on the first loop iteration (`best_diff` starts at `inf`) |
| 429 | Lt_LtE | `diff < best_diff` → `<=` only differs on an exact log-space tie, which no distinct-area target produces |

## Survivors kept in TRUE denominator (5)

| lines | operator | bucket | reason |
|---|---|---|---|
| 39 | ReplaceFalseWithTrue (`_H3_V4 = False`) | needs-heavy-lane | only reached when h3 is absent; requires an h3-uninstalled lane |
| 217 | ReplaceTrueWithFalse (`geo_json_conforming=True`) | needs-heavy-lane | h3-v3 `polyfill` branch; requires an h3-v3 lane |
| 334 | ReplaceFalseWithTrue (`geo_json=False`) | needs-heavy-lane | h3-v3 `h3_to_geo_boundary` branch |
| 225 | NumberReplacer (2) | tracked-killable | `h3_spatial_join` default resolution; a different default changes approximation granularity but not interior-point results, so no non-brittle discriminating test (deferred) |

Ledger: worker_outcome 100% NORMAL (214/214) — no timeout/contention artifacts; every KILLED is a genuine test failure.
