# E2E coverage map (#2657, epic #2655)

Governing bar: `docs/policies/RELEASE_CUT_READY_STANDARD.md` **bar 4** — E2E
tests and notebooks demonstrate a broad, representative sample of the library's
functionality in **real workflows**, with **asserted outcomes**, green under CI.
*Every major subsystem must be reachable end-to-end in at least one asserted
rig.*

"Asserted rig" = a notebook or pytest module that runs a real workflow and
asserts composed outcomes (via `assert`, `raise AssertionError`, or
`*.testing.assert_*`) — not a smoke/`print` demo and not import/parse-only.

## What each E2E rig proves (deliverable #4 — feeds wiki H-D)

| Rig | Workflow it proves end-to-end | Subsystems exercised (asserted) | Asserts |
|-----|-------------------------------|---------------------------------|---------|
| `e2e/01_geo_composition_chain` | address → geocoder → GEOID → boundary join → areal overlay (pop conserved) → choropleth GeoJSON round-trip; proves #1944 PL94-171 header rename | `geo` (providers, geoid_utils, classification, interpolation, spatial_transformations, census_files) | 34 |
| `e2e/02_engine_parity_pipeline` | one GA analysis computed identically across pandas / DuckDB / Spark; cross-engine result parity asserted | `engines`, `analytics.google_analytics`, `distributed.spark_utils` | 8 |
| `e2e/03_connector_to_report` | CRM connector → DataFrame → author-once report rendered to many formats | `connectors`, `reporting` | 13 |
| `e2e/04_census_classify` | education ingest → urbanicity classify → address-weighted distribution | `education`, `config.nces_constants`, `geo.codification_urbanicity` | 13 |
| `e2e/05_survey_to_banner_book` | survey waves → longitudinal tracker → banner-book report | `survey`, `reporting.report_generator`, `reporting.pages` | 12 |
| `e2e/06_redistricting_temporal` | which redistricting plan applied when, on which Census vintage (space-time) | `geo.plan_lifecycle`, `geo.census_files`, `geo.providers.census_geocoder` | 17 |
| `e2e/07_identifiers_fuzzy_seam` | multi-vendor precinct seam: canonicalize → identity → fuzzy score | `identifiers`, `reference.naics_soc_crosswalk` | 10 |
| `e2e/08_political_schema_fixture` | political schema DDL shape + fixture-backed read path | `political`, `schema` (political DDL) | 21 |
| `acceptance/release_seams` | cross-cutting release-seam acceptance rig | many public seams | 128 |

