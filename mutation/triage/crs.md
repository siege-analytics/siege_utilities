# Mutation triage — `siege_utilities/geo/crs.py` (#2732, part of #2655)

Configurable default CRS, geometry-level CRS detection, axis-order-aware
reprojection, and the meters→decimal-degrees conversion. The conversion and its
pole/hemisphere clamps are coordinate math — a wrong clamp or sign is a
mis-scaled/mislocated result. Covering set = direct `geo.crs` importers plus the
live-PostGIS `test_1627_geodjango_crs.py` (so `reproject_to_epsg` is covered);
this module runs on the shared score **flock** (live PostGIS), contention-free.

## Triage totals (TRUE killable, full-covering-set, annotation-filtered)

- generated: **174** (annotation-`|` excluded: 22)
- raw: killed 159 / survived 15 → 91.4%
- **TRUE killable (12 provable equivalents excluded): killed 159 / survived 3 → 98.1%** (keyed `siege_utilities/geo/crs.py`)
- buckets: killed-correctness-critical **26** (this PR) + 133 (pre-existing) · equivalent **12** · needs-heavy-lane **2** · tracked-killable **1**

## Killed this PR — `tests/test_2732_crs_mutation_kills.py` (tamper-proven RED)

| cluster | lines | what a survivor would have shipped |
|---|---|---|
| `distance_to_decimal_degrees` latitude bounds | 321 | out-of-range latitude accepted |
| conversion value (`111320 * cos(lat)`) | 324, 332 | wrong meters→degrees scale |
| pole behaviour (0 / +dist / −dist) | 329, 331 | a negative distance at the pole returning 0 or +180 instead of −180; sub-meter positive flipped to −180 |
| hemisphere clamps ±180 (incl. just-inside 179.5) | 335, 337 | a 179.5° span wrongly clamped to 180; an over-180 span not clamped |
| `detect_crs` present-CRS guard | 175 | a GeoDataFrame's real CRS skipped |
| `reproject_geom` default target | 216 (partial) | default dst ≠ 4326 for far mutations |

## Survivors excluded from TRUE (provable equivalents, 12)

| lines | operator(s) | reason |
|---|---|---|
| 113, 139 | NotEq_IsNot (`gdf.crs != target_crs` → `is not`) | different CRS objects make `is not` always True, so it always calls `to_crs(target)`; reprojecting to the CRS it is already in returns equivalent data — the only difference is skipping a no-op optimisation, not the result |
| 193 | AddNot (`if hasattr(geom_or_ds, "geom_type")`) | both branches fall through to `return None` for a bare geometry — no behaviour change |
| 290 | Eq_Is, Eq_GtE (`if src == dst: return geom`) | a no-op short-circuit; `is`/`>=` skip it and reproject src→src, returning the same geometry |
| 325 | Lt_LtE, Lt_Eq, NumberReplacer (4) | pole-detection threshold `abs(mpd) < 1e-10`: for any input, the non-pole branch divides by a tiny `mpd` and clamps to ±180, giving the **same** result as the pole branch — the threshold can't change the output |
| 331 | Gt_GtE (`distance_meters > 0` → `>= 0`) | `distance == 0` is already returned on line 329, so `> 0` and `>= 0` coincide on the reachable domain |
| 335 | Gt_GtE (`degrees > 180.0` → `>= 180.0`) | at exactly 180 the unclamped value is already 180.0, so clamping or not yields 180.0 |
| 337 | Lt_LtE (`degrees < -180.0` → `<= -180.0`) | symmetric: at exactly −180 the value is −180.0 either way |

## Survivors kept in TRUE denominator (3)

| lines | operator | bucket | reason |
|---|---|---|---|
| 269 | ExceptionReplacer (`except ImportError` for pyproj) | needs-heavy-lane | requires a pyproj-uninstalled lane |
| 277 | ExceptionReplacer (`except ImportError` for shapely) | needs-heavy-lane | requires a shapely-uninstalled lane |
| 216 | NumberReplacer (`dst_crs: Any = 4326`) | tracked-killable | near-neighbour EPSG variants (4325/4327) are geographically ~identical to WGS84, so only a sub-meter-sensitive assertion could discriminate (brittle; deferred) |

Ledger: worker_outcome 100% NORMAL (174/174), flock-serialized (PostGIS-contention-free); every KILLED is a genuine test failure.
