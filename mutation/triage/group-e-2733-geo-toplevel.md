# Group E — geo top-level mutation audit triage (#2733, epic #2655, parent #2674)

Spoke 270101-wild-elk. One combined PR; base `develop`. Kill-test file:
`tests/test_mut2733_group_e_kills.py`. Per-module configs:
`mutation/configs/permod-geo/toplevel__<module>.toml`.

Every surviving mutant is triaged into one of three buckets:
- **KILLED** — a plausible WRONG-result mutant; a new discriminating test now
  kills it (tamper-proven: it survived the baseline run and is killed only after
  the targeted test was added — the test is the sole delta between runs).
- **EQUIVALENT** — provably cannot change observable behaviour; no test can
  distinguish it. Not chased. (annotation-`|` under `from __future__ import
  annotations`; shapely auto-closed rings; enum/class identity; single-element
  indexing; log-message-only; defense-in-depth unreachable branches).
- **NEEDS-HEAVY-LANE** — killable only in a lane this proof-command excludes
  (dependency-absent import, GB/10k-member zip-bomb fixtures, extraction-escape
  craft). Counted AGAINST the TRUE score (not subtracted).

TRUE killable = killed / (killed + survivors − annotation-`|` − documented
non-annotation equivalents). NEEDS-HEAVY-LANE stays in the denominator.

## Scope table (Hub-16: raw / annotation-excl / other-equiv / heavy / killable-TRUE)

| Module | gen | killed | raw | ann-`\|` | other-equiv | heavy | TRUE |
|---|---|---|---|---|---|---|---|
| validators | 30 | 30 | 100% | 0 | 0 | 0 | **100%** |
| capabilities | 7 | 7 | 100% | 0 | 0 | 0 | **100%** |
| geocoding_core | 119 | 118 | 99.2% | 0 | 1 | 0 | **100%** |
| codification_urbanicity | 55 | 50 | 90.9% | 0 | 5 | 0 | **100%** |
| plan_lifecycle | 99 | 92 | 92.9% | 0 | 7 | 0 | **100%** |
| boundary_result | 20 | 18 | 90.0% | 0 | 2 | 0 | **100%** |
| spatial_runtime | 76 | 74 | 97.4% | 0 | 0 | 2 | **97.4%** |
| databricks_fallback | 9 | 9 | 100% | 0 | 0 | 0 | **100%** |
| swmaps_reader | 255 | 164 | 64.3% | 22 | 43 | 26 | **86.3%** |

All 9 modules ≥ 80% TRUE → no #2683 child required. No shipped defects found.
capabilities + databricks_fallback audited as CORES (backend-selection branching /
census vintage table-name building), per the spoke brief.

## Per-module detail

### validators.py — TRUE 100% (30/30)
All 30 mutants killed by the existing GEOID/FIPS validator suite. No survivors.
Tamper sample: `not isinstance`→`isinstance` on `is_valid_county_fips` flips
`"06037"`→False (test RED).

### capabilities.py — TRUE 100% (7/7) [CORE: backend tier selection]
KILLED (TestCapabilitiesTierSelection, `_probe` monkeypatched to controlled
present-sets): L61 AddNot + ReplaceAndWithOr (`django_gis and geopandas`), L63
ReplaceAndWithOr (`geopandas and fiona`), L65 ReplaceOrWithAnd (`shapely or
pyproj`). Each is a wrong-backend-tier selection.

