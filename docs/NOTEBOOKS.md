# siege_utilities — Notebook system

**Status:** Governed. ELE-2456 established the canonical notebook template, and #1227 brought every live notebook into hygiene + execution governance or archived/removed the legacy backlog.

## Shape

44 notebooks are present: 32 live notebooks and 12 archived notebooks. 32 live
notebooks are currently canonical/governed by `tests/test_notebook_hygiene.py`
and `tests/test_notebooks.py`; #1227 has no remaining legacy live notebook rewrite,
promotion, or archive/removal backlog. Canonical notebooks
remain capability showcases, not API tours: one user intent, coherent cells,
and one deliverable.

```
notebooks/
  foundations/   config, profiles, branding
  spatial/       boundaries, geocoding, maps, joins, redistricting, GeoDjango
  reports/       charts+PDF, slides (PPTX + Google), polling/survey
  analytics/     external connectors, GA end-to-end
  engines/       multi-engine DF, Spark, Databricks, statistics primitives
  archive/       retired / superseded — not part of CI
```

## Running example — two Siege Analytics partner firms

- **ElectInfo** — political / civic analytics. Most governed notebooks: foundations,
  all spatial, engines, statistics, PDF reports, polling waves.
- **Masai Interactive** — web / social analytics. Governed notebooks include
  external connectors, GA end-to-end, and slides/Google Workspace delivery.

Both firms ship as branding templates in `siege_utilities/reporting/client_branding.py`
(`elect_info` and `masai_interactive`). `foundations/02_profiles_branding.ipynb`
introduces both and proves the wire-up by rendering the same chart under each brand.

## Canonical set

| Folder | Slot | Task | Firm |
|---|---|---|---|
| foundations | 01 | Bootstrap reporting env — Hydra + Pydantic config | ElectInfo |
| foundations | 02 | Onboard two clients as branded profiles | Both |
| foundations | entity_identification | Deduplicate donor/customer records with normalized names and UUID5 IDs | ElectInfo |
| foundations | file_operations_and_security | Safe local project workspace, atomic writes, path checks, safe shell handling | ElectInfo |
| spatial | 01 | Pull TX boundaries (TIGER + ACS demographics + GADM) | ElectInfo |
| spatial | 02 | Resolve donor list to FIPS (Census batch geocoder) | ElectInfo |
| spatial | 03 | Bivariate choropleth (dem share × turnout) | ElectInfo |
| spatial | 04 | Redistricting diff — 116th vs 118th TX-32 | ElectInfo |
| spatial | 05 | Unify 3 polling vendors onto TX-32 precincts | ElectInfo |
| spatial | 06 | GeoDjango API for TX-32 precincts | ElectInfo |
| spatial | 07 | Natural-language spatial filters resolved to fixture geometry and GeoPandas handoff | ElectInfo |
| analytics | 01 | Three connectors, one call-shape pattern | Masai |
| analytics | 02 | Offline fixed-date GA demo: synthetic fixture, chart, PDF | Masai |
| analytics | 03 | Social media fixture analytics and report payload assembly | Masai |
| analytics | 04 | CRM pipeline deduplication, geographic preparation, and write-back planning | Masai |
| analytics | 05 | CRM sales reporting fixtures, charts, and report planning | Masai |
| analytics | 06 | Forecast accuracy scorecard — MAPE, bias, per-campaign breakdown | Masai |
| distributed | 01 | HDFS config factories + operations handle + content addressing, offline call-shape | ElectInfo |
| trino | 01 | Trino federation CREATE VIEW SQL over PostgreSQL (OSS UC analog), allow-list safety, offline | ElectInfo |
| config | credential_management | Credential backend discovery and missing-credential handling without real secrets | Both |
| git | repo_analysis | Repository status, branch, and commit analysis against a temporary fixture repo | Both |
| economic | economic_data_irs_bls | IRS SOI and BLS QCEW parsing with deterministic fixture data and provenance/grain notes | ElectInfo |
| engines | 01 | Same ranking, pandas vs DuckDB | ElectInfo |
| engines | 02 | Scale to Spark (call shape) | ElectInfo |
| engines | 03 | Azure Databricks — no Sedona workaround | ElectInfo |
| engines | 04 | MOE + NAICS + cross-tab primitives | ElectInfo |
| reports | 01 | Assemble Q1 PDF for Acme Campaign | ElectInfo |
| reports | 02 | Same data as branded deck (PPTX + Google Slides) | Masai |
| reports | 03 | 3-wave TX-32 party-ID tracker | ElectInfo |
| reports | 04 | Survey TableTypes and branded multi-section PDF showcase | ElectInfo |

## Data policy

**No spatial or large data is committed to the repo.** Every notebook that needs
a dataset uses one of three paths:

1. The library's own cache (e.g. `CensusDataSource` downloads + caches TIGER
   shapefiles under `~/Downloads/siege_utilities/`)
2. `siege_utilities.cache.ensure_sample_dataset(name, url)` — download-on-first-run,
   user-scoped cache under `~/.cache/siege_utilities/notebooks/`
   (overridable via `SIEGE_UTILITIES_CACHE_DIR`)
3. Synthetic data generated inline (small CSVs / DataFrames)

Small non-spatial fixtures (under ~50 KB each) may be committed under
`notebooks/fixtures/` when truly needed.

## Structural rules (enforced by `test_notebook_hygiene.py`)

