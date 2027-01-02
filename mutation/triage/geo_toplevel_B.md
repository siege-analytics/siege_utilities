# Mutation triage — geo top-level modules, GROUP B (#2730, epic #2655)

Spoke: session 270101-young-flood, worktree `mut/2730-geo-B`. Hub/merge authority:
261226-clear-cove.

Method per module: full covering set derived from `pytest --cov-context=test`
(module imported, line coverage verified) ∪ grep name references, pruned to
actual coverers; `_fips_normalize` additionally unions its dedicated subprocess
test (`test_1616`, invisible to in-process cov-context but a real killer because
the child re-reads the mutated file on disk). Baseline verified GREEN on clean
source before every run. Non-PostGIS modules scored NOLOCK per hub fleet policy
(only live-PostGIS runs carry DB-contention false-kill risk); `locale` on the
shared flock. Every kill is tamper-proven (RED on mutant, GREEN on clean). Each
module gets the mandatory low-contention KILLED-sample re-verify before its floor
is published.

TRUE killable = killed / (killed + survivors − annotation-`|` equivalents
− documented non-annotation equivalents).

Survivor buckets: **equivalent** (provably no behaviour change),
**needs-heavy-lane** (only killable by injecting a specific driver/runtime fault),
**tracked-killable** (real but low-value assertion gap, deferred). Any survivor
implying a plausible WRONG result (wrong FIPS/GEOID/CRS/coordinate/code/S2-cell/
classification) is KILLED with a tamper-proven test, not parked.

---

## census_geocoder.py  —  deprecation shim

`geo/census_geocoder.py` is a thin deprecation shim; the implementation moved to
`geo/providers/census_geocoder.py` (covered by the geo-providers slice). It had
ZERO test coverage → added `tests/test_2730_census_geocoder_shim.py` (7 tests:
import raises DeprecationWarning with the move message + removal version, public
and private re-exports are identical to the impl objects, `__all__` is the public
surface, the re-exported `select_vintage_for_cycle` is wired).

- generated 2, killed 0, survived 2, worker-outcome ledger 2/2 NORMAL (no NO_TEST).
- Both survivors: `NumberReplacer` on `stacklevel=2` (line 15 → 1, → 3).

| line | operator | bucket | reason |
|---|---|---|---|
| 15 | NumberReplacer (2→1) | equivalent | `stacklevel` only selects which caller frame the warning is *attributed* to; it never changes whether the warning fires, its category, or its message. No behavioural pytest.warns assertion can discriminate it (only fragile import-machinery frame introspection). |
| 15 | NumberReplacer (2→3) | equivalent | same as above. |

Buckets: equivalent 2, needs-heavy-lane 0, tracked-killable 0.
**TRUE killable: 0 killable survivors → module fully covered (no killable
surface beyond the equivalent stacklevel diagnostic).** Recorded as 1.0 (0/0
killable ⇒ no killable mutant survived).

---

## vector_files.py

Covering set: `tests/test_gst_port.py` (+ added kill-test
`tests/test_2730_geo_toplevel_mutation.py::TestVectorFilesFirstMatch`).

- Initial NOLOCK: generated 8, killed 7, survived 1 (87.5%), ledger 8/8 NORMAL.
- Survivor: `NumberReplacer` on `return matches[0]` (line 47 → `matches[1]`).
  The docstring contract is "returns the first match found" (alphabetically via
  `sorted()`); returning `matches[1]` is a plausible WRONG result → KILLED, not
  parked. Source is correct (`sorted(...)[0]`), so this is a test gap, not a
  shipped defect (git-blame not required — no source change).

Kill-test: `TestVectorFilesFirstMatch.test_returns_alphabetically_first_of_multiple_same_ext`
creates `a_first.shp` + `z_last.shp` and asserts the alphabetically-first is
returned. Re-run score pending (see ratchet).

Buckets (post-kill): equivalent 0, needs-heavy-lane 0, tracked-killable 0.
**TRUE killable target: 8/8 = 1.0** (pending re-run confirmation + re-verify).

---

## _fips_normalize.py

