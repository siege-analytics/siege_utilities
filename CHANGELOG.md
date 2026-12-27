# Changelog

All notable changes to siege_utilities will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- The root `conftest.py` PostGIS routing guard now classifies two more shapes of
  unmarked live-DB test so they cannot silently run in the wrong lane (#1680,
  follow-up to #1652): (B) a test whose fixture closure includes a *project*
  fixture that requests `django_db_blocker` (pytest-django's own fixtures are
  excluded by module), and (C) a `django.test.TransactionTestCase` subclass
  (which includes `TestCase`). A new `local_db` marker exempts deliberate
  non-PostGIS DB tests (in-memory SQLite); `tests/test_population_service_resilience.py`
  and `tests/test_1630_loader_query_counts.py` carry it. A `pytester`-based
  self-test (`tests/test_postgis_marker_guard.py`) pins shapes A/B/C and the
  `local_db` exemption.

- CI now has a `pandas floor (2.0.x)` lane that installs the declared
  dependency lower bounds (`pandas>=2.0.0` / `numpy>=1.24.0` and the
  reporting/survey numeric stack, via `uv --resolution lowest-direct`) and runs
  the core, reporting and survey test selections against them, so behaviour
  that differs at the supported floor is actually exercised. The lane is
  advisory (not a required check) and keeps future dependency floors honest
  (#1958).
- CI now has a `msal floor (1.27.x)` lane that pins msal to its declared floor
  and runs the Dynamics/CRM test selection against it, including a runtime guard
  in `tests/test_1449_msal_extra.py` that asserts the *installed* msal exposes
  the APIs `DynamicsConnector` uses (notably `remove_tokens_for_client`, which
  first ships in msal 1.27.0). The previous packaging test only checked the
  declaration, so a regression needing a newer msal would not have been caught.
  The lane is advisory (not a required check) (#2031, follow-up to #1449).

- `SECURITY.md` with a private vulnerability-disclosure policy (GitHub private
  advisories plus an email contact) and a supported-version policy, for a
  package that ships credential-handling and SQL-building code (#2438).

- Public API categorization batch 8 (#1176): 13 configuration and
  profile-management symbols are now declared canonical in
  `siege_utilities.__all__` — `ClientProfile`, `UserProfile`,
  `UserConfigManager`, `load_user_profile`, `save_user_profile`,
  `get_user_config`, `get_download_directory`, `create_database_config`,
  `create_spark_session_with_databases`, `verify_connection_profile`,
  `normalize_state_identifier`, `create_default_profiles` and
  `get_default_profile_location`. These were already importable lazily; this
  completes the configuration surface batch 4 deferred (the pydantic-backed
  enhanced-config/user-profile aliases and the connection-verification helper).
  Per-symbol decisions are recorded in `scripts/public_api_overrides.toml`;
  `SiegeConfig` is intentionally held out as a future/nascent type (ADR 0004).
  Promotion is public-API-contract-neutral — the lazy symbols were already in
  the generated contract via `dir()`.

### Changed

- PyPI metadata now declares `Development Status :: 5 - Production/Stable`
  (was `4 - Beta`) to match the project's business-critical posture at the
  9.0.0 cut (#2438).
- The unified grid API now reaches the signed (int64) S2 cell-ID form:
  `grids.index_points`, `grids.index_polygon` and the engine
  `DataFrameEngine.index_points` accept `as_signed=True` and thread it to the
  S2 helpers (two's-complement int64 IDs for a signed `BIGINT` / Arrow `int64`
  store). For grids with no signed form (H3) `as_signed=True` is rejected with
  a clear message instead of a generic `unexpected keyword argument`
  (#2017, follow-up to #1473/#1802).

### Deprecated

### Removed

### Fixed

- The `political` SQL schema now enforces the same single-PRESIDENT rule as the
  GeoDjango `Seat` model (#1910, follow-up to #1623 / #1755). The Django
  `seat_president_singleton` constraint (`0020_seat_uniqueness`) admits exactly
  one PRESIDENT seat whatever its other fields, but the SQL `uq_seats_natural_key`
  (V0002) keyed on `(office_code, COALESCE(state_code, ''), district_label,
  COALESCE(senate_class, -1))`, so under the SQL schema alone several PRESIDENT
  rows could coexist when they differed by `district_label` or `senate_class`.
  New migration `V0005__president_singleton_uniqueness.sql` adds the matching
  partial unique index `uq_seats_president_singleton` (keyed WHERE
  `office_code = 'PRESIDENT'`), so the ORM and the SQL schema now agree. The
  index can fail to build on a table that already holds more than one PRESIDENT
  row — reconcile duplicates first, the same precondition the Django precheck
  reports on. This change is PRESIDENT-only; the `senate_class` identity
  semantics are unchanged.

- Reverse `place_history` lineage (#2016, follow-up to #1434/#1772):
  - `place_history()` now accepts and forwards `min_weight`, so reverse pruning
    is reachable from the public entry point (it prunes branches whose
    cumulative reverse share falls below the threshold when shares are present)
    (item 2).
  - A genuinely 1:1 IDENTICAL reverse step (forward weight 1.0) with no explicit
    reverse share now publishes its trivial share of 1.0 in `terminal_weights`
    instead of leaving it empty; a fractional record defaulted to IDENTICAL is
    not treated as identical, so the missing-share-omits-totals contract is
    preserved (item 3).
  - A degenerate crosswalk record (nan/inf/zero/negative weight) is still
    dropped, but now logs a warning naming the source/target GEOIDs, the years
    and the weight, instead of being skipped silently (item 4).
  - `LineageStep` now carries an additive optional `reverse_share: Optional[float]`
    field, resolving the dual meaning of `weight` on reverse steps: it is set to
    the target's known reverse share (the provider's `reverse_weight`, or 1.0 for
    a genuine 1:1 IDENTICAL step) and left `None` on forward steps and on reverse
    steps that fall back to the ancestor's forward allocation. `weight` is
    unchanged, so callers that only read `weight` are unaffected (item 1).
- Test isolation: ten test modules no longer fake the process-wide shared
  `time.sleep` (via a dotted `"<module>.time.sleep"` / bare `"time.sleep"` /
  object-form patch target). Each now replaces only the module's own `time`
  binding, so a test can no longer stop unrelated threads from waiting or
  record their sleeps (#1906). `download_file_with_retry` imported `time`
  inside the function, so `import time` was hoisted to module level to make the
  wait patchable without touching the shared module. A new guard
  (`tests/test_1917_no_shared_time_sleep_patch.py`) fails on any new such
  patch target (#1917).
- `survey.crosstab._weighted_counts` no longer passes `include_groups=False`
  to `DataFrameGroupBy.apply` — that keyword only exists on pandas >= 2.2 and
  raised `TypeError` on the declared floor `pandas>=2.0.0`. The grouping column
  is now excluded by selecting the needed columns before `apply`, which is
  equivalent on all supported pandas versions (#1958).
- With no home directory, a cache creating the shared
  `<tempdir>/siege_utilities-<uid>` fallback root first (under umask 002) could
  leave it group-writable and make `UserConfigManager` refuse to start. Cache
  and path defaults now create that root through
  `config._home._ensure_cache_directory`, which makes it `0o700` and validates
  it the same way the config manager does, so the outcome no longer depends on
  which subsystem runs first. Seven modules
  (`economic/irs/soi`, `economic/bls/qcew`, `education/nces/files`,
  `geo/temporal/store`, `geo/providers/nlrb_cache`,
  `geo/crosswalk/crosswalk_client`) and the `UserProfile`/`User`
  download-directory default no longer call `Path.home()` at import time, so
  they import and construct without a home (#2022, follow-up to #1448/#1800).

### Security

- Caller-supplied directory/file creators in `cache.ensure_sample_dataset`,
  `admin.profile_manager` (`create_default_profiles`, `migrate_profiles`) and
  `git.branch_analyzer.generate_branch_report` now route through the files
  choke point (`ensure_directory_exists` / `reject_unsafe_new_file_path`), so a
  control-character or otherwise unsafe new path component is refused instead of
  created — draining the #1763 creator-guard allowlist for the non-GDAL modules
  (#2513). The remaining internally-derived/tempfile/`atomic_write_path`
  creators in those modules were re-justified in the allowlist; the GDAL-heavy
  geo/reporting creators remain tracked on #2513 for a GDAL-capable pass.
- The no-home fallback root and cache directories under it are now created and
  validated as private (`0o700`, owned by this uid, not group/other-writable,
  not a symlink, not under a non-sticky world-writable parent) via the shared
  `config._home._create_private_directory`, so on a host with a shared temp
  directory another local user can no longer pre-create the predictable path to
  read or replace this user's caches (#2022).

- Extended the secret-name floor (`core._sensitivity`) to classify a tight set
  of clearly-secret value names it previously missed, closing #2011 item 4:
  `passcode`, `mnemonic`, `otp`, `totp`, `hotp`, `cvv`, `cvc` (whole tokens),
  and the adjacent pairs `seed_phrase`, `recovery_phrase`, `recovery_code`,
  `backup_code`. These are matched as whole tokens / ordered pairs — bare
  `seed`/`code`/`recovery`/`backup` and ordinary neighbours (`options`,
  `opts`, `output`) still survive, and every existing locked exclusion
  (`code`/`key` alone, `public_key`, `username`, `email`, …) is unchanged.
  Config export and URL/query redaction now mask these fields. (#2011)

## [9.0.0] - 2026-12-28

### BREAKING

- **Coordinate-vocabulary standardization (BREAKING).** Coordinate columns are
  now canonical `lat`/`lon` library-wide (#2596), matching
  `geocoding.get_coordinates` (which returns `(lat, lon)`), the `GeocodingResult`
  fields, and `BatchGeocodingResult.to_dataframe`. This is the single unified
  migration section for the coordinate-vocabulary sweep. A coordinate-vocab
  drift-guard (`scripts/check_coordinate_vocab.py`) now fails CI if any emitter
  ships a non-canonical coordinate column name.
  **Renamed output columns — migration map:**
  - `geo.geocode_results_to_dataframe(...)` (a.k.a.
    `geo.providers.census_geocoder.geocode_results_to_dataframe`): the output
    DataFrame columns `latitude`/`longitude` → **`lat`/`lon`**. Migration:
    read `df["lat"]` / `df["lon"]` (and update any `df[["latitude","longitude"]]`
    selections).
  - NCES school-location downloads (`geo.providers.nces_download`,
    `SCHOOL_LOCATION_COLUMNS`): the emitted `latitude`/`longitude` columns →
    **`lat`/`lon`**.
  - `reference.sample_data` synthetic generators: emit `lat`/`lon` (were
    `latitude`/`longitude`); the companion GeoDataFrame builder now **requires**
    input columns `lat`/`lon` (was `latitude`/`longitude`).
  **Reader parameters (#2620).** The reporting-map reader *parameters* are now
  canonical `lat_col`/`lon_col` too, matching `DataFrameEngine.load_points`
  (`lat_col="lat"`). A param-coherence signature test
  (`tests/test_2620_coordinate_param_coherence.py`) now fails if a divergent
  coordinate parameter name/default reappears. **Renamed parameters — migration map:**
  - `reporting.engines.map_engine.MapChartMixin` map methods
    (`create_marker_map`, `create_3d_map`, `create_heatmap_map`,
    `create_cluster_map`, `create_choropleth_map`, `create_flow_map`, …) and the
    `reporting.chart_generator` wrappers (`create_marker_map`, `create_heatmap`,
    `create_choropleth_map`, `create_flow_map`): the keyword parameters
    `latitude_column`/`longitude_column` → **`lat_col`/`lon_col`**; flow-map
    `origin_lat_column`/`origin_lon_column`/`dest_lat_column`/`dest_lon_column` →
    **`origin_lat_col`/`origin_lon_col`/`dest_lat_col`/`dest_lon_col`**. Callers
    passing these by keyword must rename them; the `chart_types` registry
    `required_parameters` are updated to match.
  - `reporting.map_3d` (`create_3d_hexbin`, `create_3d_columns`,
    `ThreeDMapRenderer.create_hexagon_layer`/`create_column_layer`): the
    `lat_col`/`lon_col` parameter **defaults** changed from
    `"latitude"`/`"longitude"` → **`"lat"`/`"lon"`**.
  **Genuinely out of scope (tracked in #2619):** the
  `CensusGeocodeResult.match_type` ↔ `GeocodingResult.match_quality` status-field
  divergence and the legacy `use_nominatim_geocoder` (`nominatim_lat`/
  `nominatim_lng`) + `SpatiaLiteCache` row outputs.

- The module-level `user_config` singleton is no longer a public symbol:
  `from siege_utilities import user_config` now raises `AttributeError`
  (#1065, #1107). It was removed from the lazy public registry because a
  process-wide mutable config singleton is a footgun (import-time side effects,
  cross-test bleed). **Migration:** call `get_user_config()` to obtain the
  resolved config object at the point of use; `UserConfigManager`,
  `get_user_config`, and `get_download_directory` remain public.

- `get_best_dataset_for_use_case` no longer accepts `time_sensitivity=`
  (#2242, #2274). For `time_sensitivity="high"` (or another sensitivity
  label), omit the argument; it never enforced freshness. When you actually
  have a target date, use `time_period="2020-04-01"`. Do not pass the old
  label positionally: the third argument now denotes a date.

- The return annotation now matches the 8.0.0 runtime: a ranked list of
  `CensusDataset`, not a dictionary. For a nonempty result, read
  `ranked[0].dataset_id`. Rankings can change: `"income"` at `"tract"`
  now recommends ACS 5-year first, rather than the Decennial Census.

- **PL 94-171 geo-header output columns renamed to the verified Census names**
  (#1944). `get_pl_data` (and `PLFileDownloader.get_data`) previously emitted
  three misspelled geographic-header fields — `CHAESSION`, `AIESSION`, `AESSION`
  — that do not appear in the Census 2020 P.L. 94-171 field list. Verified
  against the 2020 Census State Redistricting Data (P.L. 94-171) Summary File
  States Technical Documentation, Ch. 2 "Geographic Header Record, Figure 2-4",
  they are renamed to `CHARITER` (characteristic iteration), `AIANHH` (American
  Indian Area/Alaska Native Area/Hawaiian Home Land, Census) and `AIHHTLI`
  (American Indian Trust Land/Hawaiian Home Land Indicator). The parsed-cache
  schema version is bumped (3 → 4), so previously cached PL parses are ignored
  and re-parsed once. **Migration:** read `CHARITER`/`AIANHH`/`AIHHTLI` instead
  of the old names. For one release the old names are still emitted as
  deprecated alias columns (with a `DeprecationWarning`); pass
  `include_deprecated_aliases=False` to `get_pl_data`/`get_data` to receive only
  the corrected names now. The aliases will be removed in the next release.

- The analytics Spark writers `FacebookBusinessConnector.save_as_spark` and
  `GoogleAnalyticsConnector.save_as_spark` no longer overwrite an existing path
  by default (#2008). They now take the same contract as the distributed Spark
  writers (#1838/#1839): the default `mode` is `'errorifexists'`, an explicit
  `mode` is validated before any write, and an unknown mode raises `ValueError`.
  **Migration:** pass `mode='overwrite'` to restore the previous replace-on-write
  behaviour; otherwise writing to an existing path now raises instead of
  silently replacing its contents.

### Added

- `ReportSpec` — a shared report content model promoting `Argument` to the
  common currency so one authored spec renders to **HTML, CSV, XLSX, PDF and
  PPTX** (`spec.to_html/to_tabular/to_pdf/to_pptx`), closing the fragmentation
  where HTML/CSV/XLSX consumed `Argument`, PDF a bespoke `{'sections': …}` dict,
  and PPTX its own `report_data`/`presentation_config` (#2298). The adapters sit
  on top of the existing `render_html_report` / `export_arguments` /
  `ReportGenerator` / `PowerPointGenerator` contracts (all untouched), so the
  banner-book render path and every current caller are unaffected. `theme` is a
  render-time choice on every format (a default on the spec, overridable per
  render call) — matching HTML's per-call theme and `ReportGenerator`/
  `PowerPointGenerator.rebrand`.

- `PowerPointGenerator.rebrand(theme=…, asset_registry=…)` makes `theme` a
  render-time choice for PowerPoint too, mirroring `ReportGenerator.rebrand`
  (#2298): re-apply a theme on an existing generator and re-run the same
  `create_*_presentation` call to emit the same authored content under another
  client's brand, without reconstruction. It re-resolves the theme's logo /
  brand-mark assets through the same `resolve_theme_assets` path as `__init__`,
  so a rebranded generator is indistinguishable from a freshly constructed one;
  `theme=None` clears the themed assets (an unbranded deck).

- `ReportGenerator.rebrand(branding_config=…, theme=…)` re-applies branding/
  theme on an existing generator so the SAME authored content can be
  re-rendered under another client's brand without reconstructing the
  generator — the first step of "one report spec → many branded outputs"
  (#2268). Branding resolution (theme → branding → logo → validation →
  chart generator) is factored into one `_apply_branding` path shared by
  `__init__` and `rebrand`, so a rebranded generator is indistinguishable from
  a freshly constructed one. (Unifying the PDF/PPTX/HTML content models behind
  a single ReportSpec, and making theme a render-time param on PPTX too, remain
  the larger tracked remainder of #2268.)

- `register_engine(name, cls)` / `unregister_engine` / `available_engines()` on
  `siege_utilities.engines` — a registration seam for out-of-tree DataFrame
  executors (a lakehouse/Delta or Sedona-native engine) so a downstream project
  can add one WITHOUT editing the closed `Engine` enum or `dataframe_engine.py`
  (#2269). `get_engine` resolves a registered custom name after the built-ins;
  registration validates the class is a `DataFrameEngine` subclass and refuses
  to shadow a built-in name. (Normalising the leaky `query()` return-type
  contract across engines remains the tracked remainder of #2269.)

- `atomic_write_with_staging` accepts `keep_backup: bool = True` (#2059). The
  default is unchanged — a non-empty destination's backup
  (`<name>_backup_<uuid>`) is kept. Passing `keep_backup=False` removes that
  backup only after the new output has been promoted and verified; a failed or
  refused promotion still restores it (the flag never leaves the destination
  missing), and a removal failure keeps the published output and logs the
  retained backup path instead of raising.

- `apply_crosswalk_chain(df, [crosswalk1, crosswalk2, ...])` applies an ordered
  chain of crosswalks and propagates ACS margins of error correctly across the
  whole chain (#2128). Chaining `apply_crosswalk` yourself understates the MOE
  because the second call treats the pieces of a source split by the first call
  as independent (root-sum-of-squares) when they are perfectly correlated and
  must add linearly — a 50/50 split rejoined gives 7.071 instead of 10. The new
  entry composes per-original-source lineage over the chain and applies the
  Census rule once (linear within an original source, RSS across sources),
  reusing the same machinery as `LongitudinalAligner`. `apply_crosswalk` and
  `CrosswalkProcessor.transform` now document the manual-chaining limitation and
  point to it.

- Connecticut 2020→2022 mid-decade planning-region crosswalk (#1795). CT's nine
  councils-of-government planning regions replaced its eight legacy counties as
  county-equivalents for the 2022+ vintage, recoding the county-equivalent
  prefix of every descendant GEOID. New `geo.crosswalk.ct_planning_region`
  resolves the county/county-subdivision/tract/block-group/block recode forward
  and reverse, composing with decennial transitions. `place_history` and
  `geo.timeseries.longitudinal_data` now crosswalk supported CT 2020↔2022
  crossings instead of raising — land levels as 1:1 renames, county-equivalent
  apportionment population-weighted with a land-area fallback (Dheeraj's
  ruling; housing excluded) — while still raising where a mapping is genuinely
  unavailable (all-water tracts, uncovered GEOIDs, integer GEOIDs without a
  level, and county-level longitudinal frames, which need apportionment rather
  than a 1:1 relabel). Data is derived from authoritative U.S. Census Bureau
  files; see `docs/CT_2022_PLANNING_REGION_CROSSWALK.md`.

- TMC Parsons integration substrate under `siege_utilities.integrations.parsons`
  (#1148): Table↔DataFrame adapter, credential-profile→constructor-kwarg bridge,
  and Parsons/transport exception mapping onto the siege `ConnectorError`
  hierarchy. Install via the `parsons-*` extras. Lazy-imported, so it adds no
  import cost until used.

- `files.operations.sweep_orphaned_atomic_temps(directory, ...)` — an opt-in,
  conservative sweeper for `atomic_<hex>` temp files orphaned by a SIGKILL
  during an atomic write (nothing calls it automatically; only files older than
  a configurable threshold and matching a prefix are removed) (#1707 item 3).

### Changed

- Connector HTTP error-detail extraction now funnels through a single shared
  `_SecretRedactionMixin._extract_error` (#2267). The four CRM connectors no
  longer each reimplement the `resp.json()` → `_safe_upstream_detail` wrapper
  (the structural drift risk the connector review named — one copy could forget
  to redact); only the per-API body→text navigation is overridable, via a new
  `_raw_error_detail` hook (Salesforce overrides for list bodies, Dynamics for
  nested `error.message`; HubSpot/Zoho use the default). Behaviour is
  unchanged; a new guard (`tests/test_2267_connector_error_redaction_funnel.py`)
  locks the funnel shared and verifies override output is still value-redacted.
  (The data-side connectors — Snowflake/spatial/Spark — were brought onto this
  same enforced redaction boundary in #2296.)

- **BREAKING:** `SalesforceConnector.upsert_records` Bulk API path now writes
  nested dict/list cell values as **JSON text** instead of Python repr (#2120).
  Previously the CSV cell depended on row count: the Composite path (≤2000 rows)
  sent JSON while the Bulk path (>2000 rows or `force_bulk=True`) wrote Python
  text (`{'Ref__c': 'a', 'Other': None}`, `[1, None, None]`), which is not JSON
  and whose missing values read as the text `None`, not `null`. A nested value
  now reaches Salesforce as JSON (`{"Ref__c": "a", "Other": null}`,
  `[1, null, null]`) on both paths, so the field receives the same bytes
  regardless of how many rows were in the call. Callers that relied on the
  Python-text form in a Bulk CSV cell must now read JSON. Plain scalar cells are
  unchanged.

- **BREAKING:** `convert_spatial_format(gdf, "wkb", ...)` now writes
  **GeoParquet** (OGC Well-Known Binary geometry in a standard container, CRS
  preserved in the file's `geo` metadata) instead of a pandas **pickle** named
  `*.wkb` (#1586, #1590). The previous output was not WKB, dropped the CRS, and
  could only be read with `pd.read_pickle`, which executes arbitrary code on a
  tampered file. The default `output_path` is now `output.parquet`. Read the
  output back with the new `read_wkb_geoparquet(path)` (or
  `geopandas.read_parquet`). Files produced by the old behaviour are
  intentionally **not** readable by the new reader — re-export them; no pickle
  reader is kept, by design, so the unsafe-deserialization path is removed.

- `convert_spatial_format(gdf, "postgis", ...)` now emits a loadable script —
  `CREATE TABLE` plus one `INSERT` per row carrying **every** attribute column
  and `ST_GeomFromText(wkt, <epsg>)` so the **SRID is preserved** — and honours
  a `table_name` kwarg (identifier-validated; default `spatial_table`). It
  previously wrote geometry-only `INSERT`s with SRID 0 into a hard-coded
  `spatial_table`, dropping all attributes (#1586, the #516 defect on the
  SQL-file path).

- `convert_spatial_format(gdf, "duckdb", ...)` now takes an `if_exists`
  (`"fail"` default / `"replace"` / `"append"`) and raises instead of silently
  keeping the existing table while reporting success (#1586).

- `convert_spatial_format(gdf, "wkt", ...)` now writes a `<output_path>.crs`
  sidecar so the CRS is not silently lost in the CSV output (#1586).

- CI `check_hollow_work.py --strict` is now a **blocking** guard in the hard
  `static guards` job (not the advisory one), after the 3 carried ticketless
  `NotImplementedError` refusals were ticket-ref'd (#1353/#1852/#1360, plus an
  uncovered #1148 case). It reds only on a new hollow-work regression; the
  advisory job keeps its #2214 never-fails-the-run invariant (#1991/#2282).

- CI `test` lane now also runs the in-package unit dirs
  (`siege_utilities/{identifiers,political,schema}/tests`). The bare `tests/`
  arg overrode `pytest.ini` `testpaths`, so the identifier/UUID5 +
  name-normalization spine and the migration-runner discovery tests ran in no
  lane; they now execute in the required `test (3.11)`/`test (3.12)` checks
  (#1551/#1653).

- `read_csv(path, *, schema=...)` is now honoured by every engine (#1546,
  completing the engine `read_csv` invariant). Pass `schema={col: dtype}`
  (dtype in str/string/int/float/bool) to coerce columns at parse time so
  ID columns (ZIP/FIPS/GEOID) keep their leading zeros **identically** on
  Pandas, DuckDB and Spark — previously only DuckDB preserved them, so a later
  join to string keys matched on DuckDB and silently matched nothing on the
  others. `DuckDBEngine.read_csv` accepts `schema` (other kwargs still raise);
  `SparkEngine.read_csv` casts the named columns after the read.

- **BREAKING (Spark):** `SparkEngine.read_csv` no longer forces
  `inferSchema=True`; it now defaults to Spark's own `inferSchema=False`, so
  every column reads as a string unless you pass `inferSchema=True` or a
  `schema`. This stops ID columns silently losing their leading zeros. Callers
  that relied on numeric auto-detection must pass `inferSchema=True` or a
  `schema` (#1546).

- Reporting chart engine: matplotlib/seaborn styling is now scoped per figure
  via `plt.style.context` rather than mutated into the process-global
  `plt.rcParams` in `BaseChartEngine.__init__`. Constructing a `ChartGenerator`
  no longer clobbers a host notebook's style, and two differently-branded
  generators no longer share one global style; rendered output is unchanged
  (#2270, #1615).

- The dual-source Census `Protocol` is renamed from `CensusDataSource` to
  `CensusSourceProtocol` to disambiguate it from the unrelated TIGER boundary
  downloader `siege_utilities.geo.spatial_data.CensusDataSource` (#1423). The
  old name remains as a deprecation alias (in `geo.census.dual_source` and
  `geo.census._dual_source_types`) for one minor release; prefer
  `CensusSourceProtocol`.

### Deprecated

- The module-move deprecation shims that were mis-labelled "removed in v4.0.0"
  (the release they still shipped in) now state a real future deadline,
  **v10.0.0**, and keep emitting their `DeprecationWarning`: the
  `siege_utilities.data.*`, `siege_utilities.geo.boundary_providers`,
  `geo.census_geocoder`, `geo.nces_download`, `databricks.unity_catalog` and
  `reporting.analytics.analytics_reports` shims (#1423). Update imports to the
  new module locations before v10.0.0.

- The pure state/FIPS input normalizers `normalize_state_input`,
  `normalize_state_name`, `normalize_state_abbreviation` and
  `normalize_fips_code` now import and work on a no-extras install (#1616).
  They are pure string helpers but lived in `geo/spatial_data.py` (which imports
  geopandas at module top), so a core install got a dependency stub
  (`normalize_fips_code(6)` raised `ImportError` naming geopandas). They now
  live in the dependency-free leaf `siege_utilities/geo/_fips_normalize.py`
  (re-exported from `spatial_data` unchanged) and register with no deps. The
  state *lookup* helpers (`validate_state_fips`, `get_state_abbreviation`, …)
  delegate to the Census source and correctly stay gated behind `[geo]`.

### Fixed

- Pie-legend values that are whole-number floats too large for fixed point are
  now printed as grouped digits instead of scientific notation (#2024 item 2):
  a pie holding `2**63` beside small values showed `9.223...e+18` in the legend;
  it now shows `9,223,372,036,854,775,808`. Fractional floats (`88.0`) and ints
  are unchanged.

- `float32` column values are now labelled with the same decimals as the
  equivalent `float64` (#2038 item 3): a `float32` 12.4 (stored as
  12.399999618530273) was labelled `12.40` where float64 12.4 gives `12.4`. The
  label-decimal minimiser now rounds a `float32` through its shortest
  round-tripping decimal; float64 precision is unaffected.

- Test suite: an autouse fixture now restores the shared `siege_utilities`
  logger (level, handlers, LoggerManager default name) after every test, so a
  test that mutates it can no longer silence later library records under the
  suite's CRITICAL root — the cross-test contamination that made no-echo /
  no-secret assertions pass vacuously (#2055). Restored mutations are printed
  (non-failing) in the terminal summary so leaking tests stay visible. The
  no-echo assertions in `test_1794_instagram_paging_origin.py` and
  `test_1794_instagram_redirects.py` now pin their own `caplog` capture on the
  `siege_utilities` logger so they are not vacuous when the logger was never
  configured earlier in the run (#2068); verified against a seeded
  token-logging mutant (caught with the pin, missed without it).

- The plain-matplotlib heatmap fallback now picks annotation text colour from
  the W3C relative luminance (sRGB channels linearised before the weighted
  sum), matching seaborn (#2050 item 2). Previously it summed the raw sRGB
  channels, so mid-range cells (e.g. the middle of `YlOrRd`) scored above the
  0.408 threshold and got black text where seaborn uses white.

- Pinned the chart-facade 64-bit range guard against a surviving mutant (#2024
  item 1): `_fits_int64`'s per-value clause was untested because every existing
  witness also had an out-of-range total, so dropping the per-value check (or
  either bound) still passed. Added witnesses whose total fits but a single
  value does not (`[2**63, -1]`, `[5, -(2**63) - 1]`), which a sum-only check
  would wrongly keep as ints. Also assert the "too large to draw" error chains
  its underlying `OverflowError` (#2024 item 3). Test-only; no library change.

- `test_2063_dashboard_matplotlib_missing.py` now pins which chart is drawn in
  which dashboard panel (#2081). The two-chart check previously asserted only
  that each half held some series-coloured pixels, so a legend swatch alone, the
  bars copied into both panels, or a panel swap all passed. It now requires the
  bars to fill the left panel, the right panel not to be a filled chart, and the
  line to span the right panel's width (both quarters) — distinguishing a drawn
  line from a legend swatch. Test-only; no library behaviour change.

- `test_geo_ssl_policy.py::test_discovery_suppresses_only_opt_in_request_warnings`
  no longer flakes on an unrelated `ResourceWarning` captured during its block
  (#2032). It asserted the full captured-warning list by exact equality, so an
  unclosed-SQLite `ResourceWarning` finalized by GC during the call could fail
  it (seen once on Python 3.14). The assertion is now scoped to the warnings
  the test is responsible for — the non-request `UserWarning` passes through,
  and the only surviving `InsecureRequestWarning` is the post-call one — which
  still proves "suppresses only opt-in request warnings" while ignoring
  unrelated warning categories.

- `spark_utils` summary helpers now give correct results (#1591).
  `pivot_summary_with_metrics` joins the per-group pivot to the per-group total
  NULL-safe, so groups with a NULL grouping value are no longer dropped;
  `pivot_summary_table_for_bools` no longer crashes on an empty DataFrame
  (SUM over zero rows is NULL → treated as 0); `tabulate_null_vs_not_null`
  returns one overall null/not-null tally instead of grouping by the very
  column it counts; and `sanitise_dataframe_column_names` de-duplicates names
  that normalise to the same string (`_2`, `_3`, …) instead of emitting a
  DataFrame with ambiguous duplicate columns.

- CRM upsert results now point to the right rows, and the Salesforce Bulk
  timeout is configurable and aborts its job (#1438). HubSpot per-record errors
  map to the real input row via the response `context` (they all reported the
  batch's first row before); the Salesforce Bulk failure `code` now carries the
  status-code prefix instead of duplicating the full `sf__Error` message; and
  `SalesforceConnector` gains a `bulk_timeout` parameter (default unchanged) —
  on a Bulk timeout it now issues `PATCH state=Aborted` before raising, so a
  retry no longer re-ingests every record. (Items 3 and 4 of the issue —
  Bulk success-swallow and composite partial-commit — were already fixed in
  #2095.)

- Hardened the unpublished-crosswalk tests so moving the cache lookup ahead of
  the availability guard is caught (#2080). The unpublished cases
  (`tests/test_1494_crosswalk_forward_fallback_real_client.py`) now trip an
  assertion on any `_is_cache_valid` / `_load_from_cache` access, so a cache
  read on an "unpublished" key — which writes no file and downloads nothing —
  can no longer pass silently.

- The crosswalk parquet cache now verifies an integrity checksum on read, so a
  silently damaged cache file that still parses is no longer returned as valid
  data (#2021). Each cache write stores a SHA-256 sidecar
  (`<name>.parquet.sha256`); a read whose bytes do not match the sidecar, or a
  legacy cache file with no sidecar, is treated as a miss — the caller
  re-downloads and the file is rewritten with a checksum. `clear_cache` removes
  the sidecar alongside each parquet. Without the check, a crosswalk with
  altered GEOIDs or weights corrupted every downstream reallocation.

- `HDFSConfig` no longer lets environment variables clobber explicit arguments
  (#1596). `SPARK_MASTER`, `SPARK_EXECUTOR_MEMORY`, `SPARK_DRIVER_MEMORY` and
  `YARN_QUEUE` were applied unconditionally in `__post_init__`, so
  `create_yarn_config(master='yarn')` silently ran in local mode on any box
  with `SPARK_MASTER=local[*]`. Precedence is now explicit argument >
  environment variable > default: the env is consulted only when the field
  still holds its dataclass default (mirroring the existing `num_executors` /
  `executor_cores` guard). Env fallback for unset fields is unchanged.

- `InterventionMapper` no longer blends unrelated outcomes or silently resolves
  conflicting rules (#1511). `effectiveness()` now groups by
  `(signal, action, overridden)` instead of by action alone — so a rule's
  effectiveness is not pooled with human overrides or with a different signal
  that shares the same action (`EffectivenessReport` gains `signal` and
  `overridden` fields). And the constructor now emits a `UserWarning` when two
  rules share a signal at equal priority with different actions (previously the
  input order won silently); distinct priorities and identical actions stay
  silent.

- `MigrationRunner.status()` now surfaces orphaned migrations as drift (#1617).
  Migrations recorded in the tracking table but no longer present on disk were
  reported as plain `MigrationStatus.APPLIED`, hiding exactly the drift the
  docstring promised to expose. A new `MigrationStatus.ORPHANED` is reported for
  applied-but-missing-from-disk versions; `APPLIED` now means applied **and**
  still on disk. `APPLIED`/`PENDING` reporting for a healthy tree is unchanged.

- `ConfigurationMigrator.migrate_all_configurations` / `backup_and_migrate` now
  actually persist the profiles they migrate (#1531). They previously built the
  `UserProfile`/`ClientProfile` objects, discarded them, and still reported
  `migrated: True` — writing nothing to `new_config_dir`. Each migrated profile
  is now dumped to YAML (`user_profile.yaml`, `clients/<code>.yaml`) with an
  atomic temp-file + replace, and `migrated` is set only after the write
  succeeds (a write failure is recorded as an error). Dry-run still writes
  nothing; a profile that fails to parse is still an error, not migrated.

- LakeBase connection builders (`siege_utilities.databricks.lakebase`) now
  accept real identity role names and reject a doubled port (#1606). The `user`
  allow-list permits emails (`alice@example.com`) and service-principal UUIDs
  (leading digit, hyphens) while still rejecting whitespace / `=` / quotes /
  shell metacharacters; and the `host` allow-list no longer accepts an embedded
  `:port` (the builders append the port themselves, so `host:port` previously
  produced `host:port:port` in the JDBC URL and psql conninfo) — pass the port
  via the `port` argument instead.

- `branch_analyzer` and `enforce_commit_conventions` no longer misreport branch
  state (#1575). `get_file_stats` parses the `git diff --stat` summary line with
  independent insertion/deletion regexes (it always returned 0/0 before);
  `get_file_changes` reports renames/copies in a new `renamed` bucket (they were
  silently dropped); a shared `resolve_base_branch` detects the real base
  (explicit → remote `origin/HEAD` → first of main/master/develop) instead of
  the hard-coded `main`, returning `None` (and a "BASE BRANCH UNKNOWN" report
  status, `ahead`/`behind` of `None`) when none exists rather than a misleading
  "READY FOR MERGE"; `categorize_commits` honours the conventional-commit type
  prefix (with a word-boundary keyword fallback) so `docs: add …` is docs, not a
  feature; and the imperative-mood check inspects the commit *description*'s
  first word (with an `-ss` exception) instead of the type token, so a valid
  `docs:`/`perf:` commit is no longer flagged and a real `feat: adds …` is.

- `get_repository_status` / `get_file_status` now report detached HEAD,
  merge conflicts and typechanges correctly (#1568). Detached HEAD is derived
  from an empty `git branch --show-current` (the old `"HEAD" in current_branch`
  check never matched); unmerged (conflict) and typechange entries are no
  longer silently counted as nothing — a new `conflicted_files` count is folded
  into `total_changes` / `working_directory_clean`; and `get_file_status`
  classifies the index and worktree columns independently so an `MM` file
  appears in both `staged` and `unstaged`, deletions populate the (previously
  always-empty) `deleted` bucket, and conflicts populate a new `conflicted`
  bucket.

- Git input validation no longer rejects ordinary input (#1580). Because every
  git command runs as an argv list with `cwd=` and no shell,
  `validate_commit_message` accepts shell metacharacters (`( ) & ; $ \` | < >`)
  in commit/annotated-tag/stash messages — only NUL bytes (and empty/over-length)
  are rejected — and `validate_repo_path` accepts parent-relative paths and
  expands a leading `~` instead of routing through the sandbox traversal guard,
  rejecting only NUL bytes. Ref-name validation (branch/tag/remote) is unchanged.

- `run_git_command` no longer kills slow network operations and no longer
  lets timeouts or a missing `git` binary escape its error contract (#1561).
  The timeout is now configurable and defaults by subcommand (30 s for local
  operations, 600 s for network/long-running ones: push, pull, fetch, clone,
  rebase, merge, submodule). `subprocess.TimeoutExpired`, `FileNotFoundError`
  (git not on PATH) and other `OSError`s are wrapped as `GitError` when
  `check=True` and swallowed to `""` when `check=False`, matching the existing
  `CalledProcessError` behaviour instead of propagating raw.

- A failed `update_census_inventory` refresh no longer overwrites the last
  usable TIGER directory list with an empty, fresh-looking snapshot (#2164,
  restoring the #423 disk-backed fallback). The function now reads the previous
  snapshot, carries forward years whose listing failed (flagging them under a
  new `stale` key so retained entries are not presented as newly fetched), and
  when every requested listing fails while a usable snapshot exists it leaves
  the file untouched and returns the previous contents with `failed=True`.
  A refresh records `complete` (and `stale` when partial); readers of
  `tiger[year]` / `genz[year]` are unaffected (those stay lists).

- `CrosswalkUnavailable` is now importable without pandas (#2074/#2266). The
  exception moved to a dependency-free leaf module
  (`geo/crosswalk/_exceptions.py`) and `geo/crosswalk/__init__.py` loads the
  heavy client/processor lazily (PEP 562), so a caller can
  `except CrosswalkUnavailable` on a minimal install. A new core-marked guard
  (`tests/test_2266_core_import_hygiene.py`) asserts a bare
  `import siege_utilities` pulls no optional-extra dependency and that public
  exception types import with the heavy extras blocked.

- Default-provider resolution in `place_history` and the geo overlays
  (`events`, `demographics`, `seats`, `urbanicity`) now degrades gracefully
  instead of crashing (#1457). The default imports the optional Django-backed
  provider from `siege_utilities.geo.django.providers`; when Django is installed
  but not configured, importing that chain raises `ImproperlyConfigured` —
  neither `ImportError` nor a narrow type the handlers caught — so it escaped
  and crashed any call made without an explicit `provider=`. All five resolvers
  now catch any provider-init failure (BaseException still propagates), log at
  WARNING, and return `None`, which callers already handle. (Building the actual
  Django providers is tracked separately as forward-plan feature #2312.)

- `SalesforceConnector.upsert_records` (Composite path) no longer discards the
  batches already written when a later 25-record batch fails mid-run (#2095 b).
  A session expiry, a 429, or a transport error on batch *k* previously left
  `upsert_records` while batches 1..*k*-1 were already written in Salesforce but
  their ids and per-record errors existed only in discarded local lists.
  **BREAKING (Composite path):** such a mid-run failure now **returns** an
  `UpsertResult` instead of raising — the completed batches are kept
  (`success_count`, `created_ids`, `updated_ids`) and every row not sent (the
  failing batch and any after it) is recorded in `errors` with `failure_count`,
  so the result shows exactly what landed and is resumable. (Returning rather
  than attaching the partial to the raised exception is required by the
  connector's public-edge secret-redaction boundary, which rebuilds a raised
  exception from a sanitized message and copies no attributes back. The Bulk
  path is unchanged and still raises.)

- `SalesforceConnector.soql` now flattens parent-relationship objects to dotted
  columns and unions columns across all records (#2095 c). **BREAKING:** a
  selected relationship field such as `Account.Name` now comes back as a flat
  `"Account.Name"` column with the value, not a nested dict under `"Account"`;
  and a field absent from the first record (null/omitted there) is no longer
  dropped. `attributes` metadata is still excluded.

- HubSpot CRM mapping edges (#2095 d): a blank numeric property (`""`, the value
  HubSpot returns for an unset number) no longer raises `InvalidOperation` /
  `ValueError` in `to_crm_accounts` / `to_crm_opportunities` — it becomes
  `None`; a missing record id maps to `""` instead of the text `"None"` /
  `"nan"`; and a contact's `associatedcompanyid` now maps to `CRMContact.account_id`
  instead of always `None`.

- `batch_retrieve_ga_data` no longer aborts the whole batch when one account's
  GA4 report is incomplete (#2136). `get_ga4_data` raised a bare `RuntimeError`
  when pagination hit an empty page before the advertised row count; the batch's
  per-account handler did not catch it, so it propagated out — earlier accounts
  had written their output files but the caller got no summary for them, and
  later accounts were never processed. The incomplete report is now a dedicated
  `IncompleteReportError` (a subclass of `RuntimeError`, so callers that catch
  `RuntimeError` are unaffected), caught per account, recorded in `errors`, and
  the batch continues (option a). The handler is not widened to a broad
  `except`; only this specific class is added.

- `DataFrameEngine`/`DuckDBEngine` spatial reads no longer break on DuckDB 2.0
  (#2196). `_materialize_geometry_wkb` read a geometry column's CRS with
  `con.sql(...).fetchone()`, but DuckDB 2.0 removed `Relation.fetchone()`, so
  every CRS-qualified read raised `AttributeError` once the duckdb cap was
  lifted to allow `>=2.0`. The lookup now uses `con.sql(...).fetchall()[0][0]`,
  which exists on both 1.x and `>=2.0` and leaves no unfinished result on the
  shared connection. A source guard keeps any `con.sql(...).fetchone()` from
  returning even under the pinned (`<2.0`) stack. The duckdb pin itself is
  unchanged.

- `CensusCatalog` tables now carry their geography availability, so
  `tables_for_geography()` / `geography_for_table()` return results instead of
  always `[]` (#2241, completing #1544 item 2). `CensusCatalogPopulator.populate`
  fetches the dataset's `geography.json` and sets each table's
  `geography_levels` to the published level names (e.g. us/state/county/tract).
  This is DATASET-level availability (not per-table — the API doesn't publish
  per-table geography). The sub-fetch is resilient: a missing endpoint degrades
  to `[]` with a WARN (an empty list ALWAYS means the fetch failed, never 'no
  levels'), while a malformed `geography.json` raises rather than silently
  shipping empty levels.

- `CensusCatalogPopulator` now builds catalogs for decennial and 2010-SF
  datasets (#1544 item 1b). `_build_tables` uses each variable's authoritative
  Census `group` field as the table id — so 2020 `dec/pl` `P1_001N` and 2010
  `dec/sf1` `P001001` both group under `P1` (the API's group, not the `P001`
  that parsing the code would wrongly infer), and `populate('dec/pl', 2020)`
  builds the P1/H1 tables instead of raising the item-1a zero-tables guard.
  ACS behaviour is unchanged (group equals the parsed table id), and
  `parse_table_id` / race-iteration family detection are untouched.

- GeoDjango loaders no longer issue a query per input row (#1630). The
  per-row existence SELECT in `BoundaryPopulationService.populate` /
  `link_parent_relationships`, `DemographicPopulationService.populate`,
  `CrosswalkPopulationService.populate` and `TimezonePopulationService` is
  replaced by a single prefetch of existing identities (the `nces_service`
  pattern), and parent links apply via one `bulk_update` — so a load is
  O(N / batch_size) queries, not O(N) round-trips held open under one
  transaction. (timeseries_service + nlrb_service share the pattern and are a
  tracked fast-follow; the urbanicity distance-scan this issue also cited was
  already removed when classify() began raising.)

- `reference.naics_soc_crosswalk` is now backed by the full, bundled U.S.
  Census NAICS concordances instead of a 5-entry hand-table (#1566).
  `crosswalk_naics` loads diffable CSVs (`reference/data/naics_2017_to_2022.csv`,
  `naics_2012_to_2017.csv`, generated by `scripts/regen_naics_concordance.py`
  from the public-domain Census XLSX, read at runtime with the stdlib `csv`
  module — no openpyxl dependency) so renumbered subsectors resolve correctly
  (`511110`→`513110`, `452311`→`455211`) and splits are preserved as lists
  (`517312`→`['517112','517122']`); an unknown code warns and passes through
  rather than silently asserting "unchanged". `parse_soc` now distinguishes
  minor groups (`XX-X000`) from broad groups, and `_get_naics` treats a missing
  code (`None`/NaN) as `''` instead of grouping it under a phantom `"No"`
  sector.

- Areal interpolation now conserves extensive totals regardless of PROJ version
  (#2188). Polygon boundaries are densified (`segmentize`) in EPSG:4326 before
  the equal-area reprojection, via a shared `_to_area_crs` helper used by all
  three backends (tobler/duckdb/shapely) and `compute_area_weights`. Without it,
  long straight lon/lat edges became coarse chords of curved meridians/parallels
  and a source split across target bands that tile it failed to nest after
  reprojection, so the intersection dropped area — a latent bug that surfaced on
  PROJ >= 9.8, where a 30-45 degN tiling split leaked ~40% of its mass
  (606/1000). A tunable `densify_degrees` (default 0.05, `0` disables) is exposed
  on `interpolate_areal` / `interpolate_extensive` / `interpolate_intensive` /
  `compute_area_weights`.

- GeoDjango loaders no longer stamp a constant SRID on geometries without
  checking the source CRS (#1627). `RDHLoaderService.load_enacted_plan` /
  `load_precinct_results`, `NCESPopulationService.populate_locale_boundaries` /
  `populate_school_locations`, and `BoundaryManager.bulk_create_from_geodataframe`
  now reproject the frame from its real `crs` to the SRID being stored (via the
  new `geo.crs.reproject_to_epsg`, which raises on a missing CRS) instead of
  labelling a constant — so a projected or NAD83 source is stored correctly
  rather than as mislabelled/garbage coordinates.

- The 2024/2025 `CPI_U_ANNUAL` inflation deflators are corrected to their
  sourced BLS values (#1542). The table carried unsourced `2024: 313.2` /
  `2025: 319.5` while citing a January-2024 PDF that cannot contain those
  years; they are now `2024: 313.689` / `2025: 321.943` (BLS series
  `CUUR0000SA0`, annual average, retrieved 2026-12-18), and the citation points
  at the BLS series (which always contains the latest published year) rather
  than a dated PDF. Every `inflation_factor` / `adjust_inflation` adjustment to
  2024/2025 dollars is now accurate.

- Temporal boundary queries now honour "valid at date D" semantics instead of
  returning boundaries that were not valid (#1471). `temporal_filter` treats
  `valid_from`/`valid_to` as authoritative — when no row covers the query date
  it returns an **empty** frame rather than falling through to a vintage guess,
  and the vintage fallback never selects a vintage later than the query year
  (opt in with `allow_future_vintage=True`). `TemporalDataStore.query_boundaries_at_date`
  raises `ValueError` for a date before the earliest stored vintage instead of
  silently loading that (future) vintage. `load_boundaries` recognises the TIGER
  `STATEFP`/`STATEFP20`/`STATEFP10` columns (and a GEOID prefix) for the
  `state_fips` filter, and raises if a state is requested but no state column
  exists — previously the filter was a silent no-op that returned national data.

- `CensusCatalogPopulator` now recognises data-profile, subject and
  Puerto-Rico variable codes, and fails loudly on an empty result (#1544,
  item 1a). A new `catalog.parse_variable_code` accepts ACS detailed
  (`B19001_001E`), race/PR iterations (`B05001PR_001E`), data profiles
  (`DP02_0001E`, `DP1_0001C`) and subject tables (`S0101_C01_001E`), replacing
  an ACS-only regex that silently dropped the rest; `CensusVariable.parse_code`
  delegates to it. `populate` now raises `ValueError` when a year-based dataset
  returns variables but yields zero tables, instead of logging success with a
  silently-empty catalog. (Decennial / 2010-SF grammars — `P1_001N`,
  `P001001` — are tracked as item 1b; catalog `geography_levels` population is
  tracked in #2241.)

- Census dataset recommenders (`census_dataset_mapper`, `census_data_selector`)
  now give correct answers (#1555). Use-case scoring consults each dataset's
  `variables`, so `get_best_dataset_for_analysis('income', 'tract')` recommends
  ACS 5-year instead of the income-free Decennial Census. The reliability
  filter/ranking keeps datasets **at least** as reliable as required (the
  comparison was inverted, and `estimated` — modelled output — is now ranked
  least-reliable, not most). A one-off `reliability_requirement` override is
  applied to a copy instead of leaking into the shared analysis pattern.
  "Prefer more reliable data" sorts by an ordinal rather than the reliability
  string. The Decennial endpoint is `/2020/dec/pl` (not `dec/pl94`) and every
  `alternatives` id resolves. Failure cases raise `ValueError` instead of
  returning an `{"error": ...}` dict, and `get_best_dataset_for_use_case` no
  longer feeds a time-sensitivity label into the `time_period` slot.

- Census API convenience functions no longer request unpublished vintages,
  mis-filter ZCTAs, or build invalid MOE variable names (#1587). `get_demographics`
  / `get_population` / `get_income_data` / `get_education_data` / `get_housing_data`
  default the year to the latest *published* vintage via a documented release-lag
  rule (`latest_published_acs_year`: acs5 ≈ December of Y+1, acs1 ≈ September of
  Y+1) instead of `now().year - 1`. A `zcta` request with a state now raises
  `ValueError` (ACS ZCTAs are not state-nested since 2020) rather than silently
  returning all national ZCTAs. MOE expansion only appends an `…M` variant to
  real ACS estimate cells (`B`/`C`/`DP`/`S` tables), so `NAME` is no longer
  turned into the API-rejected `NAMM`.

- `NCESDownloader` no longer mis-reads XLSX archives or invents a phantom
  locale (#1605). When an NCES archive ships only an `.xlsx`, it is now read
  with `pd.read_excel` instead of `pd.read_csv` (which produced a raw
  `UnicodeDecodeError`), and any parse failure is wrapped in
  `NCESDownloadError`. Missing or unparseable locale codes are kept as a
  nullable `Int64` `<NA>` rather than the integer `0`, so a blank LOCALE no
  longer shows up as a real locale in a `groupby`. (The partial-extraction
  cache defect was already fixed on develop.)

- `UserProfile.duckdb_path` is no longer echoed in the dataclass repr
  (`repr=False`, matching its sensitive siblings and the pydantic model's
  `sensitive` marker, which already redacts it on export); it stays a plain
  path `str` rather than `SecretStr` by design — it is a local DuckDB file
  path, not a credential, and `SecretStr` would break str-path consumers
  (#2230, sub-item of #1699). Note: pydantic `ValidationError.errors()`/`.json()`
  still carry the raw `input`; pass `include_input=False` when serialising
  validation errors into responses (e.g. API 422 bodies) to avoid echoing it.

- `CRMDynamicsConnector.get_objects` now validates the OData entity set and
  the `$select` columns with the shared `_validate_identifier` (#2227, sub-item
  of #1699): an unmapped `object_type` previously fell through raw and
  caller-supplied `$select` columns were interpolated unvalidated. Illegal
  identifiers now raise `ValueError` instead of reaching the request.

- `conf.settings` no longer advertises settings the library ignores, and the
  Census default year is deterministic (#1538). The Census client's request
  timeout and retry count, and the boundary cache timeout, are now read through
  `settings` (`SIEGE_CENSUS_TIMEOUT` / `SIEGE_CENSUS_RETRY_ATTEMPTS` /
  `SIEGE_CENSUS_CACHE_TIMEOUT` / `siege_utilities.yaml` / defaults) instead of
  hard-coded module constants, so operators can actually tune them. The single
  Census default year is `settings.CENSUS_DEFAULT_YEAR` (default 2023,
  configurable) rather than two disagreeing sources, and the available-year
  ranges (`AVAILABLE_CENSUS_YEARS`, `ACS_AVAILABLE_YEARS`) are deterministic
  caps of the latest published vintages instead of `datetime.now().year`, so
  they no longer shift every 1 January or advertise an unpublished current-year
  vintage. The six never-read keys (`WEB_CRS`, `DISTANCE_UNITS`,
  `CENSUS_DEFAULT_VINTAGE`, `SPATIAL_BACKEND`, `TABULAR_ENGINE`,
  `DATABRICKS_SECRET_SCOPE`) are removed from `DEFAULTS`.

- Place-history overlays are hardened against three weak spots (#1908, follow-up
  to #1466): `SeatsOverlayResult.districts_as_of(year)` resolves "current"
  against an explicit as-of year and returns the newest plan covering it, so a
  stale open-ended seat no longer overrides a newer-enacted plan (the inferred
  `current_districts` property keeps its documented behaviour); the
  election-result and redistricting state filters now normalize **both** the
  query and each row through `normalize_state_identifier`, so `"48"`, `"TX"` and
  `"Texas"` are equivalent and an unrecognized identifier raises `ValueError`
  instead of silently returning `[]`; and the redistricting error paths
  (`RedistrictingOverlay.fetch` raising on an in-state inverted row with a state
  filter, and `place_history` recording that failure in `result.errors` while
  omitting the overlay) now have test coverage.

- `core.logging` now behaves as a well-behaved library and stops mutating
  process-wide logging (#1548). Unconfigured siege loggers attach only a
  `NullHandler` and keep `propagate=True`, so under a host that configured the
  root logger (Airflow, `logging.basicConfig`, Databricks) messages are no
  longer emitted twice and siege DEBUG no longer leaks to the host's handlers.
  `get_logger`/`_configure_logger` no longer clear handlers the host attached to
  a shared stdlib logger (only siege-managed handlers are replaced), and an
  unconfigured default logger is reset to the library default (`propagate=True`,
  level `NOTSET`) so it is never left silenced by an earlier configuration.
  `propagate` is kept `True` throughout (siege never forces it off) so
  `caplog`-based tests and child loggers still reach the host root unchanged.
  `init_logger(level=)` is honoured without a shared file;
  `temporary_logging_config` now reconfigures existing loggers and restores
  their prior level/propagate/handlers on exit; and `parse_log_level` validates
  against the real level names and raises `ValueError` on unknown names (e.g.
  `"BASIC_FORMAT"` or a typo like `"debg"`) instead of silently returning INFO.

- `PlanRegistry` is now safe for concurrent readers and normalizes its keys and
  district ids (#1529): `register_plan` builds a new sorted list and swaps it in
  under the lock (copy-on-write) instead of sorting the list a lock-free reader
  may be iterating, removing a spurious `PlanResolutionError` race. Registry
  keys are normalized (`state_fips` zero-padded to 2 chars, `district_type`
  lower-cased) on both register and lookup, and district ids compare in
  normalized form (`normalize_district_id` strips leading zeros for numeric
  ids), so `("1", "CD")`/`("01", "cd")` and `"7"`/`"07"` no longer miss.
  `resolve_district_at_date` now selects the district row whose own
  `covers_date` includes the date, not merely the first id match.

- `GoogleAnalyticsConnector` service-account auth now fails closed on an empty
  or incomplete key file instead of silently falling back to the default
  1Password item (#2137). Only `service_account_data=None` (genuinely not
  provided) triggers the 1Password lookup; a provided mapping — including an
  empty `{}` — is used directly and raises, so `batch_retrieve_ga_data` records
  it as a per-account error (and never authenticates an account under a
  credential its profile does not name). Direct callers fail closed too.

- Removed the never-imported, un-entangled heavy packages `fonttools`
  (`[reporting]`/`[all]`) and `hydra-zen` (`[config-extras]`/`[all]`) from the
  optional-dependency extras (#1618). `pypdf2`, `osmnx` and `pysal` are
  intentionally retained despite having no import site under `siege_utilities/`:
  each is load-bearing for the test matrix rather than the library (`pypdf2`
  drives reporting PDF-readback tests and is kept beside `reportlab`; `osmnx`
  and `pysal` transitively provision `matplotlib` into the `[geo]` test
  environment). Removing those three is a separate CI-environment-decoupling
  follow-up.
  `siege_utilities.examples.enhanced_features_demo` no longer calls
  `logging.basicConfig()` at import — it moved under `if __name__ == "__main__"`,
  so importing the module (Sphinx autodoc, package walkers) no longer
  reconfigures the host application's root logger.

- `RDHCatalog.search` now applies `state`, `year`, `chamber` and `dataset_type`
  as **hard filters** (through `CatalogEntry.matches`), not score boosts, so a
  search no longer returns datasets from other states or vintages and can no
  longer surface a wrong plan as the top hit; the relevance score only orders
  the entries that already passed the filters, and `query` affects ranking only.
  A search with no filter and no query now raises `ValueError`, as the docstring
  already documented (#1534).

- `admin.profile_manager` no longer stores profiles inside the installed
  package (#1598). `get_default_profile_location()` now returns
  `~/.siege_utilities/profiles` (the tree `enhanced_config` already saves
  under) instead of `<site-packages>/profiles`, so `create_default_profiles()`
  no longer writes into the interpreter tree or raises `PermissionError` on a
  read-only install. `migrate_profiles()` writes a uniquely timestamped backup
  and never deletes a previous one (it used to `rmtree` the single
  `<target>.backup` before copying, destroying the only prior backup). And
  `validate_profile_location()` is now a side-effect-free predicate — it no
  longer creates the directory or writes/removes a `.write_test` probe.

- `data.statistics` no longer returns silently wrong numbers (#1614):
  `contingency_table`/`rate_table`/`chi_square_test` track margins through an
  explicit flag instead of the `"Total"` label, so a real category named
  "Total" survives a `margins=False` table; a misspelled `weight_var` raises
  `KeyError`; empty cells under `aggfunc="mean"` are `NaN` (not an invented 0);
  `chi_square_test` returns the p-value unrounded (p < 5e-7 no longer reads as
  0.0); `moe_cross_tab` leaves a missing cell `NaN`; `Estimate` rejects negative
  or ACS-sentinel MOEs; and `moe_sum` applies the Census zero-estimate rule
  (the largest zero-estimate MOE is used once, so four zero estimates with
  MOE 19 give 19, not 38).

- `CredentialManager` no longer runs the 1Password or macOS keychain CLIs at
  construction (#2134). External backends (`1password`, `keychain`) are now
  detected lazily — the first time that backend's availability is read or it is
  actually consulted for a credential — so constructing a manager, or an
  env-only / file-only lookup, spawns no subprocess. A new env opt-out,
  `SIEGE_UTILITIES_DISABLE_EXTERNAL_SECRET_BACKENDS`, forces both external
  backends off everywhere (including through the module-level helpers). The
  lazy availability probe is now fail-safe: any `OSError`/`SubprocessError`
  from the probe is treated as "backend unavailable" instead of escaping.
  Explicitly assigning `available_backends['1password']`/`['keychain']` still
  overrides detection. BREAKING for callers that read `available_backends`
  immediately after construction expecting it to be fully populated — the
  external entries are now resolved on first access.

- Crosswalk relationship classification now ignores non-material (zero land
  overlap) rows, so a tract that merely borders water or a lake is no longer
  reported as a split or a merge (#1508). `CrosswalkProcessor.get_relationship_type`
  returns `RelationshipType.UNKNOWN` (not `ONE_TO_ONE`) for a GEOID absent from
  the crosswalk or one with only zero-overlap rows, and returns
  `PARTIAL_OVERLAP` for genuine many-to-many relationships. `get_crosswalk_metadata`
  classifies each **source** unit into one of one-to-one / split / merged /
  partial-overlap (mutually exclusive, partitioning the source units), so a
  source that merged into a larger target is no longer double-counted as
  "unchanged" and `change_rate` uses a single source-unit denominator.
  `compute_boundary_stability` likewise ignores zero-weight rows.

- `PageTemplateManager` no longer writes custom templates into its own
  installed package directory (#1711). The default custom-template location is
  now the library's config home (`get_file_path("home")/templates`, honouring
  the `SIEGE_UTILITIES` override) instead of `site-packages/.../templates`, and
  the directory is created lazily on the first save rather than at construction
  — so merely constructing a manager has no filesystem side effects, and
  read-only installs no longer raise `PermissionError`. Custom templates
  previously saved inside the package are not auto-migrated; re-save them to
  the new location.

- IRS SOI and NCES loaders now build URLs that match published file names and
  expose a `url_override` escape hatch (#1577). `IRSSOIFiles` downloads the IRS
  all-states ZIP-code file (two-digit year, e.g. `20zpallagi.csv`) and filters
  by `STATE` in data instead of fetching a non-existent per-state URL; `url_for`
  / `download` / `load` all accept `url_override`. Every `NCESFiles` CCD/EDGE
  loader accepts `url_override` (NCES file names carry an untemplatable
  release-date suffix). CCD identifier columns with leading zeros — `FIPST`,
  `CONUM`, `LZIP`, `MZIP`, `LZIP4`, `MZIP4`, `ST_LEAID` — are now read as `str`.

- `census_registry.get_tiger_url` now builds TIGER/Line URLs that match the
  names Census publishes (#1558). Block groups resolve to `BG/` (not
  `BLOCK_GROUP/`); blocks use `TABBLOCK/tabblock10` before 2020 and
  `TABBLOCK20/tabblock20` from 2020; ZCTAs use `ZCTA5/zcta510` before 2020 and
  `ZCTA520/zcta520` from 2020; PUMAs flip to `puma20` at 2022. Congressional
  districts take an optional `congress_number` (defaulting to the vintage
  published for the year) instead of raising `KeyError`, and switch to the
  per-state file from 2022. 2010 (nested per-vintage layout) raises a clear
  error directing callers to the `TigerDiscovery` builder.

- Redacting an exact empty `SecretStr('')`/`SecretBytes(b'')` in a sensitive
  position now returns a **fresh** wrapper when the instance carries any extra
  attribute beyond `_secret_value` (#2056). A `SecretStr`/`SecretBytes` instance
  has a writable `__dict__`, so an exact empty secret could smuggle an extra
  attribute (e.g. a `client_secret`) that a downstream attribute-walking
  conversion would expose; a genuinely clean empty is still returned unchanged
  (same object), preserving the existing export→import round-trip contract.

- The `spatial_transformations` write-mode (`if_exists='fail'` non-destructive
  default + explicit `'replace'`) and CRS-preservation behaviour now have a
  demonstrated, executed coverage surface (#1844, follow-up to #1818). A
  `docs/EXAMPLES.md` section shows both engines, and two tests execute the
  behaviours each in the lane that can run it: DuckDB write-mode (in-process) in
  `tests/test_1844_spatial_write_mode_duckdb.py`. The PostGIS write-mode and CRS
  preservation are documented in `docs/EXAMPLES.md` (executing them needs the
  `[geo]` extra's `geoalchemy2`, absent from the governance/test-postgis lanes).
  The DuckDB conversion path's lack of CRS recording is documented against the
  open #2036, not papered over.

- `SalesforceConnector.upsert_records` documents the Bulk-upload no-resend rule
  in its `Raises:` block — the CSV upload is not retried after a transport error
  or 5xx (uncertain outcome; a resend could duplicate accepted data), so it
  raises naming the open job, which is left open (#2003 S4-6). Test coverage for
  the no-resend rule is widened to more transport exceptions and each retryable
  5xx (S4-2), and `is_connected()` is now pinned on the refresh-token-present
  path (it is refresh-token-independent) (S4-4).

- `DatabaseConnection` no longer echoes the stored password in validation
  error output (#1911, follow-up to #1490/#1808). A nested server connection
  with an invalid field (for example an out-of-range port) was rejected by a
  single model-level validator whose error `input` is the whole connection
  mapping, so `ValidationError.errors()` and `.json()` carried the plaintext
  password even though `hide_input_in_errors` redacted `str()`/`repr()`. The
  server requirements (host, port, username, password presence, database name)
  are now per-field validators, so a rejection reports against the offending
  field with only that field's value as its error input; a thin model validator
  keeps the same requirements for assignment paths. The RFC 1123 host rule
  (underscores rejected) and all error messages are unchanged. Also finishes
  the #1490 follow-ups: the shipped `configs/client` entries are validated by a
  test, stale password-strength references are removed from the configuration
  docs, and the server-field and database-length error tests assert their
  messages.

- Salesforce Bulk API upload failures now name the open job so the "check or
  close the open job" migration advice is actionable (#2003 S3-1). Both the
  transport/5xx `ConnectorError` and the 4xx-status `ConnectorError` from
  `_bulk_upload_data` now include the job id and log it at WARNING (it was only
  at INFO on job creation). The bulk-transfer error message now reads "after N
  transfer pass(es)" instead of "after N attempts" — the count is retry passes
  through the loop, not HTTP sends (one pass can send twice via a 401 refresh
  replay) (#2003 S4-1).

- New file/directory creators outside `siege_utilities.files` now refuse unsafe
  new component names, and a CI guard keeps it that way (#1763, follow-up to
  #1716/#1737). The seven caller-supplied-path writers the #1716/#1737 review
  named — `config.paths.ensure_directory_exists` (now sharing the `files`
  helper's rejection contract), `config.directories.create_directory_structure`
  (structure keys), `config.clients.save_client_profile`,
  `config.google_account_registry.GoogleAccountRegistry.save` and
  `save_google_account_profile`, `config.data_source_registry.save_to_yaml`, and
  `core.logging` log-file/dir creation — now route through
  `reject_unsafe_new_directory_names` / `reject_unsafe_new_file_path`, so a new
  component with a C0/DEL/C1 control character or a lone surrogate raises
  `PathSecurityError` and nothing is created. Five `files.validation` messages
  that echoed raw paths now use `repr()`. A new AST guard
  (`scripts/check_new_file_creators.py`) scans the whole package and fails CI on
  any unguarded creator, so a new raw `Path("x").mkdir()` anywhere is rejected.
  **Scope note (see the guard's module docstring and
  `scripts/new_file_creators_allowlist.json`):** a literally empty allow-list
  would require routing all ~175 creators at once; following the #1709 precedent
  the issue cites, "starts empty" means no blanket file-level exemptions with
  every entry justified — not zero entries. This change fixes the named sites
  and seeds the allow-list with the pre-existing creators, each justified by
  class (tempfile random names; internally-derived cache/output dirs; the
  geo/reporting/analytics deferral the #1716 review explicitly accepted). The
  result is zero *unlisted*; draining the seed toward zero is tracked in #2513.

- `atomic_write_with_staging` now rejects an over-long destination name early,
  before writing anything, with a `ValueError` naming the 255-character
  filesystem component limit (NAME_MAX), instead of running the Spark write and
  then failing mid-flight with a raw "File name too long" when the derived
  `.<name>_staging_<uuid>` / `<name>_backup_<uuid>` names overflow it (#2076).
  Its docstring now also documents the brief empty-destination replace window
  (an existing empty destination is removed and replaced without a backup, so a
  reader can see it absent until publish completes) and pins that an unwritable
  destination parent surfaces as a `PermissionError` (an `OSError` subclass).

- `atomic_write_with_staging` re-checks the destination immediately before
  publication under the refusing modes, not only before the Spark job (#2037,
  follow-up to #1840). A concurrent writer that creates the destination during
  the job is now refused — `mode='error'`/`'errorifexists'` raise
  `FileExistsError`, `mode='ignore'` discards the staged output and returns —
  instead of the previous behaviour, which backed up and replaced it. The
  re-check narrows the race window to the final rename; it is not an atomic
  compare-and-swap, so a creator between the re-check and that rename is still
  not caught. Also documented, without a behaviour change: two concurrent
  calls sharing one freshly created `staging_directory` can leave the (now
  empty) staging root in place — only the call that created it removes it, and
  only if empty at that moment (the #1840 contract) — and the cleanup warning
  names the root so the caller can remove it; and the decision to raise
  `FileExistsError` here rather than leak Spark's `AnalysisException` like the
  sibling writers is recorded in the docstring.

- DuckDB 2.0 compatibility restored and the `<2.0` stop-gap pin (#1861) lifted
  to `<3.0` (#1862). The split-out DuckDB Python client changed two internals
  the `DuckDBEngine` relied on: it now (a) enforces a stricter per-connection
  result lifecycle — a prior `execute()` result left unfinished raises
  `ResourceInUseException` when the connection next runs — and (b) emits comment
  tokens from `duckdb.tokenize()` that 1.x did not. Internal metadata probes in
  `DuckDBEngine._statement_returns_rows` and the spatial-upload path now drain
  their results with `fetchall()`, and the `EXECUTE` prepared-name extraction
  skips comment tokens instead of assuming the name is `tokens[1]`. Both changes
  keep DuckDB 1.x working. The round7/8/9 class-hardening suite passes on both
  1.5.6 and 2.0.0.

- `FacebookBusinessConnector.get_page_insights` is more diagnosable (#1918,
  follow-up to #1774/#1435). An unparseable `end_time` on a **requested** metric
  now raises a `ValueError` that names the page and metric instead of a bare
  `datetime` message. A requested metric absent from the response (an all-NaN
  column) and a returned metric that was not requested (dropped) are each now
  logged at warning level, naming the metrics — previously both were silent, so
  a misspelled or retired metric name produced an all-NaN column with nothing in
  the logs. No change to the returned DataFrame's shape or values.

- `FacebookBusinessConnector.get_ad_insights` takes an optional `time_increment`
  (default `1` = daily, unchanged) so callers can request coarser granularity
  (an int number of days, or `'all_days'`/`'monthly'`) (#1918). The docstring
  now warns that `reach`, `frequency`, `cpm`, `cpc` and `ctr` are **not additive
  across days** — summing/averaging daily rows does not give the range-level
  figure; request a coarser `time_increment` so the API aggregates server-side.

- `FacebookBusinessConnector` correctness follow-ups (#1918, cont.). (1)
  `get_ad_accounts` referenced `facebook_business.adobjects.user.User` while
  that submodule was never imported, so the SDK did not bind it transitively and
  the call raised `AttributeError: module 'facebook_business.adobjects' has no
  attribute 'user'`; the submodule is now imported explicitly. (2)
  `get_page_insights` drops a value entry that has no `end_time` and logs a
  warning (naming the page and metric), instead of keying every such entry by
  `''` and collapsing them into one row where later values overwrote earlier
  ones.

- Choropleth legends now make class-boundary inclusivity explicit (#1950).
  Adjacent classes printed shared endpoints as plain text (`0.0 – 2.0`,
  `2.0 – 32.0`), so a reader could not tell which class a value equal to the
  shared boundary belonged to. Every classification backend (`pd.qcut`,
  `pd.cut`, and Fisher–Jenks via numpy or mapclassify) is upper-inclusive, so
  the legend now uses interval notation: the first class is lower-inclusive
  `[lo – hi]` and every later class is lower-exclusive `(lo – hi]`. A value on a
  shared boundary belongs to the range that closes it (the lower class), which
  the notation now states. **Note:** anything parsing choropleth legend label
  text must strip the leading `[`/`(` and trailing `]` before reading the
  bounds. The heatmap legend is a continuous colour-gradient key (no discrete
  class assignment), so it is unchanged.

- Geo parquet caches and stores no longer raise a bare `ImportError` on a
  `[geo]`-only install that has no parquet engine (#2006, extending the
  crosswalk-cache fix #1994). A new `siege_utilities.geo._parquet_engine`
  helper centralises the policy: **cache** paths (`pl_downloader` geo/segment
  caches) treat a missing engine as a cache miss — one warning, re-derive the
  data, skip the write — so an optional-engine gap never turns a fetch into a
  failure; **store** paths (`TemporalDataStore` construction and
  `stage_census_boundaries` local staging) now raise a named
  `ParquetEngineMissing` (a subclass of `ImportError`) that says to install
  pyarrow or fastparquet, rather than failing deep inside `to_parquet` and
  risking silent data loss. The Spark staging path is unchanged (it writes
  parquet natively).

- A broken PROJ install no longer surfaces as a bogus `spatial_join` CRS
  mismatch (#1921). When PROJ's data directory is missing or unreadable,
  pyproj can report even a known-good value such as `EPSG:4326` as a
  `CRSError`; `_same_crs` used to swallow that as "not the same CRS", so the
  caller saw `CRS mismatch in spatial_join ... Reproject one input` with advice
  that could not help. `_same_crs` now probes the known-good `EPSG:4326` on the
  error path: if that also fails, PROJ itself is misconfigured and an
  actionable `RuntimeError` naming the PROJ data directory is raised; a
  genuinely unparseable value (with PROJ healthy) still reports a mismatch as
  before.

- Report branding: headings now resolve to the correct bold face for every
  built-in ReportLab family (#2020 item 1). The heading font was built as
  `f"{family}-Bold"`, which is `Times-Roman-Bold` for `Times-Roman` (the real
  face is `Times-Bold`) and `Symbol-Bold`/`ZapfDingbats-Bold` (no such fonts),
  so headings silently fell back to the plain weight; a lookup table now maps
  the standard-14 families to their real bold face (or the plain font where
  none exists) and keeps the `<family>-Bold` convention for registered custom
  fonts.

- Report branding: body text and the table grid now get the same contrast
  floor/warning as the header row (#2020 item 2). A body `text_color` that
  fails the WCAG AA text floor on the table body (e.g. `'#FFFFFF'` on the white
  body) is warned about rather than drawn silently near-invisible, and the grid
  falls back to black — which always shows on the white body — when a light
  primary and a light text colour would otherwise leave the rules at ~1.0
  contrast. Branding is kept matplotlib-independent by design (#2020 item 3):
  the accepted colour forms depend on whether matplotlib is installed, but the
  portable core (six-digit `#rrggbb` hex, `0x`/integer, RGB three-float tuples)
  parses identically either way; the alpha forms and matplotlib-only names are
  documented as matplotlib-dependent rather than forcing a hard matplotlib
  dependency.

- Batch geocoder follow-ups from the #1526 review (#2039). A numeric
  `street`/`city`/`state` on a directly-constructed `AddressInput`
  (e.g. `AddressInput(street=123)`) is now coerced to its text form instead of
  being dropped silently by `one_line`'s string filter; an integral float such
  as `2134.0` renders as `2134`, and non-numeric non-string values (None, NaN,
  pandas NA, lists) are still omitted rather than turned into a `str()` of
  themselves. The TAMU backend now distinguishes its failure modes: an invalid
  API key (HTTP 401), rate limiting (HTTP 429) and a network timeout each get a
  distinct reason prefix instead of the same generic "TAMU request failed", so
  a caller can tell them apart (the underlying message and URL redaction are
  preserved).

- `siege_utilities.testing` runner and environment helpers now behave as their
  docstrings describe (#1603). `build_pytest_command(module=...)` expands the
  module glob (anchored to the repo root) and appends real test files instead
  of handing an unexpanded `tests/test_core_*.py` to a shell-less subprocess
  (which made pytest exit 4); a module that matches nothing, an unknown module,
  and an unknown `mode` now raise `ValueError` instead of silently running the
  whole suite. `mode="smoke"` selects `-m smoke`, `mode="integration"` is
  supported, and the dead `"cov" in cmd` check in `run_test_suite` is replaced
  by `mode == "coverage"`. The historical `discovery` module (whose
  `tests/test_package_discovery.py` was removed in #113) now maps to
  `tests/test_package_metadata_contract.py`. `run_command` drains stdout and
  stderr via `communicate()` so a child filling the stderr pipe can no longer
  deadlock the log-file branch, and a timeout in either branch is converted to
  a logged `False` rather than raising `TimeoutExpired`. `check_java_version`
  parses the Java major version numerically and checks it against the installed
  pyspark major, so Java 17 GA (`version "17"`) and Java 21 are accepted for
  Spark 4.x while Java 8/11 are no longer reported as compatible there.

- Database config hardening follow-ups (#2018). `get_spark_database_options` no
  longer forwards the `timeout`/`pool_size` config-metadata defaults as JDBC
  options — no supported driver defines them, so they were inert and
  misleading (set a driver-specific timeout under its own option name in
  `spark_options` instead). `save_database_config` now refuses to save a config
  whose name normalizes to the same `DB_<NAME>_PASSWORD` variable as an existing
  config (e.g. `analytics-db` vs `analytics_db`), which would have silently
  shared one secret. `load_database_config` no longer echoes an unset,
  unbraced reference-shaped password (e.g. `$ecretX`) in its error — the value
  could be a literal password; braced `${VAR}` managed references still name
  the variable so it can be set.

- `GoogleWorkspaceClient.from_account` now refuses a deactivated OAuth
  integration before starting any OAuth flow (#2014). When the account resolves
  credentials through a `Person`'s `OAuthIntegration`, an integration with
  `is_active=False` raises a named `ValueError` instead of launching a fresh
  OAuth flow. Token *expiry* is deliberately not gated here — an active
  integration with an expired token still reaches the refresh flow.

- `UserConfigManager.export_config` is now secret-safe by an explicit allowlist
  instead of a denylist (#1658). It previously serialized the whole
  `UserProfile` and popped five known secret/path fields, so a future
  credential-bearing field would have been exported until someone remembered to
  add it to the denylist. Export now writes only the fields in
  `_EXPORT_SAFE_FIELDS` (username, email, full_name, github_login,
  organization, and the non-secret preference/technical settings), so any newly
  added field — secret or not — is excluded by default. The `0600`/atomic POSIX
  write is unchanged.

- `TemporalTimeseriesBuilder` no longer raises an internal pandas error for
  exotic `boundary_id` types (#1897). The single-pass grouping maps ids with
  `Index.get_indexer`, which raises `InvalidIndexError` for overlapping
  `Interval` ids; it now falls back to the previous per-id elementwise `==`
  match for that case, matching the old loop exactly. Supported id dtypes
  (int64/`Int64`, float, `bool`, `object`/`string` with `pd.NA`, tz-naive and
  tz-aware datetimes, `category`, non-unique index; tuple ids grouped by
  equality) are now covered by the equivalence tests.

- Network reads in the geo providers are now bounded by a timeout (#1572).
  `GADMProvider.get_boundary` previously handed a remote `/vsicurl` URL to
  `gpd.read_file`; GDAL has no overall timeout there, so a stalled server hung
  the caller indefinitely. It now downloads through the bounded
  `files.remote.download_file` to a temp file and reads that locally (keeping
  the `/vsizip` VFS for zipped admin levels). `PostGISConnector` passes
  `connect_timeout` to `psycopg2.connect`. The `censusgeocode` dependency
  exposes no timeout hook, so its limitation is documented rather than patched
  with a version-fragile workaround. The `check_unbounded_io` CI guard now also
  flags `psycopg2.connect` without `connect_timeout` and
  `read_file`/`read_csv`/… of a remote (http) argument, so the discipline can't
  regress.

- The NLRB cache no longer serves a partial fetch as complete (#1610). Fetch
  `errors` now round-trip through the cache (so a partial result reports
  `success == False` instead of coming back with `errors == []` /
  `success == True`), and `NLRBLoader.load` caches only a fully-successful
  result — a partial (some records but one source errored, e.g. a data.gov
  503) is no longer pinned for the 30-day TTL and re-served as complete.

- `NLRBDataClient._reconcile` no longer collapses distinct records (#1610).
  ULP charges were keyed on `case_number + allegation[:50]`, so two different
  charges on a case that shared a long allegation prefix merged to one, and
  elections keyed on `case_number + tally_date` merged every election with a
  missing tally date. Dedupe also ran within a single source. ULPs now key on
  the full allegation plus charge date and elections on disambiguating tally
  fields; keys are claimed only after each source is processed, so records
  within one source are never deduped while cross-source duplicates still
  prefer the higher-priority source.

- NLRB NxGen fetches are hardened (#1610). `NLRBNxGenClient.fetch_case` now
  rejects an empty case number and URL-encodes the case number it interpolates
  into the search URL (a `&` or `#` previously changed the query), and
  `NLRBDataClient.fetch_all` no longer calls NxGen with an empty case number —
  NxGen is a per-case search with no bulk endpoint, so the blind empty scrape
  that merged an unfiltered listing is dropped.

- NLRB closed subregional case prefixes 33, 34 and 36 now roll up to their
  current parent regional office in `assign_region` / `region_summary` instead
  of resolving to "Unknown" (#1610). Per the NLRB 2012 field-restructuring
  notice (77 FR 72886): Subregion 33 Peoria → Region 25 Indianapolis,
  Subregion 34 Hartford → Region 1 Boston, Subregion 36 Oregon → Region 19
  Seattle. Region 23 is not named in that notice and is deliberately left
  unmapped rather than guessed. (The region-28/21/32 table errors the issue
  cited at v4.0.0 were already corrected on `develop`.)

- `check_dependencies()` no longer reports a stale, hardcoded list: it dropped
  `pymysql` / `cx_oracle` / `pyodbc` (never dependencies) and now checks the real
  optional distributions, reconciled with `pyproject.toml` and guarded by a test
  that fails if the table drifts from the declared extras (#2394).

- `geo.s2_utils.s2_index_points` and `geo.h3_utils.h3_index_points` now
  range-validate each point's latitude/longitude (via the same
  `_geographic_crs._check_coordinate` the polygon/GeoSeries paths use), so an
  out-of-range or transposed coordinate raises instead of being silently
  mislocated into a valid-looking wrong cell. `geo.spatial_runtime`'s Sedona
  availability flag is documented as advisory (import-only, not proof of
  `registerAll`) (#2407).

- `analytics.scoring.HealthScorer.score` now derives the trend and its
  direction from the **reported (rounded) composite** and the rounded trend,
  so the direction can no longer contradict the displayed numbers (a reported
  70.0 against a previous 70.0 is "stable", not "improving" off a sub-0.01
  raw difference). `previous_score` is also validated to `[0, 100]` (the idiom
  rejects NaN and inf), so a non-finite or out-of-range value raises instead of
  producing a garbage trend/direction (#2406).

- `survey.crosstab` LONGITUDINAL `Δ (change)` column now carries the
  percentage-point change in `View.pct` (matching the percentage unit the
  period columns render in) with the raw-count delta kept in `View.count`,
  mirroring `survey.waves.compare_waves`. Previously the delta was a
  raw-count difference with `pct=None`, so it rendered on a different scale
  than the period columns it sat beside (#2404).

- `survey.render._select_chart_type` switches a CROSS_TAB to a heatmap on the
  number of **row categories**, not the number of break-value columns
  (`len(chain.views)` counted columns), so a many-category question broken by
  a low-cardinality variable now flips to a heatmap as intended (#2405).

- `survey.render._build_map` aggregates (row-sum) across **all** break columns
  for the choropleth value instead of using only the first column, which
  silently dropped every other break column from the map (#2405).

- `survey.significance.column_proportion_test` no longer raises `IndexError`
  when a banner has 27+ break columns: column labels continue past `Z` as
  `AA`, `AB`, … (identical to the previous behaviour for the first 26
  columns) instead of indexing a 26-element letter list (#2386).

- `analytics.forecast.ForecastAnalyzer.analyze` no longer raises `ValueError`
  when every actual is zero. It now returns an insufficient-data overall
  result (MAPE/bias `None`, grade "Insufficient data"), consistent with the
  per-category and per-period paths that already handle that condition (#2386).

- `reporting.wave_charts.heatmap` no longer annotates a missing-in-wave cell
  with the literal "nan"; non-finite cells are left blank, matching the
  masking in `reporting._heatmap` (#2386).

- `DynamicsConnector` batch upsert now reports the record **GUID** in
  `UpsertResult.created_ids` / `updated_ids` (extracted from each `$batch`
  response part's `OData-EntityId` / `@odata` link), matching the other
  connectors. It previously reported the match-field VALUE (e.g. an email),
  so downstream id-based calls in a cross-CRM pipeline silently targeted
  nothing; the match-value fallback is kept only when no id is parseable
  (#2408).

- `development.architecture` packaging generators: parse the `setuptools.setup(...)`
  attribute-call form (not only the bare `setup(...)` name), write output
  atomically so a pre-existing `requirements.txt` is never truncated to 0 bytes,
  and TOML-escape metadata so a quoted description no longer yields invalid TOML
  (#1594).

- `distributed.hdfs_operations.sync_directory_to_hdfs` no longer nests a synced
  directory one level too deep (`<subdir>/<name>/<name>`), and verification now
  asserts the actual target path instead of a just-created directory, so a
  failed sync can report failure (#1601).

- `config.models.person`: redacted exports (`to_dict(exclude_sensitive=True)`)
  now include `@computed_field` values (minus sensitive ones) instead of
  dropping them (#1857).

- `survey.crosstab.build_chain` LONGITUDINAL tables no longer order period
  columns lexicographically (`W1, W10, W2, …`), which took the delta between
  the first and the lexicographically-last period (`W9`) instead of the true
  last (`W10`). Periods are now placed in true chronological order — a natural
  numeric-aware sort by default, or an explicit `period_order=[...]` — mirroring
  the date-ordered `waves.compare_waves` path; an incomplete `period_order`
  raises `CrosstabInputError` (#2359).

- `scripts/check_secure_writes.py` no longer over-matches the bare substring
  `refresh` when deciding whether a write scope is a credential write. Its
  SECRET regex `refresh` alternative matched benign identifiers
  (`refresh_complete`, `refresh_failed`, `refresh_interval`, `last_refresh`)
  and spuriously flagged ordinary public-JSON writes as `credential-write`
  violations. It is narrowed to `refresh[_-]?token`; a real refresh token still
  matches (also via `token`), and the other credential words are unchanged. An
  over-matching gate erodes trust the same way a vacuous one does (#2285).

- `SnowflakeConnector.upload_dataframe` now passes `use_logical_type=True` to
  `write_pandas` (at both the insert and staging-load call sites) when the
  installed SDK accepts it, detected from the function signature rather than a
  version string. Without it `write_pandas` writes `datetime64` columns as raw
  Parquet integers, so naive and tz-aware timestamps loaded into
  `TIMESTAMP_NTZ`/`TIMESTAMP_TZ` as out-of-range dates or "Invalid date". On an
  older SDK that cannot accept the keyword, a frame with datetime columns now
  logs a warning and continues (no call fails, so this is not breaking).
  Timedelta columns are unaffected — the auto-create mapping deliberately gives
  them `VARCHAR` (#1484 item 1) (#1884).

- The S2 cell-ID helpers (`s2_cell_id_to_uint64`, `s2_cell_id_to_int64`,
  `s2_cell_id_to_token`, `s2_parent`, `s2_children`, `s2_kring`, `s2_distance`,
  `s2_cell_to_boundary`, `s2_uint64_to_cell_id`) now reject non-integral inputs
  with `TypeError` via `operator.index` instead of silently truncating a float
  with `int()`. A float64 cannot represent most 64-bit cell IDs exactly, so
  truncation returned a result for the wrong cell (e.g. `s2_cell_id_to_uint64(1.5)`
  returned `1`). numpy integer types are still accepted (#2019).
  **Migration:** callers that passed float cell IDs must pass integers (or hex
  token strings); such calls now raise instead of returning a wrong-cell result.

- `analytics.forecast._compute_accuracy` no longer reports `inf` for MAPE or
  bias on finite inputs whose naive sum overflows: the means are now formed
  with exact power-of-two scaling, so a finite mean-times-100 stays finite
  while ordinary results are bit-identical. The means are computed in Python
  `float` space, so a NumPy `float16` MAPE above ~655% round-trips instead of
  overflowing to `inf`, and the grade and bias direction are now derived from
  the reported (rounded) values rather than the unrounded ones (#1960, #1961).

- `core.logging` no longer resets a managed logger's level on every
  `get_logger()`. The library-default setup (NullHandler + `propagate=True`,
  level left at the logger's own `NOTSET`) is now established only on first
  init. Re-applying `setLevel(NOTSET)` on each call clobbered a level set by the
  host or by a test's `caplog.set_level(...)`; under a root raised above WARNING
  (e.g. a test suite's CRITICAL root) that silenced the library's own WARNING
  records before emission, so `caplog`/host handlers captured nothing. A leaked
  level/propagate from a cleared shared config is still restored by
  `temporary_logging_config` on exit (#1548/#2055 follow-up).

- `WikidataGazetteer` and `RDHClient` (redistricting data hub) no longer raise
  `AttributeError: '...' object has no attribute '_closed'` from `__del__` /
  `close()` when their `__init__` dependency guard (missing `requests`/`shapely`)
  raised before the instance was fully built. The `_closed` sentinel is now set
  as the first line of `__init__`, and `close()` reads it defensively
  (`getattr(self, "_closed", True)`), so teardown of a partially-constructed
  instance is a clean no-op. This fixes the collection/teardown error the geo
  lazy-load sweep (#2295) exposed.

- The declared `django` floor in the `geodjango`/`dev`/`all` extras is raised
  from `>=4.2.0` to `>=5.1` to match the GeoDjango models, which use
  `CheckConstraint(condition=...)` — a keyword added in Django 5.1. The old
  floor was import-incompatible: installing `siege-utilities[geodjango]` on
  Django 4.2/5.0 and importing the geo models raised `TypeError` at import
  time. A new guard (`tests/test_1633_django_floor.py`) ties the declared floor
  to the `condition=` usage so it cannot silently drift below the code again
  (#1633).

- `files.operations.atomic_write_shapefile` now removes stale companion files
  left by an earlier write of the same stem (e.g. a leftover `.cpg`/`.qix` the
  new write does not produce), so a reader never pairs fresh geometry with
  stale metadata; its docstring also documents the per-sidecar publish
  semantics (#1516). Only recognised Shapefile sidecar suffixes at the exact
  target stem are swept.

- `files.operations.safe_json_write` now serializes to a string before touching
  the filesystem (#1516): a non-serializable value raises before any temp file
  is created, so the original is untouched and no partial temp is left behind.

- Reporting chart engine: the >5 MB PNG "reduce quality" path re-rendered into a
  fresh buffer instead of overwriting the existing one, which left a corrupt
  double-PNG (trailing bytes after `IEND`) that was never smaller; the reduced
  render is kept only when it is genuinely smaller. Chart methods that open a
  matplotlib figure now close it on their error path, fixing a figure leak in
  long-running processes (#1615).

- Reporting: `BaseReportTemplate` branding-logo disk cache is now keyed on the
  URL hash alone, so a cached logo is reused across report builds even when the
  response `Content-Type` disagrees with the URL suffix (previously re-fetched
  on the first page of every build); logo downloads are size-bounded (#1593).

- CI now runs a class guard (`scripts/check_sql_fstring.py`, `static guards`
  job) that fails on any `.execute`/`.sql`/`.query`/`read_sql*` call whose first
  argument is an f-string, `%`-format or `+`-concatenation with an interpolated
  value not produced by a vetted helper (`validate_sql_identifier[_in]`,
  `_quote_ident`/`quote_ident`/`_quote_object_name`, `int()`/`float()`, or a
  module constant). Existing audited sites are enumerated in a reviewed
  allow-list (`scripts/sql_fstring_allowlist.json`); the check asserts zero
  unlisted instances and also fails on a stale allow-list entry (#1563).

- `distributed.spark_utils.reproject_geom_columns` now validates each geometry
  column name as a safe identifier present on the DataFrame before
  interpolating it into the Spark `expr()`, closing an injection via a crafted
  column name (#1563).

- `geo.gazetteers.census_gazetteer.CensusGazetteer._fetch_polygon` now rejects a
  non-alphanumeric GEOID before building the TIGERWeb `where` clause (#1563).

- The sample-data registry constants `SAMPLE_DATASETS`, `CENSUS_SAMPLES` and
  `SYNTHETIC_SAMPLES` now import on a no-extras install (#1616). They are pure
  data but were registered from the pandas-importing `reference.sample_data`
  module, so a core install got a dependency *stub function* — e.g.
  `siege_utilities.SAMPLE_DATASETS.keys()` raised `AttributeError: 'function'
  object has no attribute 'keys'`. They now live in the dependency-free leaf
  `siege_utilities/reference/_sample_catalog.py` (re-exported from
  `sample_data` unchanged) and register with no deps, resolving to the real
  dict/lists; the generator functions stay gated behind `[data]`.

- `distributed.spark_utils.export_pyspark_df_to_excel` now writes through
  `atomic_write_path`, so an interrupted export cannot leave a truncated
  `.xlsx` at the final path; its `scripts/atomic_write_allowlist.json` pin is
  removed (#1707 item 1).

- Engine parity for `join` column collisions and `filter` NaN handling, per
  `docs/engines/INVARIANTS.md` (#1546):
  - `SparkEngine.join` renamed nothing on a non-key column collision, returning
    two identically named columns that could not be selected. It now renames
    them with the same `_x`/`_y` suffixes `pandas.merge` uses, so the tabular
    `join()` result is identical across Pandas/DuckDB/PostGIS/Spark. (The doc's
    `join` note is corrected from `_left`/`_right` to the actual `_x`/`_y`; the
    separate `spatial_join` keeps `_left`/`_right`.)
  - `PandasEngine.filter`, `DuckDBEngine.filter` and `PostGISEngine.filter` ran
    `df.loc[condition]`, which raises `ValueError` for a float/object mask with
    NaN (the output of `str.contains` on a column with nulls). NaN/NA in the
    condition is now treated as False on every engine (Spark already excludes a
    null condition), via a version-robust coercion that avoids the pandas 3.x
    object-downcast break.

- The pure LakeBase string helpers `build_jdbc_url`, `parse_conninfo`,
  `build_pgpass_entry` and `build_lakebase_psql_command` now import and work on
  a no-extras (or `[databricks]`-without-pandas) install (#1616). The
  `databricks` package `__init__` eagerly imported `dataframe_bridge` (→ pandas)
  and `auth`/`secrets`/`session` (→ databricks-sdk/pyspark), so even
  `from siege_utilities.databricks import build_jdbc_url` raised
  `ModuleNotFoundError: pandas`. The subpackage `__init__` is now lazy
  (PEP 562 `__getattr__`), and the pure helpers register with no deps; the
  Spark/pandas bridges and SDK features stay gated behind their extras.

### Security

- `ZohoConnector.upsert_records` now rejects a null subform identity/control
  field (`id` or `_delete`) with `ConnectorError` before any request. The
  shared sanitizer preserves a nested explicit null, but for a Zoho subform a
  null `id` makes the API append a new row instead of updating the existing
  one, and a null `_delete` deletes the row — so a null that slipped in
  silently changed update/delete intent. Ordinary nullable data leaves still
  pass through as JSON null (#1816).

- Third-party ZIP archives are now extracted through bounded, streaming helpers
  so a zip bomb cannot fill the disk or exhaust RAM (#1583). `files.paths`
  gains `_safe_extractall` (total-uncompressed-size + member-count bound, then
  streams each member in bounded chunks) and `_stream_zip_member`
  (bounded single-member stream); both cap the *real* decompressed stream, not
  just the Zip header's declared `file_size`. The NCES (`geo.providers.nces_download`),
  RDH (`geo.providers.redistricting_data_hub`) `extractall` sites and the QCEW
  (`economic.bls.qcew`) / NCES (`education.nces.files`) whole-member
  `dst.write(src.read())` reads now go through these helpers. The swmaps read
  path was already fixed; the CI AST class-guard for extract/read sites remains
  tracked (#2390 follow-up).

- `files.operations` path-safety validation now fails **closed**: the per-call
  `validate_*` import, which 15+ public ops wrapped in `try/except ImportError`
  and fell back from to a bare `Path(path)` (silently skipping traversal /
  sensitive-path checks), is centralized in one `_require_path_validation()`
  helper that **raises** when the validation module is unavailable instead of
  operating on an unvalidated path (#2393).

- CRM single-record write sinks now validate the identifiers they interpolate
  into REST paths. `SalesforceConnector`/`DynamicsConnector`/`ZohoConnector`
  `create_record`/`update_record` (and `ZohoConnector.upsert_records`) passed
  `object_type` and `record_id` into the request path unvalidated, while the
  bulk upsert sinks were hardened (#2227, #2228). A value carrying a path,
  query or OData-navigation delimiter could retarget the request; these sinks
  now call `_validate_identifier(object_type)` and the new
  `_validate_record_id(record_id)` before building the path (#2386).

- `HubSpotConnector` now validates the `object_type`, `record_id` and
  association segments it interpolates into REST paths (`create_record`,
  `update_record`, `upsert_records`, `get_associations`, `create_association`,
  `remove_association`, list/search) via the new `_validate_path_segment`,
  which rejects only breakout/navigation characters and so still admits the
  varied HubSpot id forms (custom object-type ids like `2-12345`, public ids
  like `Z7q!9xA`). Previously it imported no validator at all (#2408).

- `config.models.person`'s export redactor (`_strip_sensitive_fields`, used by
  `Person.to_dict(exclude_sensitive=True)` / `to_yaml`) now traverses
  `set`/`frozenset`/`collections.deque`, `types.MappingProxyType`, and
  slots-only objects. These shapes were not traversed, so a secret inside them
  (a URL userinfo password, or a value under a sensitive key) was exported
  verbatim while the same secret in a `list`/`tuple`/`dict` was redacted
  (#2011 item 3). Set-like containers serialize to a list and a `MappingProxyType`
  to a dict, matching the existing `list`/`dict` handling. Slot traversal
  skips the serialization leaves `_convert_to_yaml_safe` handles by value
  (`Path`/`datetime`/`Enum`/`SecretStr`/`SecretBytes`) so the export round-trip
  is unchanged.

- CI workflow hardening (#1621): `ci.yml` now declares a top-level
  `permissions: contents: read` (only the `documentation` gh-pages job elevates
  to `contents: write`); third-party actions `codecov/codecov-action` and
  `peaceiris/actions-gh-pages` are pinned to full commit SHAs; and uv is
  installed via the SHA-pinned `astral-sh/setup-uv` with a pinned uv version
  instead of an unpinned `curl … | sh`.

- `connectors.salesforce.SalesforceConnector`'s composite-upsert path now
  validates `object_type` and `match_field` with the shared
  `_validate_identifier` before interpolating them into the REST path
  `/services/data/<ver>/composite/sobjects/{object_type}/{match_field}`. The
  SOQL builder validated identifiers on the read path, but this write sink did
  not, so a crafted value could break out of the path segment. Validation now
  happens before any request is issued (#2228, the #1699 sub-item b sink;
  sibling #2227 did the same for Dynamics).

- Census API error paths no longer leak a malformed or pasted API key.
  `geo.census.api.CensusAPI` builds the request URL with `&key=<api_key>`
  appended unencoded, so a `requests` exception's URL carried the key verbatim;
  a key containing quotes, a leading/inner space or tab, `&`, `#`, `<>`, or a
  `Bearer ` prefix made `redact_url_secrets` stop at the first delimiter and
  leak the tail into the raised `CensusAPIError`/`CensusServerError`. The
  request/parse error paths now redact the configured key as a whole value
  (via `redact_secrets(values=...)`), whatever characters it contains (#2013).

- `core._http.redact_secrets` now masks two URL credential shapes it previously
  echoed verbatim: plain (unencoded) URL userinfo
  (`https://user:PASSWORD@host`), and a percent-encoded nested OAuth `code`
  (`...%3Fcode%3D<value>`, at every nesting depth). The userinfo pattern was
  applied only inside percent-encoded layers, and the decoded query-layer scan
  did not treat `code` as a credential name even though the top-level `?code=`
  form already did. A connector error or log line echoing such a URL no longer
  leaks the password or authorization code. Ordinary non-URL `code`/`key`
  fields are unaffected (#1987).

- `core.sql_safety.validate_sql_fragment` now rejects **any** function call in a
  free-form SQL fragment (allowlist posture), not just the structural
  DDL/DML/comment keywords of the old denylist (#1563). DuckDB/PostgreSQL
  file and environment readers — `read_text`, `read_csv`, `read_parquet`,
  `glob`, `getenv`, `pg_read_file`, `lo_import` — could previously pass the
  denylist inside a WHERE fragment and act as a blind-exfiltration oracle
  (the row returns or not), leaking any file or environment variable the
  process can read. SQL keyword operators that legitimately precede `(`
  (`IN`, `NOT IN`, `EXISTS`, …) are still accepted; parameter-bound structured
  filters remain the preferred alternative to free-form fragments.

### CI

- The public API contract compare now tracks the public surface of subpackages
  that re-export names through their own lazy registry, starting with
  `siege_utilities.geo` (#2072). `generate_public_api_contract.py` merges each
  tracked subpackage's public names into the manifest under `<subpackage>:<name>`
  keys (e.g. `geo:CrosswalkUnavailable`), so they go through the same comparator,
  allow-list and release-impact policy as top-level names. A name added to
  `siege_utilities.geo.__all__` is now reported as an addition and fails a
  patch-level release impact; previously the compare built a manifest for the
  top-level package only and reported "Added symbols: 0". The tracked set is the
  `_TRACKED_SUBPACKAGES` constant (shared by baseline and candidate), and a
  subpackage absent from the published baseline is skipped there rather than
  erroring, surfacing its surface as additions on the candidate side.

- The `notebook-governance` job now EXECUTES the 11 governed notebooks that
  previously ran in no lane (#2390, follow-up to the #2389 coverage map): the 6
  geo notebooks (`requires_gdal`, excluded only by the pure lane's `-k` filter)
  and the offline-heavy groups — spark (1), databricks (1), reports_integration
  (3) — which are `integration`-marked and were dropped by the pure lane's
  `-m "not integration"`. Two new steps (gated to Python 3.11, reusing this
  job's existing GDAL + `--extra all` env and the `siege-notebook-ci` kernel)
  run them offline/call-shape — no live Spark/Trino cluster, databricks
  workspace, or Google Slides creds are faked. The `release_acceptance`
  notebook (`release_seams.ipynb`) is a **documented runner gap**, not wired:
  its test asserts `SU_RELEASE_ACCEPTANCE_*` built-wheel provenance and
  fails-never-skips, so it belongs to the release pipeline, not a PR lane. The
  pure lane is unchanged (still 3.11/3.13/3.14).
  `tests/test_2390_notebook_execution_lanes.py` guards the wiring so a renamed
  function, emptied group, deleted step, or dropped `addopts=''` cannot turn a
  lane back into a green no-op, and pins the `release_acceptance` exclusion so a
  naive "cover all 12" re-add can't red every PR.

### Build

- Exact-pinned the lint toolchain `flake8==7.5.0` in both places CI installs it
  (the `dev` extra used by `uv run flake8`, and the lint-ratchet job's
  `pip install`), so local verification and CI resolve the IDENTICAL flake8
  instead of a floored moving target (#2396). Behaviour-neutral today — every
  enforced rule is a stable pyflakes/pycodestyle check (`E9,F63,F7,F82` +
  `E722,F601,F403,F405,F401,F841,F541`), and all lint lanes stay green (phase-4
  ratchet: 0/0). `tests/test_2396_lint_toolchain_pinned.py` guards that both
  pins stay exact and in lockstep. No `uv.lock` is added: the CI gdal-pin sed
  rewrites pyproject and invalidates any committed lock on the gdal-bearing
  lanes (documented at pyproject `[project.optional-dependencies].geo`), so a
  lockfile gives no parity there; ruff/mypy are not wired as CI gates.

### Tests

- Added `tests/test_2364_inpackage_unit_dirs_in_required_lane.py`, a structural
  guard that the required `test` lane keeps running the in-package unit dirs
  (`siege_utilities/{identifiers,political,schema}/tests`), that each named dir
  exists and holds at least one `test_*.py`, and that the heavy
  `integration`/`postgis` cases stay deselected. Closes the vacuous-gate gap
  left by #2364: nothing caught a revert/edit that re-stranded the identifier
  UUID5/name-spine, political readers, and migration-runner tests in zero lanes
  (#1551/#1653, #2390).

### Documentation

- The three CAGR paths now document their units explicitly (#1890):
  `TimeseriesService._cagr` and `TemporalTimeseriesBuilder._cagr` return a
  **fraction** (the unit stored in `DemographicTimeSeries.cagr`), while
  `change_metrics._calculate_cagr` / the `*_cagr_<start>_<end>` column return a
  **percentage** — a factor of 100 apart. The units are left as they are (each
  is an established stored/column contract) but are now stated at every path and
  pinned on a shared input by `tests/test_cagr_unit_contract.py`, so the 100×
  footgun is documented and any future silent drift fails the test.

## [8.0.0] - 2026-12-17

### Added

- A **schematic choropleth** geom: shade any user-defined set of named regions
  (a *frame*) by a quantity — a non-geographic generalisation of the
  choropleth. Provided by the new `SchematicChartMixin` and a matplotlib-free
  frame layer (`siege_utilities.reporting.schematic_frames`).
  - `FrameSpec` / `Region` — the frame abstraction (named polygons, with an
    optional per-region label anchor). Frames come from a layout grammar
    (`shelf_frame`, `grid_frame`, `planogram_frame`) or explicit polygons
    (`polygon_frame` / a `FrameSpec` built directly) — the custom-frame
    extension point: supply your own regions and you have a new domain with
    zero new geom code. The built-in frame library ships the cooler/planogram
    frame as the reference instance plus the trivial grid frame; further
    frames (building elevation, field, court, ring) need only a new frame, not
    a new geom.
  - `ChartGenerator.create_schematic_choropleth(frame, {region: value}, …)` —
    the general, frame-first geom. `create_region_choropleth` (tabular regions
    laid out as weighted tiles in rows) and `create_planogram_choropleth`
    (product tiles sized by facings, on shelves, with a portfolio outline) are
    DataFrame-first conveniences that funnel into it. All three are also
    exported at the top level.
  - Design language: a sequential ramp resolved from an explicit
    `sequential_colors` list → the branding config's `chart_sequential` stops →
    a ramp from the branding primary colour → an explicit `cmap` → the
    `YlOrRd` default; a **mandatory** colour-bar legend; **absence is neither
    zero nor an omitted gap** — a region with no datum is drawn as a distinct
    hatched "no data" region and excluded from the colour scale; direct
    in-region labels; and a typo guard (a value naming a region not in the
    frame is an error). The geom is pure matplotlib — no tile host, CDN or web
    font — so it renders offline / first-party-only. Purely additive and
    opt-in; no existing geom's behaviour changes (#3779, folds #3763).
- `ChartGenerator.create_facet_grid` (and the top-level `create_facet_grid`
  wrapper) renders small multiples that share **one** category order — an
  honest facet, as distinct from `create_dashboard`'s free composite where
  each panel keeps its own axis. `order_by="worst_first"`/`"best_first"`
  derives the shared order from the aggregate of each category's first-dataset
  values across panels; `category_order=[...]` sets it explicitly. Every panel
  is re-indexed onto that one order, a `None`/missing category is a gap (never
  a zero bar — absence ≠ zero), and a panel with no plottable data is dropped
  (hidden) rather than drawn as a blank box.
- `RenderSpec` — a per-channel render profile (DPI, canvas size, byte cap and
  format) with `RenderSpec.for_channel("mms"|"email")`. Its `save_figure`
  honours a hard byte cap by degrading the DPI once and, if the result is
  still over the cap, dropping the file and returning `None` so an oversized
  image is never shipped. `create_facet_grid` accepts an optional
  `render_spec` + `output_path` to route through that byte-aware save. Both
  additions are additive and opt-in; no existing chart path constructs or
  requires a `RenderSpec`.

- `ChartGenerator.create_bar_chart` and `create_line_chart` gain additive,
  opt-in design-language options; every default is unchanged, so existing
  charts render exactly as before. `direct_labels=True` suppresses the legend
  and relies on the in-place labels (for lines, each line is labelled at its
  end). `gap_policy="nan"` treats a `None` value as a gap — it becomes NaN and
  is never zero-filled (absence ≠ zero). `categorical_palette=[...]` supplies an
  arbitrary ordered list of hex colours (e.g. an Okabe–Ito set) in place of the
  built-in palette, bypassing the `chart_color_palette` enum. For horizontal
  bars, `deltas=[...]` colours each bar by the sign of its own change
  (up/down/neutral), `per_datum_colors=[...]` sets those colours explicitly,
  `glyphs=("▲","▼")` prefixes each bar's label so the up/down encoding is not
  colour-only, and `sort="worst_first"` orders by ascending delta with an
  inverted y-axis. The diverging colours resolve from the explicit argument,
  then the branding config, then a built-in default.
- `BrandingConfig` gains optional `chart_up`, `chart_down`, `chart_neutral`
  (hex) and `chart_sequential` (an ordered list of ≥2 hex stops) channels, all
  defaulting to `None`, plus `get_chart_channel_scheme()` which returns only the
  channels that are set. These feed the diverging bar colours above.
### BREAKING

- `SOQLQuery.where(...)` and `SalesforceConnector.get_objects(filters=...)`
  now render dates and datetimes as unquoted SOQL literals (#1430).
  7.0.0 sent `str(value)` in quotes (`'2024-01-01 00:00:00+00:00'`), which
  Salesforce rejects, so date and modified-since filters could not be
  expressed.
  - A timezone-aware `datetime` (including a pandas `Timestamp`) becomes
    `YYYY-MM-DDThh:mm:ssZ` in UTC. Fractional seconds are dropped, because
    the documented formats carry whole seconds.
  - A `date` becomes `YYYY-MM-DD`, also inside `in_`/`not_in` and filter
    lists.
  - A naive `datetime` (or `NaT`) and a NaN or infinite number now raise
    `ValueError` before any request. In 7.0.0 they produced a query that
    Salesforce rejected with a `ConnectorError`.

  Strings, including date-like strings, are still quoted.

  **Migration:**
  - Pass timezone-aware datetimes (for example `tzinfo=timezone.utc`) and
    finite numbers.
  - Code that caught the `ConnectorError` from such a query should catch
    `ValueError`.
  - Remove any `where_raw` workaround for date filters.

### Fixed

- Nominatim clients now honour the OSM usage policy (#1545). The public
  instance is detected by parsed hostname, so `https://nominatim.openstreetmap.org/`
  and `http://...` keep the 1 req/s floor instead of running at 20 req/s
  (both `NominatimBatchGeocoder` and `use_nominatim_geocoder`). The User-Agent
  is configurable and its default identifies the library + a project URL. The
  default country filter is now the mainland + US territories
  (`us,pr,gu,vi,as,mp`) so Puerto Rico / Guam / USVI / American Samoa /
  Northern Marianas addresses are no longer dropped.

- `populate_congressional_terms` gave the 73rd Congress `end_date`
  1935-03-04, overlapping the 74th (which starts 1935-01-03) by two months;
  the 20th Amendment ended the 73rd on 1935-01-03, so terms no longer
  overlap. Corrected the inverted Senate-class comment to match the code
  (#1629).
- `trino.federation` builders (`build_trino_federation_view_sql`,
  `build_trino_schema_and_view_sync_sql`) terminated statements with `;`,
  which Trino's client/REST protocol rejects (`mismatched input ';'`) — only
  the interactive CLI strips it. Statements are now returned without a
  terminator, so programmatic `cursor.execute` works (#1609).
- `crosswalk_analytics` could not consume its own `get_crosswalk()` output:
  it read a `weight` column but the client emits `area_weight`, so
  `compute_boundary_stability`/`build_reallocation_chain` raised KeyError and
  `compute_allocation_efficiency` silently returned `n_relationships=0`
  (#1514). `_normalize_crosswalk_columns` now maps `area_weight`→`weight`, and
  a populated crosswalk with no weight column raises ValueError instead of
  reporting zero (an empty frame still returns zero metrics).

- `GADMProvider` built `gadm4.1_{ISO}_{level}.json` URLs, but GADM 4.1
  publishes `gadm41_{ISO}_{level}.json` (version digits only in the filename,
  dotted in the directory) with levels >= 1 zipped, so every international
  boundary fetch 404'd (#1600). The URL now uses the digit-only prefix, reads
  zipped levels through `/vsizip//vsicurl/`, upper-cases and validates the
  ISO-3 code, and wraps fetch failures in `BoundaryFetchError`.
- `InstagramConnector.get_posts` treated `limit=0` as falsy (unlimited);
  now `limit=0` is an explicit zero-row request (returns empty, no fetch)
  and `limit=None` means no limit, matching the cross-provider convention
  (#1834).
- `config.paths._env_path` wrongly refused EVERY operator env var that
  resolved outside `$HOME`, so a container/Airflow mount like
  `SIEGE_CACHE=/data/cache` was silently replaced by a `~`-default while
  `config.constants` honoured it — one env var, two directories (#1547).
  An explicit operator path is now honoured wherever it resolves; the
  traversal protection is narrowed to refusing a `..` path-traversal
  component (still overridable with `SIEGE_ALLOW_UNSAFE_PATHS=1`).
- `core.sql_safety` hardening (#1557). `validate_sql_identifier` used
  `re.match(r'^...$')`, so a trailing newline (`'users\n'`) passed and named
  a different object; it now uses `re.fullmatch` and takes an opt-in
  `max_length` (PostgreSQL callers pass 63 to avoid 63-byte truncation
  collisions; documented, not forced on other dialects).
  `validate_sql_fragment` scanned raw text including string-literal
  contents, so it false-rejected legitimate quoted values
  (`name = 'Drop Box Inc'`, `addr = 'Suite 1; Floor 2'`) yet passed `SELECT`
  subqueries; it now strips string-literal contents before scanning and
  flags `SELECT` and `#` comments (a `;`/keyword that breaks OUT of a
  literal is still caught).

- The Snowflake connector's per-call database/schema override
  (`upload_dataframe`, `get_table_info`, `list_tables`) issued
  `USE DATABASE` / `USE SCHEMA` on the shared session and never restored it,
  so a later call on the same connector silently ran in the overridden context
  (#2098). The session is now returned to the connector's configured default
  database and schema after each override, on success and on failure.
- Etter query geometry (#1595). A bounded directional buffer ("5 km north of
  X") was offset by 2x the buffer, excluding the band 0-buffer km adjacent to
  the reference; it now spans 0 to 2*buffer. The "near" proximity buffer was
  computed in degrees and inflated the north-south reach by 1/cos(lat) away
  from the equator (25 km became ~52 km at 61N); it is now computed in a local
  azimuthal-equidistant CRS so the N-S and E-W reach match the requested
  distance within ~1%. `EtterFilter` no longer fails open to confidence 1.0
  when the upstream reports no confidence — it is `None` (unknown), which
  `strict_mode` now rejects. `from_geoquery` also now flattens the real
  `etter` (>= 0.12) nested models — `SpatialRelation.relation`,
  `ReferenceLocation.name`, `BufferConfig.distance_m`, and
  `ConfidenceScore.overall` — to the documented str/float surface instead of
  storing the sub-model objects or missing the score (verified against a real
  `etter.GeoQuery`).

- `trend_classifier` now treats missing change values consistently with
  `classify_trends` and no longer crashes on ties (#1518). `classify_by_zscore`
  labels a NaN change `'unknown'` instead of `'average'`; `identify_outliers`
  reports NaN as `outlier_type='unknown'` / `is_outlier=<NA>` instead of a
  `'normal'` non-outlier; and `classify_by_quantiles` labels only the bins that
  survive `duplicates='drop'`, so tied change data (many 0% tracts) no longer
  raises "Bin labels must be one fewer than the number of bin edges".
- `GoogleWorkspaceClient.from_oauth` defaulted `redirect_uri` to the retired
  OAuth out-of-band URI (`urn:ietf:wg:oauth:2.0:oob`), a flow Google no longer
  supports for installed apps (#2094). The default is now `None` (desktop
  authorization uses a localhost loopback redirect); an explicitly passed OOB
  URI logs a `DeprecationWarning` and is ignored, matching the #1472 behaviour
  in `google_analytics.py`.
- GEOID handling in `geo/locale` and `geo/validators` (#1512).
  `LocaleIndex.from_dataframe` dropped leading zeros when the GEOID column was
  read as int64/float, so every lookup for states 01-09 missed and float
  columns produced `"6037101100.0"` keys; it now takes an optional
  `geography_level` and normalizes GEOIDs through `normalize_geoid`.
  `is_valid_county_fips` / `is_valid_tract_geoid` / `is_valid_block_group_geoid`
  (and the Django validators that delegate to them) switched from
  `re.match(r'^\d{n}$', …)` to `re.fullmatch(r'[0-9]{n}', …)`, so a trailing
  newline and non-ASCII decimal digits are now rejected.
- `geoid_to_slug` / `slug_to_geoid` now round-trip for every level (#1489).
  `slug_to_geoid` no longer lowercases the whole slug, so alphanumeric VTD/SLD
  codes (`0100500008A`) keep their case; non-state-prefixed levels (CBSA,
  region, division, nation) encode as `"<label>-<geoid>"` instead of borrowing
  `geoid[:2]` as a bogus state FIPS (CBSA `35620` is no longer labelled New
  Mexico); and `cousub`/`puma`/`cbsa`/`region`/`division` slugs now parse back
  instead of raising "No geography level found".
- `PollingAnalyzer.create_polling_summary` summed the metric across every
  breakdown frame, so with N alternative breakdowns of one population the
  headline total was N× too large and every leader's share was 1/N of its
  true value (#1611). The headline now uses one breakdown's total and each
  leader's share is computed against its own frame's total.
- The timezone loader swapped standard/DST offsets for every DST-observing
  *southern*-hemisphere zone (#1624). `_lookup_offset` assumed January is
  standard time and July is DST, which is only true in the northern
  hemisphere; it now identifies standard time by `dst() == 0` and follows
  `vintage_year`. The hard-coded `Australia/Sydney` row is corrected to
  `(10.0, 11.0, True)`. `TimezoneGeometry.__str__` no longer raises
  `ValueError` for a 0.0 offset (UTC, Europe/London in winter) or a None
  offset.
- `SpatiaLiteCache.get_geocode_or_fetch` keyed the cache on the address
  alone, so a result fetched with `country_codes="us"`, or from one server,
  was returned for a later `country_codes="ca"` call or for a different
  server (#1553). The cache is now scoped: `put_geocode` and `get_geocode`
  take keyword-only `country_codes` and `server_url`, store them (new
  nullable `country_codes` and `server` columns, added automatically to an
  existing cache file), and find an entry only in the same scope.
  - Country codes are compared case-, order- and separator-insensitively.
  - Server URLs are compared without scheme or trailing slash.
  - With neither given, the key is the address hash as before, so
    unscoped `put_geocode`/`get_geocode` calls and the default
    `get_geocode_or_fetch` call find the same entries as in 7.0.0.

  An entry cached by 7.0.0 through `get_geocode_or_fetch` with explicit
  `country_codes` or `server_url` was stored without its scope; such a call
  now misses it once and fetches again.
### BREAKING

- `build_isochrone_request` and `get_isochrone`, and the `fetch` methods of
  `OpenRouteServiceProvider` and `ValhallaProvider`, now request the
  isochrone the caller asked for (#1505):
  - Fractional minutes are kept. 7.0.0 truncated them with `int()`, so
    7.5 minutes was 7 and 0.5 minutes was a 0-second contour. ORS now
    receives `round(minutes * 60)` seconds (7.5 → 450) and Valhalla the
    minutes as a float (7.5). `travel_time_minutes` is annotated `float`.
  - A value that rounds to 0 seconds (under about 0.0084 minutes), or a
    non-finite value, raises `ValueError`.
  - A Valhalla profile outside `driving-car`, `driving-hgv`,
    `cycling-regular`, `foot-walking`, `auto`, `truck`, `bicycle` and
    `pedestrian` raises `ValueError`. 7.0.0 computed it as a driving
    (`auto`) isochrone; examples are `foot-hiking` and `wheelchair`.
  - ORS `extra_params` are merged into the JSON body, where ORS v2 reads
    options such as `range_type`, `smoothing` and `attributes`. 7.0.0
    sent them as query-string parameters, where they were ignored.

  **Migration:**
  - Expect exact contours for fractional minutes.
  - Pass a supported Valhalla profile, or choose ORS for other profiles.
  - Pass ORS options through `extra_params` as before; they now take
    effect.
  - Authenticate with the `api_key` argument (the `Authorization` header).
    An `api_key` passed inside `extra_params` now goes into the body
    rather than the query string.
- The `ReportGenerator` section builders now reject, at build time, a section
  that `generate_pdf_report` cannot draw, with the same `ValueError` message
  the PDF build would give, and leave the report unchanged (#2090). This covers
  `add_section` (an unknown type, or content of the wrong shape for its type),
  `add_text_section` (for example `None`), `add_table_section`, `add_map_section`,
  `add_chart_section` (for example a generator, a set, a pandas Series or a
  number in place of a list of charts) and `add_appendix`. Through 7.0.0 the
  bad section was added and only
  `generate_pdf_report` raised. `generate_pdf_report` now also raises
  `ValueError` for a report with no sections and no title, and writes no file,
  where it used to write a 0-page PDF. `create_content_page` raises
  `ValueError` for a content section `type` other than `title`, `paragraph`,
  `table`, `bullets` or `spacing`, before drawing anything; it used to skip
  that section silently. **Migration:** catch `ValueError` at the builder call
  instead of at `generate_pdf_report`, give an empty report a title or a
  section, and use one of the five `create_content_page` types.
- `add_appendix(..., appendix_type=...)` now accepts only `'data'` (the
  default), `'text'` or `'charts'`, and raises `ValueError` for any other value
  (#2090). Through 7.0.0 the argument was ignored, so calls such as
  `appendix_type="tables"`, `"methodology"`, `"DATA"` or `None` built the
  appendix and now raise. With `appendix_type="charts"`, text is no longer drawn
  as text: a mapping with a `text` string, or a string that does not name an
  existing file, now raises `ValueError`, and a string naming an existing file
  is drawn as that image. **Migration:** omit `appendix_type`, or pass one of
  the three values; pass text with `appendix_type="text"` (or the default).

### Deprecated

- `add_chart_section(layout=...)` and `add_map_section(map_type=...)` never
  changed the PDF. Any value other than the defaults (`'vertical'`,
  `'choropleth'`) now raises a `DeprecationWarning`, and both arguments will be
  removed (#2090).

### Fixed

- `create_analytics_report(..., charts=None)` builds a report with no chart
  section instead of raising `TypeError` (#2090).
- `ReportGenerator(output_dir=...)` accepts a `str` as well as a `Path`; a
  string used to raise `AttributeError` (#2090).
- `add_table_section` with no rows and explicit `headers` draws the header row,
  as an empty DataFrame already did, instead of only the section heading
  (#2090).
- `add_appendix` now uses `appendix_type`, which it used to ignore, and stores
  it on the section: `'data'` (the default) draws a DataFrame, a list of rows or
  a list of record dictionaries as a table and text as text; `'text'` accepts
  text only; `'charts'` draws images as `add_chart_section` does. Through 7.0.0
  an appendix holding a DataFrame or images was built and then rejected by
  `generate_pdf_report` (#2090). The new restriction on the argument's values
  is listed under BREAKING.
- `add_chart_section` accepts one image as well as a list: a `str` or `Path`, a
  matplotlib figure, a PIL image, an `io.BytesIO` or a ReportLab flowable,
  the single items the PDF build can draw (#2090). Any other non-list value is
  rejected at the builder (see BREAKING).

### Documentation

- Correction to the `generate_pdf_report` note under `[5.0.0]` → `BREAKING`,
  which says that non-string content in a `text`, `executive_summary`,
  `methodology`, `data_summary` or `appendix` section raises `ValueError`. A
  mapping whose `text` value is a string is also accepted; the section raises
  only when neither holds, for example for `None`, a DataFrame, or a mapping
  without a string `text`. The supported section types are `text`,
  `executive_summary`, `methodology`, `data_summary`, `appendix`, `insights`,
  `recommendations`, `title_page`, `table_of_contents`, `appendix_header`,
  `table`, `chart`, `charts`, `map` and `maps`. The released note is left as
  released (#2090).

### BREAKING

- `PostGISConnector.execute_spatial_query` reads the SRID of every returned
  row instead of the first one. Geometries with SRID 0 (unknown) are
  returned with `crs=None` and a warning instead of being labelled with the
  default CRS (EPSG:4326), and a result whose rows carry different SRIDs
  (unknown 0 included) raises `SpatialQueryError` instead of being returned
  as one frame in the first row's CRS (#1843). **Migration:** for SRID-0 data
  whose CRS you know, pass `crs=` (it is assigned with a warning, as before)
  or set the SRID in the query with `ST_SetSRID`; for mixed SRIDs, transform
  the geometries to one SRID in the query with `ST_Transform`.

- Redistricting plans loaded from RDH now resolve by date (#1599).
  `RDHLoaderService.load_enacted_plan` takes keyword-only `effective_from`
  and `enacted_date` and stores them; RDH data carries no effective date,
  so the caller supplies it. Without `effective_from` the plan keeps no
  start date, a WARNING says `RedistrictingPlan.objects.for_date()` cannot
  return it, and `for_date` documents that undated plans are never returned.
  With it, each effective date is its own plan row
  (`<state>_<chamber>_<cycle>_enacted_<YYYYMMDD>`): a court-ordered remap
  no longer overwrites the plan it replaces, which is closed the day before
  (`effective_to`) with `superseded_by` set and keeps its status, so
  `for_date` still returns it for its own period; loading an older plan
  after its remap closes the older plan; the first dated load adopts an
  existing undated row instead of duplicating it. Every load now deletes the
  plan's districts that are not in the new file, where 7.0.0 kept them. A
  new `RedistrictingPlan` with `plan_type` "proposed" or "alternative" and
  no other status now saves with `plan_status="proposed"` instead of
  "enacted", and data migration `0021_redistrictingplan_status_from_type`
  sets "proposed" on existing rows of those types that 0009's default left
  "enacted" (no schema change; other statuses and adopted plan types are
  untouched; the reverse is a no-op). Demographic `values` from
  `load_demographics_for_plan` are converted from numpy scalars to Python
  types, so the CSV path no longer fails with `TypeError` on integer
  columns. **Migration:** pass `effective_from` (and `enacted_date` when
  known) to `load_enacted_plan`, and set `effective_from` on existing plans
  you query with `for_date`; run migrations to apply 0021; expect reloads to
  remove districts that the new file drops, and proposed or alternative plans
  to stop appearing in `active()` and `for_date()`.
- `geo.locale.NCESLocaleClassifier.classify_polygon` / `classify_polygons` now
  classify each fragment with the same NCES decision tree as `classify_point`
  (#1446). They previously hard-coded three codes — every Urbanized-Area
  intersection became `21` (Suburb-Large) ignoring principal-city overlap and
  UA size, every Urban-Cluster intersection `31` (Town-Fringe) ignoring
  distance, and all remaining area `43` (Rural-Remote) ignoring distance — so
  a polygon wholly inside a large principal city returned Suburb-Large instead
  of City-Large, a polygon 1 mi outside a UA returned Rural-Remote instead of
  Rural-Fringe, and point/polygon classification of the same territory
  disagreed. Overlapping UA/UC layers were summed, so distribution fractions
  could exceed 1.0; they are now dissolved as each fragment is assigned, so the
  fractions sum to ~1.0. A **zero-area / empty polygon now raises
  `ValueError`** instead of returning a `majority`-shaped `{"locale_code": 43,
  ...}` dict for every method (including `distribution`). `"area_weighted"`
  and `"distribution"` both return the area-weighted fraction per code, as
  before. **Migration:** callers that relied on the old flat 21/31/43 output
  or on a dict for a degenerate polygon must update; results now reflect
  principal-city membership, UA/UC population and distance bands.
- `config.nces_constants.classify_urbanicity` now implements the NCES EDGE
  locale rules and takes keyword-only membership inputs instead of
  `(population, distance_to_urban)` (#1443). The old signature decided City vs
  Suburb by distance to an Urbanized Area and sized them from whatever
  population it was handed — so it labelled a place 40 mi from any UA a
  "suburb", and `UrbanicityClassificationService`, which fed it *tract*
  population (~1,200–8,000 people), classified every dense urban tract as
  `town_*`/`rural_*` (a Manhattan tract came out `town_fringe`). The function
  now takes `in_urbanized_area`, `in_principal_city`, `in_urban_cluster`,
  `principal_city_population`, `urbanized_area_population`,
  `distance_to_ua_miles` and `distance_to_uc_miles`, and applies the NCES
  tree: City (11–13) inside a principal city sized by the principal-city
  population; Suburb (21–23) inside a UA sized by the UA population; Town
  (31–33) inside an Urban Cluster by distance to a UA (10/35 mi bands); Rural
  (41–43) otherwise (5/25 mi to a UA, 2.5/10 mi to a UC). It raises
  `ValueError` when the population or UA distance needed to size the result is
  missing. The non-NCES `POPULATION_THRESHOLDS["small_city"]` (25,000) and
  `["town_threshold"]` (2,500) were removed, `DISTANCE_THRESHOLDS` is now
  documented as the rural-by-UA bands only, and `TOWN_DISTANCE_THRESHOLDS`
  (10/35) and `RURAL_UC_DISTANCE_THRESHOLDS` (2.5/10) were added. These match
  the spatial classifier in `geo/locale.py`, which the two were previously
  inconsistent with.
  **Migration:** callers must supply UA/UC/principal-city membership and the
  relevant place or UA population, not local-area population and distance.
- `geo.django.services.UrbanicityClassificationService.classify` now raises
  `NotImplementedError` instead of writing approximate, wrong
  `Tract.urbanicity_code` values (#1443). NCES City/Suburb classification is
  set by principal-city and Urbanized-Area membership and population, which
  require PL 94-171 / DHC population counts (keyed by UA ID and 7-digit place
  GEOID) and PCICBSA / OMB principal-city designations — the same sources
  `NCESLocaleClassifier.from_census_year` requires and that are not yet
  integrated. The `classify_urbanicity` management command now fails cleanly
  with a `CommandError` explaining this. Use
  `NCESLocaleClassifier.from_nces_boundaries()` for years NCES publishes, or
  construct `NCESLocaleClassifier` directly with externally sourced
  populations and principal-city boundaries.
- ACS margins of error are no longer lost or summed as counts in the
  temporal and timeseries paths (#1477). `TemporalTimeseriesBuilder.build`
  now finds an estimate's MOE: snapshots keep the Census API names, so the
  MOE of `B01001_001E` is read from `B01001_001M` (falling back to the
  estimate's own key), where 7.0.0 and earlier returned `moe_values` of
  `None` for snapshots built by `build_snapshots`. A stored MOE that is not
  a usable margin, such as the annotation `***` or a negative Census jam
  value (`-555555555`, including from profile tables such as `DP05`, which
  the API conversion does not mask), is reported as `None`, with one
  WARNING per `build` call naming the variables; a numeric string such as
  `"10"` is coerced. The builder and boundary normalization apply the same
  rule. Boundary normalization
  (`CrosswalkProcessor.transform`, `apply_crosswalk`, `normalize_to_year`,
  `get_longitudinal_data` with `normalize_boundaries=True`, and
  `LongitudinalAligner`) treats any column with an ACS MOE code
  (`..._NNNM`, including Puerto Rico tables such as `B05001PR_001M` and
  `B06004APR_001M`) as a margin of error, whether or not its estimate is
  present: with `aggregation_func='sum'`, each source piece contributes
  `w * MOE` and a target's MOE is `sqrt(sum((w * MOE)**2))`, the Census
  Bureau's root-sum-of-squares approximation (U.S. Census Bureau,
  "Understanding and Using American Community Survey Data", 2020, chapter 8,
  formulas (1) and (9)), which assumes independent estimates and fixed
  allocation shares. Pieces of the same source are added linearly before
  the root-sum-of-squares across distinct sources, within one call (two
  crosswalk rows from one source to one target) and, in
  `LongitudinalAligner`, over the whole chain (a split rejoined by a later
  step keeps its MOE). Known limitation: two separate `transform` or
  `apply_crosswalk` calls chained by the caller cannot see that their
  inputs share a source, so a split rejoined that way understates the MOE
  by `1/sqrt(k)` for `k` equal pieces; use `LongitudinalAligner`.
  7.0.0 summed `w * MOE` linearly, so a merge of MOEs 3 and 4 gave 7 instead
  of 5. A missing contributing MOE makes the target MOE missing, as for
  estimates; a non-numeric MOE value (such as the Census annotation `***`)
  or a negative one (a Census jam value such as `-555555555`) counts as
  missing, with a WARNING, so it is never squared into a positive margin.
  The MOE column (and its `<col>_coverage`) is now excluded with a WARNING
  where that formula does not apply: any other `aggregation_func`, an MOE
  or its estimate listed as intensive, a percent MOE (`..._NNNPM`), and the
  aligner's areal-interpolation fallback. Estimates and non-ACS columns are
  unchanged. **Migration:** expect smaller MOEs on merged targets and
  non-`None` `moe_values` from the builder; where you need an MOE for a
  mean, an intensive estimate or a percentage, compute it from the source
  estimates with the handbook's ratio or proportion formulas instead of
  relying on the transformed column.
- CRM report adapters no longer lose records or crash on mixed UTC offsets
  (#1445).
  - **`pipeline_adapter`, no-stage deals:** deals with no stage are kept
    under `"(no stage)"` (`NO_STAGE_LABEL`); 7.0.0 dropped them and their
    value.
  - **`pipeline_adapter` with `stage_order`:** every listed stage gets a row
    in that order, with `count` 0 and `total_value` 0 when it has no deals.
    Stages in the data but not listed follow under their own labels;
    7.0.0 relabelled them NaN.
  - **`stage` column:** it holds plain strings rather than an ordered
    categorical.
  - **`timeseries_adapter`:** it parses timestamps as UTC, so offsets that
    differ across a daylight-saving change, or between CRMs, no longer
    raise (pandas 3) or produce an object column that fails to resample
    (pandas 2). Naive timestamps are taken as UTC, periods are UTC
    periods, and `date` is UTC-aware.

  **Migration:**
  - Expect a `"(no stage)"` row and zero rows in funnels.
  - Compare `date` against UTC-aware timestamps, or convert with
    `.dt.tz_convert(...)` / `.dt.tz_localize(None)`.
- **`PowerPointGenerator` decks no longer contain placeholder slides (#1607).** `create_analytics_presentation` (charts), `create_performance_presentation` (trends) and `create_custom_presentation` (`chart`, `image` and `content` slides) now raise `ValueError`, naming the slide, where they used to write "Data visualization will be added here.", "Trend chart will be added here.", "Chart will be added here.", "Image will be added here." or "Content will be added here." into the deck.
  - A chart, trend or image with no image that can be embedded raises. That covers no `image_path`, a file that does not exist, or a value that is not an image.
  - A content slide with no `content` raises.
  - No file is written when the deck raises.
  - A table row with more values than headers raises; the extra values used to be dropped.
  - **Migration:**
    - Give each chart, and each `image` or `chart` slide, an `image_path` to an existing image file.
    - Make each `trends` value the trend's chart: an image path, a mapping with `image_path`, or a chart engine image. A text value such as `"Upward"` was never shown on the slide; put such text in `overview` or `recommendations`.
    - Give content slides `content`, and table rows no more values than headers.

### Fixed

- **`PowerPointGenerator` builds client decks with their content (#1607).**
  - Chart, trend and image slides embed the image they are given, through the same embedder `generate_powerpoint_presentation` uses. Chart and image slides keep a `caption` beneath the image.
  - The "Summary Statistics" slide of `create_presentation_from_dataframe` shows every numeric column; with one numeric column it used to be blank. With none it says so.
  - Tables in analytics and custom decks show at most 12 rows per slide and continue on `"<title> (continued)"` slides, each with the header row, instead of running off the slide.
  - `create_presentation_from_dataframe` accepts non-string column names; they used to raise `TypeError`.
### Fixed

- `test_database_connection` returns `True` or `False` as documented instead
  of always raising `UnboundLocalError` when SQLAlchemy is installed. It
  builds the URL with `sqlalchemy.engine.URL.create`, so the username and
  password are encoded exactly once (a password such as `p@ss` was
  previously encoded twice). Connection failures, including any
  `SQLAlchemyError`, and a missing database driver return `False`, and the
  engine is disposed on every path (#1470).
- `verify_connection_profile` for a `database` profile executes
  `text("SELECT 1")`, so it works under SQLAlchemy 2. Any `SQLAlchemyError`,
  such as a refused connection, is returned as `success=False` with the
  error message instead of propagating; a missing database driver is
  reported as such rather than as "SQLAlchemy not available". The engine is
  disposed on every path (#1470).
- CRM regional endpoints (#1440).
  - **Zoho data centres:** `ZohoConnector` supports Canada (`ca`), Saudi
    Arabia (`sa`) and China (`cn`), which 7.0.0 rejected with
    `ValueError: Unknown data center`.
  - **Zoho `api_domain`:** after authentication, API calls go to the
    `api_domain` the token response names, as Zoho documents. It is used
    only when it is an `https` origin on a known Zoho API host, because
    the access token is sent there; anything else is ignored with a
    warning, and the data centre's table URL is kept.
  - **Dynamics `authority`:** `DynamicsConnector` takes a keyword-only
    `authority` (the Microsoft Entra login host, default
    `https://login.microsoftonline.com`). Sovereign-cloud tenants pass,
    for example, `https://login.microsoftonline.us` (US Government) or
    `https://login.partner.microsoftonline.cn` (China, 21Vianet). A value
    that is not an `https` origin raises `ValueError`.
- The shipped example config `configs/client/client_a/database_connections.yaml`
  used the placeholder host `CHANGE_ME`, which `DatabaseConnection` rejects as
  a hostname, so the entry could not be loaded. The placeholder is now
  `client-a-db.invalid`, a valid hostname in the reserved `.invalid` domain
  that never resolves. A new test loads every shipped config file through
  the model the library builds from it (#1490).
- `get_user_config()` and `UserConfigManager` no longer raise `TypeError`
  when `user_config.yaml` has a key this version does not know, such as one
  written by a newer or older version, or when the document is not a mapping.
  An unknown key is logged by name (never its value) and kept: the next save
  writes it back unchanged, and this version's fields take precedence. It is
  not included in `export_config` output. A list or scalar document logs a
  warning and the default profile is used, as for a file that fails to parse.
  Census API key resolution and the spatial download helpers, which read this
  file through `get_user_config()`, no longer fail because of it (#1564).
- `PostGISEngine.read_spatial` recognises SQL by its statement shape instead
  of a `SELECT` prefix. A `WITH` CTE, `VALUES`, `TABLE`, DML (for example
  `INSERT ... RETURNING`), and a `SELECT` after a leading comment or
  parenthesis now reach `query()`; before, they were handed to
  `geopandas.read_file` as a file path. A file path that only starts with
  the letters `select` (`selected_counties.geojson`), or any path that exists
  on disk, is read as a file instead of being run as SQL (#1842).
### Security

- Geocoding no longer writes addresses or coordinates to the log (#1697).
  `use_nominatim_geocoder` (and so `get_coordinates` and
  `geocode_addresses_with_nominatim`) and the Census `geocode_single`
  logged the input address, and in places the matched address, at DEBUG,
  INFO, WARNING and ERROR, and logged geocoder exception text that can carry
  the request URL. Those log lines now say what happened without the
  address: for example "Geocoding one address with Nominatim", "Nominatim
  found no match for the address", the exception type name, and for a batch
  failure the address's position in the input. Exceptions raised to the
  caller still name the address. Log filters or alerts that matched the old
  messages need the new wording.
### BREAKING

- **`ChartTypeRegistry` built-in types (#1608).** `time_series`, `comparison_chart` and `sales_pipeline` are no longer registered by default. No method in the package draws them, so `create_chart` always raised `ChartCreationError` for them. `list_chart_types()` no longer returns them, `get_chart_help()` returns `{}` for them, and the `temporal` and `comparative` categories are now empty. **Migration:** to keep using one of these names, register your own `ChartType` with a `create_function`.
- **Built-in chart help lists only implemented options (#1608).** The `custom_options` of every built-in type are now empty; none was implemented. Optional parameters that no engine method takes are gone: `bar_chart` `color`; `line_chart` `line_style` and `markers`; `scatter_plot` `size_column`; `bivariate_choropleth` `classification` and `bins`. `width` and `height` are listed where the engine takes them. The `bivariate_choropleth` default `color_scheme` is now `'default'`; the engine never knew `'custom'` and drew `'default'` for it. `bivariate_choropleth` no longer claims `supports_interactive`: it draws a static map. **Migration:** passing one of the removed parameters to `create_chart` now raises `ChartCreationError` (cause `TypeError`); drop it. A creator you register with `add_chart_creator` no longer receives `color='steelblue'` or the other removed defaults.

### Fixed

- **`ChartTypeRegistry.create_chart` works for every built-in type it lists (#1608).** Before, none of the twelve listed types had a create function, so `create_chart` raised `ChartCreationError` for all of them. Each of the nine remaining types now calls its `ChartGenerator` method and returns a ReportLab `Image`:
  - `bar_chart`: `orientation` `'vertical'` or `'horizontal'` selects the bar chart type;
  - `line_chart`: `y_column` is the single series;
  - `scatter_plot`, `3d_map`;
  - `bivariate_choropleth`: the static matplotlib map. `geodata` may be omitted when `data` is a GeoDataFrame;
  - `marker_map`, `heatmap_map`, `cluster_map`, `flow_map`: Folium maps, saved as HTML under the generator's output directory, with an Image noting the path.

  A creator registered with `add_chart_creator` still replaces the built-in one.
- ACS jam values (`-111111111` ... `-999999999`) are resolved the same way on
  every path (#1403):
  - In an ACS margin-of-error column (`..._NNNM`), `-555555555` marks a
    controlled estimate, which has no sampling error, so `CensusAPI` and the
    Summary File source (`BulkFileSource`) now return its MOE as `0.0`
    instead of NaN. Every other jam value, and every jam value in an
    estimate column, is still NaN.
  - `DemographicSnapshotSchema` and `DistrictDemographicsSchema` no longer
    copy a jam value into a summary field (`total_population`,
    `median_household_income`, `median_age`, the race counts); the field
    stays `None`, and the raw `values` dict is unchanged.
  - `TimeseriesService.populate_timeseries` skips a jam-valued snapshot as a
    missing observation, with one warning giving the count, so it never
    enters the mean, standard deviation, CAGR or trend; a `-555555555` MOE
    is stored as `0.0` and any other jam MOE as `None`. A series left with
    fewer than two observations is skipped, as before.

  **Migration:** code that treated every MOE jam value as missing should
  expect `0.0` for controlled estimates; time series that included jam
  values can have fewer points, different statistics, or no series at all.
- The Connecticut 2022 planning-region guard in `place_history` and
  longitudinal boundary normalization (`get_longitudinal_data`) now also
  covers county subdivisions and integer GEOIDs. In 7.0.0 both passed through
  a 2022 crossing unchanged:
  - **County subdivisions.** 10-digit CT county-subdivision GEOIDs (and
    normalization at `cousub` / `county_subdivision`) embed the recoded county
    code and now raise the same `ValueError` naming the CT 2020->2022
    crosswalk. `place_history("0900100100", 2020, 2023)` used to report
    unchanged lineage.
  - **Integer GEOIDs.** Integer GEOIDs, including integer-valued floats from
    an integer column with missing values, used to skip the check because
    their leading zero is lost. Normalization at a recognized level now
    zero-pads them to that level's GEOID length and checks them. Without a
    recognized level they cannot be padded, so they raise `ValueError` when
    the data crosses 2022. This applies to every state, because the state of
    an unpadded integer cannot be read reliably. `place_history` takes no
    level, so an integer GEOID queried across 2022 always raises.

  **Migration:** pass GEOIDs as zero-padded strings (for example
  `pd.read_csv(..., dtype={"GEOID": str})`), and pass a recognized geography
  level to normalization. Keep CT county-subdivision queries on one side of
  2022 until the CT 2020->2022 crosswalk is supported; that work is tracked in
  #1795 (#1437).
- `NominatimBatchGeocoder` and `TAMUBatchGeocoder` now give a row
  `match_quality="error"` (`MatchQuality.ERROR`) when its request or response
  still fails after the provider's retries; 7.0.0 reported these rows as
  `"no_match"`, the same as an address the service does not know. The message
  in `BatchGeocodingResult.errors` (input ID and exception type) is unchanged,
  and an empty service response is still `"no_match"`. Through
  `CompositeBatchGeocoder` such a row is retried on the next backend as
  before; when no backend matches, the final row is now `"error"` rather
  than `"no_match"`, and when another backend's result is kept, `errors`
  also notes that the failed backend returned an error row.
  `TAMUBatchGeocoder` now returns a tract GEOID only when it is 11 digits and
  a block GEOID only when it is 15 digits; a malformed one (and a block whose
  tract is malformed) is left empty and reported in `errors` by input ID,
  while the point, match quality and the state and county GEOIDs are kept.
  **Migration:** treat `"error"` rows as retryable failures rather than
  confirmed non-matches, and read `errors` for the cause; code that counted
  `"no_match"` rows as "address not found" should exclude `"error"` rows
  from that count. Expect an empty `tract_geoid` or `block_geoid`, with an
  entry in `errors`, where TAMU returned a malformed census field (#1411).

- `NominatimBatchGeocoder` now asks Nominatim for `format=jsonv2` and
  derives each hit's `match_quality` from what was matched, instead of
  labelling every hit `"approximate"` (7.0.0): a building, or a mapped
  address point (a `place=house` node), is `"exact"`; an interpolated house
  number (`place=house` on a way, from an OSM interpolation line or a US
  TIGER range) or a rank-28 result is `"interpolated"`; a street, another
  point of interest or an interpolation line without a house number is
  `"approximate"`; a locality, postcode, city or region, or a hit without a
  usable `place_rank`, is `"centroid"`. Through `CompositeBatchGeocoder` with
  the default `min_quality="approximate"`, a Nominatim city or postcode
  centroid no longer stops the composite from trying the next backend.
  **Migration:** a caller that treated every Nominatim hit as
  `"approximate"` will now see all five tiers; code that dropped
  `"centroid"` rows will drop Nominatim city and postcode matches it used to
  keep (#1411).

- `CensusBatchGeocoder` no longer labels any Census match `"exact"`: the
  Census Geocoder places every match by interpolating along a TIGER address
  range, never at a rooftop or parcel. A Census `Exact` row is now
  `"interpolated"` (7.0.0: `"exact"`) and a `Non_Exact` row is now
  `"approximate"` (7.0.0: `"interpolated"`). `geocode_single` now returns
  `match_type="Matched"` for a match (7.0.0: `"Exact"`), because the
  one-line address response has no match-type field; `"Matched"` maps to
  `"interpolated"`. Through `CompositeBatchGeocoder` with the default
  `min_quality="approximate"`, Census rows are still accepted without
  fallback; with `min_quality="exact"`, Census rows now always fall through
  to the next backend. **Migration:** a caller that required `"exact"` to
  trust a Census point should accept `"interpolated"` for Census `Exact`
  matches, knowing they were never rooftop or parcel matches; code reading
  `CensusGeocodeResult.match_type == "Exact"` from `geocode_single` should
  test `matched` or `match_type == "Matched"` instead (#1411).
### Fixed

- The GA4 report example (`fetch_real_ga4_data` and its outputs) no longer
  shows an invented 0.0% bounce rate for a period with no sessions. A
  session-weighted bounce rate over zero sessions is 0/0, so
  `totals['avg_bounce_rate']` (and `prior_period['avg_bounce_rate']` for a
  zero-session prior period) is now `None` instead of `0.0`.
  - The PDF KPI card, summary sentence and tables, the design-kit CSV and
    markdown files, and the IDML KPI text now render it as `N/A`, and the
    design-kit metadata stores `null`.
  - No bounce-rate insight or recommendation is generated from it; the
    0.0% value previously produced an "excellent" bounce-rate insight.
  - Callers that read `avg_bounce_rate` as a number should treat `None` as
    "no sessions to rate" (#1579).
- Instagram and X `get_posts` now build their date windows from
  timezone-aware UTC datetimes and document them as the UTC calendar days
  `start_date` through `end_date`, matching the UTC dates their account
  insights use. Instagram `get_posts` previously dropped a post timestamp's
  UTC offset without converting it, so a timestamp written in any offset
  other than `+0000` was compared in that offset's local time. A post at
  `2026-01-31T20:00:00-0600` (02:00 UTC on February 1) was counted in
  January, for example. Timestamps are now converted to UTC first, and a
  timestamp without an offset is read as UTC. Timestamps Graph writes as
  `+0000` select the same posts as before. The X request window was already
  the UTC day and is unchanged. Instagram `published_at` now parses each
  timestamp on its own: parsing the column at once gave an offset-less
  timestamp the offset of the timestamp before it, so its `published_at`
  disagreed with the window (#1444).
### BREAKING

- `DataFrameEngine.apportion` (every engine) identifies targets by position
  and keeps their attributes as pass-through labels. It grouped by every
  target attribute instead, which dropped the whole apportioned weight of any
  target with a null attribute, raised `KeyError` when the source and target
  shared a column name such as `GEOID` (or the target carried `weight_col`),
  and raised when the target had no attribute columns. Now every overlapping
  target gets one row with its attributes, nulls included; if the returned
  total differs from the overlay pieces' total, a warning gives both. Rows
  are still ordered by the target attributes as before (mixed int/str labels
  included), and targets with no overlap are still omitted. A target column
  already named `apportioned_<weight_col>` raises `ValueError` (#1527).
  **Migration:** targets with identical attributes, for example several
  polygons sharing one `GEOID`, were merged into one row and now get one row
  each; to restore one row per id, aggregate the result, for example
  `result.groupby("GEOID", as_index=False)["apportioned_pop"].sum()`.
- `DataFrameEngine.apportion` no longer returns zero-valued rows for unused
  categories of categorical target columns. Grouping by categorical columns
  returned one row per combination of categories, with `0` for combinations
  no target has; only overlapping targets are returned now (#1527).
  **Migration:** to get a row for every target or category, reindex the
  result against your targets and fill `0`, for example
  `result.set_index(cols).reindex(index, fill_value=0).reset_index()`.
- Google Analytics no longer offers Universal Analytics (UA). Google shut
  down the UA API in July 2024 (standard UA properties stopped processing
  data in July 2023), and there is no replacement API for UA data.
  `GoogleAnalyticsConnector.get_ua_data` and
  `create_ga_account_profile(account_type='ua')` now raise
  `NotImplementedError` naming the shutdown. `batch_retrieve_ga_data` reports
  a saved `'ua'` profile as an error for that account before authenticating,
  and neither authentication path builds the Analytics v3 client any more.
  The method name is kept so callers get a clear error rather than an
  `AttributeError`.
  **Migration:** UA calls already fail at Google since July 2024; move to GA4
  property IDs and `get_ga4_data`. Data exported to BigQuery before the
  shutdown stays available there (#1472).
- `create_ga_account_profile` raises `ValueError` for an `account_type` other
  than `'ga4'`, `'both'` or `'ua'` (the check is case-sensitive, so `'GA4'`
  is rejected); 7.0.0 accepted any string and saved the profile.
  `batch_retrieve_ga_data` reports a saved profile with such an
  `account_type` as an error for that account, where it was previously sent
  down the Universal Analytics path (#1472).
  **Migration:** pass `account_type='ga4'` (lower case) and correct saved
  profiles to one of the three values.
- `batch_retrieve_ga_data` infers a profile's credential kind from its
  credential file when `credential_kind` is not set. A service-account key
  file without `"type": "service_account"` is therefore treated as an OAuth
  authorized-user token and fails for that account, where 7.0.0
  authenticated it as a service account. Google-issued keys always carry
  that field (#1472).
  **Migration:** for a hand-edited or third-party key file without the
  `type` field, set `credential_kind='service-account'` on the profile or
  add `"type": "service_account"` to the file.

### Fixed

- `batch_retrieve_ga_data` now authenticates each account with the kind of
  credential its profile holds. `create_ga_account_profile` takes an optional
  `credential_kind` (`'oauth-token'` or `'service-account'`); when it is not
  set, the kind is inferred from the credential file, where
  `"type": "service_account"` means a service-account key and any other JSON
  object an OAuth authorized-user token. An OAuth token saved by
  `GoogleAnalyticsConnector.authenticate()`, as the profile docstring
  describes, was previously loaded as a service-account key and failed with
  "missing fields client_email". Existing service-account profiles whose key
  file has `"type": "service_account"` (every Google-issued key) keep working
  unchanged; see BREAKING for key files without it. An invalid `credential_kind` raises `ValueError` at
  creation, and in a saved profile becomes an error for that account (#1472).
- `account_type='both'` is retrieved as GA4, with a logged warning that
  Universal Analytics data is no longer available. It never fetched UA
  before either; it now says so instead of silently returning GA4 only
  (#1472).
- An authentication error for one account (`GoogleAuthError`, including
  `RefreshError`) no longer aborts `batch_retrieve_ga_data`. It is recorded in
  `errors` with the account ID, and earlier and later accounts are still
  processed and returned. A credential file that is malformed JSON, or valid
  JSON that is not an object (such as `[]` or `null`), is likewise an error
  for that account only. Other failures are not isolated: in particular the
  `RuntimeError` for an incomplete GA4 report still stops the batch (#1472).
- `batch_retrieve_ga_data` accepts `config_directory` and forwards it to
  account discovery, so profiles saved with a non-default `config_directory`
  are found (#1472).
- The `redirect_uri` default of `GoogleAnalyticsConnector` and
  `create_ga_connector_with_oauth2` is now `None` instead of the retired OAuth
  out-of-band URI `urn:ietf:wg:oauth:2.0:oob`. Desktop authorization uses a
  localhost loopback redirect, as it already did in practice. Passing the
  out-of-band URI explicitly issues a `DeprecationWarning` and it is ignored;
  other values are passed through as before (#1472).
- Public signatures changed by the entries above; each change only appends
  an optional parameter or changes a default:
  `create_ga_account_profile` gains `credential_kind=None`;
  `batch_retrieve_ga_data` gains `config_directory=None`; and
  `GoogleAnalyticsConnector` and `create_ga_connector_with_oauth2` change the
  `redirect_uri` default from the out-of-band URI to `None` (#1472).

### BREAKING

- `SnowflakeConnector.upload_dataframe`, `get_table_info` and `list_tables`,
  and the top-level `upload_to_snowflake`, which forwards its `table_name`
  to `upload_dataframe`, resolve database, schema and table names by new
  rules (#1421). 3.23.0 sent these names unquoted, so Snowflake upper-cased
  every one of them; since 4.0.0 the connector wrapped each name in double
  quotes with its case kept, so a lower-case name such as
  `database="analytics"` asked for a case-sensitive `"analytics"` and missed
  an object created unquoted, which Snowflake stores as `ANALYTICS`. Now a
  plain name (letters, digits and underscores) written all in lower case or
  all in upper case is sent as its upper-case stored form, so `analytics`
  and `ANALYTICS` both address `ANALYTICS`, as an unquoted name and 3.23.0
  did. A plain name in mixed case keeps its case and is sent quoted, so
  `MyTable` addresses the case-sensitive `MyTable`. That differs from an
  unquoted name in SQL and from 3.23.0, which both reach `MYTABLE`; write the
  name in one case (`mytable` or `MYTABLE`) to reach `MYTABLE`. A name passed with its own double quotes is used
  exactly: `'"events"'` addresses `events`, and a quoted name may contain
  spaces (`'"My Table"'`) but no double quote and no character that is not
  printable, such as a control character, a zero-width space or a no-break
  space. A name of more than 255 characters, or a plain name with a trailing
  newline, is now rejected before any SQL: a table name raises `ValueError`,
  and a database or schema name raises `RuntimeError` (wrapping the
  `ValueError`).
  Overwrite staging tables are named from the resolved name, so
  `table_name="events"` stages in `EVENTS_SU_STAGE_<12 hex>`. DataFrame
  column labels are unchanged: they keep their exact case, as `write_pandas`
  quotes them (#2052). Raw SQL passed to `execute_query`, `execute_ddl` and
  `download_dataframe`, and the warehouse, database, schema and role given
  to `connect`, are unchanged. Not run against a live Snowflake account; the
  tests check the SQL and `write_pandas` table names the connector sends.
  **Migration:** a table, schema or database whose stored name is all lower
  case, such as a table this connector created from 4.0.0 to 7.0.0 with
  `auto_create_table=True` and a lower-case `table_name`, is no longer
  reached by its plain lower-case name. With the default
  `auto_create_table=True` the upload does not fail for such a table:
  `upload_dataframe(df, "events")` creates and loads a new table `EVENTS`,
  with `overwrite=True` as well, and the existing `"events"` table keeps its
  old rows, so readers of it see stale data. With `auto_create_table=False`
  it raises, because `EVENTS` does not exist. The connector now runs one
  `INFORMATION_SCHEMA` query per upload of a plain lower-case table name
  and logs a WARNING naming both tables when one is stored under the
  lower-case spelling; it does not raise, and if that query fails with a
  Snowflake connector error (including a closed cursor) or its result cannot
  be read, the upload goes ahead without the warning. After upgrading, check for both
  spellings, then pass the name in double quotes (`table_name='"events"'`),
  or rename the object to its upper-case form
  (`ALTER TABLE "events" RENAME TO EVENTS`).

### Fixed

- `ClientBrandingManager` no longer leaks mutations into its built-in
  templates, and resolves client display names (#1588). `get_client_branding`
  now returns a deep copy and looks the name up through the same slug function
  as the disk lookup, so editing the result no longer rewrites the shared
  template and `get_client_branding("Siege Analytics")` resolves to the
  `siege_analytics` template instead of raising. `create_branding_from_template`
  deep-copies the template before applying customisations, so a new client's
  colours/fonts no longer overwrite the template's nested dicts. The
  predefined-template delete guard uses the same slug, so a template addressed
  by display name is still protected. (Item 1 — applying the loaded branding to
  the PDF — landed earlier in #1789/#2002.)
- The six `ChartGenerator` rendering chains that build a DataFrame -
  `create_bar_chart` (incl. `chart_type="stacked"`), `create_line_chart`,
  `create_pie_chart`, `create_sparkline` and `create_dot_plot` - now return the
  dependency placeholder that names pandas when pandas is unavailable, like the
  matplotlib guard already does, instead of a generic
  `RuntimeError('Chart generation failed')` wrapping
  `AttributeError("'NoneType' object has no attribute 'DataFrame'")` (#2163). A
  `PANDAS_AVAILABLE` guard now runs before any `pd.DataFrame(...)` call.
- The plain-matplotlib heatmap fallback (`reporting/_heatmap.py`) now draws a
  nullable `Float64`/`Int64` pivot that has a missing cell the same way it draws
  a plain `float64` pivot with `NaN` - blank and unannotated (#2078). It
  converted values with `raw.astype(float)`, which raised
  `TypeError: float() argument must be a string or a real number, not 'NAType'`
  on a `pd.NA` cell; it now coerces through `to_numpy(dtype=float, na_value=nan)`.
### Changed

- API-contract allow-list `signature_changes`/`kind_changes` entries are now
  **pinned and expiring** (#2107): each records the exact `baseline` release and
  the `before`/`after` values it permits, so it exempts its name only for that
  baseline and that exact change — a different later change to the same name
  fails, and an entry written for any other baseline is reported as *expired*
  and no longer applies (entries drop out automatically at the next release).
  `compare_public_api_contracts.py --emit-pinned` generates the entries;
  `added_symbols`/`removed_symbols`/`unverified_symbols` stay flat name lists;
  plain-string entries are still accepted (legacy, name-only) but flagged. The
  repository allow-list's 19 signature entries are migrated to pinned form for
  baseline 6.0.0 (they auto-expire against the current 7.0.0 baseline).
### Fixed

- Folium-based maps (`create_marker_map`, `create_heatmap_map`,
  `create_cluster_map`, `create_flow_map`, `create_choropleth_map` and the
  Folium `create_bivariate_choropleth`) reach PDF reports and slides as a
  placeholder, because the map itself is interactive HTML. The placeholder is
  now honest and detectable (#1937): it is labelled with the saved file name
  for a reader instead of an absolute local path, and the returned image
  carries `su_is_placeholder` (True), `su_interactive_map` (the file name) and
  `su_interactive_map_path` (the full path) so a caller can tell it from a real
  map. The interactive HTML is still written to `output_dir`, and the method
  docstrings now disclose the placeholder.
- `StatsChartMixin.create_heatmap` no longer raises `RuntimeError: Heatmap
  Error: float() argument must be a string or a real number, not 'NAType'`
  when the pivoted values come from a pandas nullable dtype (`Int64`,
  `Float64`) and contain `pd.NA` (#1957). The pivot is kept with
  `dropna=False` and cast to `float64`, so a missing cell becomes NaN and is
  left blank while the colour scale is taken from the non-missing values
  only. Ordinary `float64` input with `NaN` is unaffected.
### Added

- Chart functions can now return a chart without reportlab (#1147). The
  standalone `siege_utilities.reporting.chart_generator` functions
  (`create_bar_chart`, `create_line_chart`, `create_pie_chart`,
  `create_scatter_plot`, `create_heatmap`, `create_sparkline`,
  `create_dot_plot`, `create_histogram`, `create_dashboard`,
  `generate_chart_from_dataframe`, ...) accept `output=` - `"reportlab"`
  (default, unchanged: a ReportLab `Image` for PDF embedding), `"png"` (raw PNG
  bytes), `"data_url"` (a `data:image/png;base64,...` string) or `"figure"` (the
  live matplotlib `Figure`). `ChartGenerator(image_output=...)` sets the same
  mode for the engine methods. The three raster/figure modes never import
  reportlab, so a web or non-PDF consumer can render charts without the PDF
  dependency. `_matplotlib_to_reportlab_image` only calls `_require_reportlab()`
  on the default path now.
### Fixed

- `CompositeChartMixin.create_convergence_diagram` now returns the placeholder
  chart naming the missing package when numpy is unavailable, like the module's
  other chart paths, instead of raising
  `RuntimeError: Convergence Diagram Error: 'NoneType' object has no attribute 'linspace'`
  (#2079). numpy is imported under the pandas guard, so a missing-pandas/numpy
  install left the module `np` as `None` and `np.linspace` failed on it.


### BREAKING

- `flatten_json_column_and_join_back_to_df` infers its schema from every
  non-empty value in the column instead of from the first sampled row. A key
  that appears only in later rows was dropped for every row, and a value
  whose type differed from the first row's (`1` then `2.5`, or `1` then
  `"X1"`) became null; now every key becomes a column and types are widened
  as Spark's JSON reader widens them. Rows that are not valid JSON are
  counted and reported in one warning instead of becoming nulls silently. The
  `StringType` schema fallback, which Spark always rejected, is removed, and
  an error inferring or applying the schema raises `ValueError` directly.
  The function no longer registers the global temporary view
  `json_data_view`, which replaced any caller view of that name.
  `sample_size` now only limits the rows shown when `show_samples` is True
  (#1581). **Migration:** a column can have a wider type than before (for
  example double instead of long, or string instead of long) and new columns
  can appear; cast or select the columns you need. Inference now reads the
  whole column. If you used the `json_data_view` view, register it yourself
  with `df.createOrReplaceTempView("json_data_view")`.

- **Sorted tables without `headers` sort every row (#1602).** `ReportGenerator.add_table_section(..., sort_by=...)` and `PowerPointGenerator.add_table_slide(..., sort_by=...)` treated the first row of a list `table_data` as a header and kept it on top, even when no `headers` were given. That pinned the first data row unsorted. Now the first row is a header only when `headers` is given (or the data is a DataFrame, whose columns become the headers).
  - A table that carried its header row inside `table_data` without `headers=` now has that row sorted with the data. A `sort_by` column name then raises `ValueError`, because there is no header to look it up in.
  - **Migration:** pass the header row as `headers=[...]` and only data rows as `table_data`.

- `geo.boundary_sources.stage_census_boundaries` no longer overwrites an
  existing staged dataset by default. On a Spark engine it wrote
  `{s3_base}/{boundary_type}/{year}/data.parquet` with mode `overwrite`
  unconditionally; it now uses `errorifexists`, so staging to a path that
  already holds data fails, and the new keyword-only `overwrite=True`
  replaces it (#1841). Non-Spark writes to a local staging directory also
  require explicit overwrite (see #1569 below); temporary files remain unique.
  **Migration:** to re-stage over an existing dataset, pass `overwrite=True`.
- `geo.boundary_sources` staging and loading now compose (#1569):
  - `load_census_boundaries(..., state_fips=...)` filters a national layer on
    its state column (`state_fips`, or TIGER's `statefp` / `statefp20` /
    `statefp10`) instead of a `state_fips` column that staged data never had,
    and raises `ValueError` when there is none instead of returning every
    state. It reads the staged file as GeoParquet
    (`load_polygons(path, format="parquet")`).
  - `stage_census_boundaries` adds a canonical `state_fips` column. With a
    local `s3_base`, non-Spark engines write durably to the path
    `load_census_boundaries` reads, creating parent directories, and honour
    `overwrite` (an existing file raises `FileExistsError`). Non-Spark output
    is GeoParquet, so the CRS is kept (the temporary file was WKT text with
    no CRS); Spark output keeps WKT and adds a `crs` column.
  - State-scoped types (`tract`, `block_group`, `block`, `place`, `sldu`,
    `sldl`, `vtd`, and `cd` from 2022 onward) require `state_fips` at staging
    and loading. They use `{year}/state-{NN}/`; without a state both functions raise
    `ValueError`. Congressional districts through 2021 remain national:
    omit `state_fips` at staging and optionally filter by state on load.
  - `CENSUS_BOUNDARY_TYPES` names `block_group` (as `CensusDataSource`
    does) instead of `blockgroup`; `blockgroup` is still accepted.

  **Migration:** pass `state_fips=` when staging or loading a state-scoped
  type; read non-Spark staged files with `geopandas.read_parquet` (geometry
  is no longer a WKT text column); custom engines must accept a `format`
  keyword in `load_polygons`; check membership against `block_group`.

### Changed

- CI public-API contract check (`scripts/contracts/`): lazily exported names
  now also carry a signature read from their source, so a changed parameter or
  default is reported even when a missing optional dependency makes the runtime
  object the `(*args, **kwargs)` dependency wrapper on both sides. A name whose
  signature cannot be observed at all is counted as unverified and fails the
  check unless allow-listed under the new `unverified_symbols` key. The
  comparison now prints every change it finds, including allow-listed ones with
  their before and after signatures, and the Python version, platform and
  installed extras of each side. The old runtime comparison still applies, so
  no change that failed the check before now passes. The allow-list is pruned
  from 113 to the 17 entries the 6.0.0 baseline still uses; the other 96
  matched no change but would have exempted any later change to the same
  names. Entries that match no change are now listed in a warning that does
  not fail the check, and each release PR re-prunes the allow-list
  (`RELEASING.md`) (#2087).
- Release tooling: `scripts/release_manager.py` no longer lists
  `docs/conf.py`, which does not exist; it checks the four real version files
  (`pyproject.toml`, `siege_utilities/__init__.py`, `docs/source/conf.py`,
  `docs/source/conf_fast.py`). `--check`, and step 1 of `--release`, now fail
  when a listed file is missing or has no version, and name it under a new
  `problems` key. Through 7.0.0 such a file was printed as `FILE MISSING` or
  `NOT FOUND` and then ignored, so the check could pass with a file missing
  (#2088).

### Fixed

- **Reporting outputs no longer silently overwrite each other (#1597).**
  - `_save_folium_map` wrote every map of a given type to a fixed name (`temp_choropleth_map.html`, `temp_marker_map.html`, …) under a shared `output_dir` (default `~/.siege_utilities`), so concurrent or repeated maps clobbered one another. Each saved map now gets a unique fragment before the extension.
  - `create_custom_presentation` and `create_presentation_from_dataframe` used second-resolution timestamps with no uuid suffix, so two decks built in the same second collided; all four PPTX creators now share one uuid-suffixed naming helper.
  - Client name and presentation `type` are now routed through the `_slugify_client_name` allow-list, and `client_code` (`get_report_output_directory`) is reduced to a single safe path segment (its final path component, hyphens preserved) before any path join, so a name like `"A/B Partners"` or a `type`/`client_code` of `../../x` can no longer build a nested path or escape `output_dir`.
- **Maps no longer silently drop or misplace geographic units (#1540).**
  - `hex_tile_layout(components="auto")` now orders components west-to-east by geographic centroid before stitching, so a single-polygon component such as Alaska or Hawaii stays west of the contiguous block instead of being placed east of Maine. The `components` docstring states the ordering.
  - An explicit `components=[[...]]` list that omits a code present in the source now raises `ValueError` naming the omitted codes, rather than silently dropping them from the layout.
  - `hex_tile_map` proportional/√ sizing now sizes by `abs(value)` relative to the largest magnitude in the data, so negative values (margins, swings) and the all-negative case render at full size; known zero/near-zero values keep a visible minimum-size outline. The `VALUE_SQRT` docstrings now match the code (area ∝ `√|value|` ⇒ side ∝ `|value|^(1/4)`).
  - `create_advanced_choropleth` draws polygons with no matching data in a "No data" style (`missing_kwds`) and warns with a count, instead of silently omitting them so the map looks complete.
- **IDML export writes a valid UCF container and no longer crashes on missing totals (#1573).** `_save_manual` now writes the `mimetype` entry first and uncompressed (`ZIP_STORED`), as the UCF/IDML container rules require, instead of leaving it deflated by the archive default. `export_report_idml` renders an absent or null KPI total as `"N/A"` rather than raising `ValueError: Cannot specify ',' with 's'`, so a GA property with no `users`/`pageviews` total still produces an IDML file.
- **Folium maps reproject to WGS84 before serializing (#1549).** `MapChartMixin._resolve_geo_data` (used by `create_choropleth_map`) and the Folium `create_bivariate_choropleth` previously serialized whatever CRS the caller passed, because GeoPandas' `to_json()` does not reproject. A projected GeoDataFrame (e.g. Albers EPSG:5070) was emitted in metres and the map centred on metre bounds read as lat/lon, producing an empty or broken map with no error. Both paths now reproject to EPSG:4326 (and compute the centre from the reprojected bounds) via a shared `_to_wgs84` helper; a GeoDataFrame with no declared CRS is assumed to be in degrees and passed through with a warning.
- **`sort_table_data` orders report tables correctly (#1602).** It backs `add_table_section`, `add_table_slide` and `ContentPageTemplate.add_table`.
  - Formatted numbers sort by value. That covers currency symbols (`$ € £ ¥ ₹ ₩`), thousands separators, percent signs, accounting negatives such as `(1,234)` and the Unicode minus sign `−`. `"$1,200"` used to sort as text, after every number.
  - Rows whose value is `None` or NaN (including standard text NaN spellings) always come last, in input order, in both directions. NaN used to scramble the order, and `None` came first on a descending sort. Embedded currency such as `1$2` remains ordinary text rather than being interpreted as an amount.

## [7.0.0] - 2026-12-15

### BREAKING

- `release_workflow` commits only the version files it changed (`VERSION`,
  `version.txt`, `setup.py`, `pyproject.toml`, `package.json`) and returns
  them as `committed_files`. Before 7.0.0 it ran `git add .`, so every
  untracked file that `.gitignore` did not exclude (for example `.env` or
  scratch output) and every change the caller had already staged in other
  files went into the release commit and, with the default `auto_push=True`,
  was pushed to `origin/release/<version>`. A changed version file that
  `.gitignore` excludes is rewritten but not committed, with a warning. The
  call returns `status: failed`, with no release commit and no push, when no
  committable version file changes, when a version file cannot be read or
  written (before 7.0.0 a write failure was only logged), or when
  `pyproject.toml` is not valid TOML or its version cannot be rewritten
  exactly (see Fixed). The workflow creates its `release/<version>` branch only
  after it has prepared the version changes and confirmed that at least one
  non-ignored version file can be committed. A failure before the release
  commit restores the version-file and index state and removes a branch it
  created; a push failure after commit leaves the branch available for retry.
  **Migration:** commit any other changes the release needs before calling
  `release_workflow`, and read `committed_files` (#1554).

- `complete_feature_workflow` reports `status: success` when the merge and push
  succeed but `git branch -d` refuses to delete the local feature branch (for
  example after a squash merge, which `branch -d` does not count as merged).
  The result has new `branch_deleted` and `remote_branch_deleted` keys. When
  the local delete is refused, `origin/<feature_branch>` is **not** deleted,
  because it may hold commits the merge did not include. When local deletion
  succeeds, the workflow fetches the current remote tip and deletes it only if
  that tip is included in the target branch, using a lease tied to the fetched
  SHA so a newer teammate push is preserved. Deletion failures are logged as
  warnings. Before 7.0.0 the call returned `status: failed`
  although the target branch had already been pushed, and a retry could never
  succeed. **Migration:** check `branch_deleted` and `remote_branch_deleted`,
  and delete the branches yourself, once their commits are merged, when they
  are `False` (#1554).

- `LongitudinalAligner.align` falls back to areal interpolation only when the
  crosswalk client raises the new `CrosswalkUnavailable` (a `ValueError`
  subclass exported from `siege_utilities.geo`, alongside `get_crosswalk`
  and `apply_crosswalk`, and from `siege_utilities.geo.crosswalk`; both
  names are the same class, #2066) when no crosswalk is configured for the requested year pair or geography. Every other crosswalk error, such as a download or
  validation failure or the processor's refusal to area-weight intensive
  columns on a merge, now propagates unchanged; 6.0.0 and earlier releases
  caught it and fell back to areal interpolation. If areal interpolation also
  fails after an unavailable crosswalk, `align` raises `RuntimeError` naming
  the transition and both causes, chained from the areal error, instead of
  returning partial data with `method="failed"`. A missing optional areal
  dependency raises its `ImportError` unchanged. The client also raises
  `CrosswalkUnavailable` for a geography listed as unavailable for a year
  pair, not only for an unlisted one. The fallback WARNING log now reads
  `Crosswalk <source>→<target> unavailable` instead of `... failed`.
  **Migration:** catch `CrosswalkUnavailable` (or `ValueError`) from
  crosswalk calls, importing it with
  `from siege_utilities.geo import CrosswalkUnavailable`, and `RuntimeError`
  from `align` instead of checking
  `method="failed"`; do not rely on an areal fallback after any other
  crosswalk error, and call areal interpolation explicitly for intensive
  columns on a merge the crosswalk cannot express. Log filters matching the
  old `failed` wording must match `unavailable` (#1408).

- `create_spark_session_with_databases` changes its default JDBC drivers to
  pgjdbc 42.7.15, MySQL Connector/J 26.10.0 and Oracle ojdbc8 23.26.3.0.0,
  replacing pgjdbc 42.3.1, mysql-connector-java 8.0.28 and ojdbc8 21.1.0.0
  (security fix, #1483). pgjdbc 42.7.15 is the patched version for the 14
  pgjdbc advisories published on 2026-11-23 against 42.7.14 and earlier;
  GHSA-hcjv-f5jh-r55v (low, 42.7.14 and earlier) lists no patched version and
  remains open. 26.7.0 is the version named as affected by CVE-2026-101768
  (Oracle October 2026 CPU); this pins 26.10.0, the next release, which the
  advisory does not list as affected. MySQL's Maven coordinate moves from
  `mysql:mysql-connector-java` to `com.mysql:mysql-connector-j`. Defaults now
  live in one coordinate map; callers can replace the package list through
  `conf.settings.SPARK_JDBC_PACKAGES` (a list or comma-separated string).
  Without an override, empty/None `database_names` adds no JDBC driver, where
  6.0.0 and earlier releases added the PostgreSQL driver. The new MySQL
  default requires MySQL Server 8.4+; Oracle 23.x supports Database 19c+.
  **Migration:** callers relying on the former implicit PostgreSQL driver must
  supply database names or a package override, and older server deployments
  must choose compatible patched overrides through `SPARK_JDBC_PACKAGES`.

- `write_df_to_parquet` and `export_prepared_df_as_csv_to_path_using_delimiter`
  no longer replace existing output by default. Both now default to Spark's
  `errorifexists` mode: when the destination path already exists, Spark raises
  `AnalysisException` and the existing data is left untouched. Spark checks only
  whether the path exists, so this also applies to an existing empty directory or a
  regular file at that path. Through 6.0.0,
  `write_df_to_parquet` defaulted to `mode='overwrite'` (#1838), and the CSV
  export always overwrote, with no way to opt out (#1839). The CSV export now
  accepts a `mode` argument. Both functions accept the Spark save modes
  `errorifexists` (alias `error`), `overwrite`, `append` and `ignore`,
  case-insensitively as Spark does. Any other value, including `None`, raises
  `ValueError` before anything is written. **Migration:** to keep replacing an
  existing destination, pass `mode='overwrite'` explicitly, for example
  `write_df_to_parquet(df, path, mode='overwrite')` or
  `export_prepared_df_as_csv_to_path_using_delimiter(df, path, mode='overwrite')`.
  Pass `mode='errorifexists'` instead of `None` or `'default'`.

- `atomic_write_with_staging` no longer deletes the contents of the caller's
  `staging_directory`. Through 6.0.0 it ran `shutil.rmtree` on that directory
  before writing and again on success or failure. A failed write therefore
  still destroyed any files the caller kept there, and two calls sharing one
  staging directory could delete or publish each other's files (#1840). Each
  call now writes into its own new child, `staging_{uuid4hex}`, publishes only
  that child's contents, and removes only that child. A `staging_directory`
  the call created itself is still removed afterwards when it is empty, with
  `os.rmdir`, so anything another writer put there stays. One that already
  existed, for example one made by `create_unique_staging_directory`, is left
  in place, empty, after each call.
  Because Spark now writes to a fresh path, `mode` is applied to
  `final_destination` instead. Through 6.0.0 Spark wrote into the
  pre-created staging directory, so `mode='error'` and `'errorifexists'`
  always raised `AnalysisException`, even when the destination did not exist,
  and `mode='ignore'` wrote nothing and then published an empty directory,
  replacing an existing destination and moving its old data to a backup. Now
  `'error'`/`'errorifexists'` raise `FileExistsError` only when
  `final_destination` exists, before anything is written, and publish
  otherwise; `'ignore'` leaves an existing destination untouched and
  publishes otherwise. For a destination path containing `..`, either
  reading counts as existing: the lexical one, as Spark resolves it, or the
  one the operating system resolves, including through symlinks.
  `'overwrite'` (the default) and `'append'` replace an
  existing destination as before; `'append'` does not merge into it. Any
  other `mode`, including `'default'` and `None` (which Spark reads as
  errorifexists), raises `ValueError` before anything is checked or written,
  as `write_df_to_parquet` and the CSV export do. The existence check runs
  once, before the Spark job, so a destination that another writer creates
  while the job runs is still replaced, as in 6.0.0 (#2037). A custom
  writer that does not create its output directory now gets
  `FileNotFoundError`; 6.0.0 created that directory before the write. Spark
  creates it.
  **Migration:** if you pre-create `staging_directory`, or build it with
  `create_unique_staging_directory`, remove it yourself after the call, for
  example with `os.rmdir(staging_directory)`. Callers that relied on the old
  clearing to discard leftover files must delete those files explicitly.
  Callers that passed `mode='error'` or `'errorifexists'` and relied on it
  always raising must check for an existing destination themselves. Pass
  `mode='errorifexists'` instead of `'default'` or `None`. A custom writer
  must create the directory it is given.

- `atomic_write_with_staging` now promotes Spark output through the Hadoop
  filesystem of its paths instead of the driver's local disk. Through 6.0.0
  it listed and copied the staged output with driver-local `os` and `shutil`
  calls, while Spark wrote through Hadoop (`fs.defaultFS` for scheme-less
  paths, or the URI's scheme). On HDFS, S3, ABFS or DBFS it therefore looked
  at an empty or missing local directory, and the real destination was never
  updated (#1574). Both paths are now resolved with the Hadoop configuration
  of the DataFrame's Spark session, as `df.write.save` resolves them (the
  SparkContext's configuration plus settings made on that session, #2082),
  and this call's staging child is renamed to the destination on that
  filesystem. The staging ownership and `mode` behaviour of the entry
  above are unchanged. How atomic the promotion is depends on the
  filesystem. On HDFS the staged directory is renamed to the destination,
  which is atomic within one HDFS namespace. On the local filesystem
  (`file:`) the staged output is first moved into a hidden sibling of the
  destination, `.<name>_staging_<uuid>` in the destination's own directory,
  as 6.0.0 copied it there (#1509): when the staging directory is on another
  mount, Hadoop's local rename falls back to copying file by file, and that
  copy lands only in the hidden sibling. The destination is then replaced by
  a rename within its own directory, so a reader never sees it partly
  published and a copy failure leaves it untouched. For a non-empty
  destination the backup rename and the publishing rename are two separate
  steps, so a reader can briefly see the destination absent between them: the
  rename prevents partial content but does not guarantee continuous
  availability. Object stores such as
  S3A, GCS and Azure Blob implement a directory rename as a copy of every
  object followed by a delete, so promotion there is not atomic and a
  failure part-way can leave partial output until recovery removes it. On
  those stores directories are key prefixes, so whether a
  call "created" its staging directory is a weak notion, and the staging
  directory is only ever removed with a non-recursive delete. Behaviour
  changes:
  - Staged output with no data files (nothing, or only markers such as
    `_SUCCESS`) raises `OSError` and leaves the destination unchanged.
    6.0.0 published the empty output and reported success.
  - A JVM-backed Spark session is required. Spark Connect sessions, and
    stand-in objects without `sparkSession._jvm`, raise `RuntimeError`
    before anything is written.
  - Staging and destination on different filesystems raise `ValueError`, as
    do a destination that is, or contains, the staging directory, or that
    lies inside this call's staging child. Paths are compared fully
    qualified. A destination inside the staging directory, beside the
    child, is allowed. The overlap check compares path spellings; on the
    local filesystem it additionally resolves directory symlinks and
    rechecks containment, so a staging directory reached through a link into
    the destination is rejected before anything is moved (#2082). On other
    filesystems only the spellings are compared.
  - Replacing a destination with `mode='overwrite'` or `'append'` keeps
    6.0.0's rules: a non-empty destination is renamed to
    `<name>_backup_<uuid>`, which is kept; an empty destination directory
    is removed and replaced without a backup; and a file at the destination
    raises `NotADirectoryError` before anything is published, leaving the
    file untouched (6.0.0 also raised there, when its rename failed).
    `'append'` does not merge into the destination: after promotion the
    destination holds only the newly staged output, and any previous data
    remains only in `<name>_backup_<uuid>`. The
    promoted files are verified against the staged ones (names and sizes).
    If promotion fails, the previous destination is restored, including an
    empty destination directory (on the local filesystem with its previous
    permissions); if that recovery fails, `RuntimeError` names the
    destination and the backup it kept. On a store whose rename is a copy
    followed by deletes, a failure while the previous destination is being
    moved aside, or while it is being put back, can leave the previous data
    split between the destination and `<destination>_backup_<id>`. Nothing
    is deleted and the error names both paths; check both before retrying.
    As in 6.0.0, a destination that is a symbolic link to a non-empty
    directory has the link itself moved aside as the backup, and any other
    symbolic link (to an empty directory, to a file, or dangling) raises
    `NotADirectoryError` and is left untouched. Opt-in removal after a
    verified promotion is deferred to #2059.
  - A destination spelled through `..` past a symbolic link (`link/../x`) is
    now published at its lexical reading, as Spark resolves it; 6.0.0
    published it at the path the operating system resolves through the
    link. The refusing modes still treat either reading as existing.
  - After a successful publish, an error removing a staging directory that
    the call created now propagates instead of only being logged. A refusal
    because the directory is not empty still only logs and leaves it. Because
    the destination is already published when this is raised, a retry with
    `mode='error'` then fails (the destination now exists) and a retry with
    `mode='overwrite'` makes another backup; inspect the destination before
    retrying.
  - When Hadoop's local copy into the hidden sibling fails part-way (for
    example on an unreadable part file), the JVM's exception propagates as
    `py4j.protocol.Py4JJavaError`, which is not an `OSError`; 6.0.0 raised
    `PermissionError` or another `OSError` from its driver-side copy. The
    destination is untouched in both. Code that catches only `OSError`
    around this call must also catch `Py4JJavaError`.
  - `spark_utils.shutil` and `spark_utils.tempfile` are no longer
    attributes of the module, so code that patches them must patch the
    standard-library modules instead.
  - `create_unique_staging_directory` no longer creates a literal local
    directory tree for a URI `base_path`. Any scheme of two or more
    characters, with or without `//authority` (`s3a://`, `hdfs://`,
    `abfss://`, `dbfs:/`, `hdfs:/`, `file:/`), is returned as a unique path
    string with the original slashes and nothing is created; the Spark
    write creates it on the right filesystem. As in Hadoop, a leading
    `name:` of two or more characters is a scheme, so a relative
    `data:2024/x` is treated as a URI. A URI with no authority or non-root
    path (`s3a://`, `dbfs:`, `hdfs:/`, `file:///`), or a URI passed as a
    `pathlib.Path` (which drops `//authority`), raises `ValueError`. A
    scheme-less `base_path` is still created eagerly on the driver's local
    disk and is not looked up through `fs.defaultFS`; one-letter drive
    prefixes such as `C:/` stay local.
  None of this was run against a live HDFS, S3, ABFS or DBFS cluster or
  across two real mounts; the tests use a disk-backed Hadoop filesystem
  double, including Hadoop's local copy fallback and a rename that stops
  part-way, and real Spark on the local filesystem with that fallback
  forced and with a default filesystem set only on the session.
  **Migration:** keep the staging directory and the destination on one
  filesystem, with the destination outside the staging directory's own path
  and not containing it. Expect empty output to raise rather than succeed.
  Use a JVM-backed (classic) Spark session, not Spark Connect. Pass
  staging URIs to `create_unique_staging_directory` as `str`, with an
  authority or non-root path, and on a cluster pass a fully qualified URI
  as the staging base. On object stores, don't assume readers are isolated
  from a partly published destination.

- `SnowflakeConnector.upload_dataframe(..., overwrite=True)` (and
  `upload_to_snowflake(..., overwrite=True)`) no longer drops or truncates the
  target table before the new rows are loaded. Through 6.0.0, with
  `auto_create_table=True` it ran `DROP TABLE` and then a separate
  `CREATE TABLE` under autocommit, so a failed CREATE or load left the table
  absent or empty. With `auto_create_table=False` the connector's
  `write_pandas` overwrite truncated the table before copying (#1837). The new
  rows are now loaded into a uniquely named staging table first
  (`<table>_SU_STAGE_<12 hex>`). With `auto_create_table=False`, the staged
  rows sit in a session-temporary table that the connector's `write_pandas`
  load creates (`table_type="temporary"`) with the column types Snowflake
  infers from the uploaded data, and the target's rows are then replaced in
  one `INSERT OVERWRITE` statement, which converts the values to the target's
  column types. A temporary table is not visible to other users or sessions,
  so other roles cannot read the staged rows, and Snowflake purges it when
  the session ends if cleanup fails. With snowflake-connector-python 3.7.1 or
  later the load creates the temporary table and copies into it; with 3.0.0
  to 3.7.0 it loads a temporary table with a random name and renames it to
  the staging name. If a table already has the staging name, the call raises
  `RuntimeError` before loading anything. This path was not tested against a
  live Snowflake account. In particular, whether converting the inferred
  staging types to the target's types in `INSERT OVERWRITE` gives the same
  values as 6.0.0's `COPY` into the target was not verified for
  `TIMESTAMP_TZ` and `TIMESTAMP_LTZ` targets (session time zone), for
  `VARIANT`, `OBJECT` and `ARRAY` targets, or for strings longer than a
  `VARCHAR(n)` target column. The target table object is kept, with
  its grants, owner, kind, streams and Time Travel history. Row access and
  masking policies on the target are not examined and do not apply to the
  session-temporary staging table, but no other role can read that table;
  they apply again once the rows are in the target. This relies on the
  connection's autocommit, which is assumed and not checked; the staging
  table of the `auto_create_table=True` path below is permanent. These limits
  are tracked in #2034. Column names on this
  path are quoted as the connector's `write_pandas` quotes them, so names such as
  `First Name` still work (names containing a double quote need
  snowflake-connector-python 3.1.0 or later); an empty column name or one containing a control
  character, including a trailing newline, raises `RuntimeError` before any
  staging or data SQL runs. With
  `auto_create_table=True`, the staging table is created from the
  DataFrame's columns and exchanged with the target in one
  `ALTER TABLE ... SWAP WITH`, or renamed into place when there is no
  target. As with 6.0.0's drop-and-recreate, the target then becomes a new,
  permanent table object: explicit grants, streams and Time Travel history
  of the previous object do not carry over. If any step fails, the original
  table is left as it was, the staging table is dropped if the call created
  it, and `RuntimeError` is raised. If the final `SWAP`, `RENAME` or
  `INSERT OVERWRITE` is applied on the server but the client still sees an
  error (for example a response timeout), the call raises although the
  target already holds the new rows. After a successful upload the staging
  table is dropped; if that cleanup fails, including with an
  `InterfaceError`, the upload still succeeds and the leftover table name is
  logged as an error. **Migration:** privileges depend on the path. With
  `auto_create_table=False` an overwrite needs INSERT and DELETE on the
  target, which is what Snowflake documents for `INSERT OVERWRITE` ("a role
  that has both `INSERT` and `DELETE` privileges on the target table"; 6.0.0's
  truncate needed TRUNCATE rather than DELETE). That documentation does not
  list OWNERSHIP, and `INSERT OVERWRITE` is the only statement the connector
  sends that names the target, so ownership of the target is not needed.
  Snowflake documents that creating the temporary staging table does not
  require CREATE TABLE on the schema; with snowflake-connector-python 3.0.0
  to 3.7.0, however, the load also renames the temporary table into place,
  and Snowflake's `ALTER TABLE` documentation says renaming a table requires
  CREATE TABLE on the schema, with no exemption stated for temporary tables
  (no worse than 6.0.0, which created and renamed a permanent table on those
  versions). The load's temporary stage and file format are created by
  `write_pandas` as in 6.0.0. Not tested against a live Snowflake account.
  Both overwrite paths now check a table with a `%s`-parameterised
  `INFORMATION_SCHEMA` query (the staging name with `auto_create_table=False`,
  the target with `auto_create_table=True`), so under
  `snowflake.connector.paramstyle` `qmark` or `numeric` an overwrite,
  including one with the default `auto_create_table=True`, raises before
  anything is loaded, with the target unchanged, where 6.0.0 worked (not
  run). The target must
  already exist: with `auto_create_table=False`
  and `overwrite=True` a missing table now raises, whereas 6.0.0 with
  snowflake-connector-python 5.2.0 let `write_pandas` create it; pass
  `auto_create_table=True` to create a missing table. With
  `auto_create_table=True` an overwrite needs CREATE TABLE on the schema,
  visibility of the target in `INFORMATION_SCHEMA.TABLES`, and OWNERSHIP of an existing
  target, which the swap requires as 6.0.0's `DROP TABLE` did. Snowflake
  does not allow a swap with a temporary table, so overwriting a temporary
  table with `auto_create_table=True` now fails with the original intact,
  instead of dropping it and recreating it as a permanent table. With
  `auto_create_table=False` no swap is involved; Snowflake's `INSERT`
  documentation states no table-kind restriction for `INSERT OVERWRITE`
  (it lists temporary tables as supported for its conditional form), but
  overwriting a temporary target this way was not tested. Overwrite now refuses table
  names longer than 233 characters with `RuntimeError` before any staging or
  data SQL runs (`USE DATABASE` and `USE SCHEMA`, when requested, run first),
  because the staging name adds 22 characters to Snowflake's 255-character
  identifier limit. The staging table name is logged before it is created.
  With `auto_create_table=True` a permanent staging table can be left behind
  by a failed cleanup (its name is logged as an error), by a staging
  `CREATE` that the server applied while the client saw an error (not
  dropped, because the call cannot prove it created that table; its name is
  logged as a warning), or by a process killed mid-upload. Find such tables
  with `SHOW TABLES LIKE '%_SU_STAGE_%'` and drop them. The temporary staging
  table of the `auto_create_table=False` path is purged when the session
  ends. The private
  `_create_table_from_dataframe` helper no longer accepts `overwrite=True`
  and raises `ValueError` instead of dropping the table.

- The `SocialMediaReportGenerator` and `AnalyticsReportGenerator` report
  methods now write a PDF into the generator's output directory and return its
  `Path`. Through 6.0.0 they called `ReportGenerator` methods with a different
  signature (`create_analytics_report`) or methods that do not exist
  (`create_performance_report`, `create_custom_report`), wrote no PDF, and
  either raised `AttributeError` or returned a report-content dictionary, so
  the annotated `Path` was never a real file. The PDF includes the collected
  metrics, tables, insights and charts. The file name is the report title
  reduced to `[A-Za-z0-9_-]` and cut to 80 characters (`report` when nothing
  is left), plus a unique suffix, so a repeated title never overwrites an
  earlier report. A facade chart configuration with an unsupported `type`
  raises `ValueError` naming the type. A chart raises `ValueError` naming the
  chart when a series has a different number of values than there are labels,
  when a known value is not a real number, or when the known values of a pie
  chart total zero; for a line chart with several series the message names the
  chart, not the series. Known `Decimal` and NumPy values reach the chart
  engine as built-in numbers. A missing chart value (`None`, a float or NumPy NaN,
  a `Decimal` NaN, or `pandas.NA`) is a gap: bar and pie charts omit it and
  line charts leave a break. A chart with no labels, no datasets or no known
  values is left out of the PDF together with its heading, and a warning is
  logged. Labels are checked first: a chart with no labels is left out with a
  warning even when it carries values, while a chart with labels and an empty
  series, or a series of the wrong length, raises; for example, Google
  Analytics `daily_traffic` data with dates but no user counts now raises and
  writes no PDF. The social-media generator produces PDF only; its PPTX
  wording is removed (#1461). **Migration:** use the returned `Path` as the
  PDF; code that handled the old `AttributeError` or read the returned
  dictionary must be removed or updated, and code that expected a fixed file
  name must read the returned path instead; build any PPTX separately with
  `PowerPointGenerator`.

- `Collaborator.access_expires`, `Collaboration.end_date`,
  `Credential.expires_at`, and `OAuthIntegration.expires_at` accept past
  datetimes, so persisted models can reload after expiry; constructing one with
  a past value used to raise a validation error and no longer does. Expired
  items still load as expired: `is_expired`, `is_token_expired`,
  `needs_refresh`, `is_access_expired` and `Collaboration.is_active` report
  them, and `Person.get_valid_credentials` and `get_valid_oauth_integrations`
  exclude them. These checks now accept timezone-aware values such as
  `2026-01-01T00:00:00Z` or any UTC offset and compare the instant, where
  6.0.0 and earlier releases raised `TypeError` (at construction, comparing an
  aware value with a naive `datetime.now()`). Naive values keep their meaning:
  local wall-clock time. A naive value within a day of `datetime.max` or
  `datetime.min`, such as a `datetime.max` "never expires" value, cannot be
  shifted by a UTC offset and is read at its nominal instant, so it still
  compares as far future (or far past) in any local timezone. Stored values
  are not converted, and valid naive future values behave as in 6.0.0. The
  validator methods `Credential.validate_expires_at`,
  `OAuthIntegration.validate_expires_at`,
  `Collaborator.validate_access_expires` and
  `Collaboration.validate_end_date` are removed; code that calls them
  directly, or overrides them in a subclass, must drop those calls or
  overrides.
  **Migration:** code that relied on that validation error
  to reject an already-expired value must check the value itself, for example
  by calling the model's expiry or active-state check after construction
  (#1496).

- A Dynamics `upsert_records` call that splits records into batches no longer
  loses completed batches when a later batch fails in transport or with a
  server error. The failed batch's records are reported as `UpsertError`
  entries ("Dynamics batch failed: ...") and the other batches still count,
  matching HubSpot and Zoho; in 5.0.0 and 6.0.0 the whole call raised
  `ConnectorError` and discarded the results of earlier batches.
  Authentication and rate-limit errors still stop the upsert (#1920).
  **Migration:** code that caught `ConnectorError` from a Dynamics
  `upsert_records` call to detect a failed batch must check
  `result.failure_count` and `result.errors` instead; no exception is raised
  for that case now.

- Place history reverse lineage uses `CrosswalkRecord.reverse_weight`, also
  accepted by `DictCrosswalkProvider.add`, for step weights, cumulative target
  shares, and `min_weight` pruning, so reverse-lineage steps and weights differ
  from 6.0.0. Steps pair GEOIDs with their correct vintage years, and
  `Lineage.terminal_weights` sums paths reaching the same terminal GEOID while
  preserving `terminal_geoids`. If any retained reverse terminal path lacks a
  reverse share, the entire `terminal_weights` dictionary is empty; ancestry and
  the legacy forward allocation on those steps remain available. Forward
  traversal now skips nonpositive and nonfinite record weights, and terminal
  totals contain only finite, positive values. **Migration:** supply
  `reverse_weight` on crosswalk records (and to `DictCrosswalkProvider.add`)
  wherever reverse shares or `min_weight` pruning matter; treat an empty
  `terminal_weights` as "reverse shares incomplete", not as zero weight, and
  read `terminal_geoids` for ancestry; and re-check any code that read the step
  years or terminal totals from the old output (#1434).

- Connector diagnostics (exception messages, log lines, `UpsertError` text
  and `UpsertResult` repr) keep the value of a quoted JSON or mapping field
  named `code` or `key` when that value is a plain literal: at most 32
  letters, digits and `_ . : -`, not an opaque token-like run of 16 or more
  mixed letters and digits, and containing no configured credential of any
  length. Zoho and HubSpot error codes (`"code": "INVALID_DATA"`) and record
  keys (`"key": "row-7"`) are now readable; 5.0.0 and 6.0.0 replaced every
  such value with `[REDACTED]`. Any other `code` or `key` value is still
  masked whole, including URLs, userinfo, percent or backslash escapes,
  nested JSON strings, spaces, non-ASCII text, opaque tokens and configured
  credentials. In query strings and form bodies (`?code=`, `&key=`,
  `code=...&client_secret=`) both names stay redacted, because they carry
  OAuth authorization codes and API keys there. Authorization and API-key
  headers, Bearer tokens, URL query credentials and credential-named fields
  (`token`, `secret`, `access_token`, `client_secret`, `api_key`, `password`
  and the rest) are redacted as before (#1920).
  **Migration:** a plain literal secret (for example a short alphanumeric
  value with a separator) placed in a JSON field named `code` or `key` is no
  longer hidden by the field name alone; configure it as the connector's
  credential so value-based redaction covers it, or rename the field.

- Survey inference uses separate effective sample sizes and unweighted
  respondent counts while retaining weighted display bases. Proportion tests
  skip longitudinal deltas, top-N shares keep the full denominator, and
  MEAN_SCALE uses weighted means and standard errors, so published
  significance flags, shares, means and confidence intervals can differ from
  6.0.0 for the same data. `chi_square_flag` tests the unweighted respondent
  counts, so on a weighted table it reports the unweighted sample
  association, not a design-corrected population test. `build_chain` now
  raises `CrosstabInputError` for negative, missing or non-finite weights and
  for a weight column that is not numeric (text, dates, durations, complex
  numbers or categories); Decimal, Fraction, object-dtype, nullable and bool
  weight columns, including Arrow-backed ones, are read as floats. Weighted
  sums of a Decimal metric column are computed in floating point, so their
  last digits can differ from exact Decimal arithmetic.
  `column_proportion_test` now raises
  `SignificanceError` on builder-produced metric-sum tables (a non-unit
  `metric`), not only on manually constructed Views, and chi-square rejects
  metric-sum tables. MEAN_SCALE `ci` is now `None` when the effective n is
  below 2 (6.0.0 reported `0.0` at an effective n of 1 or less and a finite
  interval between 1 and 2), and an effective n below 30 without SciPy raises
  `SignificanceError`. **Migration:** re-run published survey crosstabs and
  compare their significance flags and confidence intervals. Clean negative,
  missing or non-finite weights before calling `build_chain`. Manually
  constructed Views must provide `effective_n` for proportion tests and
  `respondent_count` for chi-square. Do not run proportion or chi-square tests
  on metric-sum tables. Treat `ci=None` as "not estimable", not zero width, and
  install SciPy for small-sample Student's t intervals (#1478).

- The Salesforce Bulk API CSV upload (used by `bulk_insert`, and by
  `upsert_records` above 2,000 records or with `force_bulk=True`) is no
  longer resent after an uncertain failure. A transport failure or server
  error on the upload now raises `ConnectorError` without a second upload,
  because the job may already have accepted the data; in 5.0.0 and 6.0.0 the
  upload was retried like any PUT. Responses that prove the upload was not
  processed are handled as before: the single replay after a token refresh on
  401, and the resend after a 429 wait (#1920).
  **Migration:** a transient network or server failure during the upload now
  surfaces as `ConnectorError` instead of being retried. Check the job's state
  in Salesforce before running the bulk call again; the failed job is left
  open and is not closed.

- `ReportGenerator.generate_pdf_report` now applies the client's branding to
  the whole PDF, not only to the charts. Through 6.0.0 the page template was
  built without it, so a report for a branded client (for example
  `ReportGenerator("elect_info")`) had no header, footer, page numbers, logo,
  brand text colours or brand margins (#1789, #1588 item 1). Every page now
  carries the header, footer and page number; before, even a template given a
  `template_config` YAML drew them on the first page only, and the first
  page's frame kept the default width despite its brand margins. The
  `page_numbers` and `header_footer` arguments of
  `create_comprehensive_report` still have no effect; a branded report draws
  the header, footer and page number on every page. The brand text colour
  applies to headings and `BodyText`; the body lines of text sections
  (`Normal`) and of insight lists (`Bullet`) stay unbranded, as before. A branded
  report's tables also follow
  the brand: the header row takes `colors.primary`, with whichever of
  whitesmoke and `colors.text_color` is readable on it (WCAG AA), the body is
  white with `colors.text_color` text, and the grid is the primary colour
  unless that would not show on white (#1993). Unbranded reports keep the grey,
  beige and black table and have no header or footer, as before. Building a
  PDF makes no network calls by default: an `http(s)` logo URL in the
  branding (every built-in profile has one) is left out, with one info log
  line per document, and a cached copy is not used either; a local logo path
  is drawn as before. `ReportGenerator(..., fetch_remote_assets=True)` (or the
  same argument on `BaseReportTemplate`) downloads remote logos, each at most
  once per document even when its saved file name differs from the URL; a
  logo that cannot be fetched is then left out, logged, and tried once per
  document, not once per page. Through 6.0.0 a `template_config` YAML with a logo URL
  was downloaded, and a failed download was retried on every page.
  `colors` values are read the way the charts read them (matplotlib names,
  `"#abc"`, `"#13293D80"`, RGB(A) tuples); `text_color` and
  `header_footer_text_color` also still accept the `"0x13293D"` strings and
  integers that template YAML could use through 6.0.0. Two values are read
  differently: `"#abc"` was `#000ABC` and is now `#AABBCC`, and
  `"#13293D80"` was `#293D80` and is now `#13293D` at 50% opacity, as in the
  charts. When the `ReportGenerator` is created, a `primary`, `secondary`,
  `accent`, `text_color` or `header_footer_text_color` entry that is present
  but not a colour (including `None`, and `0x` or integer forms for the three
  chart colours) raises `BrandingColorError` naming the key and the value;
  before, it failed later or inside seaborn with an unnamed `ValueError`, or
  a named table colour such as `"navy"` crashed the template. A `fonts`,
  `header`, `footer`, `logo`, `footer_logo` or `page_margins` entry of the
  wrong shape (including a font size or leading that is not a finite number
  of at least 1, or a logo size or margin that is not a finite, non-negative
  number), a `footer.page_number_format` that does not take exactly one
  `%` value (such as `'Page %s'`), or margins that leave less than 72 pt for
  the page frame raise `BrandingConfigError` (a `ValueError`, and the base of
  `BrandingColorError`) naming the entry; through 6.0.0 a registered profile's
  page entries were ignored, and a template YAML's raised an unnamed error.
  `None` for one of those sections, or for a font size or margin, means unset.
  **Migration:** to keep the 6.0.0 look for a known client, pass
  `ReportGenerator(client_name, branding_config={})`; a template YAML given as
  `template_config` still replaces the client branding for the page template.
  To include remote logos, pass `fetch_remote_assets=True` (this needs network
  access at build time) to `ReportGenerator`, `AnalyticsReportGenerator` or
  `SocialMediaReportGenerator`, or point `logo.image_url` at a local file,
  which needs no opt-in.

- Census catalog cache filenames percent-encode dataset ids, keeping slash-based
  ids such as `eits/resconst` and `dec/pl` in the cache directory and visible to
  cache clearing. Yearless keys use a distinct `none` suffix, and cache logging
  accepts `year=None`, including write failures. Entries in the old nested
  layout are no longer read or cleared: the next load fetches and caches a
  fresh copy at the new key, and the old nested files can be deleted by hand.
  `CatalogCache.clear(dataset, year)` removes only
  that entry, including a yearless one with `year=None`; `clear()` still
  removes every entry. Passing only a dataset or only a year now raises
  `ValueError` instead of deleting the whole cache (#1405).
  **Migration:** call `clear()` with no arguments to empty the whole cache,
  or pass both `dataset` and `year` (`year=None` for a yearless entry) to
  remove one entry; expect one refetch after upgrading for each dataset id
  containing `/` or other percent-encoded characters and for each yearless
  entry (formerly `_None.json`), and delete the old files by hand if disk
  space matters.

- PostGIS and DuckDB `upload_spatial_data` (and `upload_to_postgis` /
  `upload_to_duckdb`) default to `if_exists='fail'` instead of `'replace'`, so
  an upload no longer silently replaces an existing table. DuckDB also accepts
  `'append'` and raises for any other value, and rejects an input column named
  `geometry_wkt` (its storage column), which v6.0.0 silently overwrote.
  **Migration:** pass `if_exists='replace'` where replacing an existing table
  is intended, and rename any `geometry_wkt` column before uploading (#1818).

- PostGIS and DuckDB `execute_spatial_query` return rows for every
  row-returning statement, including CTEs (`WITH ...`) and
  `INSERT`/`UPDATE`/`DELETE ... RETURNING`. In v6.0.0 only queries starting
  with `SELECT` returned a GeoDataFrame, so a CTE or `RETURNING` write returned
  a row count (PostGIS) or the first value of its result (DuckDB) and its rows
  were lost. Fetched `RETURNING` rows are decoded
  without replaying the write. Tabular results come back without an active
  geometry; other statements still return the affected-row count, or -1
  (#1414); a DuckDB `CHECKPOINT` currently returns an empty frame instead
  (#2036). **Migration:** code that read a number from a CTE or `RETURNING`
  query now receives a GeoDataFrame; use `len(result)` for the count or read
  the returned rows.

- PostGIS `execute_spatial_query` inside a caller's transaction no longer
  rolls back that transaction on the caller's behalf, and commits it only for a
  write. A failed statement rolls back to a savepoint and keeps the caller's
  earlier work; in v6.0.0 the connector rolled back the whole transaction. The
  connector still commits the caller's transaction after a statement whose
  first word is not `SELECT` and that contains one of the write keywords
  `INSERT`, `UPDATE`, `DELETE`, `MERGE`, `CREATE`, `DROP`, `ALTER`, `TRUNCATE`,
  `COPY`, `CALL`, `DO`, `GRANT` or `REVOKE`, as v6.0.0 did. Any other
  statement does not commit: read-only statements such as `WITH ... SELECT`,
  `EXPLAIN SELECT` or `SHOW`, and statements such as `REFRESH MATERIALIZED
  VIEW`, `COMMENT ON` or `ANALYZE`, no longer commit the caller's pending
  work; in v6.0.0 every statement not starting with `SELECT` committed. Leading comments and parentheses are
  skipped when finding that first word, so a `SELECT ... FOR UPDATE` behind a
  comment keeps the caller's transaction and row locks; v6.0.0 committed it.
  A standalone transaction-control statement
  such as `BEGIN`, `SAVEPOINT` or `RELEASE` runs as written, without the
  connector committing it, and returns -1, so `BEGIN` now leaves a
  transaction open (#1818). **Migration:** after a `SpatialQueryError` inside
  your own transaction, call `connection.rollback()` if the earlier work
  should be discarded; commit explicitly after read-only statements and after
  statements without one of those write keywords; finish a
  transaction opened with `BEGIN` with `COMMIT` or `ROLLBACK`.

- PostGIS and DuckDB reads keep the source CRS when `crs` is omitted.
  `download_spatial_data` and PostGIS `execute_spatial_query` previously
  reprojected to the configured default CRS (EPSG:4326), and DuckDB labelled
  every table EPSG:4326. Now a PostGIS result keeps its native SRID (for
  example EPSG:3857), a PostGIS table without an SRID reads with CRS `None`,
  and a DuckDB table read uses the CRS stored at upload. DuckDB tables written
  before this release have no stored CRS and read with CRS `None`; asking such
  a read to reproject with `crs=` raises `SpatialQueryError`. Tables written by
  `convert_spatial_format(..., 'duckdb')` do not store a CRS yet either
  (#2036). DuckDB stores the
  CRS with `COMMENT ON TABLE`, so the `performance` and `all` extras now
  require `duckdb>=0.10.0` (previously 0.7.0). An invalid `crs=`
  passed to `execute_spatial_query` now raises before the query runs, and a
  query batch that mixes a
  transaction-control statement (`BEGIN`, `COMMIT`, `SAVEPOINT` and similar)
  with other statements is rejected before anything executes. **Migration:**
  pass `crs="EPSG:4326"` (or your target) to keep reprojected output; for a
  DuckDB table written by an earlier version, pass `source_crs=` with the CRS
  it was written in (EPSG:4326 if unsure, as before), or upload it again;
  upgrade DuckDB to 0.10.0 or later; run transaction-control statements on
  their own (#1818).

- `databricks.dataframe_bridge.spark_to_geopandas` raises `ValueError` when the
  CRS metadata column mixes null and non-null values, even when `crs=` is
  supplied, where 6.0.0 let unknown-CRS rows inherit another row's CRS. When
  the stored CRS is known and `crs=` names a different CRS, coordinates are
  reprojected to `crs=` instead of being relabelled without transformation
  (stored EPSG:4326 `POINT (1 1)` with `crs="EPSG:3857"` now has x ≈ 111319.49,
  where 6.0.0 returned x = 1.0 labelled EPSG:3857). An
  invalid stored CRS definition raises `pyproj.exceptions.CRSError` even when
  `crs=` is supplied, where 6.0.0 hid it behind the requested CRS. When the
  metadata column is absent or entirely null, `crs=` declares the input CRS
  without transforming, and omitting it leaves the CRS unknown (#1413).
  **Migration:** fill missing CRS metadata or split rows by CRS before
  conversion; fix invalid stored CRS values; if you used `crs=` to relabel data
  whose stored CRS was wrong, fix the stored CRS column instead.

- `NCESLocaleClassifier.classify_points`, `classify_polygon` and
  `classify_polygons` reproject GeoDataFrame/GeoSeries inputs that carry a CRS
  to EPSG:4269 before reading coordinates; on v4.0.0 projected metres were read
  as degrees, so a point classified 11 in EPSG:4269 classified 43 after
  `to_crs(3857)`. `h3_spatial_join` and `s2_spatial_join` reproject polygon
  frames to EPSG:4326 instead of joining on projected metres, and
  `h3_index_polygon` and `s2_index_polygon` now accept GeoDataFrame/GeoSeries
  polygon inputs (6.0.0 raised `TypeError` for them) and reproject them the
  same way. Inputs without a CRS, including bare Shapely or GeoJSON polygons,
  whose coordinates exceed ±180 longitude or ±90 latitude now raise
  `ValueError` naming the function, axis and value, where v4.0.0 passed them
  on as degrees. Caller frames are not mutated; bulk locale results keep the
  caller's original geometry, CRS, index and attributes. Valid geographic
  inputs, with or without CRS metadata, behave as before; point columns passed
  to the cell-based joins remain latitude/longitude degrees (#1451).
  **Migration:** set the true source CRS on projected data (`gdf.set_crs(...)`)
  before calling these functions; bare Shapely or GeoJSON geometries must be
  longitude/latitude degrees; expect `ValueError` where v4.0.0 silently
  returned codes, cells or join rows for out-of-range coordinates.

- Git branch operations and workflows reject refs that 6.0.0 and earlier
  releases accepted:
  option-like refs, reserved revision aliases, bare filenames and bare worktree
  path collisions are refused before git runs, a bare dotted name
  such as `v1.2` or `hotfix-1.2.3` now raises, and a name equal to a top-level
  file or directory in `repo_path` now raises, for remotes as well as branches.
  Every base, target and generated branch name is validated, ref arguments are
  passed after explicit option/path boundaries, and Git 2.23 or newer is
  required because the helpers use `git switch`. `switch_branch` resolves exact
  local and remote-tracking refs instead of substring matching, preventing
  accidental path restoration. `push_branch`/`pull_branch` keep their
  historical behaviour for a falsy `branch_name` (`None` or `""` pushes or
  pulls the current branch); only a non-empty name is validated and used as an
  exact `refs/heads/<name>`. **Migration:** upgrade Git to 2.23 or newer on any
  host that runs these helpers; rename refs, branches and worktree paths that
  are now rejected (for a dotted name use a slash namespace such as
  `release/1.2`; avoid names that equal a file or directory in `repo_path`);
  and pass an exact local branch or remote-tracking ref name to
  `switch_branch`, because a partial or substring name no longer matches
  (#1543).

- Config exports with `exclude_sensitive=True` (`to_dict`, `to_yaml`,
  `export_entities`) redact more fields and values than in 6.0.0: fields
  whose Pydantic alias names a credential, credential names in bytes keys,
  the whole value under any other non-string key except `int`, `float`,
  `bool` or `None` (for example a `date`, `datetime`, `UUID`, plain `Enum`,
  `Path` or tuple key), including wholly public subtrees, and every value in
  a sensitive position other than `None` or an exact empty or zero builtin,
  including falsey objects and secret subclasses (see Security).
  **Migration:** read credentials from the live model or your secret store,
  not from an `exclude_sensitive=True` export; such exports now carry
  `***REDACTED***` in those positions, and `import_entities` rejects them
  with `ValueError("Cannot import redacted ...")`. Use string keys for
  metadata that must survive a redacted export. Export with
  `exclude_sensitive=False` only to a trusted destination (#1460).

- `ChartGenerator` chart wrappers and both `BaseChartEngine` dispatchers
  (`generate_chart_from_dataframe` and the custom-chart dispatcher) forward
  engine arguments by keyword, so titles, column mappings, geometry and
  dimensions reach the intended engine parameters instead of shifting by
  position (on v6.0.0 a scatter title arrived as the colour column and the
  width as the title). The choropleth,
  bivariate and DataFrame wrappers take a keyword-only `geo_data`, and
  custom-chart configurations forward `geo_data` and their column selections.
  The line wrapper accepts a single `y_column` string or a list. The basic
  wrappers' `width`/`height` defaults change from `800`/`600` to `8.0`/`6.0`;
  the engines already passed these values to matplotlib as `figsize` inches,
  so the v6.0.0 "pixels" docstrings were wrong and are corrected. The
  bivariate and geographic analytics
  examples run offline with explicit sample geometry and current API
  arguments (#1517). **Migration:** pass `width`/`height` in inches, and pass
  them explicitly if you depended on the old defaults; pass `geo_data=` by keyword; check any
  call that relied on the old positional shift.

- Numpy Fisher-Jenks classification preserves the optimal partition with
  `min(k, n_unique)` nonempty classes, including singleton outliers and tight
  clusters far from the data minimum, whose segment SSE is now accumulated
  per segment instead of from cancelling prefix sums. Both classification
  backends use upper-inclusive bins and class maxima for natural-break edges,
  and the no-mapclassify `create_choropleth` path colours a value on an
  internal edge with its own (lower) class. NaN and positive/negative
  infinity receive bin `-1` and are excluded from break calculations. When
  the first class holds only the minimum, `breaks[0]` and `_break_low` are
  the next float below the minimum, so that class is not merged away. On the
  mapclassify backend, natural breaks keep every class instead of merging a
  class that holds only the minimum, and fall back to the exact calculation
  when mapclassify's result is not k strictly increasing edges. In 6.0.0 the
  numpy backend of `classify_series` assigned a value exactly on an internal
  break to the upper class (`searchsorted(..., side="right")`; the
  mapclassify backend was already upper-inclusive), masked only NaN so
  infinities were classified on both backends, and natural breaks on either
  backend could differ for small, clustered or outlier data (for example
  `[1, 2, 3]` with k=3 gave 2 classes). **Migration:** expect values on an
  internal break to move down one class on the numpy backend, infinite
  values to get bin `-1` on both backends, and natural breaks to change on
  both backends; recompute stored classifications and natural breaks rather
  than mixing them with 6.0.0 output (#1455).

- Resolve configuration paths on first access so imports survive an unset
  `HOME` and a uid without a passwd entry. Use a temporary per-uid home
  substitute when lookup fails, and check environment overrides before
  resolving defaults. Guard default downloads and defer Census catalog,
  inventory, and PL cache paths too. Every path constant in
  `siege_utilities.config.paths` (27 names, such as `LOG_DIR`, `DATA_DIR`
  and `TEMP_DIR`), `SIEGE_UTILITIES_HOME`, `SIEGE_CACHE_DIR` and
  `SIEGE_OUTPUT_DIR` in `siege_utilities.config.constants`, and
  `pl_downloader.DEFAULT_CACHE_DIR` are now resolved when first read, not
  when their module is imported. So an environment override set after
  import but before the first read now takes effect (all 20 path variables,
  for example `SIEGE_LOG_DIR`), a derived path first read after its parent
  constant was reassigned follows the new parent, the names are absent
  from `vars(module)` until first read, and `SIEGE_AUTO_INIT_DIRS=true`
  now creates directories on first path access rather than at import.
  **Migration:** code that relied on those directories existing
  immediately after import must touch the path (for example through
  `get_file_path`) or create the directory itself, and code that set a
  path variable after import and expected it to be ignored must set it
  before the first read (#1448).

- AREA, POPULATION and HOUSING crosswalk transformations use `area_weight`,
  `population_weight` and `housing_weight`, respectively, and raise `ValueError`
  naming the source and target for a missing weight on a matched
  source/target row. AREA no longer treats a missing `area_weight` as 1.0, which
  silently counted the full value toward that target; fix or drop such
  crosswalk rows before calling. The check applies to every AREA call,
  including calls that name only `intensive_variables`. Sources absent from the
  crosswalk still keep their values. POPULATION and HOUSING also raise for a
  missing weight column. The Census crosswalk client currently supplies only
  area weights. `aggregation_func='weighted_mean'` divides by the weight of the
  rows with a non-missing value, so a missing value no longer lowers the mean;
  a target whose values are all missing is NaN with coverage 0.0. Previously
  every row's weight stayed in the denominator. EQUAL now divides each source
  among its targets, so split outputs change and conserve totals. Extensive
  totals (`aggregation_func='sum'`, the default) are NaN for a target with any
  missing contributing value, meaning a matched row with a nonzero weight,
  instead of the sum of the remaining values, and all-missing targets are NaN
  instead of zero; areal interpolation already returned NaN in that case, so
  both paths agree (#1945). Each transformed crosswalk
  value column gains `<col>_coverage`: the share of target contribution weight
  with non-missing values, using allocation weights for extensive columns and
  overlap areas for intensive columns; all-missing targets and targets with no
  contribution weight have coverage 0.0. An input column already named
  `<col>_coverage` for a value column `<col>` raises `ValueError` in
  `transform` and `LongitudinalAligner.align` instead of being overwritten.
  `LongitudinalAligner` carries coverage from one step to the next instead of
  summing it, and `transform`, `apply_crosswalk` and `normalize_to_year`
  accept `carried_coverage` for chained calls. `normalize_to_year` now accepts
  `weight_method` and `intensive_variables`, and `get_longitudinal_data`
  accepts the same names as `intensive_columns` and warns when they are
  omitted during boundary normalization. **Migration:** pass
  `WeightMethod.AREA` explicitly when using the Census crosswalk client, or
  supply an enriched crosswalk to `CrosswalkProcessor` for population/housing
  weighting. String methods are converted through `WeightMethod(value)`; invalid
  methods raise instead of falling back to AREA. Name rates, ratios, medians,
  and densities in `intensive_variables` (or `intensive_columns`) when using
  `transform`, `apply_crosswalk`, `normalize_to_year` or
  `get_longitudinal_data`, so they are averaged and not summed. Fill or drop
  missing source values before transforming where a total from the remaining
  sources is wanted. When chaining calls, for example `transform` with your
  own 2000 to 2010 crosswalk table and then `normalize_to_year` from 2010 to
  2020, pass the first call's
  `<col>_coverage` columns to the second as `carried_coverage`; do not rename
  them, because a renamed coverage column is summed as a count. Rename only
  your own data columns that are named `<col>_coverage` for a value column
  `<col>`. Update downstream column selections and missing-value handling for
  the new `<col>_coverage` outputs (#1409).

- Crosswalk availability lists only transitions with a configured Census file
  pattern: `SUPPORTED_CROSSWALK_YEARS` (in `geo/crosswalk/relationship_types`)
  now contains only 2010->2020 for `tract`, `block_group` and `county`; the
  6.0.0 `(2000, 2010)` entry and the `block` geography are removed.
  `CrosswalkClient.get_crosswalk` and `normalize_to_year` already raised
  `ValueError` for these requests in 6.0.0 ("No crosswalk file available ..."
  / "Crosswalk not supported ..."); they now reject them before any cache
  access, download or crosswalk lookup, with "not supported" messages, and
  `normalize_to_year` raises "Backward normalization is not supported:
  <from>-><to>" when `data_year > target_year`. Equal years still return a
  copy. `LongitudinalAligner.align` raises `ValueError` ("No supported
  crosswalk path from <from> to <to>: backward alignment is not supported")
  before alignment for backward transitions (2020->2010, 2010->2000,
  2020->2000), where 6.0.0 planned reverse crosswalk steps and fell back to
  areal interpolation. Forward alignment is unchanged: a step with no
  published crosswalk (2000->2010, and 2010->2020 for `block`, `place` and
  other levels outside the table) still uses areal interpolation, reported as
  `method="areal"` with a warning; since #1408 that fallback applies only when
  the crosswalk client raises `CrosswalkUnavailable` (see the #1408 entry
  above). A cache file placed by hand for such a step is no longer read
  (#1494). **Migration:** normalize and align forward only (older
  vintage to newer); stop reading `(2000, 2010)` or `block` from
  `SUPPORTED_CROSSWALK_YEARS`; update any code that matches the old error
  messages.

- Google Workspace writers: `create_report_from_arguments` removes the
  existing content slides from the new presentation or template copy before
  adding exactly one slide per argument (template masters and layouts are
  kept), where v6.0.0 left the template's or default deck's slides after
  the generated ones; if those slides cannot be read or deleted, the error
  propagates and no argument slides are added. When the template's first
  slide uses a master other than the presentation's first master, that slide
  is kept until the argument slides have been added after it, so they use its
  master, and is then removed after the last argument, including when
  argument slides failed in ways collected into the aggregated error (before
  that error is raised); an uncaught API error while the argument slides are
  being added raises with that slide still in place, a failed last removal
  propagates with the argument slides already in place, and if that master
  has no BLANK layout the first argument slide is rejected with HTTP 400, as
  on 6.0.0. Google Docs `insert_text` and
  `insert_paragraph` compute text and heading style ranges in UTF-16 code
  units, so ranges no longer fall short after non-BMP characters such as
  emoji. `read_document_text` requests all tabs, visits child tabs and nested
  tables/tables of contents, and includes headers, footers and footnotes,
  reading each tab's body and then those segments in API response order with
  text-run whitespace preserved; v6.0.0 read only `body.content` of the
  document fetched without tab content (the first tab's body: top-level
  paragraphs and tables) (#1495). **Migration:** add any template sample
  slides you relied on explicitly after generation; handle the propagated API
  error where a template's slides cannot be removed. The new presentation is
  left in Drive when this happens and must be removed by the caller. If you
  need body-only text, filter the `read_document_text` result or read the
  document body yourself.

- `crm_dedup_pipeline` no longer merges people by name alone, and
  `canonical_id` now identifies an identifier-corroborated person or a single
  source record, never a name. Records are linked when their normalized
  names are equal and at least one strong identifier is equal: email
  (stripped and lowercased), phone (`normalize_phone_v1`: extension dropped,
  digits only, leading US `1` dropped, fewer than 7 digits ignored) or
  address (`normalize_address_v1` over `address_street`, `address_city`,
  `address_state` and `address_postal_code`; a street plus a postal code, or
  a street plus a city and a state, is required, since a street line alone
  names a place in many towns; unit designators are unified, so `Apt #2`
  matches `Apt 2`, and ZIPs are zero-padded to five digits). Links chain
  transitively, so an email match and a phone match can join three records.
  Only two different emails refuse a link (logged, left for review); every
  identifier column whose name contains `email`, compared case-insensitively
  (`email`, `Email`, `email_address`), counts as an email column. A record
  without an email that shares a phone or address with two people whose
  emails conflict joins neither and keeps its own ID as a review candidate.
  Phone and address link but never block, so an equal email still merges
  despite a different phone or a partial address. Each group's ID comes from
  its smallest member seed, independent of row order.
  `match_confidence` is 1.0 for an identified record, 0.75 when a same-name
  record stays in another group without an email conflict (a review
  candidate), and 0.5 or 0.25 for name-only rows; groups kept apart by an
  email conflict keep 1.0. **Residual risks:** same-name people with no
  email who share a phone or address merge; one person with two emails is
  split, the safe direction.
  A record without a corroborating identifier gets a canonical ID seeded
  from its own `source_system` and `source_id` (frame and row position when
  either is null or blank). Name matches without identifier evidence appear
  only in the new trailing, review-only `name_candidate_id` column.
  Placeholder identifiers are not corroboration: the whole values `nan`,
  `none`, `null`, `<na>`, `nat`, `n/a`, `na`, `n.a.`, `unknown`, `tbd`, `-`
  and `--`, placeholder emails such as `none@none.com`, and phones made of
  one repeated digit such as `000-000-0000`. Frames missing a required source
  column are skipped whole, and null name parts no longer become text. New
  parameters `identifier_columns`, `identifier_normalizers` (added to the default
  `{"phone": normalize_phone_v1}`) and `address_columns`, and new
  `siege_utilities.identifiers` `normalize_phone_v1` and
  `normalize_address_v1` (#1416).
  **Defaults:** the new `identifier_columns` defaults to
  `["email", "phone"]`, and the new `address_columns` defaults to
  `["address_street", "address_city", "address_state",
  "address_postal_code"]`, so email, phone and address corroborate merges
  by default. 6.0.0 had neither parameter.
  **Migration:** all canonical IDs differ from 6.0.0, and an ID can change
  when a later run adds a group member with a smaller seed, so regenerate
  persisted merge tables rather than appending. `name_candidate_id` equals
  the 6.0.0 name-only `canonical_id`, so it can join old tables during
  migration; never merge on it without review. To corroborate on email
  only, pass `identifier_columns=["email"], address_columns=[]`. Pass
  `identifier_columns=[]` and `address_columns=[]` to disable identifier
  merging, instead of the old name-only merging.

- Batch geocoder normalization now restores leading zeros in numeric ZIPs,
  preserves string ZIPs (including ZIP+4), converts the dictionary address
  fields (street, city, state, ZIP) to strings, and treats NaN/None and pandas
  NA/NaT as empty values, so the same input rows produce different query
  strings and results than on 6.0.0. Caller IDs pass through unchanged.
  Numeric ZIP+4 values are padded to nine digits; invalid numeric ZIPs
  (negative, fractional, boolean, non-finite, or over nine digits) become empty
  values. The public Census `geocode_batch` / `geocode_batch_chunked`
  dictionary path uses the same normalization. Mixed address lists and
  non-string `AddressInput.one_line` components no longer crash. Nominatim and
  TAMU query construction failures now produce one unmatched row instead of
  aborting the whole batch and causing the composite geocoder to silently drop
  the backend. Per-row failures are reported in `BatchGeocodingResult.errors`
  by caller ID and exception type, without address text; the composite
  preserves backend errors and names the caller's IDs in them.
  `concatenate_addresses` also skips missing components and restores leading
  zeros in a numeric postal code only when the country is empty or the United
  States ("US", "USA", "United States", any case); for other countries a
  numeric postal code keeps its digits (Sydney's 2000 stays 2000). Directly
  constructed `AddressInput` objects normalize their ZIP codes. **Migration:** re-key any
  stored geocoding results that were keyed on a ZIP with its leading zero
  dropped (for example `2101`, now `02101`); expect an empty ZIP, not a
  guessed one, where a numeric ZIP is invalid; and read `errors` on the batch
  result instead of relying on an exception or a silently missing backend to
  detect a failed row (#1526).

- Database JSON configs now normalize password environment-variable names and
  log the chosen name; loading raises for unset variables or invalid password
  references, without echoing the rejected value. Spark JDBC options retain
  connection parameters and map PostgreSQL `ssl_mode` to `sslmode`, preventing a
  security-relevant silent TLS downgrade. JDBC URLs preserve hosts (including
  bracketed IPv6) and consistently encode database path segments with `%20` for
  spaces. Hosts are now validated rather than percent-encoded: a hostname, IPv4
  address, or (optionally bracketed) IPv6 literal is accepted and a bare IPv6
  literal is bracketed. IPv6 literals are validated with `IPv6Address`; hosts
  containing a port, trailing newline, or URL-structural characters raise
  `ValueError`, closing JDBC URL injection through the host. IPv6 zone IDs
  (`fe80::1%eth0`) and internationalized host names (`bücher.example`) are
  rejected the same way. Connection types other than the four known ones now
  get the same host validation and database encoding, so an already-encoded
  database name such as `a%20b` is encoded again (`a%2520b`); 6.0.0 passed both
  through unchanged. Connection parameters now override a `spark_options` key
  of the same name, except a TLS mode, which must agree. Ports accept only
  integers or strings of 1 to 5 ASCII digits in range 1-65535, reject booleans,
  and are interpolated as validated integers; `create_database_config` keeps
  its 6.0.0 `port: int` annotation, and digit strings remain a runtime
  allowance. Conflicting TLS aliases raise instead of overriding the requested
  TLS mode. For PostgreSQL any spelling of `ssl_mode` or `sslmode` (for example
  `SSLMODE` or `sslMode`), in `connection_params` or in `spark_options`, counts
  as the same request and reaches the driver as `sslmode`; on 6.0.0 every
  spelling other than `sslmode` in `spark_options` was passed as written and
  pgjdbc ignored it. A null alias in `spark_options` carries no request and
  does not erase a mode given under another spelling. The same TLS mode given in both sections is one request, and
  differing TLS modes across `connection_params` and `spark_options` now
  raise. Core Spark options (`url`, `driver`, `user`, `password`) replace
  every spelling of those keys in `spark_options` and `connection_params`, so
  neither can shadow them, and two option keys that differ only by case raise
  `ValueError` because Spark would keep only one of them. A non-PostgreSQL
  `ssl_mode` now raises rather than being forwarded as an ignored literal key
  (#1476).
  **Migration:** pass the port separately from the host and drop any URL
  characters from host values; use an ASCII host name without an IPv6 zone
  ID; pass database names unencoded; resolve conflicting TLS aliases, in any
  spelling and in either section, to one value; if you relied on a
  `spark_options` TLS key such as `SSLMODE` that pgjdbc ignored, check that the
  server supports the requested mode, because it is now enforced; remove option
  keys that differ only by case; for
  non-PostgreSQL drivers set the driver's own TLS option in `spark_options`
  instead of `ssl_mode`; and set the
  `DB_<NORMALIZED_NAME>_PASSWORD` variable reported when the config is saved:
  an unset reference raises `OSError` at load, and a reference whose name is
  not a valid variable name (for example `${DB_ANALYTICS-DB_PASSWORD}`, as
  saved by 6.0.0 for the name `analytics-db`) now raises `ValueError`; save
  the config again or edit the reference by hand.

- `ChartGenerator.create_dashboard` validates one `labels`/`datasets` schema
  for bar, line, pie and scatter subplots and plots every dataset with a
  legend (multiple pie datasets as concentric rings). Overflowing layouts,
  unknown chart types and invalid datasets, including missing or non-finite
  values, now raise `RuntimeError` ("Dashboard Error: ...") naming the
  affected chart, instead of logging the subplot error and returning a
  partial image; invalid datasets raise only when matplotlib is installed,
  because without it the placeholder is returned before the data is checked
  (#2063). Facade charts still draw a missing value as a gap. A
  `layout` without a lowercase `x` (such as `"4"`, `"2X2"` or `(2, 2)`) still
  gives a 2x2 grid. The bar engine's `group_by` draws side-by-side grouped
  bars with a legend (repeated category/group pairs are summed, missing pairs
  left unplotted); horizontal bars are annotated at their ends. Value labels
  are fixed-point with thousands separators, never exponent notation, and
  keep fractional values: whole numbers when every value is whole, otherwise
  the fewest decimals that show every value, up to two (more only when the
  smallest non-zero value is below 0.1). Values are compared with a relative
  tolerance of one billionth, so cents on values from about 10,000,000 upward
  may be dropped and values below 1e-9 show as 0. `value_format` overrides
  this. Text
  heatmaps align two-character headers, accept pandas nullable dtypes and
  mark missing cells without including them in the intensity scale; pie
  legends show `0.0%` for zero totals and `n/a` for non-finite totals (#1556).
  **Migration:** convert dashboard chart configs to the documented
  `labels`/`datasets` schema, and catch `RuntimeError` (or fix the config)
  where a partial dashboard image was previously accepted; expect grouped
  rather than single-series bars when passing `group_by`.

- `ChartGenerator.create_bar_chart` honours `group_by` (#1992): one bar per
  category and group value, in first-seen order, with a legend entry per
  group, including with `x_column='index'` or no `x_column`, and for any
  column label, including `0` or `""`. Through 6.0.0 `group_by` was ignored
  and the rows were drawn as one unlabelled series with an empty legend. A
  `group_by` that is not a column of the data now raises the engine's usual
  `RuntimeError("Chart generation failed")`, chained from a
  `ChartParameterError` that names the argument, the missing column and the
  available columns, instead of being ignored. Vertical tick labels rotate
  when there are more than five categories, counted per category rather than
  per row, so two categories of three series stay level. A vertical
  single-series bar chart of whole numbers looks as before, with no legend
  entry added; horizontal charts move their labels to the bar ends, and
  fractional values gain decimals (see above). Single-series charts no longer
  emit matplotlib's "No artists with labels" warning. The #1992 regression
  test and the category-count rotation rule come from PR #2001.
  **Migration:** correct the column name where a misspelt `group_by` was
  previously ignored; the error is the `RuntimeError` already raised for other
  invalid chart data.

- `reconcile_names(precinct_names, vtd_names)` called without `precinct_county`
  used to return name matches against every VTD; it now returns `[]` and emits a
  `UserWarning`. `PrecinctVTDReconciler.reconcile` likewise compares names only
  inside the precinct's own county (official crosswalk county, then spatial
  overlaps of at least `MIN_OVERLAP_PCT`, then the provider's county) and skips
  name matching, with no mapping, when that county is missing or conflicting.
  Skipped precincts are listed in the new `ReconciliationResult.name_matching_skipped`
  (also in `to_dict()`) and logged as a warning. Name-only mappings are also
  fewer and weaker: an official mapping or a spatial overlap of at least 95%
  suppresses names pointing to another VTD, and a name-only mapping is capped at
  confidence 0.84, so it can no longer reach HIGH. **Migration:** pass
  `precinct_county` (precinct ID to five-digit state+county FIPS) to
  `reconcile_names`; for `reconcile`, give name providers county data through
  `get_precinct_counties` or `DictNameMatchProvider.add_precinct(..., county=...)`,
  or supply an official crosswalk or spatial overlaps. Code that relied on a
  HIGH name-only mapping must read `confidence_level` and `method` (COMBINED
  still reaches HIGH) instead of assuming a name match is HIGH. A precinct
  without a name match can now be told apart from one whose name matching never
  ran by checking `name_matching_skipped`. VTD name candidates whose key is not
  an 11-character VTD GEOID (for example a GEOID that lost its leading zero in
  an integer column) are never compared; `PrecinctVTDReconciler.reconcile`
  logs a warning giving their count and examples, while direct
  `reconcile_names` calls do not (#1433).

- Census dual-source retrieval: `BulkFileSource` downloads now have a total
  deadline, `total_timeout=300` seconds by default (finite and positive, else
  `ValueError`), in addition to the per-request `timeout`, which still bounds
  connecting and each read. The call raises `requests.exceptions.Timeout` no
  later than `total_timeout` plus `timeout`, even if the transfer is stalled
  or trickling, so the dual-source fallback still applies; 6.0.0 kept
  downloading. An interrupt (Ctrl-C) is not held by a running download, and an
  abandoned transfer runs on a daemon thread, so it never delays process exit
  and never publishes a cache file. Downloads still use `requests`, so
  `REQUESTS_CA_BUNDLE` and `CURL_CA_BUNDLE` and the requests exception types
  are unchanged. Cached tables are SHA-256 checked before reuse, so caches
  without a valid sidecar, including every cache written by 6.0.0 and earlier,
  are downloaded again once; a sidecar that cannot be read counts as invalid
  and is logged as a warning, and if a new sidecar cannot be written the table is still returned and is
  downloaded again next time. `Provenance` gains `location` (every origin URL, so a two-table bulk
  request reports both, where 6.0.0 kept only the first; API URLs are built
  without the key and end in `&key=[REDACTED]` when one was sent),
  `cache_hit` and `cache_paths`; `CensusAPI.fetch_data` reports the same in
  `attrs['census_source']`. `url_or_path` remains and reports the first served
  URL or cache path (for API results it was `None` on 6.0.0); for mixed
  cached/live table requests `cache_hit=True` means at least one table was
  cached. Nation-level API requests now work, using `for=us:1` and matching the
  bulk source's empty FIPS tail (6.0.0 rejected the `nation` geography); a
  nation request with state or county filters raises `ValueError`. Concurrent
  deletion during parquet cache expiry is a cache miss instead of a
  `FileNotFoundError` (#1406). **Migration:** pass a larger `total_timeout` to
  `BulkFileSource` on slow links; expect a one-time re-download of the
  existing bulk cache, since every table cached by 6.0.0 or earlier has no
  sidecar and is no longer trusted (to keep a table you know is intact, write
  its hex SHA-256 digest to `<file>.sha256` beside it before the first
  fetch); that re-download needs a writable cache directory, and if the
  directory cannot be written a table whose sidecar is missing or invalid
  raises `OSError`: `PermissionError` (a subclass of `OSError`) when write
  permission is denied, and plain `OSError` (for example `EROFS`) on a
  read-only filesystem; read
  `location`/`cache_paths` rather than `url_or_path` when more
  than one source was used.

- `atomic_write_with_staging`: when a rename that is not atomic stops
  part-way while the previous destination is moved to its backup, the call
  raises `RuntimeError` naming both paths instead of the rename's own error;
  see the Fixed entry for #2082.

- `ReportGenerator.add_table_section`: a repeated header row taller than the
  page frame less 72 pt raises `TableRowTooTallError` where 6.0.0 built the
  table, and a row that cannot be cut to fit a page raises it instead of
  `LayoutError`; see the Fixed entry for #1993.

- A chart call with a missing optional module now emits a `UserWarning`
  naming the module, so under `-W error::UserWarning` it raises instead of
  returning a placeholder; see the Fixed entry for #2041.

- `create_powerpoint_generator()` with python-pptx missing and no profile
  raises the constructor's `ImportError` instead of `FileNotFoundError`; see
  the Fixed entry for #2042.

- Report facade charts raise the named `ValueError` for a NumPy complex value,
  which 6.0.0 drew with its imaginary part dropped, and for an int too large
  even for a float; see the Fixed entry for #1988.

- A DuckDB batch that writes to two attached databases, or that runs
  `INSERT ...; CHECKPOINT`, now raises and rolls back; see the Fixed entry for
  #1818 on connector-opened writes.

- DuckDB uploads refuse an attribute column named `geometry` when the active
  geometry has another name; see the Fixed entry for #1818 on upload
  transactions.

- DuckDB `upload_spatial_data(..., if_exists='append')` refuses data in a
  different CRS; see the Fixed entry for #1818 on stored DuckDB CRSs.

- Invalid S2 cell IDs (outside the 64-bit range, or a bare `pd.NA`) raise
  `ValueError` or `TypeError` instead of returning unusable values; see the
  Fixed entry for #1473.

- A Census API data request redirected to the missing-key or invalid-key page
  raises `CensusAPIKeyError` at once, any other response that is not JSON
  raises `CensusAPIError` without retrying, and data requests now need a key;
  see the Fixed entry for #1996.

### Changed

- CI gates now detect what they claim to check (#1612). The changes add CI
  tooling and declare the optional Google packages used by reporting and
  analytics; they add no public API changes.
  - **Lint ratchet** (phases 2-4): fails when flake8 exits with a code other
    than 0 or 1, writes to stderr, or cannot be run, instead of reading that as
    "no violations". Phase 4 fingerprints carry a per-file occurrence number,
    so a second copy of a baselined violation is new.
  - **Lazy-import integrity:** a registry entry whose module cannot be
    imported because an optional dependency is missing is now checked from
    the module's source instead of skipped. That covers packages whose own
    `__init__` needs an optional dependency, and packages that keep their
    lazy map in `_LAZY`. In CI's no-extras job, 551 names that were skipped
    are now verified, and a name the source does not define fails.
  - **Unbounded-I/O scanner:** resolves import aliases (`import subprocess as
    sp`, `from subprocess import run`) and flags `communicate()`/`wait()`
    without a timeout on `subprocess.Popen` objects. A reviewed exception is
    waived with `# unbounded-io: ok -- <reason>` on the call's line.
  - **Extras coherence:** checks every package of each extra, not one per
    extra, and reports third-party imports that no declared package
    provides. Known exceptions are listed with a reason, and an entry that no
    longer matches a finding fails.
  - **Coverage:** settings moved from `pytest.ini`, which coverage.py does not
    read, to `pyproject.toml`, so the `omit` list (the in-package test
    modules) now takes effect.
  - The extras check resolves full import roots for shared namespaces, so a
    declared `google.analytics` client cannot mask another undeclared
    `google.*` dependency. Direct `google-api-core` and `google-cloud-storage`
    requirements are included with the analytics and reporting features that
    import them. The static registry, import-coherence and I/O scanners also
    fail on unparseable source instead of silently skipping it.

- `scripts/check_exception_contracts.py`, the exception-contract guard that CI
  runs, no longer exempts a broad handler (bare `except:`, `except Exception`,
  `except BaseException`) because it raises on some path. Its body must end in
  a raise, with no return, break, continue or yield anywhere in the handler
  outside the bodies of nested definitions, or the handler needs a justified
  entry in `scripts/exception_contracts_allowlist.json`. Four existing
  handlers that raise only conditionally are now listed there with their
  reasons. The DEFAULT and LOGONLY rules are unchanged. `scripts/check_broad_except.py`,
  which kept its own rules and reported 34 already reviewed handlers on every
  run, now delegates to that guard, reads the allow-list through the guard's
  own validating loader, and reports broad handlers without a reviewed entry.
  Both scripts exit 1 with "source root not found" when `--root` has no
  `siege_utilities/` directory, instead of scanning nothing and passing
  (#1971).
- CI (`.github/workflows/ci.yml`) audit (#1986). The `battle-test` job, which
  reran the `test (3.11)` selection after it passed, now runs only on manual
  `workflow_dispatch` runs. The `static guards` job also runs
  `scripts/check_credential_urls.py`. The error-path coverage step and the griffe
  API diff are named advisory, the `flake8 --exit-zero` statistics line is
  removed, and the job comments state which matrix entries the `develop`
  ruleset requires. `scripts/README.md` lists the guards CI does not run as
  local-only tools. The one-off `verify_round6_hardening.py` to
  `verify_round9_hardening.py` and `verify_batch1_1373.py` scripts, and
  `check_security.py`, which the CI bandit step replaces, moved to
  `scripts/archive/`.
- **Packaging behavior change from 6.0.0 and earlier releases:**
  `pip install 'siege-utilities[crm]'` now installs `msal>=1.27.0` and pandas
  for the CRM connectors; `[all]` also includes MSAL. 6.0.0 and earlier
  releases declared no MSAL dependency, so every extra left Dynamics
  authentication unavailable without a separate install. The floor is 1.27.0
  because Dynamics token renewal calls
  `ConfidentialClientApplication.remove_tokens_for_client`, which MSAL Python
  first ships in 1.27.0. Dynamics dependency errors now recommend `[crm]`, and
  CI installs it so the Dynamics tests execute instead of skipping (#1449).

### Added

- Design-language geoms on `ChartGenerator` (and matching top-level
  `create_*` wrappers), all additive and opt-in — existing charts and
  signatures are unchanged (#3777):
  - `create_sparkline` — an axis-free micro-trend line with an accent marker
    and label on the last real point.
  - `create_dot_plot` — a Cleveland dot plot (sorted, leader line to a dot,
    direct value label), distinct from `create_scatter_plot`.
  - `create_bar_chart(chart_type="stacked")` — a stacked-composition mode that
    stacks one Okabe–Ito segment per `group_by` series and labels the column
    total; the `bar`/`horizontal` paths are untouched.
  - `create_histogram` — a first-class histogram of one raw series with
    optional percentile markers (p50/p90 by default).
  - `create_status_panel` — a captioned "absence is not zero" placeholder for
    a section with nothing to plot.
  - `create_status_strip` — a categorical availability/status strip (one lane
    per entity, coloured state cells over time, legend), with a dedicated
    unknown (`?`) cell colour that is never the up/down colour.

  Across every geom, a `None`/`NaN` input is a gap (not instrumented, no data),
  never a plotted or counted zero. For a sparkline with an all-missing
  series, pass `value_column` explicitly if no numeric column can be inferred.

- Select a reporting theme when constructing `ReportGenerator`. To render
  with another theme, construct another generator. The bundled StoreMinder
  theme provides design tokens and font settings; the design-asset registry
  resolves catalog keys through local or object-store backends (#2151–#2154).

- `ReportGenerator(..., branding_config=...)` takes a branding dictionary
  directly, so charts, tables and the page template share one brand without
  registering a client profile. The dictionary is copied; `None` (the
  default) looks the branding up by client name. `BaseReportTemplate` accepts
  the same dictionary as `branding_config` (it raises `ValueError` when given
  both that and `branding_config_path`). The argument was first proposed in
  #2002 (#1993).
- `ReportGenerator(..., fetch_remote_assets=False)` and
  `BaseReportTemplate(..., fetch_remote_assets=False)`: opt in to downloading
  `http(s)` logo URLs when a PDF is built (#1789).
- `BrandingConfigError` and its subclass `BrandingColorError`, both
  `ValueError`s, in `siege_utilities.reporting.client_branding`, and
  `TableRowTooTallError` (a `ValueError`) in
  `siege_utilities.reporting.report_generator`.
- `AnalyticsReportGenerator` and `SocialMediaReportGenerator` take the same
  `branding_config=None` and `fetch_remote_assets=False` arguments and pass
  them to their `ReportGenerator`, so facade reports can use a branding
  dictionary and opt in to remote logos (#1789).
- `CrosswalkUnavailable`, a `ValueError` subclass that the crosswalk client
  raises when no crosswalk is configured for the requested year pair or
  geography, exported from
  `siege_utilities.geo` and `siege_utilities.geo.crosswalk` (#1408, #2066).
- `siege_utilities.identifiers.normalize_phone_v1` and
  `normalize_address_v1` (#1416).
- `crm_dedup_pipeline(..., identifier_columns=, identifier_normalizers=,
  address_columns=)` and the `name_candidate_id` column of its merge table
  (#1416).
- `ReconciliationResult.name_matching_skipped`, also in `to_dict()` (#1433).
- `s2_cell_id_to_int64`, and an opt-in `as_signed=True` on point indexing,
  polygon indexing, region covers and range generation (#1473).
- Crosswalk `<col>_coverage` output columns and a `carried_coverage` argument
  on `transform`, `apply_crosswalk` and `normalize_to_year`;
  `normalize_to_year(..., weight_method=, intensive_variables=)` and
  `get_longitudinal_data(..., intensive_columns=)` (#1409, #1945).
- `export_prepared_df_as_csv_to_path_using_delimiter(..., mode=)` (#1838,
  #1839).
- `conf.settings.SPARK_JDBC_PACKAGES` (also `SIEGE_SPARK_JDBC_PACKAGES`) to
  replace the default JDBC package string (#1483).
- `BulkFileSource(..., total_timeout=300)`, and `Provenance.location`,
  `cache_hit` and `cache_paths` (#1406).
- `source_crs=` on DuckDB reads, to supply the CRS of a table written without
  one (#1818).

### Fixed

- Natural breaks uses the float64 partition for up to 128 finite values,
  avoiding incorrect map classes for tightly grouped, offset values (#2043).
  The backend field reports `numpy` when that partition produced the breaks.
- `release_workflow` now advances the real checkout index with the base branch
  before creating its isolated release index. This keeps the caller's staged
  work while avoiding stale staged reversions for files changed by the pull.
  Repository, Git index, and version-file paths are resolved from the target
  repository, including relative paths and directory symlinks. If a hook stages
  an unexpected path into the release commit, that commit is reported as
  `pending_push` only after the caller index is reconciled to its tree (#2145).

- The public `spatial_data.download_dataset` wrapper (also exported as
  `siege_utilities.download_dataset`) returns Census TIGER/Line boundaries.
  It called a `CensusDataSource.download_dataset` method that does not exist,
  so every call raised `AttributeError`. It now delegates to
  `fetch_geographic_boundaries`, so `state_fips` accepts a FIPS code,
  abbreviation or name and the result is in the requested `crs`; on a
  retrieval failure it logs the failed stage and message and returns `None`,
  like `get_geographic_boundaries` (#1493).

- `release_workflow` now stages its version update in an isolated Git index,
  so unrelated caller staging and files added by hooks cannot silently enter
  the release commit. It verifies the committed path set before pushing,
  preserves symlink targets and line endings when updating version files, and
  reports a commit timeout according to whether `HEAD` actually advanced.
  `complete_feature_workflow` also returns its completed merge result when
  remote branch cleanup times out, and reports whether cleanup was confirmed.

- `release_workflow` (through `_update_version_files`) changes only
  `project.version` and `tool.poetry.version` in `pyproject.toml`. Each is
  rewritten in place on the line that assigns it, keeping its quote style and
  any trailing comment, and the result is checked with `tomllib`: the rewrite
  is used only if those keys, and nothing else, changed. Before 7.0.0 an
  unanchored pattern also rewrote `python_version` (`[tool.mypy]`),
  `target-version` (ruff and black), and `version` keys in any other table,
  including `[[array]]` tables and text inside multi-line strings. A version
  that is `dynamic`, absent, or declared inside an inline table is not
  rewritten (the last fails the release). In `setup.py`, keywords that end in
  `version=` (such as `python_version=`) are no longer rewritten (#1554).

- Empty geographic boundary results retain the requested CRS (#2148).
- Atomic writes clean up temporary files and descriptors if permission setup
  fails, and preserve fallback file permissions (#2147).

- `atomic_write_with_staging` resolves its paths with the Spark session's
  Hadoop configuration, the one `df.write.save` uses (#2082). The #1574
  change above read the SparkContext's configuration instead, so a setting
  made only on the session, such as `fs.defaultFS` or a storage credential
  set with `spark.conf.set`, was not seen: Spark wrote the staged output on
  the session's filesystem, the promotion looked for it on another, raised
  `FileNotFoundError`, published nothing and left the staged output behind.
  The code before the #1574 change failed the same way. Also, when a rename
  that is not atomic stops part-way while moving the previous destination
  to its backup, the `RuntimeError` now names both paths and chains an
  `OSError` saying the previous data may be split between them; before, the
  rename's own error propagated without saying so, and recovery was not
  attempted. As for any failed recovery, this holds when promotion was
  interrupted: after a `KeyboardInterrupt` or `SystemExit` during
  promotion, a recovery that fails or cannot proceed, including this
  part-way backup case, raises the `RuntimeError` naming the destination and
  the backup, and the interrupt stays in the exception chain as the recovery
  error's context. Before, an interrupt during a part-way backup rename
  propagated as itself. Whether that contract should change is tracked in
  #2085.
- Tables from `ReportGenerator.add_table_section` no longer run off the page
  (#1993). A table whose cells fit on one line within the margins is built
  exactly as before. A wider one gets column widths from its content: narrow
  columns keep their width, the wide ones share the rest, and plain values in
  the narrowed columns wrap. Words and numbers are not broken while the table
  can fit without it. Otherwise text may break inside words down to a 24 pt
  column, while numbers, and strings of up to 40 characters that read as
  numbers (`"1,234,567.89"`, `"$12.50"`, `"45.25%"`, `"(1,234)"`, dates, phone
  numbers, ZIP codes), are never split. A table that still cannot fit gives each narrowed text column
  24 pt, is wider than the frame, and logs a warning naming the section. If
  wrapping would make the repeated header row too tall to leave room for rows
  on a page, the table is drawn unfitted, as before, with a warning. Wrapped
  cells keep their line breaks, print `None` as an empty cell and print markup
  literally. Cells that are already ReportLab flowables, such as the
  `Paragraph` cells of the facade reports, are never changed, and an
  all-flowable table is sized by ReportLab as before. A body row taller than a
  page no longer raises `LayoutError`: it is cut at line boundaries into
  consecutive rows, each of which fits a page under the repeated header, so
  all of its content is drawn, in order and on the page. Plain values in such
  a row (numbers, dates, `bytes` and other objects included) are drawn as
  text, multi-line text keeps its lines, and cells that are already flowables
  (including `ImageAndFlowables`) are cut with their own `split`; small
  container flowables such as `KeepInFrame` or `ListFlowable` beside a tall
  cell are drawn whole. A row that cannot be cut that way (an image, a
  `KeepInFrame` or a `ListFlowable` that is itself taller than a page, or
  several flowables in one cell that together are) raises
  `TableRowTooTallError` (a `ValueError`) naming the section, row and column,
  and no PDF is written. So does a repeated header row taller than the page
  frame less 72 pt of room for rows, even when every row would fit below it,
  where 6.0.0 built such a table. Cells are measured with a canvas of the
  page size, so a flowable that uses the canvas while it is wrapped or split
  works; one that reads the build in progress (for example
  `canv._doctemplate.frame`) while it is measured is not supported in table
  cells. Tables keep Helvetica and
  Helvetica-Bold whatever the brand's `fonts` say; only their colours follow
  the brand. The fitting approach builds on #2002.
- A branded PDF whose `fonts.default_font` is not registered with ReportLab
  (for example the `masai_interactive` profile's `Liberation-Serif` where the
  Liberation fonts are not installed) now uses Helvetica, with a warning naming
  the font, instead of raising `KeyError` while building the template (#1789).
- A local logo file that does not exist is logged once per document, not once
  per page (#1789).
- Charts no longer come back blank when seaborn is not installed (#2041). The
  chart engines and `ChartGenerator` imported matplotlib and seaborn under one
  guard, so a missing seaborn also disabled matplotlib and every chart became
  a placeholder. matplotlib and seaborn are now guarded separately
  (`MATPLOTLIB_AVAILABLE`, `SEABORN_AVAILABLE`), and seaborn stays optional:
  heatmaps (`create_heatmap` and `PollingAnalyzer.create_heatmap_visualization`)
  use it when installed and otherwise draw a comparable heatmap with plain
  matplotlib (its tick labels are not rotated or thinned, so many or long
  labels can overlap), and default styling applies the palette and grid
  through matplotlib. The root chart functions (`siege_utilities.create_heatmap`
  and the others from `chart_generator`) no longer list seaborn as a required
  dependency. A placeholder that stands in for a chart now emits a
  `UserWarning` (and a log warning) naming the module that is actually
  missing, including the blank 1x1 image returned when matplotlib itself is
  absent. Under `-W error::UserWarning`, a chart call with a missing optional
  module therefore now raises instead of returning a placeholder.
- `create_report_generator()` and `create_powerpoint_generator()` no longer
  raise `FileNotFoundError` when the user has no profile (#2042). Each now
  builds its generator with the constructor's own default output directory
  (`Path.cwd() / "reports"` for `ReportGenerator`, `Path.cwd() /
  "presentations"` for `PowerPointGenerator`, the same as calling the
  constructor alone) and logs a warning naming the missing profile and the
  directory used. `get_report_output_directory()` is unchanged. With
  python-pptx missing and no profile, `create_powerpoint_generator()` now
  raises the constructor's `ImportError` naming python-pptx, where it
  previously raised `FileNotFoundError`.
- Report facade charts and sample tables, three follow-ups to the facade PDF
  change of #1461:
  - a NumPy complex chart value (`numpy.complex64`, `numpy.complex128`) now
    raises the named non-numeric `ValueError`, as Python `complex` already did;
    before, it was drawn with its imaginary part dropped;
  - a finite `Decimal` written without a fractional part (`Decimal("88")`,
    `Decimal("1E+3")`, `Decimal("0E+19")`) that fits a 64-bit integer reaches
    the chart engine as an `int`, so the pie legend prints `88` rather than
    `88.0`; `Decimal("88.0")` and larger whole-number values stay floats as
    before, and one fractional value in a series makes the legend print that
    series' whole values with `.0`;
  - a chart series with an int outside the signed 64-bit range, or whose ints
    total more than that range holds, is drawn from floats: a bar chart no
    longer fails with `OverflowError` on an int of 2**63 or more, and a pie
    chart no longer draws its wedges from a wrapped 64-bit total that
    disagrees with its legend; an int too large even for a float raises the
    named `ValueError`;
  - the sample-data tables of `create_custom_analytics_report` for a DataFrame
    with repeated labels on non-numeric columns now have rows with exactly as
    many cells as headers; selecting columns by label had repeated every
    column sharing a label (#1988).
- PDF headers and footers from `BaseReportTemplate` (and so `ReportGenerator`)
  now place `header.right_text`, `footer.right_text` and the page number flush
  against the right margin. They were positioned from `Paragraph.wrapOn()`,
  which returns the width it is given rather than the text width, so the
  right-hand text was drawn at the left margin on top of the left-hand text
  and the page number was drawn off the left edge of the page. Right-hand text
  now sits in the right half of the page and wraps there when it is too long.
  Header right text stays inside the top margin. Footer right text stays
  between the page number and the body frame, moving up rather than over the
  page number when it wraps. Text that still does not fit is cut and ends with
  an ellipsis. The page number is kept on the page when the bottom margin is
  small. The header, footer and page number are now drawn on every page, not
  only the first (#1998, #1789).
- `ChartGenerator.create_pie_chart` sizes its legend table from the measured
  width of its columns and keeps it inside the saved image for both
  `legend_position="right"` and `"bottom"`; the pie is shrunk to make room.
  Previously the right-hand table was a fixed box about 30% of the figure
  wide, so the value and percent columns ran off the right edge and were
  clipped, and long labels spilled out of their cells in either position.
  When the table cannot fit at the 8 pt default, the font is reduced to no
  less than 5 pt, then over-long labels are shortened with an ellipsis; a
  legend with too many rows for the figure height uses a smaller font, which
  can fall below 5 pt. When the legend is drawn, the title is placed across
  the top of the figure, above both the pie and the table, and drawn smaller
  (down to 7 pt) or wrapped if it is wider than the figure. A missing (`None`)
  label shows as an empty cell (#1999).
- PIL images passed to `ReportGenerator.add_chart_section` (and map sections)
  are downsampled to the display box at 200 DPI before embedding, never
  upsampled, with the aspect ratio kept. Bilevel (`1`) and palette (`P`, `PA`)
  images are converted to greyscale or RGB(A) first, so downsampling keeps
  thin lines. The format is chosen as follows: images with transparency, and
  colour images whose original pixels have at most 256 colours (including
  every bilevel and palette image), are stored as lossless PNG; any other
  image, colour or greyscale, is stored as JPEG at quality 85 only if that
  JPEG is at most one third of the size of the lossless PNG of the same
  pixels, and as lossless PNG otherwise. In practice photographs become JPEG
  while charts, diagrams and screenshots stay lossless. Through 6.0.0 every
  PIL image was stored as full-resolution lossless PNG, so photo-heavy reports
  were many times larger than their inputs: three 1600 x 1200 photos produced
  a 20.9 MB PDF, now 0.78 MB. 16-bit greyscale (`I;16`) is scaled to 8 bits;
  32-bit integer and float greyscale (`I`, `F`) are clipped to 0-255; CMYK,
  YCbCr, LAB, HSV, RGBX and premultiplied modes are converted to RGB(A). These
  modes were previously dropped from the report with a logged error, or, for
  `I;16`, embedded as a blank image. An image with zero width or height is
  skipped with a logged error and the rest of the report is built. Objects
  that are not PIL images but provide `save()` and `mode` are embedded as
  before, without downsampling (#2000).
- On a connection the connector opened, a spatial query's write commits only
  after its result is decoded and rolls back on any error, so a failed
  multi-statement DuckDB write leaves nothing behind. A PostGIS
  `download_spatial_data` ends the read transaction it opened, so a following
  `execute_spatial_query` on that connection still commits (#1818). Two
  downloads on one connector no longer share a transaction; open one yourself
  first when both must read the same snapshot.
  **Migration:** a DuckDB batch that writes to two attached databases, or that
  runs `INSERT ...; CHECKPOINT`, now raises and rolls back, because DuckDB
  forbids both inside one transaction, where v6.0.0 ran it; run such statements
  as separate calls.
- PostGIS uploads now run their drop, create and inserts in one explicit
  transaction regardless of the geopandas version. In v6.0.0 a failing
  `if_exists='replace'` also kept the existing table, because geopandas already
  wraps an engine write in one transaction; the PostGIS change is covered by
  mock-based tests only. DuckDB uploads run in one transaction that rolls back
  on failure, so a failed `if_exists='replace'` keeps the original table and
  rows. DuckDB uploads store the active geometry column whatever its name, and
  refuse an attribute column named `geometry` when the active geometry has
  another name, because the download would overwrite it (#1818).
- DuckDB tables keep their CRS. `upload_spatial_data` records the full CRS in
  the table comment, including for empty tables, and `download_spatial_data`
  restores it, also after reconnecting. Previously every DuckDB read was
  labelled EPSG:4326, whatever CRS was uploaded. `if_exists='append'` adds
  rows by column name and refuses data in a different CRS; an equal CRS whose
  WKT is spelled differently is recorded once and reads back. Arbitrary SQL
  through `execute_spatial_query` keeps the EPSG:4326 label (#1818).
- S2 cell IDs are documented as uint64 values that can exceed signed
  BIGINT. Add `s2_cell_id_to_int64` with an exact inverse through
  `s2_cell_id_to_uint64`, and an opt-in `as_signed=True` (default `False`, so
  existing results are unchanged) on point indexing, polygon indexing, region
  covers, and range generation so signed SQL `BETWEEN` queries match the
  unsigned cell ranges. Correct the PostGIS storage guidance. Invalid cell IDs
  (outside the 64-bit range, or a bare pd.NA) now raise ValueError/TypeError
  instead of returning unusable values (#1473).
- A Census API data request (`CensusAPI`, `CensusAPIClient`,
  `get_demographics`) that the API redirects to its missing-key or
  invalid-key page now raises `CensusAPIKeyError` at once, with a message
  saying the key is required or was rejected, instead of retrying five times
  and failing with `Expecting value: line 1 column 1`. Any other response that
  is not JSON raises `CensusAPIError` ("Invalid API response", with its content
  type) without retrying; before, it was retried because `requests` raises
  its JSON error as a request error. The no-key warning no longer says the API
  "will still work": data requests, including ACS tables, now need a key
  (#1996).
- `get_crosswalk` no longer fails when no parquet engine is installed, as
  with `pip install 'siege-utilities[geo]'`, which does not include pyarrow
  or fastparquet. The parquet cache is optional: a cache write that pandas
  cannot make is skipped with a warning and the computed crosswalk is
  returned, and a cache file that cannot be read is treated as a cache miss
  with a warning. Install pyarrow to use the cache (#1994).
- `extract_parent_geoid(geoid, "block", "block_group")` returns the block's
  12-digit block-group GEOID instead of raising `ValueError`. Block group
  from any other child level still raises (#1995).
- Precinct/VTD name matching now restricts candidates to the precinct's county,
  using official county FIPS, spatial overlap counties, then optional provider
  county keys. Unknown or conflicting counties skip name matching, and malformed
  VTD GEOIDs are ignored; `PrecinctVTDReconciler.reconcile` logs a warning for
  them. Direct `reconcile_names` callers must supply `precinct_county`;
  name-only providers can supply `get_precinct_counties`.
  Official-crosswalk mappings retain precedence (#1433).
- Precinct/VTD reconciliation emits fewer name-only mappings: an official
  mapping or spatial overlap of at least 95% suppresses names pointing to
  another VTD. Name-only confidence is capped at 0.84, below HIGH; same-VTD
  name confirmation still contributes to COMBINED confidence. Spatial overlaps
  below 1% no longer create county conflicts that block name confirmation (#1433).

### Security

- Before 7.0.0, `release_workflow` committed and, by default, pushed every
  untracked file that `.gitignore` did not exclude (see BREAKING). If it was
  run with secrets or other private files present in the working tree, check
  the `release/*` branches it created on the remote, and rotate any credential
  found there (#1554).

- **Documented behavior change from v6.0.0:** config exports with
  `exclude_sensitive=True` redact fields whose internal name or any Pydantic
  alias names a credential, including validation/serialization aliases,
  `AliasChoices`, and string components of `AliasPath`. The field-marker CI
  guard uses the same classification. Credential names in UTF-8 bytes or
  bytearray dictionary keys are now recognized; undecodable bytes and other
  non-string keys fail closed, except for `int`, `float`, `bool` and `None`
  keys and their subclasses (such as `IntEnum` members); `Decimal`,
  `Fraction` and `complex` keys are redacted. In a
  sensitive position a value is kept only when it is `None`, an exact-type
  empty `str`/`bytes`/`list`/`dict`/`tuple`/`set`/`frozenset`, an exact-type
  zero `bool`/`int`/`float`, or an exact `SecretStr`/`SecretBytes` wrapping an
  exact-type empty payload; subclasses and every other value are redacted, so
  falsey containers and objects no longer leak. Key representations,
  field-marker policies, and non-redacted exports are unchanged. (#1460)
- Connector diagnostics no longer redact a plain-literal value in a quoted
  JSON or mapping field named `code` or `key`; see the BREAKING entry for
  #1920.

### Documentation

- Dynamics `get_objects` documents that the returned frame keeps each
  formatted-value annotation as an extra
  `<field>@OData.Community.Display.V1.FormattedValue` column, and
  `DynamicsConnector.request()` documents that a 204 response returns
  `{"OData-EntityId": <url>}` when that header is present, otherwise `{}`.
  The behavior is unchanged (#1920).
- `UpsertResult` documents that `dataclasses.replace` (and Python 3.13's
  `copy.replace`) drops the connector's value-aware redactor, so the copy's repr
  uses key-based redaction; use `copy.copy` and assign the field to keep it. The
  redactor has no public attribute to re-supply — it is the private `_redact`
  (#1920; clarified in #2003 S3-2/S4-3).
  The behavior is unchanged (#1920).
- Correction (2026-11-23) to the 5.0.0 Migration note for #1436, which says
  Salesforce `is_connected()` "stays True until a request is rejected". A
  rejected request does not change it: the connector sets its authenticated
  state only at the token exchange, and a 401 or 403 raises
  `ConnectorAuthError` without clearing that state, so `is_connected()` still
  returns True afterwards. Handle `ConnectorAuthError`, as that note advises;
  `is_connected()` cannot detect a rejected token. The 5.0.0 entry is left as
  released (#1920).
- Label the spatial/06 GeoDjango notebook's management command as a schematic
  and remove the complete, copy-pasteable recipe claim. Document that
  `spatial_05_unified` refers to the spatial/05 notebook, not an importable
  module, and requires a real ingestion loader and Django project setup.
  Add a regression test for the documentation contract and clarify that
  notebook validation does not exercise the loader, ORM, or PostGIS. Track
  markdown-only schematics separately from execution groups and require code
  cells in every execution notebook. Align the notebook-system documentation
  with the schematic execution scope (#1671).
- `ChartGenerator.create_dashboard` documents when it raises without
  matplotlib: unsupported chart types, non-positive layouts and grid overflow
  raise `RuntimeError` with or without matplotlib, while invalid data raises
  only when matplotlib is installed, because without it the placeholder is
  returned before the data is checked. A new test pins that order and the
  placeholder's warning naming matplotlib. The behavior is unchanged (#2063).
- README, the Sphinx About and index pages and the Quick Start guide are
  refreshed against the current code and no longer name a current release.
  Examples that did not run are fixed: the Census examples call
  `CensusAPIClient.fetch_data` (there is no `get_acs5`) with suffixed ACS
  estimate codes such as `B19013_001E`, the PL 94-171 example
  calls `PLFileDownloader.get_data` (there is no `download_state`), the
  `populate_demographics`, `populate_crosswalks` and `populate_nces` command
  lines pass their required arguments, the Quick Start uses
  `fetch_geographic_boundaries` instead of the deprecated
  `get_census_boundaries`, imports `json` and passes a config to
  `setup_distributed_environment`. The install extras, exception table,
  services, Python support table and counts match the code, and the
  `pyproject.toml` description and `__description__` are one tagline, and the
  module docstring follows it (#1178).
- The #2063 dashboard test now also checks, with matplotlib installed, that
  every requested chart is drawn: the first series colour must appear in each
  chart's half of the image, so a skipped chart or a blank image fails it.
  The case comes from the independent review of #2064, and the existing
  with-matplotlib case is renamed to say that it checks only that no
  placeholder is used. The behavior is unchanged (#2071).
- Correction to the 4.0.0 entry for #1374, which says "Year-based discovery is
  unchanged and builds byte-identical URLs." Year-based discovery builds the
  corrected `/data/{year}/...` URLs introduced by #1373 in 4.0.0; v3.23.0
  built the incorrect `/data/data/{year}/...` URLs, so the URLs are not
  byte-identical to the prior release. The released entry is left as
  published (#1406).
- Make the Databricks bridge notebook's schematic example project to a metric
  CRS, buffer with a radius in meters, and transform back to EPSG:4326. Keep
  the angular-degree caveat and document caller-side filtering and row bounds
  before collection to driver memory. Remove the persistent-table overwrite
  from the capped sample and document the bridge's CRS column parameters and
  output (#1665).

### Known limitations

- `atomic_write_with_staging` compares path spellings and does not resolve
  symbolic links, so on a local filesystem a staging directory reached
  through a link into the destination is not detected (#2082).
- On a store whose rename is a copy followed by deletes, a failure while the
  previous destination is moved aside or put back can leave the previous data
  split between the destination and `<destination>_backup_<id>`; nothing is
  deleted and the error names both paths (#2082).
- After a `KeyboardInterrupt` or `SystemExit` during promotion in
  `atomic_write_with_staging`, a recovery that fails raises `RuntimeError`
  with the interrupt in its context rather than the interrupt itself; whether
  that should change is tracked in #2085.
- The first README rollup example sums median household income
  (`B19013_001E`) with the default `operation='sum'`, and the second
  example's `crosswalk_year=2010` / `year=2020` pairing is under review
  (#2075).
- The heatmap fallback used when seaborn is not installed raises `TypeError`
  for a nullable `Float64` or `Int64` pivot with a missing cell (#2078).
- `create_convergence_diagram` fails with an unclear error ("'NoneType'
  object has no attribute 'linspace'") when pandas or numpy is not installed
  and matplotlib is (#2079).
- Further minor issues in the staged-write path are tracked in #2082.

## [6.0.0] - 2026-11-22

### BREAKING

- `fetch_real_ga4_data` in `reporting/examples/google_analytics_report_example`
  converts each GA4 `bounceRate` ratio to a 0–100 percentage at its API read
  site, so `bounce_rate`, `avg_bounce_rate` and the report cards are no longer
  about 100 times too small; period bounce rates are weighted by sessions. A
  ratio outside 0–1 (including NaN or infinity) raises `RuntimeError` instead of
  being scaled again. An empty prior query yields an empty `prior_period` and
  `None` in `changes` (rendered as N/A in PDF, CSV and Markdown, null in
  metadata) instead of fabricated comparisons; a zero prior denominator also
  yields `None`. `top_pages` rows no longer contain the invented
  `unique_views`, and `exit_rate` is present only when GA4 returns `exitRate`.
  Re-exporting a design kit into the same folder without a prior removes that
  export's earlier period-comparison table and charts, and metadata lists only
  the tables the export wrote.
  Prior queries cover the same inclusive number of days as the current period
  (#1579). **Migration:** remove any `* 100` applied to `bounce_rate`; treat a
  `None` change and an empty `prior_period` as "no comparison"; read
  `unique_views` and `exit_rate` with `.get()`; a GA4 property that returns
  percentages instead of ratios now fails loudly.

### License

- `siege_utilities` is relicensed from `AGPL-3.0-only OR
  LicenseRef-Siege-Commercial` to `Apache-2.0` (#1967). AGPL network copyleft
  and the lack of a linking exception kept the library out of proprietary and
  commercial products unless the adopter signed a separate commercial
  agreement. Apache-2.0 allows that use, keeps attribution through the new
  `NOTICE` file and adds an explicit patent grant. `LICENSE` now holds the
  Apache-2.0 text. `COMMERCIAL_LICENSE.md`, `LICENSES/AGPL-3.0.txt` and
  `LICENSES/Siege-Commercial.txt` are removed; `LICENSES/wkls.md` (third-party
  terms) is unchanged. The package metadata declares the SPDX expression
  `Apache-2.0` (PEP 639), which needs setuptools 77.0.3 or later to build.
  The copyright holders' consent is recorded on #1967. Releases 1.0.0 through
  3.8.1 were published under the MIT License, and releases 3.8.2 through 5.0.0
  under `AGPL-3.0-only OR LicenseRef-Siege-Commercial` (effective March 6,
  2026). Every published release keeps the terms it was published under.
  Apache-2.0 applies to the current development revision and to every release
  after 5.0.0 (#1975).

### Fixed

- `AnalyticsReportGenerator` in `reporting/analytics_reports` read the
  page-view count of each `top_pages` row from `views`, but
  `fetch_real_ga4_data` and `generate_sample_ga_data` emit `pageviews`, so the
  top-pages table, the top-pages chart and the top-page insight showed 0 page
  views for real and sample GA data. They now read `pageviews` and fall back to
  `views` for caller-built rows passed to the public
  `create_google_analytics_report`; `pageviews` wins when a row has both. A
  page without either count no longer shows an invented 0: its table cell reads
  N/A, the chart leaves the page out and is skipped when no page has a count,
  and the insight names the top page without a view count. A missing
  `unique_views` shows as N/A instead of 0 in that table, and as N/A instead of
  an empty cell in the top-pages table of `export_report_idml` (#1972).

## [5.0.0] - 2026-11-20

### Changed

- New *file* names now get the same check as new directory names. The
  `siege_utilities.files` helpers that create a file refuse a name containing
  a C0, DEL or C1 control character, or a lone surrogate: they raise
  `PathSecurityError` and create nothing. The helpers are `touch_file`,
  `copy_file`, `move_file` (into an existing directory, the source's name is
  checked), `delete_existing_file_and_replace_it_with_an_empty_file`,
  `safe_file_write`, `safe_json_write`, `atomic_write_path`,
  `atomic_write_shapefile`, `download_file`, `save_spatial`, `save_tabular`,
  `secure_write_text`, and `unzip_file_to_directory` for member files, checked
  at the path `zipfile` actually writes (so `a/../f<ESC>.txt` is refused). The
  check is public as `reject_unsafe_new_file_path` (#1737).
  **Migration:** existing files with such names can still be read, moved and
  overwritten, except as a shapefile: `atomic_write_shapefile` and
  `save_spatial(..., fmt=SpatialFormat.SHAPEFILE)` refuse an unsafe target
  name even when it exists (its sidecars are published under that name), so
  rename such a shapefile first. Callers that build file names from external
  input should pass them through
  `siege_utilities.files.operations.sanitize_filename`. This check's message
  now reads "...in new name" rather than "...in new directory name";
  `validate_directory_path` (and so `ensure_path_exists`) keeps the old text.
  Writers outside `siege_utilities.files` are not yet covered (#1763).
- Docstring generation now defaults to a dry run. CLI callers must pass
  `--write` (or `--apply`), and Python callers must pass `dry_run=False` to
  `process_python_file` or `main` to modify files (#1589).
- **Release process:** PyPI releases go only through `publish-tag.yml`, on a
  `v*` tag push. It checks that the tag equals `v` + the pyproject version and
  that the tagged commit is on `main`, then runs the whole of `ci.yml` on the
  tag. Only after that passes does it build, check wheel contents and publish
  with `pypa/gh-action-pypi-publish` (using the existing `PYPI_API_TOKEN`
  secret; trusted publishing with attestations once configured, RELEASING.md). The token-based `release` job
  in `ci.yml` and its `release: published` trigger are removed.
  `scripts/release_manager.py --release` no longer uploads or needs
  `PYPI_API_TOKEN`. It pushes only the new tag, not `--tags`, and stops if
  tagging fails. `--build --pypi` defaults to TestPyPI and refuses
  `--repository pypi`. Manual uploads are prohibited; see `RELEASING.md`,
  which also records the `v3.19.0`, `v3.21.0` and `v4.0.0` dispositions.
  CHANGELOG entries for 3.18.0-3.23.0 have been added from the tags and git
  log (#1419).

- `validate_directory_path(..., must_exist=False)` now raises
  `PathSecurityError` when a path component that does not exist yet contains a
  C0 control character, DEL or a C1 control character. This covers callers that
  create directories through it, such as `ensure_path_exists`, and the
  zip-named subdirectory `unzip_file_to_directory` creates. Member directories
  inside an archive are checked too (#1716). Existing directories with such names still
  validate when they can be stat'ed, and file-path validation is unchanged.
  Path-validation messages and the debug log now show paths with `repr()`, so
  escape sequences are not written raw. Because the zip-named subdirectory is
  now validated, a zip whose stem is `..` (e.g. `...zip`) raises instead of
  extracting into the parent of `extract_to` (#1692).
- Google Slides report figures no longer persist in Drive.
  `create_report_from_arguments` / `create_argument_slide` now insert each
  chart or map through the new `temporary_public_figure` context manager: the
  PNG is uploaded into the report's `folder_id` (previously the Drive root),
  shared anyone-with-the-link only while Slides copies it, and deleted from
  Drive afterwards, including when the insert fails. Anyone relying on the
  leftover `fig_slide_*.png` files in Drive no longer gets them; keep your own
  copy of the figure if you need one. A failed delete is logged at ERROR with
  the file ID; it is raised only when the insert itself succeeded, so it never
  hides an insert error. New `publish_figures=True` keyword on both functions:
  pass `False` to create no anyone-with-the-link permission at all, in which
  case figures are left out of the slides with a WARNING. `create_argument_slide`
  also gains an optional `folder_id`. A Google API `HttpError` from the figure
  upload/insert is now reported as a failed slide like other figure errors.
  `upload_figure_to_drive` is unchanged and still leaves its file public; its
  docstring now says so. The file-ID log lines in `upload_figure_to_drive` and
  `GoogleWorkspaceClient.public_url` moved from INFO to DEBUG (#1450).
- The same check now covers every public helper that creates a directory or
  a file's parent: `ensure_directory_exists`, `touch_file`, `copy_file`,
  `move_file`, `delete_existing_file_and_replace_it_with_an_empty_file`,
  `safe_file_write`, `safe_json_write`, `atomic_write_path`,
  `atomic_write_shapefile`, `download_file`, `save_spatial`, `save_tabular`
  and the credential writer `secure_write_text`. Each raises
  `PathSecurityError` and creates nothing. Paths are checked as written, so in
  `a/<new>/../b` the `<new>` that `mkdir` would create on the way is checked
  too; where files land and how symlinks are treated are unchanged.
  `unzip_file_to_directory` refuses an archive, before extracting anything,
  if a member would create such a directory. New components containing a lone surrogate, which is
  how undecodable (non-UTF-8) bytes reach Python, are refused as well. The
  check is public as `reject_unsafe_new_directory_names` (#1716).
- `ReportGenerator.add_text_section` and `ReportGenerator.add_map_section`
  accept `page_break_before` and `page_break_after` (both default `False`),
  passed through to `add_section`, so a text or map section can start on a
  new page or end its page. Calls without them behave as before (#1927).

### Fixed

- `TemporalTimeseriesBuilder.build` groups the snapshot frame by
  `boundary_id` once and reuses each boundary's row positions for every
  requested variable, instead of filtering the whole frame once per boundary
  per variable. Output is unchanged for the `boundary_id` types covered by the
  equivalence tests (integer, float with NaN, string, mixed integer/string,
  datetime, categorical, and missing ids): the same series in the same
  first-appearance boundary order, with the same years, values, MOEs,
  statistics and created/skipped counts; a missing `boundary_id` or `year`
  column still raises `KeyError` at the same point. An equivalence test
  compares the new builder with the previous loop field by field (#1891).
  Exotic id types (overlapping intervals, mixed `Timestamp`/`np.datetime64`
  objects in one column) and further dtype coverage are tracked in #1897.
- Importing `siege_utilities.geo.django` no longer raises when Django is
  installed but the GDAL C library is not. The GeoDjango availability check now
  also catches `ImproperlyConfigured`, so `_gis_available` is `False`, and
  `get_model()` and `get_service()` raise the existing `ImportError` from the
  dependency check. Importing the `models` package, or using a service that
  loads GeoDjango, still raises Django's `ImproperlyConfigured`. Django remains
  optional (#1889).
- Correct the geocoding notebook's cache-hit claim: the timed cell scans
  already-collected results in memory to select matched input IDs. Add a
  narrative regression test and offline execution coverage for the geo notebook
  group. Correct the related notebook descriptions to cover precinct-level
  bivariate mapping and statistical primitives, and add regression coverage for
  their cross-reference claims (#1667).
- `QCEWFiles.parse()` includes ranged NAICS sectors `31-33`, `44-45`, and
  `48-49` and excludes the `10` all-industry total that caused double-counting,
  along with supersector aggregates. **Behavior change:** `parse()` and
  `load()` now default to `own_code=5` (private) and `area_level="state"`
  (statewide, `agglvl_code=54` at the default `naics_depth=2`), instead of
  mixing ownerships and statewide/county rows. Callers can select another
  ownership and `county`, `national`, or `msa` area level; the aggregation
  code follows the requested NAICS depth. Suppressed rows (`disclosure_code`
  of `N`) carry a boolean `is_suppressed` flag, so their source employment
  and wage zeros can be excluded from calculations. When their source
  disclosure columns exist, boolean `is_lq_suppressed` and `is_oty_suppressed`
  flags separately identify `lq_disclosure_code` and `oty_disclosure_code`
  values of `N`; corresponding `lq_*`/`oty_*` zeros are sentinels, not measured
  zeros. The parser docstring now describes all preserved source columns
  plus these flags (#1507).
- The reporting map engine's bivariate maps
  (`create_bivariate_choropleth_matplotlib` and the folium
  `create_bivariate_choropleth`) no longer crash on tied data: they spread
  each variable's actual classes across the 3x3 palette and raise a clear
  error when a variable has fewer than two classes (#1462).
- `PowerPointGenerator` map slides now show their description and the maps
  given as image paths or as the library's own map images (the ReportLab
  Images that the chart and map engines return, which map and chart slides
  now embed from their PNG data). `add_map_slide` stores its images under
  `maps`, but map slides were built by the chart builder, which reads
  `charts`, so every map slide came out with only its title and nothing was
  logged. A map slide now places one map full width, two side by side and
  three or four in a grid, and puts maps beyond the fourth on a slide titled
  "<title> (continued)". A map slide with no maps logs a warning. On map and chart
  slides, an image path that does not exist, a ReportLab Image without
  embedded image data, or a map or chart that is none of these nor a
  described chart, still gets a labeled placeholder and now also logs a
  warning naming it and the slide title. An image file or embedded image
  that cannot be decoded raises an error naming the file, if any, and the
  slide title: a decoding `OSError` such as PIL's `UnidentifiedImageError`
  keeps its type, and a `ValueError` (invalid base64 or an unsupported
  format) reaches the caller as `RuntimeError`, as slide-building errors
  already did. An error opening the file is raised unchanged.
  `create_comprehensive_presentation` documents that its table of contents
  and agenda list only the `sections` passed to it, not slides added later,
  and logs a warning when either is requested without sections. Chart slides
  that drop their description or an under-filled layout, callers that build
  empty contents and agenda slides, and image objects that point at a file
  are tracked in #1934 (#1933).
- `PowerPointGenerator` chart slides no longer drop charts or produce an
  empty slide without saying so. They show the description that
  `add_chart_slide` stores. A layout with fewer charts than it holds
  (`two_charts` with one chart, `grid` with one to three) places the charts
  it has instead of none, and charts beyond what a layout holds (a second
  chart on `single_chart`, a third on `two_charts`, a fifth on `grid`)
  continue on slides titled "<title> (continued)" instead of being dropped.
  Chart positions and the slide layout are unchanged, so a single chart on the
  default layout without a description produces the same slide. A chart slide
  with no charts, including `None` under `charts`, logs a warning, and so does
  a chart given as a mapping whose `image_path` or `path` is empty.
  Placeholder warnings on chart and map slides now name a missing path, but
  for any other item give only its type name, or a mapping's sorted keys,
  never its values (#1934).
- The reporting map engine's Folium maps (`create_marker_map`,
  `create_heatmap_map`, `create_cluster_map` and `create_flow_map`) no longer
  raise when given a title, and `create_marker_map` no longer raises with its
  default style. With folium 0.18 and later, the title was added as an empty
  tile layer without an attribution, and the default style
  `"open-street-map"` is not a tile provider name, so folium rejected both and
  the map raised `RuntimeError`. The title is now a heading in the saved map,
  shown as text: it is HTML-escaped, quotes included, and its braces are
  written as character references, because the heading is built with
  `folium.Element`, which reads its string as a Jinja2 template. A title such
  as `{{ 7 * 191 }}` therefore appears as typed instead of being evaluated,
  and no title can raise a template error. The default style is
  `"OpenStreetMap"`, the documented `"open-street-map"` style is mapped to it,
  and a tile provider object such as an xyzservices `TileProvider` is passed
  to folium unchanged (#1936).
- The shipped example
  `siege_utilities/reporting/examples/comprehensive_mapping_example.py` now
  runs end to end. Its choropleth maps get region boundaries built in memory
  (simplified rectangles, no data file or network access) instead of
  `geodata=None`, which raised `RuntimeError`; its maps are scaled to fit the
  report page, which previously overflowed it; and its interactive maps are
  saved under the working directory, in `interactive_maps/`, instead of in
  `~/.siege_utilities` in the user's home directory. Its cluster map no longer
  names a `region` column the city data does not have. When a step fails,
  `main()` now prints `Error while <step>: <error>`, where the step is
  creating the maps, the PDF report or the PowerPoint presentation, and
  re-raises, so the script exits with an error instead of returning normally.
  It does this for the chart engine's `RuntimeError`, `ImportError`,
  ReportLab's `LayoutError` and the `ValueError`, `TypeError`, `KeyError`,
  `IndexError`, `AttributeError` and `OSError` it already caught, where before
  it swallowed those and missed the rest. Its four interactive maps still reach
  the PDF and slides as "saved to" placeholder images, tracked in #1937
  (#1931).
- Package introspection (`analyze_package_structure`, `analyze_module` and
  `generate_architecture_diagram`) now recurses only into `siege_utilities`
  submodules, chosen by module name instead of a file-path substring, and
  classifies module attributes and class members without evaluating lazy
  objects. Module attributes of the top-level package are still analyzed as
  before. Previously, a virtualenv whose
  path contained `siege_utilities` (as on CI runners) made it walk every
  installed package, and an `isinstance` check set up Django's lazy
  `staticfiles_storage`, raising `ImproperlyConfigured` when `STATIC_URL` is
  unset. Output for package modules is unchanged (#1882).
- Instagram and X retry rate limits within the configured attempt budget and
  honor `Retry-After` up to `max_retry_wait` (900 seconds by default). Larger
  hints raise `SocialMediaRateLimitError` without sleeping and retain the hint
  in `retry_after`; configured backoff uses the same cap. `max_retry_wait` also
  bounds the total sleep across one request's retries: a wait that would push
  the total past it is not taken, so a rate limit raises
  `SocialMediaRateLimitError` and a transport or 5xx failure stops retrying and
  reports the attempts made. This covers HTTP dates and X reset epochs. An
  HTTP date without a zone is read as UTC, and a date already past falls back
  to the configured backoff instead of retrying at once.
  Instagram documents the roughly 60-day token lifetime and offers token
  exchange with stored expiry and a fresh-login path for expired tokens
  (#1458).
- Graph insight defaults use supported metrics: daily Instagram account
  insights use `reach` and `follower_count`; media use `views` and
  `total_interactions`; stories use `navigation` and accept caller overrides.
  Media insights read `total_value`. Facebook Page
  Insights pass metrics as a comma-separated `metric` parameter and use
  `page_media_view`, `page_follows` and `page_post_engagements` in place of
  retired impression, fan and engaged-user defaults. These replacements count
  views, followers and interactions, respectively. A Page Insights response
  with an insight that has no metric name raises `ValueError` instead of
  silently dropping its values (#1474).
- Social media reports no longer crash or display `nan` when follower or
  following counts are NaN, text, unparseable or infinite: numeric text such
  as `"1200"` counts as a number, and other values render as `unavailable`.
  Like counts that are NaN or non-numeric text are left out of like totals,
  averages and the top-post pick instead of crashing; the top-posts table
  shows a missing like or comment count as `unavailable` and other values as
  returned, with whole-number floats shown as integers. The top-post insight
  no longer crashes when a connector's posts frame repeats index labels.
  Daily metric charts include nullable and narrower numeric dtypes (#1469).
- Render analytics and comprehensive PDF report sections, including chart lists,
  insight and recommendation bullets, title-page details, a table of contents
  with page numbers, and appendix dividers. Normalize table record dictionaries
  into column-aligned values; `add_table_section` raises `ValueError` when a
  header is not a key of the records, or when a list whose first row is a
  dictionary contains a row that is not. Reject unsupported section shapes
  and warn about empty content or missing chart images. Continue content-page
  paragraphs, tables and bullet lists across page breaks, repeating table
  headers and raising when a fragment cannot fit, instead of silently
  discarding content. `ContentPageTemplate.add_bullet_list` now renders each
  item as a wrapped, paginating flowable rather than a fixed-height canvas line
  that dropped items past the page bottom (#1485).
- In the shipped example
  `siege_utilities/reporting/examples/comprehensive_mapping_example.py`,
  `create_comprehensive_pdf_report` and `create_comprehensive_powerpoint` now
  run: they pass the client name that `ReportGenerator` and
  `PowerPointGenerator` require, the page breaks they request work, and the
  PowerPoint comparison slide passes its columns as text. Both had failed on
  their first call since the example was added. The example's
  `demonstrate_comprehensive_mapping` step, and so `main()`, still fails
  because it passes no boundary data to the map functions, tracked in #1931
  (#1927).
- `DatabaseConnection` validates settings by database type so the shipped
  PostgreSQL and DuckDB defaults load through Hydra. Accept IPv6 hosts and
  file database paths, and allow file connections without server credentials.
  A rejected assignment raises `ValidationError` and leaves the connection
  unchanged. The stored-password policy change is listed under BREAKING
  (#1490).
- Instagram account insights now use UTC request boundaries regardless of
  the host timezone and label daily metrics with the day covered, one day
  before the end-of-period marker. X account snapshots use the UTC date.
  `PipelineAnalyzer` uses an aware UTC default and calculates elapsed time
  in UTC for aware timestamps, including across daylight-saving changes;
  naive-only inputs retain the host-local `datetime.now()` default (#1444).
  **Migration:** naive pipeline timestamps are now interpreted as host-local,
  not UTC. Mixed naive/aware input, including an `as_of` whose awareness
  differs from the items, now raises `ValueError` identifying the offending
  items. Keep naive timestamps in host-local time, or attach their actual
  timezone and use aware timestamps throughout, including `as_of`.
  The Facebook daily-label fix is tracked separately in #1435.
- Pin `duckdb` to `>=0.7.0,<2.0` in the `performance` and `all` extras so a
  DuckDB 2.0 install does not destabilize the class-hardening suite. DuckDB 2.0
  changes tokenizer byte offsets and prepared-statement result metadata; 2.0
  adaptation is tracked separately (#1861, #1862).
- The population-service resilience test for unpublished VTDs runs the
  command with `--skip-checks`, so Django's `gis.W001` system-check warning on
  runners with GDAL older than 3.9 no longer fails its empty-stderr assertion.
  Control cases confirm the warning reaches stderr without the flag and that a
  genuine command error still does with it (#1868).
- `SparkEngine.nearest` ranks candidates by a per-point row identity,
  preserving co-located points and points with no target within `max_distance`.
  Results keep one point geometry and expose `distance` and `index_right`
  without backend ranking columns. The lazy join no longer retains a checkpoint
  or temporary views per call. Shared input `distance` columns are preserved as
  `distance_left` and `distance_right`; single-sided input `distance` is still
  replaced by the computed distance. Input `index_right` and duplicate output
  names, including suffix collisions, raise `ValueError`. Drop or rename a
  previous result's `index_right` before another nearest join (#1463).
- Narrow the engines/01 notebook's teaching claim to result parity across
  pandas and DuckDB using different query implementations. Keep the existing
  queries and results comparison, with a regression test for the claim. Correct
  the synthetic data description to 5 TX counties and test it against the
  generator (#1663).
- Sanitize CRM upsert payloads for Salesforce, HubSpot, Zoho, and Dynamics:
  omit top-level missing fields to preserve existing values, serialize dates and
  timestamps as ISO 8601 strings, and convert numpy scalars to native types.
  Salesforce bulk CSV uploads use empty cells for missing values; Dynamics emits
  strict JSON (#1424).
  JSON encoding failures raise once without retrying or backoff; transport failures
  retain their existing retries and backoff.
  **Documented behavior change from v4.0.0:** all four JSON upsert paths now
  omit top-level `None`, NaN, NaT and `pd.NA`. In v4.0.0, explicit `None` was
  sent as JSON `null`; NaN failed JSON encoding in Salesforce, HubSpot and Zoho,
  while Dynamics sent literal non-standard `NaN`. This is not pre-4.0
  compatibility: v3.23.0 had no implementations of these four connectors.
  **Migration:** to send a top-level null, use
  `update_record(object_type, record_id, {"Field": None})`; whether this clears
  the field depends on the provider and field. Pandas dtype coercion can turn a
  caller's `None` into NaN before the sanitizer sees it, losing that distinction.
  Salesforce Bulk CSV keeps headers and writes blank cells for missing values.
  Nested dicts preserve explicit `None` as JSON null, including `_delete: None`
  and `id: None`. Nested dict values that are pandas/numpy missing sentinels
  raise `ConnectorError` with the key path before sending any upsert request.
  Missing list items (`None` or sentinels) remain null in place at every depth.
  Scalar leaves retain their documented conversions, including Decimal and
  infinity as strings. Unsupported containers, invalid JSON keys, circular
  references and excessive depth raise `ConnectorError`; JSON encoding failures
  keep that same error contract without retries (#1424).
  Keeping `id: None` is serialization fidelity only and does not solve the B3b
  identity concern. Provider/field identity and control validation is a separate
  follow-up. Refs #1816.
- `SalesforceConnector.get_objects()` resolves dotted relationship fields and
  matches each field segment case-insensitively, so requests such as
  `Account.Name` and `name` return values instead of all-null columns. Output
  labels keep the caller's spelling; absent fields and relationships remain
  null, and empty results keep the requested columns (#1428).
- Political schema migrations can now be applied: remove the trailing comma
  that prevented V0002 from parsing and blocked dependent V0003. Limit the
  composite foreign key's `ON DELETE SET NULL` to `(next_term_id)` so deleting
  a linked office term preserves its predecessor's required `seat_id`
  (PostgreSQL 15+). Widen congressional-terms uniqueness to
  `(congress_number, seat_id, office_term_id)` so a successor can serve the
  same seat in the same Congress (#1468).
- Label `analytics/02_ga_end_to_end.ipynb` and its chart, PDF and sharing
  example as an offline fixed-date demo. The April 2026 fixture and fixed
  prior-week comparison no longer appear to be queried GA results. Document
  a separate credentialed two-week query that raises on failed or malformed
  results, and test the offline output and documented recipe. Note that GA
  may still be processing recent days, so the latest queried week can be
  understated. Run the credential-free notebook in pure notebook CI, keep
  PyPDF2 optional during test collection, and label inbound links as the
  offline fixed-date demo (#1662).
- Docstring generation inserts lines without rewriting existing comments or
  formatting, handles async definitions, and extracts signature details without
  importing target files. File exclusions match path components and include
  Django migrations while retaining `distributed`, `redistricting`, and `builds`
  paths. Templates omit CI-rejected stub markers and skip generated doctest
  examples. Inline suites are left unchanged with a warning (#1589).
- RDH fetch and load no longer return the wrong data silently (#1571).
  `fetch_cvap` and `fetch_pl94171` match the requested geography against the
  level named in the dataset title, tokenised on spaces and underscores with
  "block group" tried before "block", or against the dataset's `geography`
  metadata when present. `geography="block"` no longer returns block groups,
  and `"block_group"` matches titles spelled "Block Group". A cached ZIP
  returns the extracted directory, as the first download does, instead of
  the archive. `load_csv` and `load_shapefile` sort the members of an
  extracted directory and raise when there is not exactly one CSV or `.shp`.
  A listing response of `RDH_MAX_RESULTS` entries logs a truncation warning.
  `RDHLoaderService.load_cvap_for_plan` and the CSV path of
  `load_demographics_for_plan` report numeric GEOID columns and unmatched
  districts instead of skipping them silently.
- Label the Spark notebook's Sedona SQL as schematic and document the required
  donor and precinct views, geometry inputs, and runtime prerequisites. Clarify
  that notebook execution checks imports, with cluster-free CI regression
  coverage for the documented contract and import smoke test. Describe both
  the Spark/Sedona and GeoDjango notebooks as schematic in the notebook guide;
  the Spark/Sedona notebook executes only an import smoke cell, while the
  GeoDjango spatial/06 notebook is markdown-only with no code cells (#1664).
- `get_directory_info`, `load_directory_config`, `list_directory_configs`,
  `load_project_config` and `list_projects` create nothing, so they are back to
  their behaviour before #1692: a missing name containing a control character
  returns `{}`, `None`, `[]`, raises `FileNotFoundError` and returns `[]`
  respectively, instead of raising `PathSecurityError` (#1716).
- The test suite drops every inherited `SIEGE_*` variable except the
  `SIEGE_TEST_*` run controls, so a run never reads or rewrites the
  developer's own config through `SIEGE_USER_CONFIG_DIR`,
  `SIEGE_SETTINGS_FILE` or any `SIEGE_<SETTING>` override (#1717).
- `is_sensitive_path` again blocks `_`/`-` prefixed private-key names outside
  `.ssh` (`deploy_id_rsa`, `github-id_ecdsa`) and now covers `id_ed25519`;
  `paid_rsa` and `*.pub` stay allowed (#1702).
- Demographic population queries now keep equal GEOIDs in different boundary
  types and datasets separate. Boundary lookups use GEOIDs instead of integer
  PKs; plan assignments accept BigAutoField-sized boundary PKs. The migration
  keeps existing GEOID matches unchanged, including those with coincident
  boundary PKs. GEOID-shaped orphans also stay unchanged: a leading zero on a
  multi-character key or a length present in that content type's loaded GEOIDs
  prevents PK conversion, even when the boundary is not loaded. Only canonical
  positive integers without leading zeros or a GEOID length can convert from a
  matching boundary PK; other unmatched keys are unresolved.
  Any unresolved or duplicate rows abort the migration atomically with counts
  per model and reason. After reviewing those counts, operators can explicitly
  set `SIEGE_DEMOGRAPHIC_GEOID_ALLOW_QUARANTINE=1` for the migration command to
  archive and remove those rows. Duplicates retain the newest `updated_at`, then
  highest PK. Recovery copies support reversal unless migrated rows were edited.
  Both migration directions allow 30 minutes per statement for large index and
  constraint builds, with a five-second lock timeout.
  Before running `migrate siege_geo`, back up `siege_geo_demographicsnapshot`
  and `siege_geo_demographictimeseries`, for example with
  `pg_dump -t siege_geo_demographicsnapshot -t siege_geo_demographictimeseries`.
  The opt-in `SIEGE_DEMOGRAPHIC_GEOID_ALLOW_QUARANTINE=1` archives removed rows
  into `siege_geo_demographickeyarchive`; this archive table is dropped when
  the migration is reversed.
  (#1560)

- Failed legacy profile migrations no longer create defaults or report
  `migrated=True`; missing files are not migrations. Missing snapshot years
  fail the requested time-series interval and report every missing year.
  Unknown city/UA populations cannot silently classify as Small. State boundary
  requests cannot return an unfiltered national file. Invalid NLRB cache
  timestamps expire the entry. Add a blocking exception-contract AST guard
  with reviewed, fingerprinted exceptions and zero unlisted handlers (#1532).
- Bulk configuration migration records missing/corrupt user-profile errors and
  continues migrating valid clients. SWMaps files with neither optional attribute
  table retain empty attributes and the selected missing-value policy; incomplete
  schemas and broken queries against existing tables raise. The exception guard
  now covers all 14 reviewer shapes, including factories, tuples, strings, log-only handlers,
  empty-frame assignments and unannotated data functions. Package `log_*` helpers,
  including attribute calls, are recognized; 14 existing log-only handlers are
  fingerprinted for consumer tracing under #1708 (#1532).

- Use cumulative volunteer sign-up counts throughout `notebooks/reports/01_charts_and_pdf.ipynb`.
  Derive the chart, table, and report's +37.8% growth from 37 baseline sign-ups to 51 Q1 sign-ups,
  replacing the unsupported percentage-share labels.
  Pass the DataFrame directly to the PDF table builder so the rendered table shows
  51, 37, and `+14 (+37.8%)`, with a regression test on the rendered table cells.
  Clarify that only the chart image uses the client template's primary color; the PDF frame
  has no client header, footer, or page numbering. The library's
  `generate_pdf_report` ignoring `self.branding_config` is tracked separately in #1789 (#1673).
- `populate_nlrb_regions` now creates registry-only rows by default without
  raising `IntegrityError`. Migration 0018 makes only `NLRBRegion.geometry`
  nullable; callers must allow NULL geometry, and population returns and logs
  the count of regions without geometry. County dissolves filter by the
  requested vintage and use a database-side `Union` aggregate, returning NULL
  if any requested state has no counties at that vintage. Explicit rebuilds
  clear incomplete geometry; metadata-only updates retain existing geometry.
  The command reports the without-geometry count and warns instead of printing
  a success message when any region lacks geometry. The provider and service
  now share one registry of the 26 regional offices listed by
  [nlrb.gov](https://www.nlrb.gov/about-nlrb/who-we-are/regional-offices)
  (checked 2026-10-17), excluding subregional offices 11, 17, 24 and 26.
  State lists are corrected for Regions 20 (CA/HI), 21 (CA), 27 (CO/UT/WY),
  28 (Phoenix, AZ/NM/NV) and 32 (Oakland, CA/NV). The lists still approximate
  primary coverage with whole states; dissolved polygons overlap where regions
  share states and do not certify that every county is loaded. Exhaustive
  sub-state jurisdiction mapping is tracked in [#1713](https://github.com/siege-analytics/siege_utilities/issues/1713).
  Restore IA/KS/NE/OK coverage under Region 14 and AR under Region 15;
  remove WY from Region 19, leaving WY under Region 27 only. Coverage tests
  require all 50 states plus DC, PR and VI to resolve to a regional office.
  The command prints `stale_registry_rows=N` and the offending region numbers
  across all vintages without deleting any rows. See the BREAKING upgrade
  note below for existing databases. Historical subregional case prefixes
  roll up to verified parent offices through `NLRB_SUBREGIONS`.
  (#1585)

- Cache/output/config writers now publish complete files atomically so interrupted
  downloads, extractions and serialization cannot be served as valid cached data.
  `atomic_write_path` preserves umask-derived permissions and fsyncs before
  replacement, with best-effort directory fsync after replacement.
  `safe_file_write` and `safe_json_write` now use the atomic helper;
  `secure_write_text` atomically replaces credential/profile files with mode
  0600 throughout. Spark staged exports finish copying beside the destination
  before publication, preserving existing data on copy failures (#1509).

- `RDHClient.download_dataset` streams to a temporary file beside the cache
  entry and publishes it with `os.replace` only after the byte count matches
  `Content-Length` when present, requesting identity encoding so the length
  describes the stored bytes. For a response the server still content-encodes,
  the bytes received on the wire are compared instead, since requests may
  store them decoded; an encoded response whose received size cannot be
  determined is rejected, and a malformed `Content-Length` raises
  `requests.RequestException`. The file is fsynced before it is published,
  and on POSIX the directory after, best effort: a failed directory sync is
  logged, not raised. An interrupted or short download raises,
  removes its temporary file, and leaves any existing cache entry intact;
  v4.0.0 wrote the cache path directly and later reused the truncated file. A
  new entry gets the umask-derived mode of any new file and a refresh keeps the
  replaced entry's permission bits, as v4.0.0's in-place write did. Cache
  entries already truncated by v4.0.0 are still served, because a cache hit
  checks only that the file exists; delete them, or pass `use_cache=False`
  once after upgrading. ZIP extraction is not yet atomic; #1925 tracks it
  (#1415).

- The natural-language geometry notebook resolves Lausanne and Lake Geneva to
  distinct illustrative fixtures, rejects unknown place names, and labels
  directional results against the queried fixture's centroid. The Lake Geneva
  fixture joins Grand Lac and Petit Lac boxes so south-shore towns fall south of
  its centroid (#1672).
- Attach `BoundaryManager` to all boundary models so the documented
  `.objects.containing_point/nearest/for_state/for_year` API works. Distance
  filters on SRID-4326 geometry now cast to geography to honor meters, and
  GeoJSON output emits geometry objects instead of strings (#1570).

- NCES locale classification returns the published City/Suburb/Town/Rural
  codes instead of collapsing to -Small or recomputing distance subtypes.
  `from_census_year` now raises with the required population and principal-city
  sources instead of silently degrading; custom place population lookups use
  the full 7-digit GEOID to prevent cross-state PLACEFP collisions. (#1441)

- `CensusDataSource.fetch_geographic_boundaries` no longer reports success
  for a scope or vintage it did not serve. `context['served_year']` is always
  set, and the `census_year` column holds the served vintage (it was always
  null). `county_fips` now filters on `countyfp`. `aitsce`, `ttract` and
  `tbg` are filtered by state like the other national-only layers, and a
  state request against a national layer with no `statefp` column fails with
  `STATE_FILTER_UNAVAILABLE` and `context['state_filter_applied']=False`
  instead of returning the national file. The module-level
  `fetch_geographic_boundaries` forwards `county_fips` and
  `allow_nearest_year`; the module-level `get_geographic_boundaries` no longer
  passes `state_identifier` into the `county_fips` slot (#1482).
- TIGER URL construction: `anrc` always resolves to the Alaska file
  `tl_{year}_02_anrc.zip`; `concity` requires `state_fips`; `cd{n}` resolves
  to the `CD/` directory for the congress that vintage publishes
  (`YEAR_TO_CONGRESS[year]`, so `cd119` for 2024 works; other pairings stay
  "not available" instead of building a 404); `rails` is national
  (`tl_{year}_us_rails.zip`, flat `TIGER2010/RAILS/` in 2010); `submcd` uses
  the published `subbarrio` filename from 2013; the 403/429 fallback directory
  list names `COUSUB` and `ADDRFEAT` and drops the non-existent `COUNTYSUB`,
  `SDELM`, `SDSEC` and `SDUNI`. An opt-in `-m integration` test HEADs one
  built URL per catalog type for 2010, 2019 and 2023 (#1464).
- The CI battle-test script now runs the repository-root test suite and
  returns pytest's exit status, so the job reflects real test results.
  It applies the main lane's selection (`-m "not integration and not
  postgis"`, `--ignore=tests/test_notebooks.py`) on both its uv and python
  paths. Logs, coverage reports and the summary JSON are saved in the
  repository-root `overnight_results/` directory used by CI, including when
  tests fail. A failed write of `overnight_results/test_output.txt` now fails
  the run instead of reporting exit 0, and `summary.json` records the pytest
  and tee statuses and whether the output artifact was written (#1475).
- `notebooks/analytics/01_connectors.ipynb` no longer advertises live
  Google Analytics / Snowflake queries while only initializing the
  connectors and always returning a hardcoded fixture. The notebook now
  has an opt-in credentialed path (GA4 when
  `GOOGLE_APPLICATION_CREDENTIALS`, `GA_PROPERTY_ID` and
  `GA_PROPERTY_TIMEZONE` are set, else a configured Snowflake rollup) that
  issues the real `get_ga4_data` / `execute_query` calls over the previous two
  complete Monday-through-Sunday weeks and fails visibly on a missing property,
  a missing or unknown time zone, or a query error. The GA4 weeks are chosen in
  the property's time zone, matching how GA4 interprets report dates, not on the
  host clock. `SNOWFLAKE_CONFIG_FILE` is documented as the JSON file the
  connector loads with `json.load`, with an example of its keys, and the
  Snowflake connection is closed after the query, also when it fails. The offline
  path's output is clearly labelled an illustrative fixture. Empty or malformed
  live results fail rather than silently becoming the fixture: missing dates
  and null or non-finite session counts raise before grouping, and the
  week-over-week change is withheld unless both weeks observed all seven
  calendar days (#1661).
- Instagram follows all account, post and insight pages across Graph hosts
  and versions, filters every post page by date and limit, and splits daily
  insights into at most 30-day UTC windows. GA4 retrieves every reported row
  using offsets; `row_limit` now controls page size, and an incomplete report
  raises. Vista Social account/profile lists document their first-page limit
  and expose `has_more` (including unknown completeness) and pagination
  metadata on a list-compatible result (#1439).
- CI installs the GDAL/PostGIS system packages through a local
  `.github/actions/apt-install` action, so a slow or stalled Ubuntu mirror no
  longer cancels a required job or dequeues the merge queue (#1871):
  - The downloaded `.deb` archives are cached with `actions/cache`, keyed on
    the runner image and the package list, so most runs download nothing.
  - apt drops a connection that sends no data for 30 seconds and retries it.
  - The first attempt stops downloading from the primary mirror after two
    minutes. Before the retry, `dpkg --configure -a` repairs any interrupted
    install and apt switches from `azure.archive.ubuntu.com` to
    `archive.ubuntu.com`.
  - The final attempt gives downloads a 45-minute budget, above the slowest
    install seen to finish (38 minutes on `develop`), so a slow but live
    download completes and a trickle cannot hold the runner. The install from
    the downloaded files stays bounded.
  - Every install step has a step timeout above the script's own bounded
    worst case: 80 minutes where the job has no timeout, and 15 minutes in
    `test-postgis`, whose install uses shorter limits (worst case 851 seconds)
    so a slow mirror fails the step and leaves 5 minutes of the 20-minute job
    instead of cancelling it. Job timeouts are unchanged.
- Place-history overlays apply the `state_fips` filter to election results and
  redistricting assignments, including numeric FIPS codes. Reversed year
  ranges are handled and empty half-open redistricting spans are excluded.
  The state filter runs before span validation, so an inverted span in
  another state does not abort a state-scoped provider query, overlay fetch,
  or `place_history` result. Seats use inclusive years; plans use half-open
  dates (#1466).

### BREAKING

- `PowerPointGenerator.add_chart_slide` raises `ValueError` for a `layout`
  other than `"single_chart"`, `"two_charts"` or `"grid"`, naming the layout
  and listing the valid ones, and for `charts` that are not a list, tuple or
  `None` (for example a single path string, bytes or a mapping), naming the
  slide and the type. A chart slide section built by hand with either raises
  when the presentation is generated, as `RuntimeError` with the same
  message, as other slide-building errors do. In v4.0.0 an unknown layout was
  accepted and produced a slide with only its title, placing no chart, and a
  single path string produced one slide with a placeholder for its first
  character (#1934). **Migration:** use one of the three layouts
  (`"single_chart"` is the default; charts beyond what a layout holds now
  continue on further slides), and pass charts as a list, for example
  `["chart.png"]` instead of `"chart.png"`.
- Instagram and X return missing account, post and insight metrics as `None`
  instead of `0`; in v4.0.0 an omitted follower, like, comment or impression
  count, and an Instagram media or story insight without a value, became 0.
  Instagram media insights read `total_value` and keep a missing value as
  `None`, and Facebook Page Insights report a missing daily value as
  unavailable (NaN) instead of `0` (#1474, #1435). Post frames keep their existing columns, add a `metrics`
  dictionary and return `published_at` as a UTC-aware timestamp (NaT if
  unavailable) instead of the API's string, with a stable schema for empty
  results. When a later page stays throttled, the posts collected so far are
  returned with a warning instead of raising `SocialMediaRateLimitError`.
  Instagram classifies Graph error codes before usage telemetry, so code 190
  raises `SocialMediaAuthError` instead of being treated as a rate limit when
  usage was high, and subcode 463 records expiry on first pages, later pages
  and exchanges of the current token; a supplied token that has already
  expired raises `SocialMediaAuthError` before any request (#1458).
  **Migration:** treat `None` as unavailable and fill zeros only where zero is
  meant; compare `published_at` with timezone-aware datetimes; check for the
  throttling warning, or the number of posts returned, where completeness
  matters; catch `SocialMediaAuthError` for expired or rejected tokens.
- X validates user ID lookups during authentication, so `authenticate()`
  raises for an unknown user ID. Non-public and organic insight fields are
  requested only with the `user_context=True` opt-in for OAuth user tokens; in
  v4.0.0 the post-insights request always asked for them. A zero post limit returns an empty
  frame without requests; in v4.0.0 `limit=0` meant no limit. Requests ask for
  at least five tweets per page while honoring smaller result limits, and
  public, non-public and organic insights combine with that precedence.
  Request path identifiers are validated before percent-encoding: user/post
  IDs accept 1 to 19 ASCII digits and usernames accept 1 to 15 ASCII letters,
  digits or underscores. Invalid values raise `ValueError` before requests
  (#1465). X checks `budget_limit` before every attempt, including retries:
  once the estimated cost has reached the limit, a retry after a 5xx or 429 is
  not sent and `SocialMediaError` ("API budget limit reached") is raised. In
  v4.0.0 the cap was checked once per request, so a 5xx retry could still be
  sent past the cap and succeed. A 429, which v4.0.0 never retried and raised
  as `SocialMediaRateLimitError`, now raises the budget error when the cap is
  reached before the retry. A transport failure adds no estimated cost, so
  its retry is still allowed within the cap (#1835). **Migration:** pass
  `user_context=True` with an OAuth user token to keep non-public and organic
  metrics; pass `limit=None` for no limit; check user IDs and usernames before
  calling; raise `budget_limit` or call `reset_cost_tracking()` where a retry
  must be allowed to exceed the previous cap, and catch `SocialMediaError` for
  the budget stop.
- Social reports render missing platform metrics as `unavailable` instead of
  0. Totals sum known values and remain unknown when none are available.
  Comparisons, post rankings and chart data keep null values instead of
  replacing them with zero. Known integer counts still render as integers
  (`7`, not `7.0`) when other values in the same column are missing. The
  "largest audience" insight needs at least two known follower counts, and
  when some are unknown it names the largest among those with a known count.
  The X connector-to-report fixture covers an empty `public_metrics` object
  (#1812). **Migration:** code that reads report chart, comparison or ranking
  data must handle `None` for unavailable metrics.
- Census dual-source retrieval falls back to bulk Summary Files on HTTP 5xx,
  HTTP 408, connection/DNS failures and timeouts via the new
  `CensusServerError`, while other 4xx errors still propagate. Permanent
  client errors (4xx other than 408 and 429) now raise `CensusAPIError` after
  one request instead of five with backoff.
  `CensusAPI` owns retries for `ApiSource`; retries no longer multiply, and no
  delay follows the final attempt. Sustained 429s now accumulate at most 240
  seconds of retry sleeps before bulk fallback with `degraded=True`, down from
  900 seconds (#1404).
  **Migration:** code that caught `CensusAPIError` for a Census API outage or
  a 408 now receives bulk Summary File results instead; check `degraded` on
  the result to tell them apart. Code that relied on a permanent 4xx being
  retried must fix the request or retry around the call itself. With
  `ApiSource`, `max_api_attempts` no longer multiplies `CensusAPI`'s own
  retries, so expect fewer source-level attempts, shorter waits, and fallback
  provenance that counts one API call and one bulk call.
- RDH enacted-plan selection maps SLDU to state senate and SLDL to state
  house, and matches chamber keywords on token boundaries so titles such as
  `household` and `houses` no longer match. `get_enacted_plans` and
  `fetch_enacted_plan` raise `ValueError` with the candidate titles when
  multiple plans match; `RDHProvider.get_boundary` raises
  `BoundaryFetchError` for that ambiguity and for other dataset-lookup
  failures, chaining the client error. In 4.0.0 `state_senate` also matched
  `sldl` titles and `state_house` matched `sldu` and any title containing
  `house`, and `fetch_enacted_plan` and `RDHProvider.get_boundary` silently
  loaded the first match; a failed `get_boundary` lookup raised the client's
  `OSError` or `ValueError` unchanged. **Migration:** a request that matched
  several plans now raises instead of loading one: narrow the year filter, or
  call `list_datasets` and load the chosen dataset directly. Code that
  catches `OSError` or `ValueError` around `RDHProvider.get_boundary` must
  also catch `BoundaryFetchError` (a `RuntimeError`). Re-check stored
  `state_senate`/`state_house` results fetched with 4.0.0, which may hold the
  other chamber's plan (#1480).
- `place_history` and longitudinal boundary normalization now raise `ValueError`
  when CT county-equivalent, tract, block-group, or block GEOIDs cross the 2022
  planning-region recode, including normalization to a target across 2022.
  The error names the required CT 2020->2022 crosswalk. In 4.0.0 these queries
  returned a result, reporting unchanged lineage or merging incompatible GEOIDs
  silently. Normalization checks only those levels, so CT SLDU/SLDL frames,
  whose 5-digit GEOIDs collide with the county codes, pass unchanged. A
  nationwide frame at an affected level that contains any CT row raises for
  the whole request. **Migration:** keep CT county, tract, block-group and
  block queries on one side of 2022, or drop CT rows (state FIPS `09`) from
  nationwide frames that cross 2022 and handle them separately until the CT
  2020->2022 crosswalk is supported; that work is tracked in #1795 (#1437).
- `SocialMediaReportGenerator.create_social_media_report` raises
  `SocialMediaError` naming the platform, the failed operation and the error
  type when a connector's account info, insights or posts call fails. In 4.0.0
  it logged a warning and built the PDF from empty data. The connector's error
  text is not included, and the connector error is neither chained as the
  cause nor reachable from the raised error's context (`__cause__` and
  `__context__` are both `None`), because it can carry access tokens in
  request URLs or headers. **Migration:** catch `SocialMediaError`
  around `create_social_media_report`, or drop the failing connector from
  `connectors` and regenerate, if a partial report is acceptable (#1469).
- Social media reports show an unavailable count as `unavailable` (metrics,
  comparison table, insights) or `None` (chart and daily-series data) instead
  of `0`. This covers a missing `followers_count` or `following_count` and a
  missing `like_count` column. Totals sum only known values and are
  `unavailable` when none is known; the largest-audience insight ranks known
  audiences only; average likes use known counts only. Known zeros stay `0`.
  Post metrics describe the analyzed sample: `create_social_media_report`
  takes a keyword-only `posts_limit` (default 50, the 4.0.0 fixed limit). The
  posts metric keys, the comparison table's posts header and the executive
  summary now say "analyzed" and name the limit; the likes chart title, the
  top-posts table titles and the average-likes and top-post insights now say
  "analyzed" without naming it. **Migration:** treat `None` and
  `unavailable` as unknown rather than zero; if a zero is required, have the
  connector return an explicit `0`. Code that reads the private report
  builders' metric keys or titles must use the new labels (#1469).
- Bivariate choropleths in `siege_utilities.geo.choropleth` with tied values
  use the actual quantile grid and preserve the palette's low and high colors.
  Crosstab dimensions and legend ticks match the retained breaks.
  `verify_bivariate_classification` reports a reduced class count as an
  error, and also a variable with fewer populated classes than requested
  (for example, 2 units classified into 3 classes). Rendering raises a clear
  `ValueError` if ties leave fewer than two bins on an axis, unless one class
  was requested, and `create_bivariate_crosstab` raises `ValueError` for a
  variable with zero classes (all values identical or missing). In 4.0.0 these functions classified with
  `qcut(..., duplicates="drop")` and labelled the legend with one tick per
  requested class boundary but one label per retained break. When ties
  collapsed a quantile boundary, `create_bivariate_choropleth` and
  `create_bivariate_analysis` raised matplotlib's `ValueError` that the number
  of tick locations does not match the number of labels, and
  `create_bivariate_crosstab` raised `ValueError` (`Length mismatch`, or a
  pandas error for a constant variable); 5.0.0 renders and tabulates the
  actual grid. Ties that left every boundary distinct rendered in 4.0.0 and
  still do. This 4.0.0 behaviour is derived from source (v4.0.0
  `choropleth.py` lines 220-228, 505-512 and 856, with matplotlib 3.7.5 or
  later), not executed. **Migration:** `verify_bivariate_classification` now
  returns `valid: False` for a reduced or unpopulated class count where 4.0.0
  returned `valid: True`; treat those results as errors. Callers that caught
  the 4.0.0 matplotlib error on such data now get a figure (#1462). To render a
  single-class grid, pass both `n_classes=1` **and** a `color_scheme` of
  exactly one color -- the palette resolver needs `n_classes * n_classes`
  colors, so the default nine-color scheme cannot satisfy a one-class grid:
  `create_bivariate_choropleth(gdf, 'a', 'b', n_classes=1, color_scheme=['#3b4994'])`.
  Note that `nunique()` is only a coarse precheck, not a guarantee of retained
  quantile bins: a variable with two distinct values (for example `[0] * 9 +
  [1]`) can still collapse to a single bin when three classes were requested,
  so a renderable reduced grid is not the same as passing strict
  `verify_bivariate_classification` (#1888).
- `generate_pdf_report` now raises `ValueError` for a section `type` outside
  the supported set (`text`, `executive_summary`, `methodology`,
  `data_summary`, `appendix`, `insights`, `recommendations`, `title_page`,
  `table_of_contents`, `appendix_header`, `table`, `chart`, `charts`, `map`,
  `maps`), and for non-string content in the
  `text`/`executive_summary`/`methodology`/`data_summary`/`appendix` sections.
  It also raises `ValueError` for these shapes: `insights` or `recommendations`
  content that is not a list of nonempty strings; `table` content that is not
  a mapping, whose data is not a list of rows or a DataFrame, or whose headers
  are not a list or tuple; chart content that is not a list, tuple or mapping,
  map content that is not a mapping (including a bare list), or a mapping
  whose `charts`/`maps` value is not a list, tuple or `None`; a `title_page` section
  with content, non-string fields or no title; a `table_of_contents` section
  with content; an `appendix_header` section with content or without a
  title; and a chart or map description that is neither `None` nor a string.
  A chart or map section with no renderable image still renders, with a
  warning. `ContentPageTemplate` raises `ValueError` for table rows of
  differing lengths or with no columns, and for a non-positive paragraph font
  size or line spacing. `executive_summary`, `methodology`, `data_summary` and
  `appendix` text is now split into lines with `- `/`* ` bullet detection, as
  `text` already was; 4.0.0 rendered it as one paragraph. A report with a top-level `title` and no `title_page` section
  now gets a title page (#1485).
  **Migration:** callers that relied on a custom `add_section` type, a
  DataFrame `add_appendix`, or `None` text must change: put custom prose in a
  `text` section and tabular appendices in a `table` section through
  `add_table_section`. An explicit `title_page` section replaces the
  automatic title page, and a report with no `title` in its content or
  metadata gets none.
- `DatabaseConnection` no longer enforces a password-strength or length
  policy. Server connections still require a non-empty password, and stored
  passwords load as given. In 4.0.0 the model required at least 8
  characters, an uppercase letter, a lowercase letter and a digit, and
  rejected common passwords, on construction and on assignment
  (`validate_assignment=True`); such a password now loads without
  `ValidationError`. **Migration:** callers that relied on
  `DatabaseConnection` to enforce password strength must validate passwords
  themselves before constructing it (#1490).
- GEOID utilities accept uppercase alphanumeric SLD and congressional district
  codes, including undefined districts and Alaska senate letters; SLD codes
  may also contain hyphens, as in Vermont's lower-chamber `50F-3`. Numeric
  levels reject non-digit input; normalization converts integral floats and
  checks state FIPS prefixes, preventing extra zero-padding from creating
  state `00`. Float columns with missing values now retain valid join keys.
  `normalize_geoid` and the column helpers return lowercase SLD and CD
  district letters in canonical uppercase (`"0200a"` becomes `"0200A"`);
  strict `validate_geoid` and `GEOIDValidator` require the uppercase form,
  while `validate_geoid(..., strict=False)` accepts any value that
  `normalize_geoid` accepts. `slug_to_geoid` returns CD and SLD district codes
  in canonical uppercase and keeps hyphens inside an SLD code, so districts
  such as `06ZZZ` and `50F-3` round trip through `geoid_to_slug`.
  `can_normalize_geoid` now reports whether `normalize_geoid` succeeds, so for
  VTD levels it follows the existing padding-only VTD normalization and
  accepts non-digit values it previously rejected; VTD normalization and VTD
  validation are unchanged. In 4.0.0 `normalize_geoid` only zero-padded:
  `normalize_geoid("CA037", "county")` returned `"CA037"`,
  `normalize_geoid("1001020100", "block_group")` returned `"001001020100"`
  (state `00`), `normalize_geoid("0200a", "sldu")` returned `"0200a"`, and
  `slug_to_geoid("ca-cd-zz")` returned `"06zz"`. **Migration:**
  `normalize_geoid` and the column helpers now raise `ValueError` for
  non-digit values at numeric levels and for values whose padding would
  invent state `00`; clean or drop such numeric-level GEOIDs first. A value
  missing only one leading zero, such as `"6037"` for a county, is still
  padded. Valid SLD and CD district codes, including hyphenated SLD codes,
  need no change. Compare or join normalized and `slug_to_geoid` district
  output against uppercase codes. Code that used
  `can_normalize_geoid(..., "vtd")` to reject non-digit VTDs must check
  `str.isdigit()` itself (#1486).

- CRM transport and server-error retries are limited to GET, PUT and DELETE.
  POST and PATCH requests are sent once, avoiding duplicate creates after a
  lost response; in v4.0.0 they were retried. HTTP 429 responses wait for
  `Retry-After` (seconds or HTTP date), falling back to the configured
  backoff; only idempotent methods retry. Every wait is capped by the new
  `max_retry_wait=900.0` setting: over-cap and non-finite hints raise
  `ConnectorRateLimitError` with `retry_after` and do not sleep, fallback waits
  are bounded, and wait settings must be finite and nonnegative. Auth and
  rate-limit errors stop batch upserts, and failed HubSpot token validation
  leaves the connector disconnected. Dynamics batch upserts inspect inner
  responses, report missing responses as failures, and mark every record in a
  rolled-back changeset as failed (#1417). **Migration:** a POST or PATCH that
  fails in transport now raises after one attempt; retry it yourself only after
  checking whether the record was created. Code that relied on long
  `Retry-After` sleeps must catch `ConnectorRateLimitError` and reschedule from
  `retry_after`, or pass a larger `max_retry_wait`. v3.23.0 had no connector
  implementations.
- Zoho canonical contacts and opportunities take account and owner
  relationships from the lookup ID (`Account_Name_id`, `Owner_id`, or the raw
  lookup's `id`) instead of display names or missing IDs; in v4.0.0 `owner_id`
  could hold the owner's display name and a flattened account lookup gave no
  `account_id`. `CRMOpportunity` probability uses a documented 0-100
  percentage scale: HubSpot's 0-1 fraction is multiplied by 100 in decimal
  arithmetic, so `0.29` becomes exactly `29.0`, while
  Salesforce, Zoho and Dynamics keep their percentage values. Dynamics requests
  formatted-value annotations on every page and uses the industry label when
  present; without a label, industry remains the option-set code as a string
  (#1426). **Migration:** code that read Zoho `owner_id` as a name must look
  the owner up by ID; code that multiplied HubSpot `probability` by 100 must
  stop; code that matched Dynamics `industry` option-set codes must match
  labels when one is returned. v3.23.0 had no implementations of these
  connectors.
- `DynamicsConnector.create_record()` returns the new record ID from the
  `OData-EntityId` header on a 204 response; in v4.0.0 it returned an empty
  string. Representation responses keep the edit-link and primary-key
  fallbacks, with the correct keys for all standard entities, including
  `opportunityid` and activity `activityid`. A response without a record ID
  raises `ConnectorError` instead of returning an empty string (#1427).
  **Migration:** code that tested the result for `""` must catch
  `ConnectorError` instead.
- HubSpot, Zoho and Dynamics return zero rows without a data request for
  `limit=0`; in v4.0.0 `limit=0` fetched every record. `None` remains
  unlimited. Zoho COQL stops at the requested count, and record listing uses
  continuation tokens past 2,000 rows. Dynamics FetchXML follows paging
  cookies and raises on missing, invalid or repeated cookies when more rows
  remain. HubSpot search raises a clear error before paging beyond its
  10,000-result cap (#1429). **Migration:** pass `limit=None`, not `0`, for no
  limit; narrow HubSpot search filters or use unfiltered listing for more than
  10,000 results. v3.23.0 had no connector implementations.
- Salesforce, HubSpot, Zoho and Dynamics `to_crm_*` helpers map missing
  numeric, date and string values (`None`, NaN, NaT and `pd.NA`) to `None`
  before conversion. Missing required account and opportunity names become an
  empty string, so unnamed records stay in the result instead of aborting the
  whole list. Valid values and zeros are preserved (#1425). **Migration:** to
  drop unnamed accounts or opportunities, filter on `name == ""`. v3.23.0 had
  no implementations of these connectors.
- Salesforce, HubSpot and Zoho authorization URLs percent-encode OAuth
  parameters, preserving redirect URI queries and state values containing
  reserved characters. HubSpot scope separators use `%20` (#1431); in v4.0.0
  parameters were joined without encoding. **Migration:** pass redirect URIs,
  scopes and state as plain values; do not encode them before calling
  `get_authorization_url()`, or they will be encoded twice. v3.23.0 had no
  connector implementations.
- Salesforce, HubSpot, Zoho and Dynamics renew credentials once after HTTP 401
  and replay the rejected request once when renewal is available, including
  Dynamics public batch upserts and Salesforce CSV uploads and result
  downloads. Persistent authentication failures raise `ConnectorAuthError`;
  result-download errors and incomplete result IDs cannot become successful
  upsert results. Transport and server-error retry limits remain in place.
  Known token lifetimes use timezone-aware UTC with a 60-second refresh
  margin. Salesforce does not report an access-token lifetime, so its expiry
  stays unknown and renewal happens on 401; v4.0.0 assumed two hours from
  issue. Dynamics renewal clears cached client-credential tokens before
  acquiring a replacement (#1436). **Migration:** remove caller-side
  re-authentication around HTTP 401, which the connector now handles once per
  request. Salesforce `is_connected()` no longer turns False two hours after
  issue; it stays True until a request is rejected, so code that polled it to
  decide when to re-authenticate must instead handle `ConnectorAuthError`.
  v3.23.0 had no connector implementations.
- Exceptions leaving a public CRM connector method are rebuilt with a
  sanitized message: the same exception type where it can be built from one
  message, otherwise `ConnectorError` whose text is `"<original type>:
  <sanitized message>"` and whose `original_type` names the original class
  (for example pydantic `ValidationError` or `json.JSONDecodeError`). Only the
  validated `status_code`, `status` and `retry_after` attributes are carried
  over; all other attributes of the original exception are dropped. The
  original is never chained as the cause and is not shown in tracebacks (#1846).
  **Migration:** code that caught `pydantic.ValidationError`,
  `json.JSONDecodeError`, `UnicodeDecodeError`, or their base `ValueError`, from
  a connector method must catch `ConnectorError` and check `original_type`. Read
  the field or position from the message text instead of exception attributes;
  when a configured credential is shorter than eight characters or cannot be
  collected, the text is only the type name.
- DuckDB `query` binds `parameters` (or `params`) and rejects unknown keywords
  and parameterized multi-statement SQL before execution; in v4.0.0 keywords
  other than `table` and `df` were silently ignored. WKB materialization
  retains per-column CRS in pandas attrs, including empty results; unknown CRS
  remains `None`. DuckDB `read_spatial` preserves file CRS and coordinates by
  default and reprojects only when a target is requested, rejecting
  reprojection when the source CRS is unknown; in v4.0.0 it returned EPSG:4326
  by default (#1412). **Migration:** pass only `parameters`/`params` (plus
  `table`/`df`) to `query` and run parameterized statements one at a time;
  pass `crs="EPSG:4326"` to DuckDB `read_spatial` to keep the previous output
  CRS.
- Pandas, DuckDB and PostGIS `to_geodataframe` preserve an existing
  GeoDataFrame's CRS when no target is supplied; in v4.0.0 they reprojected to
  EPSG:4326. Base nearest, apportion and dissolve retain projected inputs;
  their new `crs` argument reprojects on request. Nearest distances and
  apportion area shares use projected units, and geographic, unknown or
  mismatched measurement CRSes raise `ValueError` in apportion on every engine
  and in nearest on the Pandas, DuckDB and PostGIS engines; v4.0.0 imposed no
  CRS requirement and measured in the EPSG:4326 frame that `to_geodataframe`
  returned (on Spark, the stored coordinates labelled EPSG:4326), so a v4.0.0
  call with geographic input now raises. `SparkEngine.nearest` keeps its
  v4.0.0 CRS handling: it measures in the stored coordinates' units with no
  CRS check, and its new `crs` keyword raises `NotImplementedError`. (Its
  ranking, result columns and error behaviour did change in 5.0.0 -- see the
  #1463 entry above.) Plain geometry with
  no CRS metadata is read in the default CRS (EPSG:4326 unless changed with
  `set_default_crs`) on the Pandas, DuckDB and PostGIS engines: WKT text,
  Shapely objects such as `load_points` output, and all-null columns.
  In nearest, apportion and dissolve a requested `crs` reprojects it rather
  than relabelling lon/lat values, while `to_geodataframe(crs=...)` labels it
  with that CRS (#1497, #1852). DuckDB `buffer` with `crs` likewise treats
  plain Shapely geometry as the default CRS and reprojects the result.
  DuckDB WKB bytes and hex WKB without CRS metadata have an unknown CRS,
  which `crs` declares. On `SparkEngine`,
  which stores no source CRS, `crs` on `apportion` and `dissolve` declares the
  CRS the stored coordinates are already in and does not reproject, matching
  `SparkEngine.to_geodataframe`. Reproject through
  `read_spatial(crs=<projected>)`, or `to_geodataframe(crs=<actual CRS>)` then
  `to_crs` and the Pandas engine; `to_pandas` returns plain WKT text, which has
  no `to_crs`.
  **Migration:** pass `crs="EPSG:4326"` to
  `to_geodataframe` for the previous output CRS; give nearest and apportion
  inputs in one projected CRS, or pass a projected `crs=`, and read distances
  in that CRS's units. In nearest, apportion and dissolve, `crs=` transforms
  only inputs whose CRS is known (including plain WKT and plain Shapely
  geometry, both read in the default CRS); on `SparkEngine` frames and
  no-CRS geometry (including DuckDB
  WKB without CRS metadata) it declares the CRS the stored coordinates are
  already in and does not reproject, so never declare lon/lat degrees as
  projected. A call without `crs` on Spark frames, plain WKT or plain Shapely
  geometry, which v4.0.0 ran on the stored coordinates, now raises under the
  EPSG:4326 default. For plain lon/lat WKT or Shapely geometry on the Pandas,
  DuckDB and PostGIS engines, pass a projected `crs` to reproject it. For
  Spark frames, reproject upstream (for example
  `read_spatial(crs=<projected>)`), or pass the projected CRS the stored
  coordinates are truly in. A configured projected default (for
  example `set_default_crs("EPSG:5070")`) runs without `crs`.
- Spark spatial joins and boundary assignments keep one left geometry and
  suffix shared attributes with `_left`/`_right`, matching the join invariant
  and nearest contract; in v4.0.0 the join returned every left and right
  column (`l.*, r.*`), including both geometries and duplicate names.
  Multi-layer assignment prefixes polygon attributes before joining, preserves
  point names, drops the generated right index, and keeps Spark frames native
  between layers without collecting to the driver (#1479). On Spark, because
  the result keeps only the left geometry, `spatial_join` and
  `assign_boundaries` accept
  `how="inner"` or `how="left"` only; `right`, `outer` and `full` raise
  `ValueError` before any temp view is registered, where v4.0.0 ran them
  (#1852). **Migration:** read shared attributes by their `_left`/`_right`
  names; select a right-side geometry under another name before joining if you
  need it; for a right join, swap the inputs, use `how="left"` and reverse a
  directional predicate (`within` and `contains` swap; `intersects`,
  `touches`, `crosses` and `overlaps` are symmetric). For `assign_boundaries`
  with `how="right"`, call `spatial_join(polygons, points, how="left",
  predicate="contains")`.
- On the Pandas, DuckDB and PostGIS engines, `multi_assign` prefixes each
  layer's attributes before joining, resets the layer's index, keeps the
  layer's active geometry column under its own name and drops the generated
  right index. It converts a non-GeoDataFrame layer with `to_geodataframe`.
  A layer of WKT text, Shapely objects or all-null values without CRS
  metadata keeps the default CRS that conversion gives it, as a direct
  `spatial_join` would, unless the points have a different known CRS; then
  the layer joins with an unknown CRS, so there is no false mismatch, and
  geopandas warns about the CRS difference as v4.0.0 did. A DuckDB layer of
  WKB without CRS metadata stays unknown, so geopandas warns even for
  default-CRS points, where v4.0.0 labelled it EPSG:4326 and was silent. On
  Pandas, a non-GeoDataFrame layer and a layer whose active geometry is not
  named `geometry` now join, where v4.0.0 failed. A prefixed layer column
  that collides with a point column, for example when `multi_assign` runs
  again with the same layer name, raises `ValueError`; v4.0.0 silently
  produced duplicate column labels. PostGIS `multi_assign` now returns a
  GeoDataFrame, where v4.0.0 returned a plain DataFrame (#1852).
  **Migration:** v4.0.0's `{layer}_index_right` column is no longer
  returned. A column that both the points and the first layer sharing it
  have, which v4.0.0 returned as `{layer}_{col}_left` and
  `{layer}_{col}_right` (later layers already used `{layer}_{col}`), is now
  `{col}` (the points' value) and `{layer}_{col}` (the layer's value).
- `DuckDBEngine.join` resolves a coalesced geometry join key by source (the
  left frame's CRS for inner and left joins, the right frame's for a right
  join), rejects two conflicting known CRSes before the merge in every join
  mode with a `ValueError` naming both, and rejects a known-vs-unknown key CRS
  for outer joins. The rule applies to GeoDataFrame inputs as well as raw-WKB
  frames, resolving each key from the live GeoSeries CRS. None/None stays None
  and non-key geometry keeps its own CRS under its suffix. CRS is compared
  semantically (EPSG/WKT/PROJJSON/proj4 canonicalized). Previously mixed CRS
  was accepted, a GeoDataFrame join bypassed the rule, and the result was
  mislabelled EPSG:4326 (#1852). **Migration:** reproject both inputs to one
  CRS before joining on a geometry key.
- Batch geocoding joins responses to inputs by a library-assigned unique ID
  through `CompositeBatchGeocoder`, `CensusBatchGeocoder` and the Census CSV
  submission (`geocode_batch` / `geocode_batch_chunked`), never by position or
  by caller ID. Caller `input_id` values, including duplicates and blanks, are
  restored on the returned results. Reordered or dropped response rows can no
  longer move coordinates to another address. `CensusBatchGeocoder.geocode`
  handles failures per chunk: successful chunks are kept, and failed or missing
  rows now have `match_quality == MatchQuality.ERROR` (`"error"`, new) with a
  diagnostic in `errors`, where v4.0.0 reported them as `no_match` or lost
  every chunk. `GeocodingResult.matched` is false for both `error` and
  `no_match`. Composite fallback keeps every backend's errors in `errors` when
  another backend's non-error result is kept, including an error row a backend
  returns without a message. Low-level Census parsing marks a missing row
  `match_type="Error"` and raises `CensusGeocodeError` for a non-list response,
  a non-dict row, or an unknown or duplicate response ID; `chunk_size <= 0`
  raises `ValueError`. `geocode_batch_chunked` still raises on request failure.
  When no composite backend is available, `results` holds one `error` row per
  input (caller ID, order and duplicates kept, no coordinates) and `errors`
  holds the "No available geocoding backends" summary followed by one entry
  per input naming its caller ID; v4.0.0 returned no rows and only the
  summary. Composite per-row diagnostics for missing or duplicate backend rows
  name the caller ID, not the internal batch ID (#1410). **Migration:** add
  `"error"` to any exhaustive `match_quality` mapping; treat
  `matched == False` as "no coordinates" and inspect `match_quality` to tell
  errors from genuine no-match; custom `BatchGeocoder` backends and Census
  `addressbatch` stand-ins must echo the `input_id` they were given (rows with
  unknown or duplicate IDs are rejected); read per-row status separately from
  the attempt history in `errors`; code that counted `errors` (for example
  expecting exactly one entry when no backend is available) must expect the
  summary plus one entry per input. The #1667 notebook test's `addressbatch`
  stub now echoes the submitted IDs, and the #654 test
  `test_all_unavailable_returns_error` now expects the per-input entry, for
  these reasons.
- `ConversionRate` is replaced by `StageRatio` (the `siege_utilities.analytics`
  export is renamed), `PipelineReport.conversions` by
  `PipelineReport.stage_ratios`, and `ConversionRate.rate` by
  `StageRatio.ratio`. The value is next-stage count / current-stage count of
  independent snapshots, not a cohort conversion rate: it may exceed 1.0 and
  is `None` when the earlier stage is empty (v4.0.0 returned 0.0) (#1422).
  **Migration:** import `StageRatio`; read `report.stage_ratios[i].ratio`;
  handle `None`.
- `PipelineAnalyzer(aging_threshold=...)` is now an absolute number of days,
  default `30.0`, instead of a multiplier of the stage's average age (default
  `2.0`); non-finite or non-positive values raise `ValueError`. Items older
  than the limit are flagged even in stages with one or two timed items
  (#1422). **Migration:** callers relying on the old default 2.0× stage-average
  multiplier must pass `aging_threshold` explicitly, in days; a v4.0.0 call
  such as `aging_threshold=2` now means two days. The #1444 test
  `test_pipeline_aware_timestamps_are_normalized_to_utc` now passes
  `aging_threshold=14.0` for this reason.
- `ForecastAnalyzer.analyze` reports `grade="Insufficient data"`,
  `bias_direction="insufficient-data"` and `None` MAPE/bias for groups with
  missing (`None`) or non-finite inputs, where v4.0.0 returned a Poor/neutral
  result for NaN or raised `TypeError` for `None`; such periods are left out of
  trend fitting, as are periods whose MAPE or bias overflows to a non-finite
  value. Trends sort period labels lexicographically and fit OLS across the
  reported two-decimal period MAPEs exactly, as equally spaced periods. A
  reported change of exactly 1.00 percentage point is stable; direction uses
  the fitted change with an inclusive one-percentage-point stable band,
  instead of comparing the first and last periods in input order (#1422).
  **Migration:** handle the insufficient-data grade and `None` metrics; use
  sortable period labels (for example `2026-01`, not `Jan 2026`).
- `HealthScorer.score`/`score_batch` and `RiskAnalyzer.assess`/`assess_batch`
  assign tiers (and risk interventions) from the reported two-decimal
  composite score, so 69.999 reported as 70.0 gets the 70.0 tier (#1422).
  **Migration:** none for callers that read `tier`; boundary results can
  differ from v4.0.0.
- `ComparativeAnalyzer.__init__` rejects negative, non-finite and zero-sum
  weights with `ValueError` and normalizes valid weights before `compare` runs,
  so scaled weights give the same totals (#1422). **Migration:** pass
  non-negative finite weights; totals computed from unnormalized v4.0.0
  weights change.
- `analyze_price_sensitivity` raises `ValueError` naming the zero-based
  response index when a respondent's answers violate
  `too_cheap <= cheap <= expensive <= too_expensive` (ties allowed), instead
  of building curves from inconsistent answers (#1422). **Migration:** clean or
  drop inconsistent survey responses before calling.

- `CensusDataSource.fetch_geographic_boundaries` (and the module-level
  wrapper) no longer substitutes the nearest published TIGER vintage. A
  request for an unpublished year now returns `success=False`,
  `error_code="VINTAGE_NOT_PUBLISHED"`, `error_stage="discovery"`, with
  `context['served_year']` naming the vintage that would have been used.
  The legacy `get_geographic_boundaries` therefore returns `None` for such a
  year. A year with no TIGER directory at all (for example 2006, 2007 or a
  future year) still fails earlier, with `error_code="INVALID_PARAMETERS"` at
  `error_stage="input_validation"`, as in 4.0.0. **Migration:** callers that
  can request a vintage Census has not published for that layer must handle
  both codes. Treat `VINTAGE_NOT_PUBLISHED` and `INVALID_PARAMETERS` as "not
  published" and skip or retry later, or pass `allow_nearest_year=True` and
  key the rows by `result.context['served_year']` (or the frame's
  `census_year` column), never by the requested year. Do not write one
  vintage's data under another vintage's year (#1482).
- A `state_fips` request for a national-only layer that has no state FIPS
  column (`cbsa`, `csa`, `metdiv`, `micro`, `necta`, `nectadiv`, `cnecta`,
  `aiannh` and similar) now fails with `STATE_FILTER_UNAVAILABLE`
  (`error_stage="configuration"`) instead of returning the whole national
  file. **Migration:** request these layers without `state_fips` and
  intersect spatially if a state subset is needed. This includes
  `populate_boundaries --type cbsa --state ...`. `county_fips` now filters
  and must be a 3-digit code with `state_fips`; a layer without a `countyfp`
  column fails with `COUNTY_FILTER_UNAVAILABLE` (#1482).
- `address_features`, `linear_water`, `area_water`, `roads` and `edges` are
  removed from `BOUNDARY_TYPE_CATALOG`, and `construct_download_url` raises
  `BoundaryConfigurationError` for them. Census publishes these only per
  county, so every URL the builder produced for them 404'd. **Migration:**
  download the per-county files directly
  (`tl_{year}_{state}{county}_linearwater.zip`, `areawater`, `roads`,
  `edges`, `addrfeat`) until county-level support lands. `anrc` with a
  `state_fips` other than `02`, and `concity` without `state_fips`, now raise
  `BoundaryConfigurationError`. `rails` with `state_fips` now fails with
  `STATE_FILTER_UNAVAILABLE` (the national file has no state column) instead
  of building a per-state URL that 404'd (#1464).
- `populate_demographics --variables all` stores every variable group. A
  group whose snapshot already exists is merged into it instead of being
  skipped, so income, education, housing and the other groups are no longer
  silently dropped after `total_population`. The Census API's `NAME` label is
  no longer stored in `DemographicSnapshot.values`. Census sentinels
  (`-666666666`, `-999999999` and other negatives), non-numeric values and
  out-of-range values become NULL in `total_population`,
  `median_household_income` and `median_age` instead of raising
  `IntegrityError` and rolling back the group load; the raw value stays in
  `values` (#1550).
- Bulk loaders now set the fields `save()` derives. Census boundaries get
  `feature_id`, `boundary_id` and `source`; NCES locale boundaries, school
  locations and timezones get `feature_id`/`source`; `DemographicSnapshot`
  rows get `total_population`, `median_household_income` and `median_age`.
  This repairs `classify_urbanicity`, `by_population()` and weighted rollups
  after `populate_demographics`. Each model exposes `prepare_for_bulk()`,
  which `save()` also calls, and `schemas_to_orm` returns prepared instances.
  Loaders that insert with `ignore_conflicts=True` now report the rows
  actually inserted. New `backfill_derived_fields` command repairs rows
  loaded before this fix (#1539).
- `SnowflakeConnector` auto-create (`upload_dataframe(...,
  auto_create_table=True)`) chooses column types with `pandas.api.types`
  predicates instead of matching the dtype name (#1484):
  - Nullable `Int64`/`UInt8`-style integers now get `NUMBER(38,0)`, and
    nullable `Float64` gets `FLOAT`; v4.0.0 created `VARCHAR`.
  - Timezone-aware datetimes (pandas `DatetimeTZDtype`) now get
    `TIMESTAMP_TZ`; v4.0.0 created `TIMESTAMP_NTZ`.
  - Categoricals take the type of their categories, so integer, float or
    datetime categories are no longer `VARCHAR`.
  - Interval dtypes now get `VARCHAR`; v4.0.0 created `NUMBER(38,0)`.
  - NumPy integer, float, bool and naive `datetime64` columns, nullable
    `boolean`, strings, objects, string categories, periods and timedeltas
    keep their v4.0.0 types. Arrow-backed timestamp dtypes (for example from
    `convert_dtypes(dtype_backend="pyarrow")`) are not recognised and stay
    `VARCHAR`, as in v4.0.0; no native Arrow loading or round-trip is claimed.
  - Because the mapping is by `pandas.api.types` predicate, pyarrow-backed
    **scalar** numeric/boolean dtypes are recognised like their NumPy
    counterparts: `double[pyarrow]` → `FLOAT` and `bool[pyarrow]` → `BOOLEAN`,
    where v4.0.0's dtype-name match gave `VARCHAR` (the names contain neither
    "int" nor "float"); `int64[pyarrow]` stays `NUMBER(38,0)`. Parametrized or
    nested pyarrow dtypes (timestamp, list, decimal, string) still fall back to
    `VARCHAR` — notably a list-of-`int64` pyarrow column now maps to `VARCHAR`,
    where v4.0.0's name match (the name contains "int") gave `NUMBER(38,0)`
    (#1907, verified on pandas 2.3.3 + pyarrow 27.0.0).

  Existing tables are not altered. Logical-type loading in `write_pandas`
  and restoring the session database/schema after a per-call override are
  not part of this change (#1484 remaining items; the latter rides with
  #1421). **Migration:** tables auto-created from such frames now have
  numeric or `TIMESTAMP_TZ` columns where v4.0.0 created `VARCHAR` or
  `TIMESTAMP_NTZ`. Drop casts that compensated for `VARCHAR`. To keep the
  v4.0.0 column types, create the table yourself and pass
  `auto_create_table=False`.
- A redistricting assignment in the queried state whose span is inverted
  (`from_date` after `to_date`) now raises `ValueError` from the redistricting
  provider, `RedistrictingOverlay.fetch` and `active_at`; 4.0.0 raised no
  error for such rows. Assignments in other states are filtered out before
  this check. **Migration:** close or correct inverted rows at the data
  source, or catch `ValueError` around state-scoped redistricting queries
  (#1466).
- This qualifies the entry above: the inverted-span check reaches callers in
  three different ways. Only
  `DictRedistrictingDataProvider.get_district_assignments` and
  `RedistrictingOverlayResult.active_at` perform it;
  `RedistrictingOverlay.fetch` raises only when its provider does. The Dict
  provider checks spans before applying the year range, so a row outside the
  queried years can still raise; it skips rows for other states first only
  when `state_fips` is passed, and without it checks every stored row.
  `active_at` checks every assignment in the result, whatever its state or
  dates. `place_history` does not raise when the overlay's
  provider does: it records the failure in `result.errors` ("Overlay
  '<name>' failed: ...") and leaves that overlay out of `result.overlays`.
  **Migration:** with `place_history`, check `result.errors` for a failed
  redistricting overlay; around direct provider calls, `fetch` and
  `active_at`, catch `ValueError` (#1466).
- `SeatsOverlayResult.current_districts` keeps every row of the chosen
  start-year group: two same-office seats starting in the same year, one
  finite and one ongoing, are both returned (4.0.0 returned only the finite
  one), so split districts are retained. Among the seats covering the shared
  reference year, the newest start-year group that contains an ongoing seat
  wins, so an older ongoing seat is kept over a newer finite one.
  **Migration:** treat `current_districts` as a list of one or more rows per
  office, and do not assume the newest finite seat is the current one
  (#1466).
- Redistricting `to_date` is now exclusive.
  `RedistrictingOverlayResult.active_at` no longer returns an assignment on
  its `to_date`, and
  `DictRedistrictingDataProvider.get_district_assignments` no longer returns
  an assignment whose `to_date` is January 1 of the earliest queried year.
  4.0.0 treated `to_date` as the last active day. Data stored with an
  inclusive last day, such as a plan ending December 31 followed by one
  starting January 1, now has no active plan on December 31, and no error is
  raised. A one-day assignment stored with `from_date` equal to `to_date` is
  now an empty span, which `active_at` and the Dict provider skip.
  **Migration:** store the day after the last effective day as `to_date`
  (#1466).
- The state filters in `DictElectionDataProvider` and
  `DictRedistrictingDataProvider` now map a recognised two-digit FIPS
  `state_fips` to its abbreviation before comparing it, case-insensitively,
  with each row's `state`; the row value is not mapped. 4.0.0 compared the
  two values case-insensitively without mapping, so a row whose `state` held
  a FIPS code matched the same code in `state_fips`. Such rows no longer
  match a recognised FIPS query, and no error is raised. **Migration:** store
  `state` as the two-letter state abbreviation (#1466).
- A reversed year range (`from_year` after `to_year`) now covers the same
  years as the ordered range in `DictElectionDataProvider` and
  `DictRedistrictingDataProvider`. For a reversed range, 4.0.0 returned no
  election results, and only the redistricting assignments that began by
  the end of the earlier year and lasted at least to the start of the later
  year. **Migration:** if code relied on an empty or partial result for a
  reversed range, check the order before querying (#1466).
- `SeatsOverlayResult.current_districts` now selects within each office at a
  shared reference year: the latest end year across all rows, counting an
  ongoing row by its start year. 4.0.0 kept only rows whose end year (or
  start year, for an ongoing row) equalled that latest year, so it dropped
  any office whose latest year was earlier, including an office served only
  by an ongoing seat that started earlier. Now every office with a row
  covering the reference year contributes its chosen start-year group, and
  only that group: where 4.0.0 returned two overlapping periods of one office
  because both ended (or, if ongoing, started) in that year, one group is
  returned now. Rows come back grouped by office in first-seen order instead
  of input order. A row whose `from_year` is after its `to_year` is never
  returned (4.0.0 returned it when its `to_year` was the latest year), but
  its `to_year` still sets the reference year, so it can leave its own and
  other offices with no current district. An ongoing row with no
  `from_year` is treated as starting before every known year: it always
  covers the reference year, and unless another ongoing row of the same
  office has a known `from_year`, its group is chosen over that office's
  finite rows. 4.0.0 dropped such a row unless no row in the result had a
  known end or start year. **Migration:** expect rows for more offices, do
  not rely on row order across offices, read `assignments` to see every
  period of an office with overlapping periods, correct inverted seat rows
  at the data source, and set `from_year` on ongoing seat rows (#1466).
- DuckDB and PostGIS `spatial_join`, along with `point_in_polygon`,
  `assign_boundaries`, `intersect_boundaries`, and `multi_assign`, now raise
  `ValueError` on mismatched known CRS like PandasEngine. The check reads
  the CRS of the inputs as passed: a frame without CRS metadata, such as a
  pandas frame of WKT or a DuckDB query result, counts as unknown CRS and
  joins as before. A CRS recorded per geometry column in a DuckDB frame's
  pandas attrs is not read by the check, so such a frame also counts as
  unknown. On the Pandas, DuckDB and PostGIS engines, `multi_assign` checks
  every boundary layer against points with a known CRS; points without CRS
  metadata stay unknown for every layer, and a layer without CRS metadata
  is not compared against points in another known CRS (#1898, #1852). On
  Spark, only `spatial_join` and the
  `point_in_polygon` and `intersect_boundaries` helpers that delegate to it
  run the check, and only when both frames carry an explicit `crs`
  attribute; Spark `assign_boundaries` and `multi_assign` do not check
  (#1896). Known CRS values are compared as coordinate reference systems
  through pyproj when it is installed, so `"EPSG:4326"` and `"epsg:4326"`
  match; without pyproj they are compared literally, with a warning when
  they differ. Matching and unknown CRS retain their existing behavior
  (#1619). **Migration:** inputs with mismatched known CRS used to join raw
  coordinates on DuckDB and PostGIS, and on Spark through the three checked
  methods, and now raise; reproject one input to match the other before
  calling them (for example `right.to_crs(left.crs)` for GeoDataFrames;
  after reprojecting a Spark frame, update or remove its `crs` attribute).
- Codification recency and demographic metrics return corrected values for
  the same input (#1492):
  - `compute_recency` and `AddressVintage.is_new_construction` measure new
    construction against the latest TIGER vintage (`TIGER_VINTAGES[-1]`)
    instead of the area's own newest first year or an address's last
    observation. An all-2010 area now reports `new_construction_pct` 0
    instead of 1.0, and an address seen only in 2010 is no longer new.
  - An even-count `median_vintage` is the lower central observed vintage, so
    it is always a real vintage year; v4.0.0 averaged the two, giving years
    such as 2011.
  - `compute_demographic_signature` keeps zero-population blocks for the
    housing rates, and divides `pct_housing_occupied` and
    `pct_housing_vacant` by the addresses in blocks with `housing_total > 0`,
    so group-quarters blocks no longer deflate them. `weighted_blocks` now
    counts every matched block, including zero-population ones. Population
    rates keep their nonzero-population denominator.
    When no matched block has any addresses, `weighted_blocks` and
    `total_block_population` still count those blocks and their population,
    and every rate is 0.0; 4.0.0 returned all defaults in that case.

  **Migration:** recompute any stored portraits or headline metrics.
  Expect lower `new_construction_pct` for established areas, observed-year
  medians, and higher housing occupancy where group-quarters blocks were
  present. Code that relied on `weighted_blocks` excluding zero-population
  blocks must filter those blocks itself.
  Do not treat `weighted_blocks > 0` as a sign that the rates have data.

### BREAKING

- `DemographicPopulationService.populate` (and `populate_demographics`,
  `populate_all_groups`) no longer skips an existing snapshot. Without
  `update_existing`/`--update` it merges in only the variables the snapshot
  lacks and counts it as `records_updated`; it counts `records_skipped` only
  when nothing new arrived. A group load that used to report `N skipped`
  now reports `N updated`. Variables a snapshot already holds are still
  overwritten only with `update_existing=True` (#1550).
- `DemographicSnapshot.total_population`, `median_household_income` and
  `median_age` are NULL when the source estimate is a negative Census
  sentinel or not numeric. Fractional estimates (for example rollup
  averages) are rounded to the nearest integer instead of truncated (#1550).
- Pandas geocode validation uses world ranges for geographic CRSs, retaining
  NAD83/EPSG:4269 coordinates on both sides of the antimeridian and in Guam,
  American Samoa and Saipan. A projected coordinate is valid when it
  inverse-projects into the CRS's published area of use (within 0.01 degrees,
  the precision of EPSG area-of-use bounds) and projects back to itself, so
  southern CONUS points and projection extrema in EPSG:5070, EPSG:5069 and
  EPSG:3413 are kept and points outside the area of use are invalid.
  Both filtering and validity marking reject the exact geographic `(0, 0)`
  failed-geocode sentinel while accepting single-zero coordinates and valid
  projected origins. If a projected CRS has no area of use or its
  transformation fails, a warning is logged and finite coordinates are
  accepted instead of being compared with degrees. Spark
  `validate_geocode_data` and `mark_valid_geocode_data` now reject the exact
  geographic `(0, 0)` sentinel, matching pandas; single-zero coordinates within
  world ranges remain valid. Which rows are kept or marked valid therefore
  differs from v4.0.0: rows at the `(0, 0)` sentinel are dropped or marked
  invalid, coordinates v4.0.0 wrongly dropped are kept, and projected
  coordinates outside the CRS area of use are invalid. **Migration:**
  re-check any count or join that depended on which geocodes passed
  validation; to retain sentinel or out-of-area rows for inspection, use the
  marking function instead of the filtering function (#1459).
- `records_created` from the demographic, rollup, timeseries, crosswalk,
  NCES and timezone loaders and `populate_pl_demographics` counts only rows
  inserted: rows dropped by `ON CONFLICT DO NOTHING` (concurrent loads,
  repeated keys in a source file) are no longer included, so counts can drop.
  `BoundaryManager.bulk_create_from_geodataframe` returns only the objects
  actually inserted. Crosswalk `CrosswalkDataset.record_count` follows the
  corrected count (#1539).
- The derivations moved from the `save()` overrides into `prepare_for_bulk()`
  on `TemporalGeographicFeature` subclasses and `DemographicSnapshot`.
  `save()` behaves as before. Subclasses that overrode `save()` to change a
  derivation should override `prepare_for_bulk()` and end with
  `return super().prepare_for_bulk()` so bulk paths see the change too (#1539).
- **Upgrade:** rows loaded before this release keep empty `feature_id`,
  `boundary_id` and `source`, NULL summary columns and `values["NAME"]`.
  Nothing repairs them automatically. Run
  `python manage.py backfill_derived_fields --dry-run --strip-name` to see
  the counts, then the same command without `--dry-run` (#1539, #1550).
- Facebook page insights now merge every metric's daily values by measured day.
  For `period=day`, `date` is a `YYYY-MM-DD` string: `end_time` normalized to
  UTC (an `end_time` without an offset is read as UTC, not host local time),
  minus one day. The frame always has the columns `date` plus the requested
  metrics in requested order; a requested metric absent from the response is a
  column of NaN, and an empty response, or one holding only metrics that were
  not requested, is a zero-row frame with those columns. Returned metrics that
  were not requested are dropped. Missing per-day values and metric/day pairs
  are NaN, not zero; a reported 0 stays 0. An insight without a metric name
  raises `ValueError`, even when it has no values. Each connector uses its own
  API session for page, ad, business, and account calls, preventing token
  sharing while preserving any existing SDK default API. Because the connector
  builds its own `FacebookAdsApi(FacebookSession(...))` and no longer calls
  `FacebookAdsApi.init`, it does not install itself as the SDK's process-wide
  default API and does not enable the SDK crash reporter; and an `app_secret`
  supplied without an `app_id` now signs requests with an appsecret proof (the
  proof is added whenever `app_secret` is set).
  Facebook ad insights now request daily rows (`time_increment=1`) and include
  `ad_id`, `ad_name`, `date_start`, and `date_stop`, including when callers
  supply custom fields; missing ad and business metrics are NaN instead of
  zero. `batch_retrieve_facebook_data` documents its accepted `data_types` as
  `ad_account`, `page`, and `business` and accepts `config_directory` to load
  the client profiles used by all three retrieval paths. **Migration:** parse
  page-insight `date` as a `YYYY-MM-DD` string for the UTC day before
  `end_time` (it was the raw `end_time` string in v4.0.0), and re-check any
  code that assumed the old date value; select page-insight columns by the
  metric names you requested, since unrequested metrics are no longer returned;
  handle `ValueError` for a response with an unnamed insight; treat NaN as "no
  value" and fill it explicitly if zero was intended; expect one row per day
  from ad insights and the added `ad_id`, `ad_name`, `date_start` and
  `date_stop` columns; and if you built SDK objects without `api=` and relied
  on the connector installing the default API, pass `connector.api` explicitly
  or call `FacebookAdsApi.init(...)` yourself (#1435).
- `CrosswalkPopulationService.populate` (and `populate_crosswalks`) now loads
  crosswalks: it calls `get_crosswalk(geography_level=...)` instead of the
  nonexistent `geography_type=` keyword, which raised `TypeError` on every
  call. Weights are read from the client's `area_weight` column and stored
  as-is, so a 0.6/0.4 split stays 0.6/0.4 and a real 0.0 stays 0.0. A frame
  with no weight column returns an error result, and a row with a missing or
  NaN weight is reported in `errors`; neither is defaulted to 1.0. Two or more
  sources mapping to one target at full weight are classified `MERGED`. Level
  names are canonicalised through `resolve_geographic_level`, so block-group
  crosswalks are requested and stored as `block_group`; `populate_crosswalks
  --type` accepts `block_group` and keeps `blockgroup` as an alias (#1613).
- `DemographicRollupService.rollup` no longer overwrites a target snapshot
  that already holds the variable, and reports writes to existing snapshots
  in the new `RollupResult.records_updated` instead of `records_skipped`.
  Crosswalk mode maps crosswalk targets up to `target_level` (truncating the
  GEOID) instead of writing tract GEOIDs as county snapshots, uses only
  crosswalk rows whose `target_type` is the source level, and applies the
  crosswalk weight once: `sum` adds `value·w`, `avg` is `Σvalue·w / Σw`, and
  `weighted_avg` is `Σvalue·pop·w / Σpop·w`. Level names share the
  `block_group` vocabulary with the crosswalk loader, so block-group
  crosswalks are found. `coverage_ratio` counts expected children from the
  source-level boundary table (latest vintage <= `year`), or the crosswalk
  sources in crosswalk mode, so missing children lower it; when no boundaries
  are loaded it logs a warning and falls back to existing snapshots (#1604).
- Seat uniqueness includes Senate class, so a state's two U.S. Senate seats
  can coexist with an empty district label. A partial unique constraint allows
  only one PRESIDENT seat, including when its state is NULL; creating a second
  PRESIDENT seat now raises `IntegrityError`. Django migration
  `0020_seat_uniqueness` replaces the old uniqueness constraint while preserving
  duplicate protection for seats without a Senate class (#1623).
  **Migration:** before applying `0020_seat_uniqueness`, reconcile duplicate
  PRESIDENT seats, including rows that reference them (deleting a seat
  cascades). If duplicates remain, the migration stops before changing any
  constraint and reports their count and lowest primary keys; it never deletes
  or merges rows. Set `senate_class` on both of a state's U.S. Senate seats so
  they can coexist; seats without a class still allow only one per office,
  state and district label. Reversing 0020 restores the old
  `(office, state, district_label)` key, so it fails while a state still has
  two Senate seats with the same district label.

### BREAKING

- `DemographicRollupService.rollup` has a new `overwrite: bool = False`
  parameter, and by default it no longer replaces a value already present on
  the target snapshot (for example a county value fetched from the Census
  API). Callers that refreshed targets by re-running a rollup must pass
  `overwrite=True`; such writes are counted in `RollupResult.records_updated`.
  Crosswalk-mode `avg`/`weighted_avg` results change numerically (the weight
  was applied twice), and crosswalk-mode targets are now `target_level`
  GEOIDs; snapshots previously written with source-level GEOIDs under the
  target content type are wrong and should be deleted and recomputed (#1604).
- RDH compactness scores now use the true minimum bounding circle for Reock
  and a per-district local AEQD projection for Polsby-Popper, Reock and
  Schwartzberg, correcting the previous rectangle-based Reock estimate and
  Mollweide shape distortion. The numeric scores therefore differ from v4.0.0
  for the same districts. `compare_plans` uses the same scoring as
  `compute_compactness` and adds mean Reock and Schwartzberg fields.
  **Migration:** recompute any stored compactness scores, and re-check any
  threshold or ranking that was tuned on the old Reock or Mollweide-based
  values; read the added mean Reock and Schwartzberg fields from `compare_plans`
  if comparing plans (#1467).
- Block-group crosswalks are stored with `source_type`/`target_type`
  `"block_group"` instead of `"blockgroup"`. Rename existing rows, e.g.
  `TemporalCrosswalk.objects.filter(source_type="blockgroup").update(source_type="block_group", target_type="block_group")`.
  Any `TemporalCrosswalk` row written with weight 1.0 by an earlier version
  should be reloaded with `populate_crosswalks --update` (#1613).
- `[etter]` caps `pandas<3.0` like the other pandas-pulling extras; etter
  requires `geopandas>=1.1`, so an etter-only install could resolve pandas 3
  and hit #1365. The pyproject comments on the removed `streamlit`/`export`
  extras now say 3.24.0 (#1186), not v3.19, and the `all` comment lists the
  extras it leaves out (#1419).
- **Packaging:** the wheel ships only `siege_utilities`. 4.0.0 also installed
  a top-level `spikes` package at the site-packages root; package discovery is
  now `include = ["siege_utilities*"]`. The wheel now carries the files the
  library loads at runtime, which no published wheel had:
  `political/migrations/V*.sql` (so `political.schema_migrations_dir()`
  exists in an installed package) and `configs/**/*.yaml` (the default Hydra
  config dir, which `HydraConfigManager` raises on when absent). The CI
  `build` job runs `scripts/check_wheel_contents.py` on the built wheel and
  fails on any other top-level entry, a missing referenced data file, a member
  name containing whitespace (3.22.0 shipped two Finder `" 2.py"` copies) or
  bytecode. (#1420)

### BREAKING

- `groupby_agg` on PandasEngine, DuckDBEngine and PostGISEngine now keeps
  NULL-key groups (pandas `dropna=False`, matching SQL and SparkEngine);
  previously rows with a NULL group key were silently dropped, so totals
  could be short. The `sum` of a group with no non-null values is now NULL
  (NaN/NA), not 0.0; INVARIANTS.md is updated to match SQL/Spark. Callers
  that relied on 0.0 should `.fillna(0)` explicitly. `first`/`last` still
  differ between the pandas-backed engines and Spark (documented) (#1454).

- `DemographicSnapshot` and `DemographicTimeSeries` now use GEOID-native keys.
  The indexed `object_id` CharField is retained as the ORM/storage name and
  repurposed as GEOID-only; `geoid` is a read/write instance alias (also accepted
  by `create`). `content_type` is a plain FK. `content_object`, including
  `create(content_object=boundary)`, is deprecated for one release and will be
  removed in v4.2.0; it warns and now stores/resolves the boundary's GEOID, never
  its PK. Use `create(content_type=..., object_id=boundary.geoid)` and
  `get_boundary(vintage_year=...)`; omitted vintage selects the newest available
  boundary. Reverse access is `County.objects.filter(pk=...).snapshots()`.
  `by_population(..., dataset="acs5")` now scopes by content type and dataset and
  selects the newest data year when no year is specified. GFK-specific relation
  introspection/prefetch APIs no longer apply. (#1560)

- `TimeseriesService.populate_timeseries` computes CAGR per calendar year:
  the exponent is the elapsed span `end_year - start_year` instead of the
  number of observation gaps, so sparse series no longer overstate annual
  growth by roughly the observation spacing (values 1000, 1100 and 1210 for
  2000, 2010 and 2020 now store about 0.0096 instead of 0.10). A missing MOE
  is stored as `None` in `moe_values` instead of being dropped, so `years`,
  `values` and `moe_values` stay positionally aligned; a series with no MOEs
  now stores a list of `None` instead of `[]`. Snapshots and existing series
  are read once per variable instead of once per GEOID; `years` and `values`
  are unchanged. A negative end value, such as a raw Census sentinel
  (`-666666666`) kept in a snapshot, now stores `cagr` as `None`: earlier
  versions stored a meaningless negative rate for a two-observation series
  and failed to save longer series, because the fractional power of a
  negative number is complex (#1622).
  **Migration:** no schema migration is needed. Rows written by earlier
  versions keep the old CAGR and compacted `moe_values` until
  `populate_timeseries(..., update_existing=True)` recomputes them. It
  rewrites a stored row only when the geography level, GEOID, variable,
  dataset and start and end years all match a recomputed series, so
  snapshots for both stored endpoint years must still exist and be among
  the requested years. Affected rows have
  `end_year - start_year != len(years) - 1`,
  `len(moe_values) != len(years)` or a negative last value. Treat `None` in
  `moe_values` as an unavailable MOE and `None` in `cagr` as undefined.

- `ConfigurationMigrator.migrate_user_profile` and `migrate_client_profile`
  in both `config.enhanced_config` and `config.migration` now propagate file,
  YAML/JSON and validation errors; missing files raise `FileNotFoundError`.
  `migrate_all_configurations` records user failures in `user_profile.error`
  while continuing independent client migrations. `UserConfigManager.export_config`
  and `import_config` propagate file/YAML errors, including failed persistence
  of an imported profile (#1532).
- Direct `NCESLocaleClassifier` classification raises `ValueError` for missing
  or unparseable place/UA populations. `get_census_boundaries` raises
  `ValueError` for invalid state identifiers or missing state FIPS columns.
  `VariableRegistry.get_variable_metadata` raises `LookupError` for a 404,
  transport/HTTP errors for request failures, and `ValueError` for malformed
  JSON/metadata. The public `CensusAPIClient.get_variable_metadata` and
  `CensusAPI.get_variable_metadata` wrappers propagate these failures too.
  These calls no longer return defaults or unknown labels (#1532).
- `ChartGenerator.create_bar_chart`, `create_line_chart`, `create_pie_chart`,
  `create_proportional_text_bar_chart` and `create_heatmap_text_chart` raise
  `RuntimeError` on rendering errors instead of returning error placeholders.
  `read_features` and `extract_attributes_swmaps` raise `sqlite3.DatabaseError`
  for failed joins when either attribute table exists. Only when neither table
  exists do they yield empty attributes or honor the documented missing policy (#1532).
- `SpatialDataTransformer`, `PostGISConnector` and `DuckDBConnector` propagate
  user-configuration failures. `PostGISConnector` raises for missing connection
  settings/dependencies and uses `ConnectionError` for connection failures.
  `classify_series` raises `RuntimeError` when mapclassify fails rather than
  changing algorithms; CRS normalization (including `detect_crs`) raises for
  invalid CRS input or missing pyproj (#1532).
- `TimezonePopulationService` raises `ValueError` and stops population at the
  first unresolved timezone ID;
  `load_gadm_boundaries` raises `RuntimeError` when staged data cannot be read;
  `codify_area` raises on default-geocoder construction failure. NLRB
  `NLRBDatagovClient.fetch_cases`, `NLRBLabordataClient.fetch_cases` and
  `NLRBNxGenClient.fetch_case` raise `RuntimeError` on the listed HTTP/XML
  failures. `NLRBNxGenClient.fetch_case` also raises on result parsing failures,
  and `NLRBDataClient.fetch_all` aborts when any source fails.
  `setup_distributed_environment` raises `RuntimeError` on HDFS sync
  failure instead of returning a local path (#1532).

- The public `NLRB_REGIONS` registry removes keys 11, 17, 24 and 26 because
  these are subregional offices, not regional offices. Direct dictionary
  callers must use the parent regional keys. `assign_region` and
  `region_summary` now roll historical prefixes up through
  `NLRB_SUBREGIONS = {11: 10, 17: 14, 24: 12, 26: 15, 30: 18, 37: 20}`;
  summaries combine their counts under the parent office. Unverified prefixes
  33, 34 and 36 remain unmapped and report office `"Unknown"`.
  Upgrade existing NLRB tables by re-running `populate_nlrb_regions --update`
  (with `--year` for each stored vintage) to refresh regional metadata, then
  manually delete rows whose `region_number` is 11, 17, 24 or 26. The command
  only reports stale rows; it does not delete them. (#1585)

- `NCESLocaleClassifier.from_census_year` now raises instead of approximating
  missing population and principal-city inputs. Use `from_nces_boundaries` or
  supply authoritative data to the direct constructor, with place populations
  keyed by 7-digit GEOID. NCES point lookups outside published coverage now
  raise instead of assigning an inferred rural code. (#1441)
- Non-secret data files written by `atomic_write_path` now use `0666 & ~umask`
  (0644 with umask 022), including replacement of previously owner-only data
  exports. This also covers the public re-exported helpers that write through
  `atomic_write_path` — `safe_file_write` and `safe_json_write` — whose output
  is likewise now `0666 & ~umask` rather than the old accidental 0600.
  Consumers that relied on the old accidental 0600 mode should use
  umask 077. Credential/token/config exports using `secure_write_text` remain
  0600 and are not routed through this helper. `atomic_write_path` and
  `secure_write_text` replace final-component symlinks rather than following
  them; the referenced file is left unchanged (#1509).

- `BoundaryQuerySet.geojson()` and `BoundaryWithDemographicsSerializer.get_geometry`
  now return GeoJSON geometry objects (dicts) instead of JSON strings. A consumer
  that applied `json.loads()` to the geometry value must drop it; the value is
  already a `dict`. (#1570)
- Facebook, Instagram, X/Twitter, Google Analytics and connection profile helpers
  now default to `~/.siege_utilities/<service>/` instead of CWD-relative `config/`.
  Matching loaders/listers use the same new default. Pass `config_directory="config"`
  explicitly to retain the old location; existing profiles are not migrated.
  `create_temporary_service_account_file` must now be used as a context manager;
  its returned path is valid only inside the `with` block. (#1541)
- `select_vintage_for_cycle` now selects `CENSUS_2010` for the 2012-2020
  election cycles (years 2012 through 2021), correcting the decade-off
  block/tract GEOIDs. The `CURRENT` tier starts at 2022 and currently supplies
  2020 Census blocks; pre-2012 years retain the documented `CENSUS_2010`
  fallback because 2000 geography is not offered. Re-geocode affected cycle
  results before joining them to 2010-based block-assignment or district
  files. (#1498)

- Config passwords, tokens, client secrets and API keys now use Pydantic
  `SecretStr`, including the API keys on `User` and `postgresql_connection`
  on `EnhancedUserProfile` and `User`. Consumers must call
  `.get_secret_value()` when passing these values to clients or string APIs.
  `UserConfigManager.get_database_connection()` and explicit YAML persistence
  continue to return or store the real values. (#1552)

- `populate_boundaries`, `populate_demographics`, `populate_crosswalks`,
  `populate_timezones`, `populate_nlrb_regions`, `populate_nces`, and
  `classify_urbanicity` now exit non-zero when a load reports errors, after
  printing the existing details and summaries. Use `--allow-partial` to retain
  tolerant behavior when at least one record was created, updated, or classified;
  errors with nothing loaded still fail. Multi-result runs count successful
  records across all requested types, groups, or actions. (#1533)

- CredentialManager Keychain reads now skip every field other than `password`,
  including `secret`; writes of other fields raise `ValueError`. Use environment
  variables, service-scoped files, or 1Password for distinct `secret`, OAuth, and
  service-account fields.
  1Password retrieval raises on every nonzero exit, including exit 1, because
  absence cannot be distinguished safely from authentication or server failure.
  Supply the exact item title or ID for both reads and writes; failed reads no
  longer try title variants or fall through to other backends. Stores refuse
  legacy title variations with guidance to use the exact title or ID, rather
  than editing an item that retrieval cannot resolve. (#1513)
- Credential resolution now defaults to env -> 1Password -> service-scoped
  files -> Keychain -> prompt. Unscoped credential files are no longer searched.
  Move files to a service directory (for example `postgres/password.txt`) or
  use a service-prefixed filename such as `postgres_password.txt`; set
  `backend_priority` explicitly to change backend precedence. (#1402)
- 1Password updates refuse all Login items because CLI JSON cannot establish
  passkey absence and template edits can delete passkeys. Missing/unknown
  categories, SSH Key/Document items, attachments, and passkey/SSHKEY/OTP/TOTP/file
  fields are also refused with `SiegeConfigError`. Use the 1Password app for
  these edits. New items use API Credential so password rotation stays editable;
  existing Login items still require the app.
  Other edits preserve the full item JSON and verify the saved field before
  reporting success; failed persistence checks raise `SiegeConfigError`. (#1402)
- `populate_demographics --api-key` is rejected without echoing its value.
  Set `CENSUS_API_KEY` in the environment instead. (#1402)
- `scripts/release_manager.py --token` is rejected without echoing its value.
  Set `PYPI_API_TOKEN` in the environment for CLI uploads and releases. (#1402)
- `UserConfigManager` now creates configuration directories with mode 0700
  and atomically saves `user_config.yaml` with mode 0600, including when
  replacing an existing file. The temporary fallback moves from
  `$TMPDIR/siege_utilities/config` (or `/tmp/siege_utilities/config`) to
  `tempfile.gettempdir()/siege_utilities-<uid>`. Pre-existing fallback paths
  that are symlinks, are not directories, belong to another uid, or are
  group/other-writable are rejected with `ValueError` before loading or
  saving credentials, even if passed explicitly as `config_dir` (including
  aliases of the predictable temp path). Shared config directories lose
  group/other access; use a private `SIEGE_USER_CONFIG_DIR` if the fallback
  is unsafe. Old
  fallback files are not migrated or trusted automatically. Platforms without
  a POSIX uid use per-user Windows LocalAppData/AppData instead of shared temp;
  Windows file privacy depends on the user's inherited ACLs, not POSIX chmod.
  (#1452)
- `UserConfigManager.export_config()` no longer writes `postgresql_connection`
  or `duckdb_path` (in addition to the three API keys), and writes the export
  atomically at mode 0600 on POSIX. Exports are no longer a way to copy the
  database DSN between machines; set it again with `set_database_connection`.
  (#1452)
- `Person.from_yaml` and `import_entities` now reject imported string values
  containing `***REDACTED***` (including nested mapping/list values and
  scrubbed URLs), rather than restoring those placeholders as credentials.
  The redaction guard does not inspect mapping keys. `exclude_sensitive=True`
  exports write `***REDACTED***` for redacted fields; use an unredacted export
  for restoration. These input values were previously accepted. (#1460)
- `safe_join_paths` now confines a joined path to its resolved first component
  by default and rejects later absolute, rooted, or drive-qualified components
  (including Windows forms). Joins that previously escaped this boundary now
  raise `PathSecurityError`. Pass a trusted `base_directory` to override the
  containment boundary; it is not prepended to path components. (#1528)

- RDH (#1571). Callers of these functions need to be checked, including
  electinfo `spark_jobs/geo/spatial_fetch_rdh.py`:
  - `fetch_cvap` and `fetch_pl94171` raise `FileNotFoundError`, listing the
    available titles, when no dataset is at the requested geography. Before,
    they loaded `datasets[0]`, and with a single dataset they skipped the
    filter. Pass the level you want, or `geography=None` to take the first
    listed dataset unfiltered.
  - `RDHClient.load_csv` reads `GEOID*`, `*FP`, `*CE` and `*NS` columns as
    `str` unless you pass `dtype`. Code that compared or joined these columns
    as integers needs string keys, or `dtype={...}` to opt out.
  - `load_csv` and `load_shapefile` raise `ValueError` for a directory with
    more than one CSV or `.shp`. Load the member you want by path.
  - `download_dataset` returns the extracted directory on a cache hit for a
    ZIP, where it used to return the `.zip` path. `gpd.read_file` and
    `load_*` accept the directory.
  - `RDHLoaderService.load_cvap_for_plan` takes `geography` (default
    `"tract"`), which is passed to `fetch_cvap`. If no district matches,
    the result now has an error and `success` is False; before, it returned
    success with 0 updated. Unmatched districts are counted in
    `records_skipped`, and a partial match adds a warning. Pass the CVAP
    level whose GEOIDs equal your plan's district GEOIDs.
- `siege_utilities.geo.plan_lifecycle`: court-stayed plans are no longer in
  effect. `ACTIVE_STATUSES` no longer contains `PlanLifecycleStatus.STAYED`, so
  `is_active`, `was_active_at`, `PlanLineage.plan_at` and `resolve_plan_at` stop
  returning stayed plans; challenged plans remain active, and `resolve_plan_at`
  falls back to an older plan only if its own lifecycle still marks it enacted
  or challenged. Same-date lifecycle events now resolve to the most advanced
  stage in both `status_at` and `latest_event`, so a plan adopted and enacted on
  the same day is returned by `resolve_plan_at`. Effective date remains the
  primary ordering key (#1442).
  Migration: code that must still treat a stayed plan as in effect should test
  `plan.status_at(d) in ACTIVE_STATUSES | {PlanLifecycleStatus.STAYED}` instead of
  `was_active_at(d)`; code that relied on the first same-date event should
  select from `plan.events` explicitly.
- PL 94-171 parsing names geographic header fields from the 2020 schema, so
  GEOIDs use STATE instead of DIVISION. H1 is read after P3/P4 in segment 2, as
  specified by the Census technical documentation; segment 1 contains P1/P2 and
  segment 3 contains P5. This restores housing columns and fixes P3/P4 requests
  failing with a column-count mismatch. Malformed segment widths, a record whose
  field count differs from the first record of its file, a data-segment count
  that is neither empty nor digits, text that is not valid UTF-8, and segments
  missing from the archive raise `ValueError`, before the affected file's parsed
  cache is written (a header or segment already parsed in the same call keeps
  its valid cache). Fields are split on every `|` and quote characters are kept
  as data, so a record is never padded with missing values or collapsed into
  fewer fields; only an empty field becomes a missing value, and whitespace-only
  lines are skipped. PL text is decoded as UTF-8, as the Census 2020 files are
  encoded, so accented place names are no longer misread as Latin-1. Repeated linking fields no
  longer collide when merging all tables, and old parsed caches are bypassed. Parsing
  2010 files raises `ValueError` explaining their fixed-width geographic headers
  and comma-delimited data segments; raw archive downloads remain supported.
  `get_data` downloads each state archive at most once per call, streamed to a
  temporary file. `P1_009N`–`P1_011N` labels match the 2020 table (#1488).
  Migration: GEOIDs from v4.0.0 PL results (e.g. `09037101110` for a California
  tract) were wrong and should be regenerated; code that caught a `KeyError` or
  merge failure for 2010, or relied on an empty frame for a missing segment,
  should catch `ValueError`. Geographic header columns are named (`FILEID`,
  `STUSAB`, `SUMLEV`, `LOGRECNO`, `STATE`, and so on; fields after the named
  prefix are `GEO_EXTRA_<n>`) instead of integer labels, so select them by
  name. Joined results carry a single `STUSAB` (and `FILEID`, `CHAESSION`,
  `CIFSN`) from the geographic header instead of suffixed pairs such as
  `STUSAB_x`/`STUSAB_y`; replace suffixed selections with the single name.
  Code that matched accented place names as v4.0.0 misread them must match the
  correct UTF-8 text. A record with the wrong field count, or a count field
  holding anything but digits, now raises instead of being padded or dropped,
  so repair the input file. Text such as `NA` or `NULL` in a geographic field
  is kept as text rather than read as a missing value. Parsed caches from earlier versions
  are not reused, so the first call after upgrading re-downloads and re-parses
  each state archive.
- `CensusAPI` response processing maps all nine ACS jam sentinel values to NaN
  in ACS detailed-table estimate/MOE columns, using the same sentinel sets as
  the bulk source. Geography components (e.g. `zip code tabulation area`,
  `congressional district`), `GEO_ID` and annotation variables (`..._EA`,
  `..._MA`) keep their text and leading zeros. Every other variable column,
  including decennial (`dataset='dec'`) and PEP (`dataset='pep'`) variables,
  is still converted to numbers. Jam values are matched by numeric value
  after parsing, in both `CensusAPI` and the bulk Summary File source, so
  encodings such as `' -666666666 '`, `'-666666666.0'` and `'-6.66666666e+08'`
  become NaN as well; before, only the canonical integer string was masked.
  The processed-response cache key now includes a format version, so frames
  cached by v4.0.0, with the jam values kept and leading zeros and
  annotations lost, are no longer returned (#1403).
  Migration: code that compared ACS values against jam codes such as
  `-666666666` should test `isna()`; code that relied on numeric geography
  components or annotations should cast them explicitly (e.g.
  `df['zip code tabulation area'].astype(int)`). The first `fetch_data` call
  for each request cached before this version makes one fresh API request
  instead of reading the cache. The old Parquet cache files are left in
  `cache_dir` and are no longer read; `clear_cache()` removes them. Legacy
  Django cache entries are left in the backend and remain subject to its
  configured TTL and eviction policy; entries stored without an expiry
  persist until removed with the backend's own cleanup. The library does not
  purge Django keys.
- `google_sheets.write_dataframe` now writes with `RAW` input by default,
  preserving leading zeros and storing formula-like strings literally; pass
  `value_input_option="USER_ENTERED"` to have Sheets parse values as typed.
  Any other value raises `ValueError` before any request. Dates and datetimes
  are serialized as ISO-8601 strings, numpy scalars become native Python
  values without row-wise integer-to-float coercion, missing values become
  empty strings, and other objects are stringified (#1432). Non-finite
  numbers (`inf`, `-inf`, including numpy floats) raise `ValueError` naming
  the row and column before anything is cleared or written; `NaN` is still
  written as an empty string.
  Migration: callers that relied on formulas or on Sheets parsing numbers
  and dates pass `value_input_option="USER_ENTERED"`. Callers whose frames
  can hold infinities replace them before writing, for example
  `df.replace([np.inf, -np.inf], np.nan)`; the tab is left untouched when
  the check fails.
- `google_sheets.write_dataframe` clears all values in the selected tab before
  writing, including cells outside the new DataFrame footprint and before
  `start_cell`, so smaller replacements leave no stale rows or columns.
  Formatting and other tabs are unaffected. Clear and update are separate
  requests; an update failure after clearing leaves the previous values
  removed (#1432).
  Migration: use `write_values` for partial updates or to share a tab with
  other tables; its `USER_ENTERED` default is unchanged.
- `google_sheets.read_dataframe` no longer raises `ValueError` on ragged
  sheets: with `has_header=True`, rows are right-padded with `""` and missing
  trailing header cells are named `column_<n>` (#1432).
  Migration: callers that caught the `ValueError` to detect ragged sheets
  should check for `column_<n>` names or `""` padding instead.
- `interpolate_areal` (and `interpolate_extensive` / `interpolate_intensive`)
  measures source and overlap areas in an equal-area CRS on every backend
  (tobler, DuckDB and Shapely), correcting latitude-biased extensive
  allocations and intensive averages. The CRS is the new keyword-only
  `area_crs` (default World Mollweide, `ESRI:54009`); an invalid value, or
  one that is not a projected CRS (geographic, or geocentric such as
  `EPSG:4978`), raises `ValueError`, and the CRS used is recorded in the new
  `ArealInterpolationResult.area_crs`. Whether a source and a target overlap
  is decided per pair in the common working CRS before areas are measured,
  and only overlapping pairs contribute on every backend: a pair that only
  shares an edge adds no mass, no rate weight and, with tobler's
  `allocate_total`, no share of the source's total, even where projecting
  only vertices to `area_crs` leaves a thin sliver. A target with no
  overlapping pair receives zero for extensive and NaN for intensive
  variables, whatever the other targets in the call. Output geometries default to the
  original source CRS, as documented, or use the explicit `crs` argument;
  source CRS metadata also retains the original input CRS (#1407).
  Migration: allocations change for geographic inputs (e.g. a 30–45°N source
  split by latitude now gives 525.2/474.8 instead of 500/500), including on
  the tobler backend, which no longer warns about a geographic CRS; callers
  that need another equal-area projection pass `area_crs`, and callers that
  relied on the library-default output CRS pass `crs` explicitly. A
  geocentric or other non-projected `area_crs` must be replaced with a
  projected equal-area CRS. On the tobler backend the area table is now built
  by the library and passed to tobler, so `n_jobs` no longer has an effect.
  `ArealInterpolationResult` is a plain dataclass that gains a trailing
  `area_crs` field with a default: keyword and positional construction keep
  working, but `dataclasses.astuple()` / `asdict()` output gains one element /
  key and equality now also compares `area_crs`.
- `demographic_profile` assigns Census units by their representative interior
  points, so units straddling district boundaries are counted once rather than
  dropped; a point on a shared district edge goes to the first matching
  district with a non-null ID in `plan_gdf` row order (rows without a district
  ID are ignored). Every district in `plan_gdf` now appears in
  the result, with zeros where no unit is assigned, and units whose interior
  point intersects no district with a non-null ID raise a `UserWarning` stating
  how many were excluded and their summed population (for population columns
  of any dtype, including object and Arrow). Districts that receive no unit
  are named in a `UserWarning` and listed, in plan order and as plain Python
  values, in `result.attrs["districts_without_units"]`, so their zeros can be
  told apart from real zero totals; this holds for categorical district IDs
  too. Rows follow the first-occurrence order of district IDs in `plan_gdf`
  (#1562).
  Migration: district totals change wherever units straddle boundaries; to
  recover v4.0.0's omission of empty districts, drop the districts listed in
  `result.attrs["districts_without_units"]` (a `result[population_col] > 0`
  filter also drops districts whose real total is zero), and treat the
  warnings as the signal that census coverage and the plan do not match.
  v4.0.0 returned rows sorted by district ID; call
  `sort_values(district_id_col)` where order matters.
  `RDHLoaderService.load_demographics_for_plan`
  (`geo/django/services/rdh_loader.py`) still stores nothing for districts
  that receive no census unit, as in v4.0.0, but now counts them in
  `records_skipped` and reports them as a warning; a load in which no
  district receives a unit now fails (`success` is False), where v4.0.0
  reported success with nothing stored. The overlay's warnings are recorded
  in the result's `warnings`.
- Reporting legends and classification describe the data (#1535). Heatmap
  legends show contiguous bins covering the full data range, with both ends
  shown, and support a single bin in both ReportLab tables and Matplotlib
  legends. Bivariate legends place the second
  variable's High colors at the top, matching the map. Advanced choropleth
  legends show the actual classification ranges with matching swatches,
  including when duplicate bin edges are dropped. `create_advanced_choropleth`
  with `classification="natural_breaks"` computes Fisher-Jenks breaks through
  `siege_utilities.geo.classification.classify_series` instead of quantiles;
  its legend ranges are upper-inclusive and end at each class's largest value
  on both classifier backends, and constant data no longer breaks the legend.
  Heatmap and advanced choropleth range labels take their decimals from the
  bin edges as well as the bin widths. Decimals stop at six, or at the
  width-based count if that is larger. Every edge that reads back as the same
  float at up to that many decimals is written with at least that many, so
  fractional offsets are kept (0.004 to 0.054 in five heatmap levels reads
  0.004 - 0.014 up to 0.044 - 0.054, and 0 to 7.5 reads 0.0 - 1.5 up to
  6.0 - 7.5). An edge that cannot be written exactly within that cap (1/3, or
  0.0000013) is shown as its value at the cap, with only as many decimals as
  give that value; a first or last edge of that kind is rounded outward, which
  can take one more digit at the cap (1,000.000001) and can show a range
  slightly wider than the data (0.0000013 to 0.0000113 reads from 0.000001 to
  0.000012). Within the cap a value closer to an interior edge than the last
  printed decimal can still sit on the printed edge rather than inside its own
  range (an edge of -4.16e-17 prints as 0.00). Equal-interval legends show the
  slightly lowered first edge that pandas uses to include the minimum (data
  from 10.125 to 20.125 starts at 10.115). Zero-width advanced legend ranges
  still print the value itself. `create_heatmap` no longer centres its
  sequential `YlOrRd` colormap at 0.
  Migration: legends, natural-breaks classes and heatmap colours change for the
  same data; legend labels for fractional data can show more decimals than
  before; callers that relied on quantile classes should pass
  `classification="quantiles"`, and images compared against v4.0.0 output need
  new baselines.

### Security

- The `geo`, `web` and `all` extras require `soupsieve>=4.0.0` on Python
  3.11.5 and newer (`python_full_version >= '3.11.5'`), so installs there
  cannot resolve a soupsieve release affected by CVE-2026-126190, a
  denial of service in its CSS selector engine. soupsieve comes in through
  `beautifulsoup4`. `requires-python` stays `>=3.11`.
  **Residual exposure:** soupsieve 4.0 and 4.1 require Python 3.11.5 or
  newer, so on Python 3.11.0 to 3.11.4 an affected soupsieve <4 (currently
  2.10) remains installable. The remedy there is upgrading to Python 3.11.5
  or newer.
  **Reachability:** siege_utilities itself does not call BeautifulSoup's CSS
  selector API (`select`, `select_one`, `css`), but downstream or third-party
  code that runs those on untrusted markup is still exposed on Python below
  3.11.5.
  **Audit coverage:** the CI dependency audit resolves at Python 3.11.5 on
  the Linux runner only, matching the marker floor; it does not audit the
  full `>=3.11` range, and adds no ignore for this advisory (#1895).
- Instagram token exchange errors omit response bodies and transport exception
  text. Malformed responses use fixed diagnostics; transport retries report
  the exception class and attempt number. Dummy sentinel coverage checks error
  strings, repr and logged tracebacks. The credential URL guard now states that
  exchanges carry `client_secret` and `fb_exchange_token` in query parameters
  even though the bearer header is removed. While the exchange runs, URL
  secrets are redacted from `urllib3.connectionpool` log records, which at
  DEBUG level include each request's full path and query string. Proxies,
  load balancers and CDNs in front of graph.facebook.com still see the full
  URL and must redact `/oauth/access_token` query strings themselves (#1812).
- CRM connectors redact sensitive URL, header, form and JSON values from
  exceptions, tracebacks, log records and upsert result representations, and
  keep raw transport exceptions out of displayed exception chains, including
  Dynamics batch errors. Redacted connector log records keep the real
  caller's file, line and function, and a log template that does not match
  its arguments logs a marked fallback instead of raising into the caller.
  Quoted JSON secret redaction runs in linear time, so a long run of
  backslashes in an error body cannot stall it. HubSpot, Zoho and Salesforce
  token failures whose JSON body is not an object raise `ConnectorAuthError`
  instead of `AttributeError`. An `UpsertResult` pickles without the
  connector's redactor, so a pickled result never carries the connector or its
  credentials; after unpickling its repr uses key-based redaction. Credentials
  supplied per call are redacted too:
  a `DynamicsConnector.request(headers=...)` credential header and the code
  passed to HubSpot, Salesforce and Zoho `authenticate_with_code` are removed
  from that call's exceptions and log records, including a nested token
  refresh. A short or unreadable one, or a `str` or `bytes` subclass (whose
  sent value cannot be known from the object), leaves only the error type and
  HTTP status. The values sent are unchanged and are not kept after the call
  (#1846).
- Credential files are written with mode 0600 before writing their payload,
  including existing files, with no write-then-chmod race. Missing parent
  directories are created with mode 0700. Profile defaults use per-user paths;
  service-account key files are always deleted on context exit. Non-Spark
  boundary staging uses a private random temporary directory and returns/logs
  its actual local path, with no predictable `/tmp` path or false S3 report.
  A blocking AST guard rejects unsafe credential writes, write-then-chmod and
  unlisted fixed `/tmp/` literals. Also secured configuration/entity YAML
  exports and database configuration writes; the latter retain the legacy
  CWD-relative `config/` default, so shared-host callers should explicitly
  choose a private per-user directory. (#1541)

- Config secret fields no longer expose their values in model `repr`/`str`
  or those models' validation error messages, including nested validation
  failures on `Person` and `ClientProfile`. Legacy dataclass API keys and
  PostgreSQL connection strings are omitted from repr. A CI AST class guard
  rejects secret-, connection- and DSN-named plain string fields without
  `repr=False`, and treats string defaults as values, not annotations. (#1552)
- `stage_boundaries_s3` rejects removed `--access-key` and `--secret-key`
  options without echoing their values, for both spaced and equals forms.
  Parser errors also redact underscore spellings and values with whitespace.
  Set `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` or use a boto3 profile.
  CI checks every management command parser for non-None credential defaults,
  including access and private keys. The required test matrix scans the
  published package for credential literals. (#1578)
- Closed OData filter injection in Dynamics list filters with shared string
  literal escaping for scalar filters and batch alternate keys. Zoho criteria
  now escapes backslashes and parentheses while preserving quote escaping.
  Batch alternate-key literals are percent-encoded after OData escaping to
  prevent encoded quotes, fragments, spaces, and CR/LF from changing the inner
  request URI or headers. Structured Dynamics, Zoho COQL, and Salesforce SOQL
  builders reject invalid identifiers with `ValueError`; Salesforce and Zoho
  fields allow dotted relationship paths and custom-field suffixes.
  (#1418)
- Escape report data in Paragraph text, Folium popup HTML, and IDML XML.
  Closes stored XSS in saved Folium maps and fixes report/IDML crashes on
  `& < > "` while preserving intentional markup. (#1565)
- For the planned 5.0.0 release, SSL failures now raise instead of silently
  retrying with `verify=False`. The optional `download_file` parameter
  `allow_insecure_fallback=False` is allowlisted in the API contract gate as
  a backward-compatible addition. Verified downloads honor `REQUESTS_CA_BUNDLE`,
  then `CURL_CA_BUNDLE`, before platform defaults. TIGER, government dataset,
  and NCES downloads honor `SIEGE_INSECURE_SSL` as an explicit opt-in with
  ERROR logging; warning suppression is limited to individual unverified
  discovery requests. (#1456)
- Credential prompts hide all fields except `client_id`, `client_email`,
  `project_id`, and `username`. Backend availability probes time out after five
  seconds, log the timeout without command output, and mark the backend
  unavailable. CredentialManager no longer loads user configuration for the
  nonexistent `credential_paths` attribute; pass paths to the constructor. (#1513)
- Path validation permits data inside a cwd or base at or below `/root` while
  keeping root's `.aws`, `.netrc`, `.kube`, `.docker`, `.pgpass`,
  `.git-credentials`, and `.config/gcloud` locations blocked. Both file and
  shell validation explicitly block `/etc/shadow-`, `/etc/gshadow`,
  `/etc/gshadow-`, and `/etc/passwd-`. (#1528)
- HTTP diagnostics redact complete query secrets containing encoded delimiters
  or punctuation. Nested URLs are decoded up to a fixed limit before their
  secrets are removed, with excessive encoding redacted in full. The credential
  URL guard also checks positional requests.get params, Request construction,
  setdefault, and in-place dictionary merges. Userinfo matching avoids quadratic
  scans of long alphanumeric runs. The guard follows params forwarded through
  kwargs and positional Session.request calls. (#1400)
- PyPI uploads pass credentials through the child environment and capture
  diagnostics. `run_command` and `run_subprocess` log status only, omitting all
  arguments and output rather than guessing which values are secrets. Their
  exceptions retain failure types and timeout/errno information without raw
  command details or output; returned output remains available to callers. (#1402)
- `exclude_sensitive=True` now recursively redacts credentials across live
  models, subclass fields, nested dataclasses and plain objects, dictionaries
  and lists. YAML exports use safe mappings instead of Python-object tags.
  One shared `SECRET_FIELD_NAME` classifier covers both config field names and
  URL query/fragment keys, with a provider-signature alias floor. URL userinfo,
  nested percent-encoded redirect passwords and secret query values are
  scrubbed without discarding benign URL context; decoding is bounded and
  fails closed. JSON-encoded strings still need an explicit sensitive marker
  or structured dictionary fields to redact secrets by name. (#1460)
- File-path validation rejects actual `..` components, sensitive targets and
  symlink escapes under an explicit base, while allowing benign embedded dots,
  literal percent sequences, and non-sensitive names such as `paid_rsa`.
  `/dev/shm` and standard pseudo-devices remain usable; root-in-container
  workflows have a documented `/root` cwd/base carve-out, with other listed
  sensitive files still blocked. Without a trusted `base_directory`, the
  blocklist is a guardrail, not a sandbox; filesystem changes after validation
  remain outside this check. (#1528)
- Instagram checks every request URL, including `paging.next`, before
  sending credentials. URLs must use HTTPS, the exact `graph.facebook.com` or
  `graph.instagram.com` host, port 443 (or the default), and no user
  information. **Behavior change from v4.0.0:** non-HTTPS, foreign-origin and
  malformed URLs now raise `SocialMediaError` before a request is sent, and the
  rejected URL is omitted from the error to protect embedded tokens.
  Redirects are never followed: any 3xx response raises `SocialMediaError`
  without echoing its `Location`, so a Graph response cannot forward the
  request, or a token in the redirect target, to another host. (#1439,
  #1833)

## [4.0.0] - 2026-10-11

Major release. The public surface changes incompatibly (the data.world
connector and its exports are removed, and several packaging extras changed),
so this supersedes the 3.24.0 in-repo version and bumps the major per Semantic
Versioning. 3.24.0 was never tagged or uploaded to PyPI, but a 3.24.0 wheel is
on Nexus (#1401).

### BREAKING

- **Removed the data.world connector** (`siege_utilities.analytics.datadotworld_connector`
  and its exports: `DataDotWorldConnector`, `get_datadotworld_connector`,
  `search_datadotworld_datasets`, `load_datadotworld_dataset`,
  `query_datadotworld_dataset`, `search_datasets`, `list_datasets`,
  `DATADOTWORLD_AVAILABLE`). The upstream open-source `datadotworld` product was
  discontinued, so the connector is removed rather than repaired. The
  `datadotworld` dependency is dropped from the `analytics` extra. Code importing
  these symbols must remove those imports. (C15/C16, #1358.)

### Added

- Dual-source Census retrieval framework with provenance. A `CensusDataSource`
  protocol abstracts a source; `ApiSource` wraps the Census API and exposes an
  exhausted-timeout cause so the fallback policy recognizes it;
  `DualSourceCensusClient` retries the primary on configured errors (rate limit,
  timeout) up to a budget, then tries the secondary once, recording per-request
  `Provenance` (source, location, attempts, degraded). If both sources fail the
  last error propagates rather than returning an empty frame. `AlternationPolicy`
  is pure, validated configuration. (#1375.)
- ACS table-based Summary File bulk source (`BulkFileSource`), the secondary for
  the dual-source client: streamed per-table caching, geography filtering, API
  variable names, numeric estimates and MOEs, sentinel normalization, and
  fallback provenance. Malformed records (width drift, embedded control bytes,
  duplicate or BOM-masked headers, quoted delimiters, non-finite tokens) raise
  rather than returning misaligned or NaN data. Geographic name enrichment is
  deferred; bulk `NAME` values are missing. (#1385.)
- First-class yearless Census timeseries support. `CensusCatalogPopulator.populate`
  accepts `year=None` to discover a Census timeseries dataset, building
  `{base}/timeseries/<program>/<dataset>/` variables and groups with no injected
  year; a `_TIMESERIES_PATHS` alias registry maps names like `eits/resconst`.
  `CensusCatalogDataset.year` becomes `int` or `None` and gains
  `timeseries_variables` and `timeseries_groups`, retained through the disk-cache
  round trip. Year-based discovery is unchanged and builds byte-identical URLs.
  (#1374.)
- Python 3.13 is now a blocking CI gate (previously allowed to fail). The full
  Linux suite passes on 3.13. Python 3.14 is tested as a non-blocking CI gate
  while its recently released native stack stabilizes. (#1365.)

### Changed

- Capped `pandas>=2.0.0,<3.0` across every extra that declares pandas (data,
  geo, reporting, analytics, survey, all; geo pins it explicitly because
  geopandas pulls pandas transitively). pandas 3.0 makes
  the default string dtype Arrow-backed, so `.str` operations dispatch into
  `pyarrow.compute` and segfault on 3.13 with the current native stack. The cap
  keeps strings on the stable backend; lift it once pandas 3.x + pyarrow string
  interop is verified green on the CI matrix. (#1365.)

### Fixed

- Docstring hygiene tool works on Python 3.14: it matches `ast.Constant` instead
  of the removed `ast.Str` alias, and renders rewritten source with stdlib
  `ast.unparse` rather than the unmaintained `astor` (which still reached for
  `ast.Str` when rendering f-strings and raised `AttributeError` on 3.14). The
  `astor` dependency is dropped from the dev extra (#1365).
- EPSG:2163 round-trip property test compares the minimal angular longitude
  difference, so the antimeridian (lon 180 emitted as -180 by newer PROJ) is no
  longer read as a 360-degree drift (#1365).

- Engine aggregation set honors advertised `stddev`/`variance` on the
  pandas-family engines (C17, #1359).
- Boundary normalization raises instead of silently returning un-normalized data
  on crosswalk failure (C3, #1351).
- Census sample datasets are flagged unavailable instead of advertised as working
  (C9/C10, #1360).
- `spark_to_geopandas` rejects a mixed-CRS metadata column instead of silently
  unifying it (C6, #1354).
- Snowflake connector is enabled on an installed SDK and its config-file factory
  works (C13/C14, #1357).
- DuckDB engine `query()` returns an eager, materialized frame with stable
  snapshot and lifetime semantics, converts native GEOMETRY to WKB by column
  position for every result-producing statement (including DML `RETURNING`),
  loads the spatial extension only when a result carries geometry so ordinary
  SQL runs under a restricted configuration, preserves DML affected-row counts,
  and matches prepared-statement names on engine token boundaries with a binary
  collation (#1369).
- Crosswalk intensive variables area-weight by true overlap area with
  real-tobler parity, exclude missing values per variable, treat zero-overlap
  sources as non-contributing instead of a false merge rejection, and areal
  interpolation leaves a no-valid-contributor target undefined rather than
  fabricating `0.0` (#1369).
- Census catalog rejects a dataset-path base URL keyed to the Census API host
  with percent-decoded path validation, so an arbitrary proxy prefix is accepted
  while a real dataset endpoint is rejected (#1369).
- DuckDB engine `read_spatial` is robust across DuckDB spatial 1.4.x and 1.5.x:
  geometry columns are identified by scalar type (bare `GEOMETRY` or
  `GEOMETRY(<crs>)`, never a `GEOMETRY[...]` collection), the scan is bound with
  collision-proof positional aliases so a property named `geom` no longer breaks
  the `SELECT *` bind on 1.5.x, and the driver-injected `OGC_FID` column that
  1.5.x emits is dropped so the output schema matches 1.4.x. Metadata-read
  failures propagate rather than silently changing the schema (#1380).

### Documentation

- Added [docs/EXPANDING_THE_LIBRARY.md](docs/EXPANDING_THE_LIBRARY.md), a
  contributor guide for adding an optional extra, a `DataFrameEngine` backend, a
  lazily-imported symbol, a provider, or a governed notebook, and linked it from
  the architecture and developer guides. It records the engine, geo, and census
  extension contracts hardened in #1369 and the Python and pandas version-support
  policy (#1369).

## [3.24.0] - 2026-09-12

Scope note: this release covers everything promoted to `main` since the
`v3.23.0` tag, including the 2026-09-12 develop→main promotion in #1257.
That promotion brought the public API, notebook governance/runtime,
geocoding contract, Parsons spike, lint-ratchet, and CI hardening work that
had landed on `develop` through #1256. The original release motivators remain
#1115/#1121 (RDH auth failure surfaced instead of empty datasets) and #1117
(`UserConfigManager` no longer crashes under unwritable `HOME`). Issue #1222
tracks final tag/publish/post-publish verification; no tag or PyPI publish is
implied by this changelog/version bump PR.


### Shelf alignment (2026-08-27 modernization session)

- **CI job `griffe api-diff (writing-releases:1)` (added in PR #1191) is now the reference implementation** cited by `claude-configs-public` writing-releases:1 as the tool-agnostic optional mechanical assist for signature-level BREAKING detection (see claude-configs-public#646). Behavior changes that preserve signatures (e.g., a validator becoming stricter) remain operator-judgment per the rule; a green griffe run is not evidence of non-BREAKING.
- **CRS round-trip property tests (added in PR #1193)** are consistent with the strengthened `_property-testing-rules.md` guidance for data-heavy libraries (claude-configs-public#646), which now flags "hypothesis-in-dev-extras-but-few-property-tests" as a coverage-debt signal. siege_utilities' `tests/property/` directory has 8 files post-#1193 covering grid, join, filter, read, spatial-join, to-geodataframe, engine-invariants, and CRS round-trip.
- **DRF serializers audited against the new `_django-rest-framework-rules.md` shelf (claude-configs-public#651, merged to main via #652).** `siege_utilities/geo/django/serializers/boundary_serializers.py` — the library's only DRF surface — is already compliant: every serializer uses an explicit `fields = [...]` allowlist (never `"__all__"`), `read_only_fields` is used for immutable timestamps, no `Meta.depth` (which the shelf forbids for real APIs), and `rest_framework_gis.GeoFeatureModelSerializer` is used with a graceful fallback to `ModelSerializer` when the extra is absent. Zero new violations introduced by the new shelf; documented here so future contributors know the DRF rules apply.

### Shelf additions (2026-08-28)

- `_react-rules.md` + `skills/react/` — new shelf domain, currently no library consumers (siege_utilities has no React frontend). Referenced here for future contributors who add browser-facing surfaces (e.g., embedded Streamlit alternatives, notebook widgets).
- `_django-rest-framework-rules.md` + `skills/django-rest-framework/` — new shelf domain, applies to `siege_utilities/geo/django/serializers/boundary_serializers.py` and any future DRF work.

### Removed

- **BREAKING (packaging):** the `[streamlit]` extra (streamlit + altair + bokeh
  + pydeck + ipywidgets + jupyter + notebook) is removed. No library code ever
  imported streamlit, altair, bokeh, or ipywidgets — the extra added 7 packages
  of ecosystem infrastructure without any siege_utilities-specific consumer.
  Users needing streamlit can `pip install streamlit altair bokeh` directly.
  Verified: `grep -rn "import streamlit\|from streamlit" siege_utilities/
  --include="*.py"` returns 0 matches. Closes #1180.
- **BREAKING (packaging):** the `[export]` extra (openpyxl + xlsxwriter + psutil
  + memory-profiler) is removed. No library code imported any of these — pandas
  reaches openpyxl transitively when needed, and xlsxwriter / psutil /
  memory-profiler had zero library-side consumers. Verified: `grep -rn
  "import xlsxwriter\|import psutil\|import memory_profiler"
  siege_utilities/ --include="*.py"` returns 0 matches. Closes #1179.

### Changed

- **BREAKING (packaging):** the native GDAL/OGR Python bindings (`gdal`) are now
  a dedicated optional `[gdal]` extra and are no longer pulled in by `[geo]` or
  `[all]`. The OSGeo `gdal` wheel requires a matching system `libgdal` +
  `gdal-config` and must be pinned to the installed libgdal version, which is
  unavailable on Databricks / Lambda / serverless and on CI jobs that exercise
  the documented no-GDAL path. The pure-Python geo path
  (geopandas/shapely/pyproj/fiona, bundled-GDAL wheels) continues to work via
  `[geo]` with no system GDAL. To install the native OSGeo bindings, pin to your
  system libgdal — the path CI exercises (a bare `[geo,gdal]` resolves the newest
  `gdal` in `>=3.6,<4` and fails to build against an older libgdal):

  ```bash
  pip install siege-utilities[geo]
  pip install "gdal==$(gdal-config --version)"
  ```

### Fixed

- The Django test settings and the GeoDjango-availability guards in nine test
  files now degrade cleanly when the GDAL shared library is absent **without**
  swallowing unrelated errors. `django.contrib.gis.gdal` raises
  `ImproperlyConfigured` ("Could not find the GDAL library") — not
  `ImportError`/`RuntimeError` — so the original guards aborted on no-GDAL
  runners; a subsequent broad `except Exception` over-corrected and would have
  hidden a real Django/GIS misconfiguration. The guards now catch exactly
  `(ImproperlyConfigured, ImportError, OSError)` (plus `RuntimeError` in the test
  guards), so a real misconfig surfaces loudly (writing-code:7).
- **`siege_geo` migration 0006 no longer re-adds `RedistrictingPlan.state`, which broke a fresh `migrate` with `DuplicateColumn`.**
  Migration 0005 already adds `redistrictingplan.state` (identical `ForeignKey` definition); 0006 added it a second time. On an already-migrated database the second `AddField` was a no-op, but on a fresh database (CI, new deploys) it ran `ALTER TABLE siege_geo_redistrictingplan ADD COLUMN state_id` on a column 0005 had just created, aborting the whole migration graph. `state` is now owned solely by 0005; 0006 keeps its four genuinely-new fields (`effective_from`, `effective_to`, `superseded_by`, `court_case`). Model state is unchanged. A new static guard `tests/test_geo_migration_graph.py` fails if any `(model, field)` is `AddField`-ed twice without an intervening removal, so this bug class cannot recur.

## [3.23.0] - 2026-06-19

Tag `v3.23.0` (`09bd9cac`, on `main`). Uploaded to PyPI 2026-06-20. The
Nexus wheel with this version number is not this tag (#1401).

- Fixes from a hostile review: the lazy loader distinguishes a missing
  dependency from an internal import bug (#1041); dead `shell=True`
  subprocess helper removed (#1042); the GA connector raises on missing
  credentials (#1043); `RDHProvider` raises `BoundaryFetchError` instead of
  returning `None` (#1044); overlay registry constructor errors propagate
  (#1045); reporting raises on missing ReportLab (#1046); `quote_ident`
  docstring corrected (#1047); config fallbacks log warnings (#1048).
- Packaging: `exclude-package-data` for Finder `" 2.py"` copies (#1049). It
  filters data files only, not modules; see #1420.
- CI: the `build` and `release` jobs no longer depend on the test jobs.
  Since #1419, publishing waits for the full CI run on the tag.

## [3.22.1] - 2026-06-04

Tag `v3.22.1` (`4ce78f52`, on `main`). Uploaded to PyPI 2026-06-20.

- `dir(siege_utilities)` no longer raises `NameError`, and the `connectors`
  package is registered in the lazy-import table (#1038).

## [3.22.0] - 2026-06-03

Tag `v3.22.0` (`a53f5cf1`, on `main`). Uploaded to PyPI 2026-06-04. The
wheel contains two Finder duplicates,
`examples/enhanced_features_demo 2.py` and
`geo/django/migrations/0010_seat_state_constraint 2.py` (#1420).

- New `connectors/` package (`ConnectorProtocol`, `UpsertResult`,
  `UpsertError`) (#1011); HubSpot, Zoho and Dynamics OAuth providers (#1014).
- Geo: GST geocoding helpers (#515), IRS SOI files (#539), DuckDB and Shapely
  areal-interpolation backends (#986), pure-numpy choropleth classification
  (#987), `from_geodataframe()` and `engine=` on boundary providers (#988).
- Fixes: HTTP session lifecycle (#979), CRS agreement before spatial joins
  (#976), equal-area compactness (#975), atomic file writes (#978).

## [3.21.0] - 2026-06-01

Tag `v3.21.0` (`7764b35d`, on `main`). **Not published to PyPI** and has no
GitHub release; a wheel exists on Nexus only (#1419). See RELEASING.md.

- Architectural principles codified and the developer docs aligned (#953,
  #955).
- SU-1/SU-2 sweep: return-empty-on-error removed in config, distributed,
  files, survey, geo providers and examples (#959-#961); `__all__` added
  across the package; star imports converted to lazy loading (#962);
  credential files written `0o600` (#950); large HTTP downloads streamed with
  a size cap (#910).

## [3.20.0] - 2026-05-30

Tag `v3.20.0` (`bd187ce4`, on `main`). Uploaded to PyPI 2026-06-20.

- **BREAKING:** functions in analytics, config, data/statistics, distributed,
  files, geo and reporting that returned empty results on failure now raise
  (SU-1). Callers that tested for an empty DataFrame, `{}`, `None` or `False`
  need exception handling instead.
- `__all__` completeness and annotation fixes (SU-2); `examples/` held to
  library standards (SU-3); `raise ... from e` throughout.

## [3.19.0] - 2026-05-28

Tag `v3.19.0` points at `75c8125f`, a version-string-only commit made on
2026-06-19 on top of `main`@`13a2653f` (2026-05-28); `75c8125f` is not on
`main`. Uploaded to PyPI 2026-06-20 from that commit. See RELEASING.md.

- Census table catalog with caching and search; `VARIABLE_GROUPS`
  deprecated in favour of `CensusCatalog` (SU#601-606).
- Place history with seats, demographics, urbanicity and events overlays
  (SU#607-612); NCES urbanicity batch classification (SU#615-616); NLRB
  clients and models (SU#617-621).
- Batch geocoding with Census, Nominatim and TAMU backends and fallback
  chaining (SU#622-626); codification pipeline (SU#627-632); Redistricting
  Data Hub catalog, plan lifecycle and precinct-to-VTD reconciliation
  (SU#633-636).
- Hostile-review fixes: SQL-injection and credential-exposure surfaces
  closed, silent `except: pass` sites narrowed (SU#558-761).

## [3.18.0] - 2026-05-26

Tag `v3.18.0` (`6eec45d9`, on `main`). Uploaded to PyPI 2026-06-20.

- Identifiers, schema `MigrationRunner`, the `political` namespace and its
  SQL migrations (#381). No wheel shipped those SQL files until #1420.
- Geo boundary models: TribalArea, CountySubdivision, PUMA and special
  districts (SU#535, SU#551); `RedistrictingPlan.plan_status` (SU#552);
  migrations 0006-0009.
- `detect_crs` and axis-order-aware `reproject_geom` (SU#546), format
  detection (SU#545), `.swmz` reader (SU#547); QCEW and NCES file lifts
  (SU#533, SU#534); Trino federation and OSS Unity Catalog external tables
  (#521).

## [3.17.2] - 2026-05-14

Patch release: hydra is an optional extra; importing siege_utilities without it must not emit a misleading "Pydantic config system" warning. Closes #498.

### Fixed

- **Hydra absence no longer surfaces as "Could not import Pydantic config system"** (#498).
  `siege_utilities/config/__init__.py` had `from .hydra_manager import HydraConfigManager` inside the pydantic try block. When hydra was absent, the whole block failed and emitted a WARNING blaming pydantic. The eager hydra-manager import is now in its own narrow try/except; hydra absence drops to DEBUG (it's an optional `[config-extras]` extra), and the dependency wrapper cites `hydra-core` / `omegaconf` rather than `pydantic` when the consumer tries to use `HydraConfigManager`.

  writing-code:8 (conditional-import callsite hygiene) territory. Three regression tests in `tests/test_config_hydra_optional.py` pin the new behavior.

## [3.17.1] - 2026-05-14

Patch release: package-hygiene fix surfaced by the v3.17.0 consumer-side verification (proposed claude-configs-public writing-releases:5).

### Fixed

- **`scripts/`, `tests/`, `docs/` no longer ship to `site-packages` root** (#496):
  setuptools `find_packages(include=["*"])` was matching every directory
  containing `.py` files at the repo root. `pip install siege-utilities`
  was installing `site-packages/scripts/` as a top-level package, polluting
  every downstream venv (a user could `from scripts import release_manager`
  and collide with their own top-level `scripts/` package). Pre-existing
  in v3.16.0 and earlier; v3.17.0 added `check_unbounded_io.py` to the
  polluted namespace.

  Fix: explicit `exclude` in `[tool.setuptools.packages.find]` for
  `scripts*`, `tests*`, `docs*`. Wheel verified post-fix: zero matches
  for those prefixes.

  Surfaced by the v3.17.0 consumer-side verification per the proposed
  writing-releases:5 rule: source-side green (25 CI jobs pass; twine
  check pass; scanner clean) but two real consumer-side bugs reached
  PyPI. Recurrence 3 of LESSON 323a0f5 family in the rule's originating
  arc.

## [3.17.0] - 2026-05-14

Minor release rolling up a 12-PR rule-cohort fix-exercise session against
claude-configs-public v2.2.0 through v2.6.0. New scanner `writing-code:15`
(unbounded blocking I/O) wired into CI. Four BREAKING changes to specific
public surfaces, each cited against the rule that drove the change.

### Added

- **writing-code:15 unbounded-I/O ratchet** (`scripts/check_unbounded_io.py`, #492):
  AST scanner that flags any `subprocess.run` / `subprocess.check_output` /
  `subprocess.check_call` / `requests.{get,post,...}` / `urllib.request.urlopen`
  / `socket.create_connection` / `sqlite3.connect` call that lacks an
  explicit `timeout=` kwarg. Every unbounded blocking call is a DoS
  primitive against the caller's process. Wired into CI as a new job
  (`unbounded-io-check`) that runs against the full repo on every PR.
  Per claude-configs-public v2.6.0 writing-code:15 ratification.
- **Sprint C gazetteers** (#470, closes #454): `CensusGazetteer` + `WikidataGazetteer`
  under `siege_utilities/geo/gazetteers/`. Two-step lookup against the
  Census Geocoder + TIGERWeb for US administrative places; SPARQL +
  Overpass for non-administrative places via Wikidata + OSM. Includes
  OSM way-segment stitching for split-outer multipolygon relations.
- **15 `_add_*_slide` methods return `Slide`** (#487, #492, closes #485):
  `PowerPointGenerator` private methods now return the python-pptx
  `Slide` object instead of `None`. Class docstring documents the
  convention. Per writing-code:11 floor (a) inspectable return value.
- **`_ENGINE_MAP` module-load-time exhaustiveness assertion** (#492):
  `engines/dataframe_engine.py` validates the engine-name map covers
  every Engine enum member at import time. New engine added without
  map entry now fails-fast at import, not lazily at lookup.

### Security

- **`databricks.lakebase` + `databricks.unity_catalog` input validation** (#482):
  SQL identifier validation in `build_foreign_table_sql`; shell injection
  prevention in `build_lakebase_psql_command` via `validate_sql_identifier`
  + `shlex.quote`. `build_pgpass_entry` correctly escapes `:` and `\` in
  passwords (previously emitted malformed pgpass lines on special chars).
- **`credential_manager` silent-swallow drain** (#484): five `except: pass`
  patterns narrowed; backend dispatch distinguishes "credential not found"
  from "credential lookup errored" via `op` exit code as trust boundary.

### Changed

- **Bounded blocking I/O across the library and scripts** (#492, writing-code:15): 55
  unbounded `subprocess.run` / `check_output` / `urlopen` /
  `sqlite3.connect` call sites now declare explicit timeouts. Per-call
  defaults reflect the operation (`git`/`hdfs`/`twine check` = 30-60s;
  `pip install` = 300s; `setup.py` build / `twine upload` / test
  runner = 600s; HTTP downloads = 60s; SQLite lock-wait = 10s; `op`
  CLI = 60s for biometric prompts). Sites that previously could hang
  the caller's process indefinitely now surface failure instead.
- **`DataFrameEngine.multi_assign` produces layer-prefixed columns** (#492, closes #473):
  Previously chained `assign_boundaries` without renaming — second join
  silently overwrote the first layer's `geoid`/`name`/etc. when TIGER
  layers shared column names. Now every polygon-side column is prefixed
  `{layer_name}_*`. Documented behavior now matches code.
- **Em-dash and other AI-typographic punctuation removed** (#478, #492):
  Per writing-prose:1, across `engines/dataframe_engine.py`,
  `geo/spatial_data.py`, `analytics/vista_social.py`, `core/sql_safety.py`,
  and all 8 `survey/*.py` files (~70+ ASCII conversions).
- **Cross-module return-type annotations corrected** (#492): five sites on
  `discover_boundary_types`, `get_available_boundary_types`,
  `get_available_state_fips`, `get_state_abbreviations` were annotated
  `List[str]` but always returned `Dict[str, str]` at runtime. Type
  stubs now match reality.
- **History-reference sweep** (#476, writing-code:2): PR/issue/commit
  references purged from code comments and docstrings across
  `engines/dataframe_engine.py` and `geo/spatial_data.py`. Per
  writing-code:2: code documentation must not reference git history.
- **`assign_boundaries` and `multi_assign` docstrings reflect actual behavior** (#472, #474):
  Two docstring-vs-code mismatches in `DataFrameEngine`.
  `assign_boundaries` was documented `predicate='contains'` but used
  `'within'`; `multi_assign` claimed layer-prefixed columns that #492
  delivered.
- **`_ensure_sedona` emits observable signal on every path** (#487):
  Three states (already-registered, sedona-disabled, fresh-registration)
  each log at DEBUG. Per writing-code:11 floor (b) audit-trail.
- **`spatial_data.py` failure-mode contract sweep** (#478, #489): consistent
  failure-mode contract across `GovernmentDataSource._get_dataset_metadata`,
  `OpenStreetMapDataSource.download_osm_data`, and related
  metadata-fetch surfaces. Per writing-code:13.
- **`databricks.get_dbutils` content-distinguishable dispatch** (#491):
  Two-path import (`pyspark.dbutils` vs IPython namespace) now uses
  module-presence checks rather than `try/except` for branching. Per
  writing-code:14 (no exception-as-dispatch when content is
  distinguishable).
- **`init_logger` deprecation note** (#492): `init_logger` is a
  get-or-create alias for `get_logger` despite its name suggesting
  first-time setup. Docstring marker `.. deprecated::` directs callers
  to `configure_shared_logging` + `get_logger`.

### Fixed

- **`flatten_json_column_and_join_back_to_df` corrupt-record paths** (#492):
  Both fallback branches wrap `validate_json` as a Spark UDF before
  passing to `.otherwise()`. Plain Python call had been evaluated once
  at plan-build time with a `Column` object, producing constant
  `lit(None)` per row instead of per-row validation.
- **`testing.environment.check_java_version` subprocess timeout** (#492):
  Was unbounded; a hung JDK process would cascade through
  `setup_spark_environment` → `quick_environment_setup` indefinitely.
  Now `timeout=10`.
- **`vista_social` history-reference scrub** (#492): docstring references
  to `issue #306` / `PR #433` / `Phase-3 sweep` purged per writing-code:2.
- **`scan_unbounded_io.py` self-greppable regression** (#492): scanner
  source includes a comment hash for itself; a revert that drops the
  UDF wrapping turns the regression test red.

### BREAKING

**From the v2.3.0 fix exercise (PR #487):**

- **`siege_utilities.databricks.ensure_secret_scope`** now returns the scope name (`str`) instead of `True`. Callers asserting on the bool return need to update; callers ignoring the return value are unaffected.
- **`siege_utilities.databricks.put_secret`** now returns the scope-qualified key (`str`, e.g. `"my-scope/my-key"`) instead of `True`. Callers asserting on the bool return need to update; callers ignoring the return value are unaffected.
- **`siege_utilities.databricks.runtime_secret_exists`** no longer catches `Exception` and silently returns `False` on lookup errors. The function now propagates the underlying exception (scope-missing, auth-denied, etc.) so the caller can distinguish "key not present in scope" from "lookup failed entirely." Callers relying on the silent-False on lookup errors need to wrap in their own exception handler or pre-check scope existence.

All three are public-API changes per `__all__` in `siege_utilities.databricks` and the top-level `siege_utilities` namespace. The new contracts are stricter (more informative returns; no silent error swallowing) but break callers depending on the previous shapes. Drift is intentional: the previous contracts violated [`writing-code:7`](https://github.com/siege-analytics/claude-configs-public/blob/main/skills/_writing-code-rules.md) (silent error swallowing) and [`writing-code:11`](https://github.com/siege-analytics/claude-configs-public/blob/main/skills/_writing-code-rules.md) (no silent processes) from claude-configs-public v2.3.0.

**From the v2.3.1 fix exercise (PR #489):**

- **`siege_utilities.reporting.PowerPointGenerator.generate_powerpoint_presentation`** now returns `Path` (the saved file location) instead of `bool`. Raises on any python-pptx or filesystem error. Consistent with sibling `create_*_presentation` methods per [claude-configs-public v2.3.1 writing-code:13](https://github.com/siege-analytics/claude-configs-public) (sibling methods within a class follow the same failure-mode contract). Callers using the bool return need to switch to try/except + Path; callers ignoring the return value are unaffected. The bundled example in `siege_utilities/reporting/examples/comprehensive_mapping_example.py` was updated as part of the change.
- **`siege_utilities.geo.spatial_data.GovernmentDataSource._get_dataset_metadata`** now raises `SpatialDataError` on HTTP non-2xx instead of returning `None`. Per writing-code:13 (consistent failure-mode contract), the mixed contract (return None for HTTP non-2xx, raise for transport/parse errors) collapsed to a single raise-everything-non-success contract. The private method's contract change is invisible to external consumers; the public `download_dataset` caller's contract is unchanged.

**From bugfix/logging-silent-nullhandler-fallback (PR #480):**

- **`LoggerManager._create_rotating_file_handler` now raises `OSError`** (or subclass: `PermissionError`, `FileNotFoundError`, etc.) on failure instead of silently substituting `logging.NullHandler()`. Previous behavior masked permission-denied / disk-full / invalid-path failures: the caller asked for file logging, the directory was unwritable, the call succeeded silently, and no logs were ever written. Callers configuring file logging must now handle `OSError` from `configure_shared_logging` / `init_logger` / `get_logger`. Per writing-code:11: file-handler creation failures are now observable rather than swallowed.

Drift is intentional and traceable: each BREAKING entry cites the rule that drove it. Per claude-configs-public v2.3.1 writing-releases:1 composition discipline, BREAKING-changelog entries land as separate commits on the fix-exercise PRs, composing writing-code:13 / writing-code:11 with writing-releases:1 without losing per-rule attribution.

## [3.16.0] - 2026-05-13

Minor release rolling up the post-v3.15.1 backlog and a six-round
hostile code review of that work.

### Added

- **Sprint B connector test coverage** (#459, #463): mock-test suites for
  `snowflake_connector`, `facebook_business`, `datadotworld_connector`,
  `vista_social`, and `google_workspace`, plus a live-API smoke
  addition to the existing `google_analytics` suite. All live-API
  tests are gated behind `@pytest.mark.requires_api_key` and skip
  when `~/.siege-test-credentials.yaml` is absent. Documentation at
  `docs/testing/sprint-b-credentials.md`.
- **Sprint E Phase 1 invariants doc** (#462): `docs/engines/INVARIANTS.md`
  defines what cross-engine `DataFrameEngine` behaviour is mandatory
  vs. allowed to differ across PandasEngine, DuckDBEngine, SparkEngine,
  and PostGISEngine. Hypothesis-based skeleton property test that
  actually crosses an engine boundary (pandas vs. raw DuckDB SQL).

### Changed

- **NCES populator vectorisation** (#461): the three
  `NCESPopulationService` methods (`populate_locale_boundaries`,
  `populate_school_locations`, `enrich_school_districts`) pre-fetch
  existing rows into a dict keyed by the unique-together tuple,
  collapsing N+1 SELECT patterns to a single SELECT plus batched
  `bulk_update`. `objects_to_update` lists now flush every
  `batch_size` rows mid-loop so memory growth is bounded. `bulk_update`
  bypasses Django's `auto_now=True`, so `updated_at` is set explicitly
  via `timezone.now()` and included in the update field list.
  `enrich_school_districts` now accepts a `batch_size` keyword argument
  matching the other two methods.
- **PostGIS upload via `executemany`** (#461): replaces per-row
  `cursor.execute` with batched `executemany` and pandas-level
  geometry extraction.
- **PostGIS `execute_spatial_query` uses `gpd.read_postgis`** (#465):
  the previous manual-fetch path returned a non-geo frame with raw
  WKB bytes in the geometry column. `gpd.read_postgis` decodes
  geometry and picks up SRID from the geometry column metadata.
  SELECT and non-SELECT branches each have their own
  try/except/rollback so a failed read does not leave the connection
  in an aborted-transaction state.
- **DuckDB upload via explicit `register`/`unregister`** (#465):
  `DuckDBConnector.upload_spatial_data` and
  `_convert_to_duckdb` no longer rely on duckdb's replacement scan
  finding `df` in the caller frame. The unregister call is wrapped
  so it cannot mask the original exception.
- **`DataFrameEngine.groupby_agg` agg-name validation** (#465):
  all four engines now route through the shared
  `_validate_agg_names` helper at the top of `groupby_agg`. Unknown
  agg names raise `ValueError` consistently; empty `agg_dict` raises
  with the same shape; `avg` is normalised to `mean` so the
  documented synonym works everywhere.
- **`spatial_transformations._convert_to_postgis` vectorised**
  (#461): the SQL-file generator builds the line set with
  `Series.apply` and string concatenation instead of an `iterrows`
  loop. Output is byte-identical to the old path.

### Fixed

- **Bulk_update timestamp regression** (#464, #465): the in-loop
  flush path is exercised by Django-backed tests under
  `requires_api_key`-style gating (`pytest.mark.django_db` plus
  GDAL skipif) seeding `batch_size + N` rows so both the in-loop
  and the post-loop bulk_update branches are hit.
- **Perf test fraud** (#465): `tests/perf/test_iterrows_regressions.py`
  now imports and drives `SpatialDataTransformer._convert_to_postgis`
  rather than re-inlining the algorithm. A revert of the production
  vectorisation now turns the test red.
- **Cross-engine property test fraud** (#465): the skeleton compared
  `PandasEngine` to `DuckDBEngine`, but `DuckDBEngine.groupby_agg`
  passes pandas DataFrames straight through to pandas. The test could
  not detect a divergence. Rewritten to compare PandasEngine's output
  to raw DuckDB SQL via `duckdb.connect`, parametrised across
  `sum`/`mean`/`min`/`max`/`count`. Added fixed-case tests pinning
  the documented `sum`-of-all-NaN-is-0.0 and `count`-excludes-NaN
  invariants.
- **`api_credentials` fixture polarity** (#465): malformed YAML now
  raises via `pytest.fail` instead of skipping silently.

### Sprint summary

- Sprint A (#452): reliability fixes -- shipped in v3.15.1.
- Sprint B (#453): connector test coverage -- complete.
- Sprint C (#454): Census + Wikidata gazetteers -- deferred per the
  ticket's own reactive-only guidance; remains open as a placeholder.
- Sprint D (#455): iterrows vectorisation -- complete; perf benchmarks
  reframed as correctness checks.
- Sprint E (#456): cross-engine invariants -- Phase 1 (design doc +
  skeleton) complete; Phase 2 and Phase 3 to be filed.

## [3.15.1] - 2026-05-12

Patch release: Sprint A reliability fixes (#452, shipped via #457). Nine
small correctness improvements flagged in the 2026-05-08 hostile review
but deferred from v3.15.0. Each fix carries a regression test in
`tests/test_sprint_a_reliability.py`.

### Fixed

- **`survey/crosstab.build_chain`** rejects empty / schema-incompatible
  input with `CrosstabInputError` instead of returning a silent blank
  `Chain` indistinguishable from "no significant results."
- **`engines/dataframe_engine.SparkEngine.groupby_agg`** validates
  aggregation function names against a known set; unknown names raise
  `ValueError` up-front instead of cryptic `AttributeError` from
  `getattr(F, func)` deep in the Spark call stack.
- **`survey/weights.apply_rim_weights`** pre-validates target columns
  and categories before handing off to weightipy, which otherwise fails
  to converge with an opaque message after a long run. NaN target keys
  are skipped (NaN != NaN was tripping false positives).
- **`analytics/google_analytics`** validates GA date parameters as
  `YYYY-MM-DD` or recognized relative keyword (`today`, `yesterday`,
  `NdaysAgo`) before the API call. Docstrings now state that GA dates
  are interpreted in the property's configured timezone.
- **`reporting/report_generator`** escapes `<` and `&` in user text
  before passing to ReportLab `Paragraph` at every call site
  (mini-HTML parser would otherwise crash on `Q&A` / `<3`-style
  content). Applies to titles, text sections, bullets, image / map
  descriptions, and the default-section fallback.
- **`reporting/powerpoint_generator`** appends a `uuid4` fragment to
  the timestamp filename so two reports generated in the same second
  no longer overwrite each other (cron batch hazard).
- **`reporting/report_generator.generate_pdf_report`** pre-checks
  output-directory writability and builds the PDF into a sibling
  `.part` temp before `os.replace` into the final path. Partial PDFs
  no longer appear on disk on failure; the temp is cleaned up on
  rename error.
- **`config/credential_manager._redact`** carves out 40-char Git
  SHA-1s from the "long hex run" redaction rule so commit IDs pass
  through in error messages, while still redacting other long hex
  tokens and base64/JWT-style secrets.

### Notes

- IDML `add_text_frame` `style_name` parameter was already addressed in
  v3.15.0 (a525ba2); verified and tested in this release.
- `scripts/check_no_stub_docstrings.py` / `scripts/check_lazy_imports.py`
  remain clean.

## [3.15.0] - 2026-05-11

A combined feature + hardening release. Five new substantive surfaces
(grid utilities, gazetteers, hex cartograms, NL→geometry resolver) plus
the full landing of the 2026-05-08 hostile code review (15 Blockers,
≈11 Major-tier findings, 20+ CodeRabbit follow-ups, stub-docstring
cleanup).

### Added — new public surfaces

- **H3 + S2 grid utilities** with grid-agnostic dispatcher (`#438`):
  `siege_utilities.geo.grids.index_points` / `index_polygon` /
  `infer_grid`. Pass `resolution=` for H3, `level=` for S2, or
  `grid=` explicit. Wired through the multi-engine
  `DataFrameEngine.index_points` / `index_polygon` (`#439`).
- **Hex cartograms** (`#440`) — `siege_utilities.reporting.hex_cartogram`
  with `hex_tile_layout`, `hex_tile_map`, three algorithms
  (`Algorithm.GREEDY` / `HUNGARIAN` / `ANNEALING`) and three sizing
  modes (`Sizing.EQUAL` / `VALUE_PROPORTIONAL` / `VALUE_SQRT`).
  Connected-component splitting handles non-contiguous admin sets
  (CONUS + AK + HI).
- **Gazetteer protocol** (`#441` + `#442`) —
  `siege_utilities.geo.gazetteers`: a typed `Gazetteer` Protocol with
  `lookup` / `search`, two backends:
  - `WklsGazetteer` (Overture Maps admin boundaries via embedded
    sedonadb, no API key, no rate limit).
  - `NominatimGazetteer` (geopy wrapper requesting
    `geometry='geojson'`).
  Plus `resolve_gazetteer(prefer='wkls' | 'nominatim')` factory and
  typed error hierarchy (`GazetteerError` / `NotFoundError` /
  `AmbiguousError` / `BackendError`).
- **`etter_to_geometry` resolver** (`#447`) —
  `siege_utilities.geo.providers.etter_to_geometry`. Turns an Etter
  `EtterFilter` plus a `Gazetteer` into a shapely geometry. Three
  relation-semantics modes:
  - `RelationSemantics.BOUNDED` (default) — finite directional buffer
    suitable for indexed-lookup workloads.
  - `RelationSemantics.HALFPLANE` — unbounded halfplane clipped to
    world bbox.
  - `RelationSemantics.CONTAINS_CENTROID` — returns a
    `PointPredicate` callable instead of a polygon.
- **End-to-end NL→geometry showcase notebook** (`#448`) —
  `notebooks/spatial/07_natural_language_to_geometry.ipynb` chains
  Gazetteer → Etter → resolver → grid dispatcher in one demo.

### Security & correctness

- **SQL injection sweep** (`#443` B1) — parameterized or
  allow-list-validated identifier interpolation at 8 sites across
  DuckDB, Snowflake, PostGIS, and Spark/Sedona.
- **Zip-slip protection** (`#443` B2) — `unzip_file_to_directory`
  now validates AND extracts per member; previous validate-then-
  `extractall` ignored the check.
- **`run_command(unsafe=True)` no longer implies `shell=True`**
  (`#443` B4) — the two are now orthogonal; argv-level execution
  preserved for safety even when bypassing the allow-list.
- **SSL `verify=False` fallback is now opt-in** (`#444`) — controlled
  by `SIEGE_INSECURE_SSL=1`. Previously the spatial-data downloader
  silently disabled verification on every SSL error, which is exactly
  the case a MITM proxy creates.
- **Env-path traversal guard** (`#444`) — `SIEGE_OUTPUT`,
  `SIEGE_DATA`, `SIEGE_CACHE` etc. refuse paths outside `$HOME` by
  default; `SIEGE_ALLOW_UNSAFE_PATHS=1` to override.
- **`_slugify_client_name`** (`#444`) — branding directory names are
  now allow-list normalised. Previously `replace(' ', '_')` left
  `../` and OS path separators free to escape `config_dir`.
- **Platform-aware Liberation font lookup** (`#444`) — was hardcoded
  to `/usr/share/fonts/truetype/liberation` (Linux-only).
- **`print()` log fallbacks removed** (`#444`) — `geo/geocoding.py`
  and `providers/census_geocoder.py` previously bypassed user
  logging config when the package-level helpers couldn't be
  imported. Stdlib `logging.getLogger` is a hard requirement now.
- **PostGIS uploads pass SRID** (`#443` review-followup) —
  `PostGISConnector.upload_spatial_data` now calls
  `ST_GeomFromText(wkt, srid)`. Previously the 1-arg form returned
  SRID=0 and failed against `_create_spatial_table`'s
  `GEOMETRY(<type>, <srid>)` constraint.
- **DuckDBConnector / PostGISConnector init repair** (`#443` B5) —
  both classes used `self.user_config` before initialising it and
  crashed on construction. Now actually usable.
- **DuckDB connection lifecycle** (`#443` B6) —
  `SpatialDataTransformer._convert_to_duckdb` wraps `duckdb.connect`
  in a context manager.
- **NaN-drop fix in `apportion`** (`#443` B8) — zero-area source
  polygons are detected and logged BEFORE `gpd.overlay`; previously
  they silently disappeared from the weighted aggregation.
- **`to_geodataframe` IndexError fix** (`#443` B10) — predicate
  evaluated on the dropna result, not on `len(df)`.
- **Survey significance SE underflow** (`#443` B9) — guard
  tightened from `se == 0` to `not finite or se <= 1e-12` so
  underflowed-but-nonzero SEs don't produce inf/NaN z-scores.

### Changed — architecture

- **`BoundaryRetrievalError` now inherits from `SiegeGeoError`**
  (`#445`) — `except SiegeError` now catches the entire geo
  exception family. Previously this stood alone outside the
  documented hierarchy.
- **Spark temp views get uuid-suffixed names** (`#445`) — 8 sites
  (`spatial_join`, `buffer`, `distance`, `assign_boundaries`,
  `nearest`). Concurrent calls no longer clobber each other's
  catalog state.
- **`apportion` NaN-drop detection moved to pre-overlay** (`#445`).
- **matplotlib figure cleanup in `try/finally`** (`#445`) — leaks
  on `savefig()` exceptions are gone.
- **Cache LRU + atomic write** (`#445`) —
  `siege_utilities.cache.ensure_sample_dataset` enforces a per-call
  size budget (default 5 GiB; configurable via
  `SIEGE_UTILITIES_CACHE_MAX_BYTES`) and atomic-renames via
  `tempfile.mkstemp` instead of a predictable `.part` filename.

### Tooling

- **`scripts/check_no_stub_docstrings.py`** — CI gate that fails
  any new placeholder docstring (`"Description needed"`,
  `"Auto-discovered and available"`). Initial backlog of 18
  placeholders rewritten in `#449`; baseline drained to `{}`.
- **`scripts/check_lazy_imports.py`** — CI gate that verifies every
  `_LAZY_IMPORTS` registry entry resolves to a real attribute.
  Tolerates optional-dep failures; fails on registry drift.
- **`siege_utilities.core.sql_safety`** extended:
  `validate_sql_identifier_in(name, allowed)`,
  `escape_sql_string_literal(value)`, and `allow_dotted=True`.
- **`[credentials]` extra populated** (`#444`) — now pulls
  `keyring>=24.0.0` so `pip install siege-utilities[credentials]`
  isn't a no-op.

### Notable behaviour changes (for library consumers)

- `SIEGE_INSECURE_SSL=1` is required to restore the legacy
  verify=False fallback in `siege_utilities/geo/spatial_data.py`.
- `SIEGE_ALLOW_UNSAFE_PATHS=1` is required for any `SIEGE_*` env-var
  path outside `$HOME` (CI / Docker setups pointing at `/data` or
  `/var/cache/X` need this).
- `siege_utilities.cache.ensure_sample_dataset` evicts LRU when the
  cache exceeds 5 GiB; tune via `SIEGE_UTILITIES_CACHE_MAX_BYTES`.
- Connector identifiers (`table_name`, `schema`, column names) are
  now validated against `[A-Za-z_][A-Za-z0-9_]*`. Identifiers
  containing spaces / dashes raise `ValueError` rather than landing
  in SQL.
- Nominatim timestamps are timezone-aware (`datetime.now(timezone.utc)`).
  Code comparing returned timestamps to naive `datetime.now()` will
  raise `TypeError` — call `isoformat()` or use tz-aware comparisons.
- `BoundaryRetrievalError` now inherits from `SiegeGeoError`. Code
  catching `except BoundaryRetrievalError` still works; broader
  `except SiegeError` now catches it where it didn't before. Net
  additive.

### Added — ELE-2415 library audit

- **Typed exception hierarchies** across silent-swallow sites in `reporting/` and `geo/`:
  - `siege_utilities.reporting.ReportingConfigError` (new) — raised by top-level
    `export_branding_config` / `import_branding_config` / `export_chart_type_config`
    instead of returning `False` on failure.
  - `siege_utilities.reporting.chart_types.UnknownChartTypeError` /
    `ChartParameterError` / `ChartCreationError` — raised by
    `ChartTypeRegistry.create_chart()` and `validate_chart_parameters()`
    instead of returning `None` / `False`.
  - `siege_utilities.reporting.client_branding.ClientBrandingError` /
    `ClientBrandingNotFoundError` — raised by `ClientBrandingManager`
    methods for unexpected I/O and missing-client paths.
  - `siege_utilities.geo.census_geocoder.CensusGeocodeError` — raised by
    `geocode_single()` / `geocode_batch()` on API/network failure. Previously,
    failures returned `CensusGeocodeResult(matched=False)`, indistinguishable
    from genuine no-match results.
  - `siege_utilities.geo.spatial_data.SpatialDataError` — raised by
    `GovernmentDataSource` and `OpenStreetMapDataSource` download helpers on
    HTTP/parse failures instead of returning `None`.

  All new exceptions use `raise ... from e` chaining. See
  `docs/FAILURE_MODES.md` (pattern CC1) for the full catalog.

- **Survey waves subsystem** (ELE-2440 / D7 part 2):
  - `siege_utilities.survey.Wave` — one fielding: `id`, `date`, optional
    respondent-level `df`, optional per-wave `stack` and `weight_scheme`.
  - `siege_utilities.survey.WaveSet` — ordered set of Waves with
    `compare_chain(row_var, break_vars=…)` returning a LONGITUDINAL Chain
    aligned across waves (columns = wave ids in date order, trailing Δ
    column when ≥2 waves).
  - `siege_utilities.survey.waves.compare_waves` — primitive the WaveSet
    method delegates to; raises `WavesError` on empty WaveSet or missing
    per-wave DataFrame.
  - `siege_utilities.reporting.wave_charts` — `trend_chart` and `heatmap`
    rendering helpers consuming a LONGITUDINAL Chain.

  Completes the PollingAnalyzer migration path: longitudinal polling
  analysis is now a WaveSet composition on top of the survey primitives
  rather than a separate analyzer class.

- **Client ↔ Survey registry** (`siege_utilities.survey.registry`):
  - `WaveSet.client_id` — optional string keying into the branding /
    profile system or an external CRM.
  - `ClientSurveyRegistry` — in-memory map of ``client_id → {name →
    WaveSet}`` with `register` / `register_for` / `surveys_for` /
    `get_survey` / `require_survey` / `unregister` / `client_of`.
    Supports `"acme" in reg` and `("acme", "Tracker") in reg`
    membership checks; `len(reg)` counts all surveys across clients.
  - `ClientSurveyError` (subclass of `KeyError`) raised on missing
    lookups, duplicate survey names within a client, or registration
    without a client_id.

  Survey names are scoped per-client: ``("Acme", "Tracker Q2")`` and
  ``("Beacon", "Tracker Q2")`` coexist fine. Branding / display info
  stays in `reporting/client_branding`; the registry only answers
  "which surveys belong to this client".

### Documentation

- **`docs/INTENT.md`** — per-module purpose and 9 divergence candidates.
- **`docs/FAILURE_MODES.md`** — 5 cross-cutting anti-pattern categories (CC1–CC5)
  with per-module site inventory.
- **`docs/TEST_UPGRADES.md`** — coverage scorecard and 5 test-upgrade patterns
  (PU1–PU5); zero-coverage modules identified.
- **`docs/ARCHITECTURE.md`** — three-layer model (core → domain → consumers),
  imports-go-DOWN invariant.
- **`docs/adr/0001–0007`** — Architecture Decision Records covering Chain
  pipeline ownership, chart/map generator injection, BoundaryProvider
  registration, dataclass-vs-Pydantic, lazy-import convention, analytics
  location split, and model type location.
- **`docs/NOTEBOOKS.md`** — inventory of 27 notebooks, consolidation plan
  to 12 canonical + 7 focused specializations.

### Test coverage

New dedicated test modules for previously-untested code:
- `tests/test_admin_profile_manager.py` (16 tests)
- `tests/test_hygiene_generate_docstrings.py` (22 tests)
- `tests/test_files_paths.py` (28 tests)
- `tests/test_reporting_config_exports.py` (10 tests)
- `tests/test_chart_types_errors.py` (10 tests)
- `tests/test_client_branding_errors.py` (14 tests)
- `tests/test_census_geocoder_errors.py` (6 tests)
- `tests/test_spatial_data_errors.py` (7 tests)

### Changed

- `pytest-randomly`, `hypothesis`, `nbmake` added to `dev` extras.

### Migration notes

Callers that relied on the old silent-swallow behavior (checking for
`None` / `False` return) must migrate to `try/except` around the new
exception types. The exception types are subclasses of standard Python
exceptions (`LookupError`, `ValueError`, `RuntimeError`) so broad
existing handlers will still catch them.

## [3.13.0] - 2026-03-30

### Added
- **First-class geospatial in every DataFrame engine** — 5 spatial abstract methods (`read_spatial`, `spatial_join`, `buffer`, `distance`, `to_geodataframe`) + 2 concrete sugar methods (`point_in_polygon`, `dissolve`) in DataFrameEngine ABC. All 4 engines (Pandas, DuckDB, Spark, PostGIS) implement spatial operations using native capabilities.
- **SparkEngine Sedona integration** — `enable_sedona=True` parameter registers Apache Sedona UDFs for distributed spatial operations.
- **DuckDB spatial extension** — lazily activated via `_ensure_spatial()` for `ST_Read`, `ST_Buffer`, `ST_Distance`, etc.
- **Temporal political models (Phase A)** — `CongressionalTerm`, `Seat`, `StateElectionCalendar` Django models + Pydantic schemas + `populate_congressional_terms` management command.
- **Temporal event models (Phase B)** — `Race`, `RaceEvent`, `SpatioTemporalEvent`, `ReturnSnapshot` for election event tracking and progressive result reporting.
- **PlanDistrictAssignment (Phase C)** — GenericFK bridge mapping Seats to boundary polygons within redistricting plans.
- **Django migration 0005** — creates tables for all temporal, redistricting, and event models.
- **SpatiaLite geocoding cache** — `SpatiaLiteCache` for portable file-based caching of geocoding results, boundary lookups, and crosswalk mappings with bounding-box queries.
- **S3 boundary staging** — `stage_boundaries_s3` management command exports TIGER boundaries to MinIO in Parquet and GeoJSON formats.
- **Census API refactoring** — monolithic `census_api_client.py` split into `census/` subpackage (variable_registry, dataset_selector, api modules).
- **Papermill notebook test runner** — `test_notebooks.py` runs all 27 notebooks headlessly with dependency grouping (pure-python, geo, django, analytics, spark, credentials).
- **6 new notebooks** — NB22 (Temporal Political Models), NB23 (Redistricting Analysis), NB24 (DuckDB & Engine Abstraction), NB25 (SpatiaLite Cache & Geocoding), NB26 (International Boundaries / GADM), NB27 (Advanced Census MOE & NAICS/SOC).
- **SiegeSpatialError** exception class under `SiegeGeoError`.
- **boto3 optional dependency** in `[s3]` extras group.
- **papermill + nbformat** in `[notebooks]` and `dev` extras.
- **29 Django ORM tests** against PostGIS verifying CRUD, FK relationships, constraints, GenericFK, M2M, and model methods.
- **19 spatial engine tests** verifying Pandas and DuckDB spatial operations and cross-engine consistency.

### Fixed
- **PlanDistrictAssignment FK bug** — string reference `"temporal_political.Seat"` used wrong app label; fixed to direct `Seat` import.
- **NB10 generate_sample_ga_data()** — updated call signature and data key references for changed API.

### Changed
- **Notebook NB02/NB03** — added cross-reference notes clarifying scope overlap.
- **Notebook NB04** — added navigation note pointing to focused notebooks for specific subsystems.
- **Notebooks NB16/19/20** — moved to `integration` marker (require Spark/external downloads).

## [3.12.1] - 2026-03-22

### Fixed
- **Missing data exports** (su#328) — `data/__init__.py` missing 7 exports from `redistricting_data_hub`.
- **Name collisions** (su#329) — top-level `__init__.py` had two name collisions (`get_dataset_info`, `diagnose_environment`).
- **extras_require sync** (su#330) — `setup.py` extras out of sync with `pyproject.toml`.
- **Bare except clauses** (su#331) — replaced 19 bare `except:` with `except Exception:` across 7 files.
- **CONTRIBUTING.md test count** (su#332) — updated from 1884 to 3058.
- **CI contract allowlist** — updated for changed top-level API signatures.
- **geo-no-gdal CI lane** — updated ignore list for Django/Google-dependent test files.
- **F401/F841 lint violations** — cleaned up unused imports and variables across source and test files.

## [3.11.0] - 2026-03-22

### Added
- **Enterprise onboarding notebooks** — NB21 for branded PPT/PDF generation using `ChartGenerator` and `ClientBrandingManager`.
- **Commit-to-issue linkage script** — `scripts/link_commits_to_issues.py` for retroactive GitHub issue traceability.

## [3.10.0] - 2026-03-11

### Added
- **Vector chart export** — `ChartGenerator.save_figure_as_vector()` for SVG/EPS/PDF output.
  All 7 GA report chart functions gained `vector_export_path` parameter; `generate_ga_report_pdf()`
  gained `vector_export_dir` for batch SVG export (designer handoff for InDesign/Illustrator).
- **Period-over-period comparison** (su#304) — `create_period_comparison_chart()` overlays
  current vs prior period daily sessions with fill_between shading and change annotation.
  Prior daily data added to both `generate_sample_ga_data()` and `fetch_real_ga4_data()`.
- **Report cosmetic enhancements** (su#305) — GA term definitions footnote system after KPI
  and traffic tables, cover page logo support (`client_logo_path`/`company_logo_path`),
  dynamic section numbering across all report sections.
- **Raster chart export** — `generate_ga_report_pdf()` gained `raster_export_dir` parameter
  to save high-resolution PNG copies (300 DPI) of all 8 charts for presentations and web use.
- **Design kit export** — `export_design_kit()` produces a complete InDesign handoff package:
  SVG vector charts, PNG raster charts, CSV data tables, report narrative markdown, and
  metadata YAML with KPIs and file inventory.
- **SVG logo support** — Cover page logo auto-converts SVG to PNG via `cairosvg` for
  ReportLab compatibility (graceful fallback if cairosvg not installed).

### Fixed
- **GA4 API response parsing** (su#302, PR #299) — `dimension_headers`/`metric_headers`
  now read from the Response object (not Row objects). Metric columns coerced to numeric
  via `pd.to_numeric()` to fix `nlargest`/aggregation on string-typed values.

### Tests
- **GA4 connector tests** (PR #301) — 7 unit tests covering response parsing, numeric
  coercion, empty responses, dimensions-only, metrics-only, and unauthenticated state.

## [3.9.1] - 2026-03-10

### Fixed
- **Credential hygiene** — `.gitignore` blocks `*credentials*.json`, `*service_account*.json`,
  `*token*.json`, `*client_secret*.json`, `*.pem` from accidental commits.
- **Hardcoded credentials removed** — `database_connections.yaml` now uses `CHANGE_ME` placeholders.
- **Name collision fix** — `load_client_profile`/`save_client_profile`/`list_client_profiles`
  rename shims in `__init__.py` to avoid shadowing.
- **`get_download_directory()` signature** — fixed call in `files/__init__.py` and
  `reporting/__init__.py` to pass `username` arg, added `client_code` path handling.
- **`release_manager.py`** — now tracks `docs/source/conf_fast.py` version.
- **Geocoding log noise** — demoted `log_warning` to `log_debug` in `use_nominatim_geocoder`.
- **`get_available_survey_years`** — added alias in `geo/timeseries` for clarity
  (`get_available_years` still works).

## [3.9.0] - 2026-03-10

### Added
- **1Password integration for Google Workspace** — `GoogleWorkspaceClient.from_1password()`
  auto-detects OAuth client secret vs service account key from 1Password Document items.
  `get_google_oauth_document_from_1password()` in credential_manager.
- **URL helpers** — `GoogleWorkspaceClient.spreadsheet_url()`, `document_url()`,
  `presentation_url()`, `file_url()` static methods. Create functions now log live URLs.
- **folder_id support** — `create_spreadsheet()`, `create_document()`, `create_presentation()`
  accept `folder_id` to place files in a specific Drive folder at creation time.
- **Auth script** — `scripts/google_workspace_auth.py` with `--mode`, `--item`, `--vault`,
  `--account` CLI options. Supports both OAuth (browser) and service account (headless) modes.

### Fixed
- **Registry register() self-default bug** — re-registering an account with `is_default=True`
  no longer clears its own default flag.
- **from_service_account() null crash** — raises `ValueError` instead of `AttributeError`
  when 1Password returns no data.
- **credential_manager error logging** — `op` stderr now surfaced in error messages.

## [3.8.4] - 2026-03-09

### Added
- **Google Workspace write APIs** (su#289) — `GoogleWorkspaceClient` base client with
  OAuth2 and service account auth. Module-level functions for Sheets (`create_spreadsheet`,
  `write_dataframe`, `read_dataframe`), Slides (`create_presentation`, `add_blank_slide`,
  `create_textbox`), and Docs (`create_document`, `insert_paragraph`, `insert_table`,
  `replace_text`). Drive utilities (`copy_file`, `share_file`, `move_to_folder`).
- **Multi-Google-account management** (su#290) — `GoogleAccount` model, `GoogleAccountRegistry`
  with JSON persistence and default selection, `Person.google_accounts` integration,
  `GoogleWorkspaceClient.from_account()` / `from_registry()` factory methods,
  `migrate_single_account()` utility.
- **Tiered geo extras** (su#275) — `[geo-lite]` tier (shapely, pyproj, geopy — no GDAL),
  import guards on 5 modules, `geo_capabilities()` runtime detection function.
  `[geo]` and `[geodjango]` tiers preserved. Managed environments docs (Databricks, Colab, SageMaker).
- **IsochroneResult Django model** + `IsochroneComputeService` + migration 0004 (su#287).
- **Isochrone quality rewrite** (su#268) — Domain exceptions (`IsochroneError`,
  `IsochroneNetworkError`, `IsochroneProviderError`), TypedDict result types, retry logic,
  method dispatch, configurable CRS via `get_default_crs()`/`set_default_crs()`.
- **CRS parameter** on 19 spatial-returning functions across `spatial_data`, `spatial_transformations`,
  `temporal/query`, `interpolation/areal`, `schemas/converters`, `nces_download`, `boundary_manager`.
- **Python version support policy** doc and CI for Python 3.13 (su#274).
- **Convergence diagram** chart type in reporting module.
- **Notebook NB18** — Google Workspace demo using elect.info onboarding content.
- **Sphinx docs** — `google_workspace.rst`, updated `geo.rst` with tiered extras and isochrones.

### Changed
- **License model update (effective March 6, 2026)** — moved from MIT to a dual-license model:
  - AGPL-3.0-only for open-source use
  - Commercial license path for proprietary/commercial use by separate agreement
  - Attribution required in both license paths
- **Raised dependency floors** — pandas>=2.0, numpy>=1.24, scipy>=1.11, shapely>=2.0.0,
  geopandas uncapped (removed <1.0 cap). Python floor: 3.11.
- **Version sync** via `importlib.metadata` — single source of truth in pyproject.toml.

## [3.2.0] - 2026-03-01

### Changed
- **Lazy imports** — `import siege_utilities` is now lazy-loaded via PEP 562 `__getattr__`. Import time reduced from ~29s to ~0.02s. All public API names remain accessible via `from siege_utilities import X` (su#183)
- **Optional dependencies** — Core install (`pip install siege-utilities`) now pulls only 4 packages: pyyaml, requests, tqdm, pydantic. All heavy packages (geopandas, matplotlib, pyspark, etc.) moved to optional extras. Use `pip install siege-utilities[all]` for previous behavior (su#181, su#182)
- All subsystem `__init__.py` files converted from eager imports to lazy `__getattr__` registries: distributed, core, geo, reporting, analytics, testing
- `release_manager.py` tracks 5 version locations (removed hardcoded `get_package_info` version, now uses `__version__` dynamically)

### Added
- **New dependency extras**: `data`, `config-extras`, `web`, `database` (joins existing `geo`, `reporting`, `analytics`, `distributed`, `geodjango`, etc.)
- **CI lanes**: `test-core` (core-only install), `test-geo-no-gdal` (geo without GDAL system libs) (su#184)
- **Pytest markers**: `core`, `geo`, `requires_gdal`, `requires_spark`, `integration`
- **`check_ci_status()`** in `release_manager.py` — queries GitHub Actions before release
- **`tests/test_backward_compat.py`** — 202-test regression gate verifying all critical names remain importable

### Migration guide
- `pip install siege-utilities` — only 4 core packages installed
- `pip install siege-utilities[all]` — full install, identical to v3.1.0
- `pip install siege-utilities[geo]` — geo functions only
- `from siege_utilities import X` — works exactly as before (lazy loaded)

## [3.1.0] - 2026-03-01

### Added
- **NCES urbanicity download** — `NcesDownloadService`, Django models (`NcesSchool`, `NcesDistrict`, `NcesLocale`), and `populate_nces` management command (PR#173, su#136-138)
- **Areal interpolation** — `ArealInterpolationService` wrapping PySAL Tobler for area-weighted and dasymetric interpolation between geographic boundaries (PR#174, su#140)
- **Crosswalk time series analytics** — `CrosswalkTimeSeriesService` for temporal analysis across geographic boundary changes, with rollup and trend detection (PR#175, su#139)

### Fixed
- `county_fips` threading issue in geography services (su#176)
- Geography alias normalization for Census boundary lookups (su#177)
- GEOID preservation during geographic enrichment joins (su#178)
- `strict_years` validation rejecting valid year ranges in time series queries (su#180)
- Stale/missing source references in Census dataset documentation (su#163)

### Changed
- `run_tests.py` rewritten to match actual 41 test files in test suite

### Removed
- `hdfs_legacy.py` — broken duplicate stubs of HDFS utilities
- Stale `__init__.py.backup` artifact

## [3.0.1] - 2026-02-27

### Added
- **Census Django gaps** (su#116) — `nearest()` query, Tract urbanicity lookup, GEOID validators, GEOID slugs, Django cache layer, timeseries + rollup services
- **Urbanicity classification** (su#131) — `UrbanicityClassificationService` and `populate_urbanicity` management command
- Migration 0002: `urbanicity_code` field + GEOID check constraints
- Census dataset relationships documentation (`docs/data-relationships/`)
- Spatio-temporal events design doc for election cycles and races

### Fixed
- `CensusDataSelector` primary dataset bonus never applied (su#164, PR#169)
- `CheckConstraint` API: `check=` → `condition=` for Django 5.2 compatibility
- Pydantic v2 config system lazy-loaded for Databricks v1 compatibility (su#160, PR#170)

## [3.0.0] - 2026-02-25

### Added
- **Unified Geographic Model** (Epic 14) — complete rearchitecture of spatial data layer:
  - `TemporalGeographicFeature` → `TemporalBoundary` → `CensusTIGERBoundary` hierarchy replacing `CensusBoundary`
  - `TemporalLinearFeature` + `TemporalPointFeature` abstract bases for roads/addresses
  - 25+ new models: political districts, GADM administrative boundaries, education boundaries, federal boundaries, intersections, crosswalks
  - 50+ geometry columns across 34 tables in initial migration (`0001_initial.py`)
  - Full Pydantic schema layer (`geo/schemas/`) with GDF↔Schema↔ORM converters
- Updated managers, serializers, and services for v3 field renames
- CBSA, UrbanArea, and intersection models
- Template architecture problem design doc
- Sphinx `conf.py` files added to release manager version tracking

### Changed
- Version bump 2.2.0 → 3.0.0 (breaking: model renames and field changes)
- CI updated to install GDAL/GEOS/PROJ for GeoDjango test jobs

## [2.0.0] - 2026-02-23

### Added
- **Person/Actor architecture** — unified domain model for people across political, business, and nonprofit contexts, with Hydra config integration, JSON/CSV/Parquet export, and deprecation shims for legacy code
- **Geographic reconciliation** — canonical `CANONICAL_GEOGRAPHIC_LEVELS` (20 entries), `resolve_geographic_level()` alias resolver, `GeographyLevel` enum with `_missing_()`, 75 tests
- **Census API client** — `CensusDataIntelligence` with retry/fallback, boundary type catalog, and state FIPS lookup
- **GeoDjango integration** — spatial data utilities for choropleth and bivariate choropleth map generation
- **OAuth2 1Password credential wiring** — `get_google_oauth_from_1password()` for GA4 reporting, with service-account-first fallback to OAuth2
- **GA4 multi-client reporter** — real Google Analytics 4 data fetching via `fetch_real_ga4_data()` with cached OAuth2 tokens
- **Choropleth library** — heatmap dispatcher, bivariate choropleth serialization, Folium attribution fixes
- **Credential manager** — 1Password integration for secure credential retrieval across notebooks
- **Release manager** — consolidated `scripts/release_manager.py` with PyPI upload, twine validation, dry-run, git tagging, and changelog extraction
- **Boundary type catalog** — comprehensive reference for Census geographic boundary types
- **Census data intelligence** — smart data retrieval with automatic variable resolution
- **17 Jupyter notebooks** — NB01 through NB17 covering data science workflows, spatial analysis, GA4 reporting, and more
- **724 tests** — comprehensive test suite covering unit, E2E, and pipeline/environment tests

### Changed
- Python version floor raised to **3.11** (from 3.9)
- Structured logging across 32 modules via `siege_utilities.core.logging`
- Dynamic package discovery in `setup.py` and `pyproject.toml`
- CI/CD pipeline: UV-based installs, Java 17 for Spark, branch pattern expansion, twine validation in build job
- Branch naming convention updated: developer-prefixed (`dheerajchand/<feature>`), release branches accept `v` prefix and `-rc.N` suffixes

### Fixed
- Census API retry fallback for intermittent 500 errors
- Bivariate choropleth serialization for GeoJSON export
- Folium map attribution rendering in notebook environments
- Heatmap dispatcher type resolution for custom color schemes
- NB10 SecurityError with pickle deserialization
- NB16 JAVA_HOME detection for PySpark sessions

### Deprecated
- `siege_utilities.hygiene.pypi_release` — all public functions emit `DeprecationWarning`, use `scripts/release_manager.py` instead

### Removed
- 20 unvalidated test files from early restoration (preserved in git history)
- Stale merge artifacts from initial branch setup

## [1.1.0] - 2024-12-15

### Added
- Hygiene module with docstring generation and PyPI release utilities
- Git workflow utilities for branch validation and commit conventions
- Core logging module with structured output

### Changed
- Package structure reorganized into core/, git/, hygiene/ submodules

## [1.0.0] - 2024-08-01

### Added
- Initial release of siege_utilities
- Spatial data processing functions
- Multi-client reporting framework
- Basic choropleth generation
- Package configuration with setup.py and pyproject.toml
