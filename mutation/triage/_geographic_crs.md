# Mutation triage — `siege_utilities/geo/_geographic_crs.py` (#2731)

Coordinate-range validation for APIs that consume lon/lat — `_check_coordinate`
/ `_validate_geographic` reject coordinates outside [-180,180] lon and [-90,90]
lat on both the shapely `.bounds` path and the GeoJSON coordinate walk
(including Feature / FeatureCollection unwrapping). A mutated limit, range
comparison, or loop-control silently ACCEPTS an out-of-range coordinate (bad
data reaches H3/S2) or REJECTS a valid one — a correctness defect. All such
survivors were killed.

- Covering set: full `--cov-context` ∪ grep-ref set (`test__geographic_crs`,
  `test_2015_geographic_crs_range_check`, `test_2407_point_coordinate_validation`,
  `test_1451_locale_h3_s2_crs`, `test_1473_s2_signed`, `test_1481_s2_antimeridian_cover`,
  `test_2017_grids_as_signed`, `test_grids`, `test_grids_engine_integration`,
  `test_h3_utils`, `test_s2_utils`, property/`test_grid_invariants`) ∪ new
  `tests/test_2731_geographic_crs_killers.py`.
- Annotation-`|` equivalents removed: 0.
- New kills (tamper-proven RED): the `~limit` lower-bound (`USub`→`Invert`
  accepting -180.5); per-bound limit literals (180/90) on the `.bounds` path,
  isolated with distinct-min/max LineStrings; per-axis GeoJSON leaf limits
  (180→179/90→91/89); empty-coordinate skip (`len==0`→`<0`/`==-1` IndexError)
  and its `continue`→`break` (abandoning a later bad coordinate).

**TRUE killable (full-covering-set, annotation-filtered, documented-equivalents
removed): killed 80 / survived 1 → 98.8%** (keyed
`siege_utilities/geo/_geographic_crs.py`). Above the 80% floor. No shipped
wrong-result defect.

## Triage totals

- **equivalent**: 6
- **needs-heavy-lane**: 0
- **tracked-killable**: 1

## Survivors

| function | line | operator | bucket | reason |
|---|---|---|---|---|
| `_validate_geographic` | 45 | ReplaceComparisonOperator_Eq_Is | equivalent | interned GeoJSON type literal — `is`≡`==` |
| `_validate_geographic` | 49 | ReplaceComparisonOperator_Eq_LtE | equivalent | `gtype` routing over the valid GeoJSON-type domain — `==`≡`<=` (same branch) |
| `_validate_geographic` | 49 | ReplaceComparisonOperator_Eq_Is | equivalent | interned GeoJSON type literal — `is`≡`==` |
| `_validate_geographic` | 55 | ReplaceComparisonOperator_Eq_LtE | equivalent | `len(coordinates)` is always ≥ 0, so `== 0`≡`<= 0` |
| `_validate_geographic` | 57 | NumberReplacer (`[0]`→`[-1]`) | equivalent | the isinstance-`Real` probe: for a `[lon, lat]` pair both ends are Real; for a nested list both ends are lists — same branch taken |
| `_geographic_geometries` | 68 | ReplaceComparisonOperator_Eq_Is | equivalent | `source_crs is crs` vs `==` only changes the reproject-skip optimization; an equal-but-not-identical CRS merely triggers an identity `to_crs` that returns the same coordinates |
| `_geographic_polygon` | 83 | ReplaceAndWithOr | tracked-killable | `hasattr(crs) and hasattr(geometry)` GeoPandas probe; `and`→`or` differs only for a contrived object carrying exactly one of the two attributes (no real GeoSeries/GeoDataFrame/bare-shape input does) — killable with a synthetic one-attr stub (deferred) |