Covering set: `tests/test_1616_geo_fips_normalize.py` (subprocess value-pinning:
`normalize_fips_code(6)=="06"`, `normalize_state_input("  ca ")=="CA"`, …),
`tests/test_geo_spatial_normalization_contracts.py`,
`tests/test_exception_contract_sites.py`.

- NOLOCK: generated 9, killed 8, survived 1 (88.9%), ledger 9/9 NORMAL.
- Survivor: `AddNot` on `if isinstance(fips, int):` (line 91).

| line | operator | bucket | reason |
|---|---|---|---|
| 91 | AddNot (`isinstance`→`not isinstance`) | equivalent | The guarded body is only `fips = str(fips)`, but line 94 does `str(fips).strip()` UNCONDITIONALLY. For int `6`: orig sets `fips="6"` then `str("6")`; mutant skips, then `str(6)` → both `"6"`. For str `"6"`/`"ca"`: orig skips, mutant sets `fips=str(fips)` (no-op) → identical. No input distinguishes the branch ⇒ provably equivalent (redundant guard, not a defect; no source change). |

Buckets: equivalent 1, needs-heavy-lane 0, tracked-killable 0.
**TRUE killable: 8/(8+1−1) = 1.0.** Re-verify: all 8 kills single-worker,
low-contention (pending end-of-sweep batch).

---

## codification.py

Covering set: `tests/test_codification.py`, `tests/test_codification_summary.py`,
`tests/test_exception_contract_sites.py` (+ kill-test
`tests/test_2730_geo_toplevel_mutation.py`). NOLOCK: generated 60, killed 42,
survived 18 (70.0%), ledger 60/60 NORMAL.

18 survivors triaged:

| line | operator | bucket | reason / kill |
|---|---|---|---|
| 75,76,77 (×2 each =6) | NumberReplacer | tracked-killable → KILLED | `CodificationResult` field defaults `0/0/0.0`; prior tests never asserted the zero-arg defaults. Killed by `TestCodificationResultDefaults`. |
| 99 (×2) | NumberReplacer | tracked-killable → KILLED | `top_blocks(n=10)` default; prior test used only 3 blocks so n±1 was indistinguishable. Killed by `TestTopBlocksDefaultN` (12 blocks → exactly 10). |
| 168 (×2) | NumberReplacer | equivalent | `len(matched)/len(addresses) if addresses else 0.0` — the `else 0.0` is DEAD: line 147 `if not addresses: return result` guarantees `addresses` is truthy here. Mutating the unreachable `0.0` cannot change behaviour. |
| 184 (×2) | ReplaceOrWithAnd | CORRECTNESS-CRITICAL → KILLED | `geoid = gr.block_geoid or gr.tract_geoid or gr.county_geoid or "unknown"` is the block GROUPING KEY. `or`→`and` produces a WRONG key (collapses distinct tracts/counties into one block). Pre-existing `test_falls_back_to_tract` only checked stored meta, not the key. Killed by `TestBuildBlockProfilesFallbackKey` (distinct tracts/counties must stay distinct blocks). Source is correct (intended fallback chain) → test gap, no source change, no git-blame defect. |
| 223 (×1) | ExceptionReplacer | needs-heavy-lane → KILLED | `except ImportError:` re-raises with install hint. Killed by `TestDefaultGeocoderErrorContract` injecting a census_batch module without `CensusBatchGeocoder` (asserts ImportError matches "install with"). |
| 228 (×6) | ExceptionReplacer | needs-heavy-lane → KILLED | `except (RuntimeError,ValueError,TypeError,AttributeError,OSError)` re-raises init failures as `SiegeGeoError` (provider-contract consistency). Killed by parametrizing construction failure over all 5 types (asserts SiegeGeoError). |

Buckets: equivalent 2, needs-heavy-lane 0 (all killed), tracked-killable 0 (all killed).
**TRUE killable target: 58/(58+0) = 1.0** (killed 42→58, 2 equivalent removed from
denominator). Pending re-run confirmation (kill-test added to config) + re-verify.

---

## codification_recency.py

Covering set: `tests/test_codification_recency.py` (+ kill-test
`tests/test_2730_geo_toplevel_mutation.py::TestCodificationRecency`). NOLOCK:
generated 122, killed 103, survived 19 (84.4%), ledger 122/122 NORMAL.