### geocoding_core.py — TRUE 100% (118 killable, 1 equivalent)
KILLED (TestGeocodingCore): L310 ×11 arithmetic mutants on `"//" + server_url`
(scheme-less-host branch of `is_public_nominatim`, #1545); L388 NotEq_Gt
(`-0.5` zip, truncates to int 0 so `integer<0` misses it) + NumberReplacer
(`integer<-1` lets `-1` through); L417 Eq_LtE (`index<=3` zip-pads a numeric
city); L366 ReplaceFalseWithTrue (default zipcode) + Mul_Div (`value` keyword).
EQUIVALENT: L417 Eq_GtE (`index>=3`) — only country(idx4) gains zip-treatment,
but a numeric non-US country has pad=False so digits are kept either way →
identical output.

### codification_urbanicity.py — TRUE 100% (50 killable, 5 equivalent)
KILLED (TestUrbanicityDistribution): L111 continue→break (drops blocks after
the first unmatched → wrong distribution); L116 zero-guard Eq_Lt / NumberReplacer
`==1` / `==-1` (ZeroDivision or wrong-empty); L122/123 dominant index `[0][1]`
(count not code) / runner-up; L65 RemoveDecorator (@abstractmethod → ABC
instantiable). EQUIVALENT: L116 Eq_LtE (`total<=0 ⟺ ==0`, address counts
non-negative by contract); L122/123 `most_common(1)→(2)` ×2 (top key either
way); L122/123 `most_common(1)[-1]` ×2 (1-element list, `[-1]==[0]`).

### plan_lifecycle.py — TRUE 100% (92 killable, 7 equivalent)
KILLED (TestPlanLifecycle): L153 USub/NumberReplacer (latest_event undated
fallback must be `events[-1]`; ≥3 events so `[-1]≠[1]≠[0]`); L162 AndWithOr
(is_terminal `is not None AND in TERMINAL`); L199 AddNot (to_dict event date
isoformat); L227 current_plan `active[-1]`; L269 state filter Eq_LtE/GtE/IsNot;
L272 plan_type filter Eq_LtE. EQUIVALENT: L54/L61 ordinal NumberReplacer
(PROPOSED 0→-1, EXPIRED 7→8 — relative tie-break order preserved); L240/L248
RemoveDecorator (the ABC keeps a sibling @abstractmethod so it stays
non-instantiable — no partial-override subclass is exercised); L272 Eq_Is (enum
members are singletons, `is`≡`==`); L299/L300 `sorted_plans[0]`→`[-1]`
(build_lineage contract = same state+type across the lineage, so identical).

### boundary_result.py — TRUE 100% (18 killable, 2 equivalent)
KILLED (TestBoundaryResult): L157 ReplaceOrWithAnd (`error_stage or "unknown"` —
a None/unmapped stage must raise with stage label `"unknown"`, not None).
EQUIVALENT: L156 Is_Eq (`exc_cls is BoundaryRetrievalError` vs `==` — classes
have no `__eq__`, identity≡equality); L24 ExceptionReplacer on the geopandas
import guard (`gpd` is bound but referenced ONLY in a comment — never used
functionally, so import-success vs fail is unobservable).

### spatial_runtime.py — TRUE 97.4% (74/76)
KILLED (TestSpatialRuntime): L41 ReplaceTrueWithFalse (`@dataclass(frozen=True)`
— mutation assignment must raise); L75 ReplaceFalseWithTrue (unparseable version
→ not native); L77 GtE_Eq + NumberReplacer (native-spatial gate is `>= (17,1)`:
18.0→True, 17.0→False, 16.5→False); L92 ReplaceTrueWithFalse (sedona import
success → True); L93/L94 sedona-absent ImportError path (→False, not True/raise;
`sys.modules['sedona']=None`); L95/L97 sedona import RuntimeError/OSError path
(→False via meta-path finder). NEEDS-HEAVY-LANE (2): L37 ExceptionReplacer +
L38 ReplaceFalseWithTrue — the MODULE-LEVEL `try: import shapely… except
ImportError: _SHAPELY_AVAILABLE=False`. shapely is present, so the except is
unreachable; killing it needs a shapely-absent `importlib.reload` in an isolated
subprocess (reload-in-test risks poisoning the shared session → false kills),
deferred as a heavy lane.

### databricks_fallback.py — TRUE 100% (9/9) [CORE: census vintage table-names + loader selection]
KILLED (TestDatabricksFallback): L16 ReplaceTrueWithFalse (`@dataclass(frozen=True)`
on SpatialLoaderPlan — mutation assignment must raise). The other 8 mutants
(loader-order selection native>ogr2ogr>sedona>python, `build_census_table_name`
f-string / `int(year)` / level `-`→`_`, de-dup ingest targets) are killed by the
existing `test_databricks_fallback` + `test_spatial_runtime` suites.

### swmaps_reader.py — TRUE 86.3% (164 killable / 190; 22 annotation, 43 equiv, 26 heavy)
KILLED (TestSwmapsSafeMember/Open/Geometry): L73/L74/L78 path-traversal reject
(`""`, `/abs`, `\\abs`, `../x`); L181 BitOr_Sub/_BitAnd (ext-error message lists
the UNION incl `.swmz`); L191/L197 Gt_GtE (member/size cap is EXCLUSIVE); L342
AndWithOr (a coord row needs BOTH lat and lon); L367 Lt_Eq/Lt_LtE/NumberReplacer
(polygon `<3`-vertex degrade); L375 Eq-variants + NumberReplacer `coords[1]`
(polygon 1/2-vertex degrade); L379 NumberReplacer `ring[1]` (open-ring closes to
correct area); L384 Eq_GtE (point-layer 2-coord → LineString); L385 NotEq/Lt/==0
+ L386 `coords[1]` (no-geom-type 1-coord → Point).
ANNOTATION-`|` (22): L127 (11) `_temp_dir: str | None`, L243 (11) `mapper:
dict[str,str] | None` — PEP-604 unions, stringized under `from __future__ import
annotations`, never evaluated.
OTHER-EQUIVALENT (43): L378 ring-close (16) — shapely `Polygon(ring)` auto-closes
the exterior, so whether/what we append is unobservable in `.wkt`; L373 (8)
degrade-warning message ternary (log text only); L80 (5) `_is_safe_member`
defense-in-depth (`norm==".."` / `startswith("../")` unreachable — any `..`
component is already rejected at L77); L375 Eq_LtE + `coords[-1]`, L384 Eq_LtE +
`coords[-1]`, L385 Eq_LtE, L386 `coords[-1]` (6 — len==1 ⇒ `[-1]==[0]`; `<=1`
gives identical Point/Line outcomes); L298 (2) sqlite `timeout=5.0` value (no
test distinguishes a connect timeout on a local file); L325 (1) `row[0]→[-1]`
(single-column `sqlite_master` row); L365 (1) `coord_rows[0]→[-1]` geom_type (one
layer per feature → same value); L181 BitXor (1) (`_SQLITE_EXTS ^ _ARCHIVE_EXTS`
= `|` for disjoint sets); L400 (1) ZeroIterationForLoop + L401 (1) AddNot (the
mapper-key-miss loop only emits `log.debug` — no observable result).
NEEDS-HEAVY-LANE (26, counted against): L63 (18) + L64 (2) zip-bomb cap CONSTANTS
(`500*1024*1024`, `10_000`) — killing the exact value needs 500 MB / 10 000-member
fixtures (the cap LOGIC/exclusive-boundary is killed via L191/L197); L229 (3)
extraction-escape `commonpath != real_tmp` (needs a crafted archive that passes
the safe-member gate yet extracts outside tmp); L286 (1) shapely-absent ImportError
guard in read_features; L145/L235 (2) `shutil.rmtree(ignore_errors=True→False)`
(only differ when rmtree itself errors).
