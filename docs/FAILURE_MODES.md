# siege_utilities — Failure Mode Catalog

**Goal:** classify every public-function failure path. Silent swallows become visible; category-(b) sites get a target fix.

**Scope:** ELE-2418 (audit sub-issue 3/6). Rubric: `coding/python-exceptions/SKILL.md` + `_data-trust-rules.md`.

**Snapshot:** 2026-08-27 (refreshed from the 2026-04-22 initial snapshot per #1182). Previous snapshot's numbers were 16–136% below current state — see the "Historical: 2026-04-22 snapshot" section below for the pre-refresh baseline.

## Categories

| Code | Meaning |
|---|---|
| (a) | Handled correctly — specific `except`, typed raise with `from e`, docstring mentions raises |
| (b) | Silent swallow — broad catch + sentinel return (`None`/`False`/`{}`/`[]`) with no way to distinguish success from hidden error |
| (c) | Not handled — raises opaque `KeyError` / `ValueError` / `AttributeError` without domain context |

## Library-wide density (2026-08-27)

Counts are raw `grep -rn 'except '` (across all handler shapes, including narrow `except X:` — the growth in narrow catches from the 2018-2026 sweep pushes the total up faster than the sentinel-return count) and `grep -rnE 'return (None|False|\[\]|\{\})'`.

| Module | `except X:` | Sentinel returns | (b) density |
|---|---:|---:|---|
| `reporting/` | 188 | 11 | Medium |
| `geo/` | 309 | 182 | Very high |
| `config/` | 101 | 79 | Medium |
| `files/` | 84 | 6 | Medium |
| `analytics/` | 77 | 16 | Medium |
| `distributed/` | 21 | 7 | Low |
| `git/` | 35 | 1 | Medium (raises dominate) |
| `hygiene/` | 4 | 0 | Very low |
| `testing/` | 15 | 15 | Low |
| `data/` | 1 | 0 | Very low |
| `admin/` | 6 | 2 | Very low |
| `databricks/` | 7 | 0 | Very low |
| `survey/` | 13 | 5 | Low (excepts fixed #391) |
| `core/` | 1 | 1 | Very low |

**Priority order (refreshed):** `geo/` is now the dominant target — 309 except handlers + 182 sentinel returns dwarfs every other module. Recommended sweep order: `geo/` → `config/` → `reporting/` → `analytics/` → `files/`.

The 4-month growth vs. the 2026-04-22 snapshot (below): reporting +35%, geo +136%, config +16%, files +83%, analytics +67%. The direction is clear — except-handler count is growing faster than the sweep is reducing it. See #1182 for the underlying audit that surfaced the staleness.

### Historical: 2026-04-22 snapshot

Retained for continuity; do not use for prioritization. See snapshot above for current state.

| Module | `except X:` | Sentinel returns | (b) density |
|---|---:|---:|---|
| `reporting/` | 139 | 88 | Very high |
| `geo/` | 131 | 139 | Very high |
| `config/` | 87 | 134 | High |
| `files/` | 46 | 56 | High |
| `analytics/` | 46 | 47 | High |
| `distributed/` | 28 | 21 | Medium |
| `git/` | 22 | 3 | Medium (raises dominate) |
| `hygiene/` | 16 | 9 | Medium |
| `testing/` | 13 | 12 | Medium |
| `data/` | 11 | 22 | Medium |
| `admin/` | 6 | 2 | Low |
| `databricks/` | 3 | 1 | Low |
| `survey/` | 0 | 10 | Low (excepts fixed #391) |
| `core/` | 1 | 2 | Very low |

## Cross-cutting patterns

Each pattern is tracked by ELE-2420 sub-issues.

| ID | Pattern | Fix |
|---|---|---|
| **CC1** | `except Exception: return <sentinel>` — silent swallow | Narrow catch, log, raise domain exception with `from e` |
| **CC2** | `int(df[col].sum())` — precision loss at return boundaries | Return float; cast only at display |
| **CC3** | `logger.warning(...); return None` — half-log/half-silence | Raise on real failure; return None only when absence is legitimate and caller can distinguish |
| **CC4** | `try: import X / except: def stub(): pass` — silent stub when dep missing | OK for logging; anti-pattern for load-bearing functions |
| **CC5** | `validate_credentials() -> bool` — returns False on missing creds | Raise typed error or return explicit `CredentialStatus` enum |
| **CC6** | Inconsistent failure contracts across provider/connector classes | Standardize on `BoundaryFetchResult`-style structured result objects (see below) |

### CC6 — Inconsistent failure-mode contracts across providers

**Problem:** Six provider/connector class families each use a different failure
signaling convention. A caller cannot write generic error handling because the
same semantic ("this operation failed") is expressed as `False`, `None`,
`pd.DataFrame()`, `[]`, a raised exception, or a structured result object
depending on which provider it hits.

| Class / Method | Success type | Failure type | Raises? |
|---|---|---|---|
| `GoogleAnalyticsConnector.authenticate` | `True` | `False` | No |
| `GoogleAnalyticsConnector.get_ga4_data` | `pd.DataFrame` | `pd.DataFrame()` (empty) | No |
| `FacebookBusinessConnector.get_ad_accounts` | `List[Dict]` | logs and re-raises | Yes |
| `FacebookBusinessConnector.get_ad_insights` | `pd.DataFrame` | logs and re-raises | Yes |
| `CensusDataSource.get_geographic_boundaries` | `GeoDataFrame` | `None` | No |
| `CensusDataSource.fetch_geographic_boundaries` | `BoundaryFetchResult.ok()` | `BoundaryFetchResult.fail()` | Only on unexpected errors |
| `load_client_profile` (config/clients.py) | `Dict` | `None` | No |
| `GADMProvider.get_boundary` | `GeoDataFrame` | — | **Yes** (ImportError, ValueError) |
| `RDHProvider.get_boundary` | `GeoDataFrame` | — | **Yes** (`BoundaryFetchError`, `ValueError`, `ImportError`) |

**Consequence:** Callers must know each provider's convention. Generic wrappers
(batch jobs, retry middleware) cannot distinguish "no data" from "failed" for
the sentinel-return providers, and cannot uniformly catch failures from the
raising providers.

**Recommended target state:** Adopt the `BoundaryFetchResult` pattern
(`fetch_geographic_boundaries`) as the canonical model for all provider
operations:

1. Return a typed result object with `.ok`, `.error_code`, `.stage`, `.message`,
   `.context`.
2. Never return bare `None`/`False`/empty-container as failure signals.
3. Raise only for programming errors (bad arguments, missing required deps),
   not for runtime failures (network, auth, parse).
4. Log structured diagnostics at the provider layer; callers inspect the result
   rather than parsing log messages.

**Migration plan:** This is a breaking-contract change. Wrap behind a
v4.0.0 migration gate:

- v3.x: Add a `result_style="legacy"` parameter to affected methods. Default
  keeps old behavior; `result_style="structured"` returns the new type.
- v4.0.0: Flip default to `"structured"`, deprecate `"legacy"`.
- v5.0.0: Remove `"legacy"` path.

**Tracking:** SU#593. Not scheduled for implementation in current cycle — this
is a design note recording the inconsistency and the agreed target state.

### CC1 — confirmed silent-swallow sites

| File | Lines | Status |
|---|---|---|
| `geo/boundary_providers.py` | L118 | CensusTIGERProvider — **fixed** #385 |
| `geo/census_geocoder.py` | L249, L303 | — **fixed** #401 (ELE-2420) |
| `geo/spatial_data.py` | L1395, L1412, L1433, L1484, L1536 | — **fixed** #405 (ELE-2420) |
| `geo/geocoding.py` | L315 | False positive — legitimate not-found return |
| `reporting/chart_types.py` | create_chart + validate | — **fixed** #399 (ELE-2420) |
| `reporting/client_branding.py` | L217, L221, L238, L259 + 2 more | — **fixed** #400 (ELE-2420) |
| `reporting/__init__.py` | L138, L149, L161 | — **fixed** #397 (ELE-2420) |
| `reporting/powerpoint_generator.py` | 2 sites | Pending ELE-2420 |
| `reporting/report_generator.py` | 1 site | Pending ELE-2420 |
| `reporting/engines/base_engine.py` | 1 site | Pending ELE-2420 |
| `analytics/snowflake_connector.py` | 7 sites | Pending ELE-2420 |
| `files/operations.py` | 12 sites | Pending ELE-2420 (high blast radius) |
| `files/remote.py` | 4 sites | Pending ELE-2420 |
| `geo/spatial_transformations.py` | 17 sites | Pending ELE-2420 (DRY refactor opportunity) |
| `geo/census/api.py` | L353, L373 | False positive — legitimate cache-miss |

## Per-module deep dive

### `geo/boundary_providers.py`

| Function | Failure mode | Category | Fix |
|---|---|---|---|
| `CensusTIGERProvider.get_boundary` | Downstream fetch fails | (a) #385 | Raises `BoundaryFetchError` |
| `GADMProvider.get_boundary` | geopandas missing | (a) | Raises ImportError with hint |
| `GADMProvider.get_boundary` | Unknown level / country | (a) | Raises ValueError |
| `GADMProvider.is_available` | geopandas missing | (a) | Returns False, documented |
| `RDHProvider.get_boundary` | Dataset lookup fails (OSError/ValueError) | (a) #1797 | Wraps in `BoundaryFetchError` (cause chained) |
| `RDHProvider.get_boundary` | Ambiguous match (>1 plan or precinct dataset) | (a) #1797/#1912 | Raises `ValueError`, wrapped in `BoundaryFetchError` |
| `RDHProvider.get_boundary` | No dataset matches | (a) #1797 | Raises `BoundaryFetchError` (no longer returns `None`) |
| `RDHProvider.get_boundary` | Shapefile load error | (a) #386 | Wraps in `BoundaryFetchError` |
| `RDHProvider.get_boundary` | Empty credentials | (b) — CC5 | Return `CredentialStatus` or raise `RDHAuthError` |
| `resolve_boundary_provider` | Unknown country code | (c) | Raise early with list of known codes |

### `geo/census_geocoder.py`

| Function | Failure mode | Category | Fix |
|---|---|---|---|
| `geocode_single` | HTTP/API failure | (a) #401 | Raises `CensusGeocodeError` |
| `geocode_batch` | HTTP timeout | (a) #401 | Raises `CensusGeocodeError` with batch size in message |
| `geocode_batch` | Parse error | (a) #401 | Raises `CensusGeocodeError` |

### `geo/spatial_data.py`

| Function | Failure mode | Category | Fix |
|---|---|---|---|
| `GovernmentDataSource._get_dataset_metadata` | HTTP/parse failure | (a) #405 | Raises `SpatialDataError` |
| `GovernmentDataSource._find_best_format` | Metadata parse failure | (a) #405 | Raises `SpatialDataError` |
| `GovernmentDataSource._download_and_process_dataset` | File processing failure | (a) #405 | Raises `SpatialDataError` |
| `OpenStreetMapDataSource.download_osm_data` | Overpass API failure | (a) #405 | Raises `SpatialDataError` |
| `CensusDataSource.fetch_geographic_boundaries` | Any stage failure | (a) | Returns `BoundaryFetchResult` with error context |

### `reporting/chart_types.py`

| Function | Failure mode | Category | Fix |
|---|---|---|---|
| `create_chart` | Unknown chart type | (a) #399 | Raises `UnknownChartTypeError` |
| `create_chart` | Missing required params | (a) #399 | Raises `ChartParameterError` |
| `create_chart` | No `create_function` registered | (a) #399 | Raises `ChartCreationError` |
| `create_chart` | `create_function` raised | (a) #399 | Raises `ChartCreationError` with cause chain |
| `create_chart` (built-in types) | Keyword the `ChartGenerator` method does not take, bad `orientation`, bivariate map with no geometry | (a) #1608 | Raises `ChartCreationError` (cause `TypeError` or `ValueError`); nothing is silently ignored |
| `validate_chart_parameters` | Unknown chart type | (a) #399 | Raises `UnknownChartTypeError` |
| `validate_chart_parameters` | `validate_function` raised | (a) #399 | Raises `ChartParameterError` |

### `reporting/client_branding.py`

| Function | Failure mode | Category | Fix |
|---|---|---|---|
| `get_client_branding` | I/O or YAML parse failure | (a) #400 | Raises `ClientBrandingError` |
| `update_client_branding` | Client not found | (a) #400 | Raises `ClientBrandingNotFoundError` |
| `update_client_branding` | Save failure | (a) #400 | Raises `ClientBrandingError` |
| `delete_client_branding` | I/O failure | (a) #400 | Raises `ClientBrandingError` |
| `export_branding_config` | Not found / I/O failure | (a) #400 | Raises typed errors |
| `import_branding_config` | YAML parse failure | (a) #400 | Raises `ClientBrandingError` |
| `get_branding_summary` | I/O failure | (a) #400 | Raises `ClientBrandingError` |

### `reporting/__init__.py` (top-level convenience API)

| Function | Failure mode | Category | Fix |
|---|---|---|---|
| `export_branding_config` | Any failure | (a) #397 | Raises `ReportingConfigError` |
| `import_branding_config` | Any failure | (a) #397 | Raises `ReportingConfigError` |
| `export_chart_type_config` | Any failure | (a) #397 | Raises `ReportingConfigError` |

### `reporting/engines/*_engine.py`

Deferred — needs shared-core rewrite to avoid duplicating fixes. ELE-2420 follow-up.

### `config/credential_manager.py`

79 `except X:` clauses; many likely (b). Deferred to dedicated rewrite under ELE-2420. Initial audit:
- `L380`, `L744`: hardcoded `"password"` / `"1password"` — confirm these are field-name strings, not secrets
- Broad exception counts suggest widespread silent-swallow needing narrow catches

### `files/operations.py`

12 silent-swallow sites, high blast radius (every file op in the library touches this). Needs careful per-function audit — some `False` returns are legitimate ("file doesn't exist"), others mask real I/O errors. Pending ELE-2420.

### `files/remote.py`, `files/paths.py`, `files/hashing.py`

- Download failures → should retry (does) but final failure should raise `DownloadError`, not return None (CC1)
- Hash mismatches → should raise `IntegrityError`, not silent return
- Path manipulation → most (a); audit Windows / UNC / symlink loop edge cases

### `analytics/*_connector.py`

All wrap external APIs. Common pattern: broad except + `return {}`. Each gets its own rewrite PR with:

```python
# Before:   try/except Exception: return {}
# After:    try/except (RequestException, ValueError): raise AnalyticsAPIError from e
```

## Edge cases validated post-recent PRs

| Edge case | Where | Status |
|---|---|---|
| Empty DataFrame → `pd.crosstab` | `polling_analyzer::create_cross_tabulation_matrix` | (a) #389 |
| Mixed dtype heatmap | same | (a) #389 |
| Cross-vintage FIPS join safety | `geo/` | Partial — `_is_vtd_pl_boundary` done #386; broader join safety TBD |
| Zero-baseline change detection | `polling_analyzer::create_change_detection_data` | (a) #389 |
| `geo_column ≠ row_var` in chain_to_argument | `survey/render.py` | (a) #391 |
| Unknown `alpha` in significance test | `survey/significance.py` | (a) #391 |
| Missing metric column in `_build_mean_scale` | `survey/crosstab.py` | (a) #391 |
| `geopandas` absent | `boundary_providers::GADMProvider` | (a) |
| `reportlab` absent at module load | `reporting/analytics/polling_analyzer.py` | (c) — deprecated entirely under ELE-2439/0006 |

## Method notes

```bash
# Find broad catches
rg "except Exception" siege_utilities/<module>/

# Find sentinel returns
rg -nE "return (None|False|\\{\\}|\\[\\]|'')\\s*$" siege_utilities/<module>/

# Find CC3 (half-log / half-silence)
rg "log_warning|log_error" siege_utilities/<module>/
```

See also: [INTENT.md](INTENT.md) · [ARCHITECTURE.md](ARCHITECTURE.md) · [adr/](adr/)