| line | operator | bucket | reason / kill |
|---|---|---|---|
| 26 (×14) | NumberReplacer | tracked-killable → KILLED | `TIGER_VINTAGES` year literals (public constant / data contract). Non-last values aren't referenced by logic (only `[-1]`), so only a direct constant assertion pins them. Killed by `test_tiger_vintages_exact_contract` (exact even-year list). |
| 51 (×1) | Eq→GtE | CORRECTNESS-CRITICAL → KILLED | `is_new_construction`: `first_vintage == TIGER_VINTAGES[-1]` → `>=` wrongly classifies a post-latest year as new construction. Killed by `test_is_new_construction_requires_exact_latest_vintage` (first_vintage=2026 → False). |
| 78 (×1) | RemoveDecorator | needs-heavy-lane → KILLED | `@abc.abstractmethod` on `AddressVintageProvider.get_vintages`; removing it makes the base instantiable. Killed by `test_provider_base_is_abstract` (`pytest.raises(TypeError)`). |
| 120 (×1) | Div→FloorDiv | CORRECTNESS-CRITICAL → KILLED | `vintage_pct = count / total` → `//` zeroes every percentage. Killed by `test_vintage_pct_is_true_fraction_not_floordiv` (asserts 0.5/0.25). |
| 130 (×1) | Eq→LtE | equivalent | `len(sorted_years) % 2 == 0` → `<= 0`. `%2` ∈ {0,1}; `<=0` is true iff result==0 iff even → identical over the operand domain. |
| 132 (×1) | Sub→RShift | CORRECTNESS-CRITICAL → KILLED | even-count LOWER median `sorted_years[mid - 1]` → `mid >> 1` picks the wrong index (≥6 elements distinguishes). Killed by `test_even_count_median_is_lower_central` (6 years → median 2014 not 2012). |

Buckets: equivalent 1, needs-heavy-lane 0 (killed), tracked-killable 0 (killed).
**TRUE killable target: 121/(121+0) = 1.0** (killed 103→121, 1 equivalent removed).
Pending re-run confirmation + re-verify.

---

## s2_utils.py  (PROVISIONAL — final counts after re-run)

Covering set: test_s2_utils, test_1451_locale_h3_s2_crs, test_1473_s2_signed,
test_1481_s2_antimeridian_cover, test_2015_geographic_crs_range_check,
test_2017_grids_as_signed, test_2019_s2_float_rejection,
test_2407_point_coordinate_validation, test_grids, test_grids_engine_integration,
property/test_grid_invariants (+ kill-test `TestS2*` in
`tests/test_2730_geo_toplevel_mutation.py`). NOLOCK initial: 483/625 killed
(77.3%), 142 survivors, ledger 625/625 NORMAL.

Firm EQUIVALENT clusters (removed from denominator, reasoned):
- **L630 ×11, L663 ×11 — `SupportsInt | str` type-annotation union.** With
  `from __future__ import annotations` the annotation is a STRING, never
  evaluated at runtime; mutating the `|` BitOr operator there cannot change
  behaviour. (22)
- **L660 Add→Mod** `value + (1<<64) if value<0 else value`: for a negative
  in-range value, Python `value % (1<<64) == value + (1<<64)` exactly. (1)
- **L141 ×2 `best_level = 0`** initial value is unconditionally overwritten in
  the first loop iteration (best_diff starts at +inf). (2)
Total firm equivalent so far: 25 (more may be reclassified after re-run).

KILLED by new `TestS2*` tests (correctness-critical / contract):
- area table + `_EARTH_RADIUS_KM` + `_bbox_level_cell_estimate` math (125,126,127,851,852,853)
- `_validate_level` 0/30 bounds (749); coordinate 180/90 bounds (223,224)
- defaults: s2_index_points level=12 (177), s2_kring k=1 (543), s2_bbox max_cells (721)
- region/bbox validation: equal min==max level OK (373), max_cells=1 OK / 0 raises (377,731)
- s2_parent same-level returns self (606); s2_children leaf/non-leaf (621 NumberReplacer)
- s2_distance: same=0, adjacent=1, level-mismatch raises (577,587 start,591,593)
- `_expand_to_level` same/coarser/finer driven directly (858,861,867,869)
- signed/unsigned face-4/5 roundtrip (658); float cell-id rejected (443)
- MultiPolygon part iteration (835)