Each rig `0N` is pinned against decay by a paired
`tests/test_2539_e2e_*_notebook_truth.py` (#1676 claim/code-drift gate,
#2567 honest-outcome pattern): the truth test asserts the real assertion
strings remain present in named cells.

## Subsystem → asserted-rig reachability (deliverable #1)

Scope = the 18 packages classified **`demonstrated`** (user-facing surface) in
`notebooks/capability_coverage.json`. `support` (admin, conf, configs, core,
examples, testing) and `docs_tests` (development, hygiene, integrations,
oss_unity_catalog, schema) packages carry a deliberately lower bar.

| Package | In an asserted E2E rig? | Capability-notebook depth | Verdict |
|---------|-------------------------|---------------------------|---------|
| `geo` | ✅ 01, 04, 06 (34/13/17) | strong | **COVERED** |
| `reporting` | ✅ 03, 05 (13/12) | survey_full_showcase=11 | **COVERED** |
| `connectors` | ✅ 03 (13) | 01_connectors=0 (smoke), crm=3 | **COVERED** (capability thin) |
| `survey` | ✅ 05 (12) | polling=2, showcase=11 | **COVERED** |
| `identifiers` | ✅ 07 (10) | entity_identification=0 (smoke) | **COVERED** (capability smoke) |
| `reference` | ✅ 07 (10) | — | **COVERED** |
| `political` | ✅ 08 (21) | — | **COVERED** |
| `education` | ✅ 04 (13) | — | **COVERED** |
| `config` | ✅ 04 (nces) + foundations/01=14 | credential_mgmt=8 | **COVERED** |
| `engines` | ✅ 02 (8) | 01_multi_engine=2, 04_statistics=0, 02_spark=0, 03_databricks=0 | **COVERED** (capability smoke/thin) |
| `analytics` | ⚠️ 02 (GA path only, 8) | 01_connectors=0, 05_crm_sales=0, 06_forecast=0, 02_ga=2, 03_social=5 | **PARTIAL** — only GA submodule e2e; CRM/social/forecast paths un-asserted |
| `distributed` | ⚠️ 02 (spark_utils only, 8) | 01_hdfs=0 (smoke) | **PARTIAL** — HDFS path un-asserted |
| **`trino`** | ❌ none | 01_federation_views=1 (thin) | **GAP** |
| **`databricks`** | ❌ none | 03_databricks_geo=0 (smoke) | **GAP** |
| **`economic`** | ❌ none | economic_data_irs_bls=7 (capability only) | **GAP** |
| **`git`** | ❌ none | repo_analysis=15 (capability only, decent) | **GAP** |
| **`files`** | ❌ none | file_operations_and_security=6 (capability only) | **GAP** |
| **`data`** | ❌ none dedicated | multi_engine=2, statistics=0, geocoding_quality=2 | **GAP** — exercised implicitly only |

### Gaps to close (ranked by severity)

1. **`trino`** — no asserted e2e; capability notebook has 1 assert (SQL-injection
   reject only). Federation-view SQL generation + identifier quoting need
   asserted round-trip. → new asserted rig or pytest E2E.
2. **`databricks`** — no asserted e2e; capability notebook 0 asserts (offline
   lane). → deepen offline capability notebook + pytest E2E for the geo path.
3. **`data`** — no dedicated asserted rig; only implicit via engines. → assert a
   real data-pipeline outcome (dataframe builder / statistics primitives).
4. **`economic`** — no e2e; capability 7 asserts isolated. → fold into a
   connector→analysis rig or add pytest E2E (IRS/BLS crosswalk outcome).
5. **`git`** — no e2e; capability 15 asserts (decent). → add pytest E2E
   (repo-analysis real outcome on a fixture repo).
6. **`files`** — no e2e; capability 6 asserts. → add pytest E2E (hashing /
   secure-write round-trip outcome).
7. **`analytics` / `distributed`** partials — deepen CRM/social/forecast and
   HDFS capability notebooks from smoke → asserted outcomes.

### Broader depth gap (bar 4 "representative sample")

12 capability notebooks are **SMOKE (0 asserts)** and 7 are **thin (1-2)**.
These execute green under CI but assert no outcomes, so they do not count toward
bar 4's "asserted outcomes in real workflows". Converting them is Batch 2.

SMOKE (0): `distributed/01_hdfs_operations`, `analytics/06_forecast_accuracy`,
`foundations/entity_identification`, `engines/03_databricks_geo`,
`spatial/05_multi_source_joins`, `spatial/01_boundaries`,
`foundations/02_profiles_branding`, `spatial/07_natural_language_to_geometry`,
`analytics/05_crm_sales_reports`, `engines/04_statistics_primitives`,
`analytics/01_connectors`, `engines/02_distributed_spark`.

THIN (1-2): `trino/01_federation_views`, `reports/02_slides_pptx_and_google`,
`playground/01_geocoding_data_quality`, `engines/01_multi_engine_dataframes`,
`reports/03_polling_survey_analysis`, `reports/01_charts_and_pdf`,
`analytics/02_ga_end_to_end`.

(`spatial/06_geodjango` is markdown-only/schematic by governance — excluded.)

## Delivery plan

- **Batch 1** — close the hard GAPS (trino, files, git, economic, data,
  databricks) by adding asserted pytest E2E under `tests/integration/` /
  `tests/e2e` where a notebook can't assert cleanly, and deepening the thin
  capability notebook where it can. One PR.
- **Batch 2** — deepen the SMOKE/thin capability notebooks to real asserted
  outcomes (analytics, engines, spatial, distributed/HDFS, databricks), each
  guarded by a truth test where it mirrors an e2e seam. One or more PRs.
- **Batch 3** — wire this coverage map into the wiki/docs index (H-D) and
  update `notebooks/README.md` with the rig index.

Each batch: PR base `develop`, title `...(#2657)`, body "Part of #2655.
Addresses #2657.", reported to Hub 2, HELD for merge.