Every canonical notebook must:

- Open with `# Title` markdown
- Have a `## What this shows` cell in the first two cells
- Have exactly one `## Related` cell at the end
- Have no `NB0\d` / `NB1\d` / `NB2\d` stale cross-references
- Have no `try: import X` guards at cell top level
- Have no `if HAS_X:` guards wrapping main content

Violations fail CI.

## Credentials & graceful fallback

Notebooks that need credentials gate the live path behind an env var / config
check and fall back to either a fixture (for analytics) or a synthetic
stand-in (for spatial). The user-visible call shape always runs, whether or
not credentials are present.

| Credential | Used by | Absent behavior |
|---|---|---|
| `CENSUS_API_KEY` | `spatial/01` (ACS demographics) | Skip income join, render boundary map without overlay |
| `GOOGLE_APPLICATION_CREDENTIALS` | `analytics/01` | Call shape printed; analysis runs on fixture |
| `GOOGLE_APPLICATION_CREDENTIALS` | `analytics/02` (documentation-only `live-recipe` cell) | Demo always offline on the synthetic fixture; the `live-recipe` markdown cell documents the credentialed path and does not run |
| `SNOWFLAKE_CONFIG_FILE` | `analytics/01` | Call shape printed |
| `DW_AUTH_TOKEN` | `analytics/01` | Call shape printed |
| RDH API | `spatial/04` | Synthetic stand-in polygons with call shape in comments |
| Azure Databricks workspace | `engines/03` | Pure-Python URL / SQL builder cells run; cluster-dependent cells conceptual |
| Local PostGIS | `spatial/06` | Schematic GeoDjango call shapes; markdown-only, no code cells execute |

## Why `engines/02` and `spatial/06` don't execute their primary cells

Local Spark inside nbconvert is fragile (JVM startup, Py4J gateway lifetime,
serializer registration). Likewise a Django + PostGIS server spun up inside a
notebook is unsafe to provision from CI. Both notebooks are schematic: their
Spark/Sedona and GeoDjango sections document call shapes, not runnable copy-paste
recipes. engines/02 executes only an import smoke cell; spatial/06 is markdown-only
and has no code cells to execute. The documented patterns require separately
configured runtimes, data, and services.

## Inventory, capability coverage, and CI truth checks

Run the scriptable inventory before changing notebook docs or governance:

```bash
python3 scripts/check_notebook_inventory.py --json
python3 scripts/check_notebook_inventory.py --check
```

The strict all-live-governed gate enforces that every live notebook is listed
in the hygiene or execution lists; it checks list membership only. Markdown-only
schematics are listed separately in `SCHEMATIC_MARKDOWN_ONLY` in
`tests/test_notebooks.py` and remain covered by `tests/test_notebook_hygiene.py`.

```bash
python3 scripts/check_notebook_inventory.py --check --require-all-live-governed
```

Every notebook in `NOTEBOOK_GROUPS` must have at least one code cell, and every
notebook in `SCHEMATIC_MARKDOWN_ONLY` must contain only markdown cells. The
inventory gate does not inspect cells; these pytest checks enforce both rules:

```bash
pytest tests/test_notebooks.py -k "test_execution_notebook_has_code_cells or test_schematic_notebook_is_markdown_only"
```

Notebook capability coverage is also explicit and machine-readable in
`notebooks/capability_coverage.json`. Every top-level `siege_utilities/*`
package directory must have one entry classified as:

- `demonstrated` — a user-facing package exercised or instantiated in one or
  more live governed notebooks;
- `support` — internal/support surface that is intentionally not a standalone
  notebook capability, with rationale;
- `docs_tests` — package covered by docs/tests rather than notebooks, with
  rationale.

The coverage checker fails when a new top-level package lacks an explicit entry,
when entries cite missing or ungoverned notebooks, or when non-notebook surfaces
lack rationale:

```bash
python3 scripts/check_notebook_capability_coverage.py --check
```

## CI (current and follow-up)

```yaml
- name: Structural hygiene
  run: pytest tests/test_notebook_hygiene.py

- name: Execute canonical notebooks  # gated on credentials being wired
  run: |
    uv pip install -e '.[all,dev]'
    pytest --nbmake \
      notebooks/foundations/*.ipynb \
      notebooks/analytics/01_connectors.ipynb \
      notebooks/engines/01_multi_engine_dataframes.ipynb \
      notebooks/engines/04_statistics_primitives.ipynb \
      notebooks/reports/03_polling_survey_analysis.ipynb \
      notebooks/spatial/02_geocoding.ipynb \
      notebooks/spatial/03_choropleth_maps.ipynb \
      notebooks/spatial/04_redistricting.ipynb \
      notebooks/spatial/05_multi_source_joins.ipynb
```

Notebook execution gating must become tier-complete, not decorative smoke.
Every executable live notebook needs an assigned execution tier and command; PRs touching
notebooks or public APIs used by notebooks must run the impacted tier or expose
an explicit tracked external-service skip with a fixture-backed offline path.
Markdown-only schematics require structural hygiene and documentation contract checks.
See #1224 and #1227.

## See also

- [INTENT.md](INTENT.md) · [ARCHITECTURE.md](ARCHITECTURE.md) · [FAILURE_MODES.md](FAILURE_MODES.md) · [TEST_UPGRADES.md](TEST_UPGRADES.md)