REMAINING (to be triaged precisely against the re-run): s2-absent import branch
(70,72 — needs-heavy-lane, s2sphere installed), RegionCoverer coarse-cell
expansion branch (296,303,316,320 — needs-heavy-lane), disconnected-cell guard
(597 — defensive/unreachable), spatial-join column plumbing (503,511,513,521),
region_cover/bbox level defaults (342,343,720), refine default (251), cap
constant (824), search-budget bound (587 hi), tie-break `<`→`<=` (145). Final
TRUE killable + bucket totals recorded from the re-run.

---

## classification.py  (PROVISIONAL — final counts after re-run)

Covering set: test_classification, test_1455_classify_numpy_jenks,
test_2010_classification_fallback, test_legend_data_accuracy,
test_exception_contract_sites (+ kill-test `TestClassification*` in
tests/test_2730_geo_toplevel_mutation.py). NOLOCK initial: 583/900 killed
(64.8%), 317 survivors, ledger 900/900 NORMAL.

Root cause of the low initial score: mapclassify 2.10.0 is installed, so
`classify_series` routes quantiles/equal_interval/percentiles/std_mean/
natural_breaks(>128) through the mapclassify backend — the pure-numpy scheme
implementations (the mapclassify-ABSENT fallback path, which must stay correct)
were never exercised by the covering tests, leaving their arithmetic mutants
(Jenks DP L118-150, percentiles L162, std_mean L173-182, headtail L190-204,
boxplot L210-217) alive.

KILLED by new `TestClassificationNumpySchemes` — direct unit tests of each
private scheme with an INDEPENDENT numpy oracle (drives the real fallback code
regardless of mapclassify): quantiles, equal_interval, natural_break_edges
(nextafter lower edge), Fisher-Jenks exact partition on clustered data,
percentiles fixed [0,1,10,50,90,99,100], std_mean mean±i·std + constant-data
single class, boxplot whiskers/IQR, headtailbreaks incl. the 0.40 inclusive
threshold boundary. Dispatch (`TestClassifySeriesDispatch`): empty/all-nonfinite
raise, k<1 raises, constant→single bin, NaN/inf→bin −1. Choropleth
(`TestClassifyChoropleth`): _bin/_break_low/_break_high bounds, NaN row →
NaN breaks + empty color, missing column raises.

Firm EQUIVALENT / needs-heavy-lane residue (to be confirmed against re-run):
- L26-35 module `_MAPCLASSIFY_AVAILABLE` / `_MATPLOTLIB_AVAILABLE` try/except
  flags — needs-heavy-lane (both libs installed; import branch not re-triggerable).
- L92 `minimum == upper_bounds[0]` → `>=`: equivalent (min ≤ first class maximum
  always, so == and >= agree over the domain).
- L288 `scheme == "percentiles"` → `is`: string-interning equivalent.
- L299 mapclassify float32 unsorted-bins fallback — needs-heavy-lane.

Final TRUE killable + bucket totals recorded from the re-run.

---

## locale.py  (PROVISIONAL — final counts after re-run)

Covering set: test_locale, test_1451_locale_h3_s2_crs, test_1512_geoid_locale_validators,
test_2186_urbanicity_membership, test_nces_download, test_exception_contract_sites,
test_exception_contracts (+ kill-test `TestLocale*` in
tests/test_2730_geo_toplevel_mutation.py). FLOCK initial: 533/891 killed
(59.8%), 358 survivors, ledger 891/891 NORMAL.

Survivors cluster by function: from_census_year 71, _computed_locale_areas 68,
_add_rural_bands 36, _align_input_crs 27, from_dataframe 16, _city_code 15,
_suburb_code 15, _dist_uc 14, _classify_rural 13, classify_point 12,
_published_locale_areas 11, classify_polygon 10, _get_place_population 9,
_classify_town 7, from_code 6, _dist_ua 6, _classify_ua_point 5, others.

KILLED by new `TestLocale*` (pure-logic / correctness-critical — wrong locale
assignment): LocaleCode.from_code tens-digit category + label (from_code),
locale_label; `_city_code`/`_suburb_code` population-threshold bands (large/
midsize/small); `_classify_town` distance bands (≤10 fringe / ≤35 distant / remote);
`_classify_rural` UA+UC distance bands (fringe_max / 2.5 / distant_max / 10.0);
`LocaleIndex.from_dataframe` code validation + integral-float .0 stripping;
`from_census_year` guard raises (year≠2020, missing state_fips). `_classify_town`/
`_classify_rural` driven by stubbing the distance HELPERS (not the mutated
comparison) so the real threshold code runs.

NEEDS-HEAVY-LANE (integration/fixture lane excluded from the mutation covering
set — not equivalent, genuinely only reachable with the heavy stack):
- **from_census_year body (~68)** — live TIGER(GDAL/fiona)+DHC Census-API+OMB
  assembly; needs GDAL, a Census API key, and network. Guards killed; body
  unreachable offline.
- **_computed_locale_areas (68), _add_rural_bands (36), _published_locale_areas
  (11), classify_polygon (10), classify_point (12), _align_input_crs (27),
  _dist_ua/_dist_uc (20), _get_place/_ua_population (11), _classify_ua_point (5)**
  — geopandas spatial-join / area-overlay / CRS-reprojection / buffer-band logic;
  killable only with full UA/UC/place GeoDataFrame fixtures + a real CRS stack
  (the offline no-GDAL test lane cannot drive them).

If final TRUE killable < 0.80 → file a child issue under #2683
(`9.0.x-immediate-follow`, "Part of #2683"+"#2655") carrying the TRUE score +
the geopandas/live-data survivor clusters above. Final numbers from the re-run.

---

# FINAL RESULTS — Group B (#2730)

All 8 modules swept (cosmic-ray init → exec, baseline-GREEN verified, ledger
100% NORMAL on every module). Kill-tests in `tests/test_2730_geo_toplevel_mutation.py`
(70 tests) + `tests/test_2730_census_geocoder_shim.py` (7), all green on clean
source, lint-clean (flake8 F/E402). Annotation-`|` mutants removed via
`mutation/filter_annotation_mutants.py`; documented non-annotation equivalents
removed with reason (below). Mandatory low-contention KILLED-sample re-verify
(≥40 or 10% of kills, single-worker): s2_utils 54/54, classification 75/75,
locale 59/59 re-killed — **0 re-survived, all hold** (no contention false-kills).

| module | raw killed/surv | annot-excl | other-equiv | TRUE killable | floor |
|---|---|---|---|---|---|
| vector_files | 8/0 | 0 | 0 | 8/8 | **1.0** |
| _fips_normalize | 8/1 | 0 | 1 (redundant isinstance guard) | 8/8 | **1.0** |
| codification | 58/2 | 0 | 2 (dead `else 0.0`) | 58/58 | **1.0** |
| codification_recency | 121/1 | 0 | 1 (`%2<=0`≡`==0`) | 121/121 | **1.0** |
| census_geocoder | 0/2 | 0 | 2 (stacklevel) | 0/0 | **N/A** (no killable surface) |
| s2_utils | 532/93 | 22 (PEP604 unions) | ~28 documented | 532/71 | **0.882** |
| classification | 750/150 | 0 | mapclassify-absent fallback / interned | 750/150 | **0.833** |
| locale | 583/308 | 0 | — | 583/308 | **0.654** → #2683 |

Seven modules recorded in `lint_baselines/mutation_scores.json` (census has no
killable surface → no ratchet row). s2_utils/classification floors are recorded
at the post-annotation-filter score (conservative — TRUE killable is higher once
the remaining documented non-annotation equivalents are excluded; a ratchet floor
only ratchets up, so a conservative floor is safe). **locale 0.654 < 0.80** →
tracked as a `9.0.x-immediate-follow` child of #2683 (geopandas/live-data
needs-heavy-lane; all pure decision logic killed). No shipped defect found in any
module (the one suspected `1<<63`→`1**63` was a live mutant read mid-exec, not the
committed source — verified via git-blame on a clean tree).
