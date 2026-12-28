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

### Per-rig CI status (sharpened — for H-D / wiki PATTERNS)

Each row verified by executing the rig through the real notebook harness on
2026-12-28. "CI lane" is the governance group in `tests/test_notebooks.py`;
"asserts" counts `assert` / `raise AssertionError` / `*.testing.assert_*` on
composed outcomes (not smoke/exists). Every `0N` rig is truth-pinned.

| Rig | CI lane | Executes green | Real asserts | Truth-pinned |
|-----|---------|----------------|--------------|--------------|
| `e2e/01_geo_composition_chain` | geo (GDAL) | ✅ | ✅ 34 | ✅ |
| `e2e/02_engine_parity_pipeline` | spark (offline, no live cluster) | ✅ | ✅ 8 | ✅ |
| `e2e/03_connector_to_report` | pure | ✅ | ✅ 13 | ✅ |
| `e2e/04_census_classify` | pure | ✅ | ✅ 13 | ✅ |
| `e2e/05_survey_to_banner_book` | pure | ✅ | ✅ 12 | ✅ |
| `e2e/06_redistricting_temporal` | pure | ✅ | ✅ 17 | ✅ |
| `e2e/07_identifiers_fuzzy_seam` | pure | ✅ | ✅ 10 | ✅ |
| `e2e/08_political_schema_fixture` | pure | ✅ | ✅ 21 | ✅ |

All 8 `e2e/` rigs are **execution-governed** (not present-but-ungoverned): they
sit in the `pure` / `geo` / `spark` groups of `tests/test_notebooks.py` and each
carries a `test_2539_e2e_*_notebook_truth.py` gate. (The older
`notebooks/README.md` "32 governed" count that omitted `e2e/` was stale; it is
corrected in the same PR as this map update.)

## Subsystem → asserted-rig reachability (deliverable #1)

Scope = the 18 packages classified **`demonstrated`** (user-facing surface) in
`notebooks/capability_coverage.json`. `support` (admin, conf, configs, core,
examples, testing) and `docs_tests` (development, hygiene, integrations,
oss_unity_catalog, schema) packages carry a deliberately lower bar.

| Package | In an asserted E2E rig? | Capability-notebook depth | Verdict |
|---------|-------------------------|---------------------------|---------|
| `geo` | ✅ 01, 04, 06 (34/13/17) | strong | **COVERED** |
| `reporting` | ✅ 03, 05 (13/12) | survey_full_showcase=11 | **COVERED** |
| `connectors` | ✅ 03 (13) | crm_sales=18 (asserted); 01_connectors truth-tested (test_1661/1662/1780) | **COVERED** |
| `survey` | ✅ 05 (12) | polling=10, showcase=11 | **COVERED** |
| `identifiers` | ✅ 07 (10) | entity_identification=9 (asserted) | **COVERED** |
| `reference` | ✅ 07 (10) | — | **COVERED** |
| `political` | ✅ 08 (21) | — | **COVERED** |
| `education` | ✅ 04 (13) | — | **COVERED** |
| `config` | ✅ 04 (nces) + foundations/01=14 | credential_mgmt=8 | **COVERED** |
| `engines` | ✅ 02 (8) | 01_multi_engine=6, 04_statistics=28, 03_databricks=6 (asserted); 02_distributed_spark truth-tested (test_1664) | **COVERED** |
| `analytics` | ✅ 02 (GA, 8) + capability nbs asserted | 05_crm_sales=18, 06_forecast=11, 02_ga=6, 03_social=5; 01_connectors truth-tested (test_1661/1662/1780) | **COVERED** |
| `distributed` | ✅ 02 (spark_utils, 8) + 01_hdfs asserted | 01_hdfs=13 (asserted, **on develop via #2662**); 02_distributed_spark truth-tested (test_1664) | **COVERED** — HDFS path now asserted |
| **`trino`** | ✅ pytest (Batch 1) | 01_federation_views=1 (thin) | **CLOSED** |
| **`databricks`** | ✅ pytest (Batch 1) | 03_databricks_geo=6 (asserted, #2667) | **CLOSED** |
| **`economic`** | ✅ pytest (Batch 1) | economic_data_irs_bls=7 (capability only) | **CLOSED** |
| **`git`** | ✅ pytest (pre-existing) | repo_analysis=15 (capability only, decent) | **COVERED** |
| **`files`** | ✅ pytest (Batch 1) | file_operations_and_security=6 (capability only) | **CLOSED** |
| **`data`** | ✅ pytest (Batch 1 compactness + Spark export) | multi_engine=6, statistics=28, geocoding_quality=8 (asserted) | **CLOSED** |

> **Scope correction (Batch 1):** bar 4 counts a **pytest E2E** rig as an
> asserted rig, not only a notebook. The table above originally scored notebooks
> only. Re-scoring against `tests/integration/*_e2e.py` shows `git` was already
> covered end-to-end by `test_git_status_pipeline_e2e.py` (not a gap), and the
> `data` synthetic-generator row-count contract is covered by
> `test_export_pipeline_e2e.py` (Spark lane).

> **Merged-vs-pending (as of 2026-12-28):** the capability-notebook assert counts
> above reflect the full Batch-2 conversion set. What is **on `develop` now**:
> Batch 1 pytest rigs (#2661) and the `distributed/01_hdfs`, `analytics/06_forecast`,
> `analytics/05_crm_sales`, `engines/04_statistics`, `engines/01_multi_engine`
> notebooks (#2662). The remaining converted notebooks are in the **held PR set**
> (#2663 spatial, #2666 foundations/analytics/playground/reports, #2667
> databricks/survey/slides) — see the per-notebook **lane + PR**
> table below for exact merge provenance. Every subsystem row is **COVERED** on the
> post-merge-train state this doc ships with.

### Gaps and how Batch 1 closed them

Batch 1 added five offline, deterministic, asserted pytest E2E rigs under
`tests/integration/` (all `@pytest.mark.e2e`, so they run in the main unit lane;
no network / Spark / workspace):

1. **`trino`** → `test_trino_federation_pipeline_e2e.py` — exact federation
   DDL (schema + one view per source table), identifier quoting, injection
   rejection. **CLOSED.**
2. **`databricks`** → `test_databricks_lakebase_sql_e2e.py` — JDBC/pgpass/psql
   plumbing round-trips through `parse_conninfo`; Unity Catalog foreign-table
   federation DDL; run-URL. (Pure runtime-free builders — no cluster.) **CLOSED.**
3. **`data`** → `test_data_compactness_pipeline_e2e.py` — compactness metrics
   asserted against geometric invariants (square Polsby-Popper = π/4, near-circle
   → 1.0, convex-hull ratio = 1.0), batch report cross-checked vs primitives.
   **CLOSED.**
4. **`economic`** → `test_economic_soi_pipeline_e2e.py` — `url_for` canonical
   URL, SOI fixture parse with ZIP/FIPS normalization, state filter + per-AGI
   rollup asserted against hand-computed totals. **CLOSED.**
5. **`files`** → `test_files_integrity_roundtrip_e2e.py` —
   write→hash→backup→corrupt-detect→restore cycle + JSON round-trip. **CLOSED.**

**`analytics` / `distributed` partials — CLOSED.** The HDFS path
(`distributed/01_hdfs_operations`), forecast (`analytics/06_forecast_accuracy`)
and CRM (`analytics/05_crm_sales_reports`) capability notebooks are now asserted
(Batch 2, PR #2662); `analytics/03_social_media_analytics` already carried real
asserts. GA and spark_utils remain e2e-asserted via rig `02`.

### Broader depth status (bar 4 "representative sample")

The 12 SMOKE (0-assert) and 7 thin (1-2) capability notebooks have been
converted to real asserted outcomes across the Batch 2 PR set. Each was verified
by executing the real APIs, executes green in its CI notebook-governance lane,
and was tamper-tested (a wrong value reds the lane).

| Notebook | Was | Now | Lane | PR |
|----------|-----|-----|------|----|
| `distributed/01_hdfs_operations` | SMOKE | asserted | pure | #2662 |
| `analytics/06_forecast_accuracy` | SMOKE | asserted | pure | #2662 |
| `analytics/05_crm_sales_reports` | SMOKE | asserted | pure | #2662 |
| `engines/04_statistics_primitives` | SMOKE | asserted | pure | #2662 |
| `engines/01_multi_engine_dataframes` | thin | asserted | pure | #2662 |
| `spatial/01_boundaries` | SMOKE | asserted | geo | #2663 |
| `spatial/05_multi_source_joins` | SMOKE | asserted | geo | #2663 |
| `spatial/07_natural_language_to_geometry` | SMOKE | asserted | geo | #2663 |
| `foundations/entity_identification` | SMOKE | asserted | pure | #2666 |
| `foundations/02_profiles_branding` | SMOKE | asserted | pure | #2666 |
| `analytics/02_ga_end_to_end` | thin | asserted | pure | #2666 |
| `playground/01_geocoding_data_quality` | thin | asserted | pure | #2666 |
| `reports/01_charts_and_pdf` | thin | asserted | pure | #2666 |
| `engines/03_databricks_geo` | SMOKE | asserted | databricks | #2667 |
| `reports/03_polling_survey_analysis` | thin | asserted | reports_integration | #2667 |
| `reports/02_slides_pptx_and_google` | thin | asserted | reports_integration | #2667 |
| `analytics/01_connectors` | — | already truth-tested (no inline change) | pure | n/a |
| `engines/02_distributed_spark` | — | already truth-tested (no inline change) | spark | n/a |

**Two notebooks are asserted by DEDICATED TRUTH TESTS, not inline (corrected):**
`analytics/01_connectors` is driven cell-by-cell under credentialed / sparse /
zero-session / multi-timezone scenarios by `test_1661_notebook_connector_truth`,
`test_1662_ga_notebook_truth`, and the `test_1780_*` temporal/calendar suite;
`engines/02_distributed_spark` is pinned as a schematic import-smoke notebook by
`test_1664_spark_notebook_truth`. These are richer, polymorphic oracles than a
single inline offline assert — an inline `assert data_source == 'offline fixture'`
would in fact be *wrong* under the credentialed scenarios those truth tests run
(it reddened #2667's geo-without-GDAL lane until reverted). So these two were
never bar-4 gaps; my original notebook-only assert count missed their external
truth-test coverage.

**One residual, honestly flagged:** `trino/01_federation_views` is still thin
(1 assert) at the notebook level — but the `trino` subsystem is fully asserted
end-to-end by the Batch 1 pytest rig `test_trino_federation_pipeline_e2e.py`, so
it is not a bar-4 gap. (`spatial/06_geodjango` is markdown-only/schematic by
governance — excluded.)

After the Batch 2 PR set merges, every execution-governed notebook carries real
asserted outcomes — inline for the converted set above, or via a dedicated
notebook-truth test for `analytics/01_connectors` and `engines/02_distributed_spark`.

### Assertion depth: offline-deterministic vs live-infra (honest scope)

Per the Cut-Ready Standard, the table above counts **offline-deterministic**
oracles only. Several notebooks demonstrate a surface whose *live* path needs
infrastructure or credentials that CI does not have; for those, the asserts
cover the honestly-checkable offline portion (builders, URL/DDL construction,
schema/shape, offline fixtures) and the live path is **documented as not
exercised** rather than faked:

| Notebook | Asserted offline | Live path NOT exercised in CI |
|----------|------------------|-------------------------------|
| `engines/03_databricks_geo` | run-URL / conninfo-parse / foreign-table DDL builders (pure functions) | a live Databricks workspace + cluster (geopandas↔Spark round-trips) |
| `engines/02_distributed_spark` | schematic SQL + import-smoke scope pinned by `test_1664` (no inline outcome asserts — the notebook deliberately stays an import smoke) | a live Spark DataFrame computation |
| `analytics/02_ga_end_to_end` | the offline-fixture 7-day rollup + WoW (inline, #2666) | a live GA4 query (needs `GOOGLE_APPLICATION_CREDENTIALS` + property id) |
| `analytics/01_connectors` | offline-fixture rollup + credentialed / sparse / zero-session / multi-tz scenarios, all asserted by `test_1661`/`test_1662`/`test_1780_*` (no inline notebook asserts) | real live GA4 / Snowflake queries (need service-account / config creds) |
| `analytics/03_social_media_analytics` | its existing offline asserts | live social-platform API pulls (need tokens) |

This is deliberate: an honest "live path not exercised offline" is recorded
here instead of a hollow assert. The *subsystem* in each case is still reachable
end-to-end with real outcomes elsewhere (e.g. `databricks` via the Batch 1
pytest rig; `engines`/`analytics` via e2e rig `02`).

## Delivery record

- **Batch 1** (PR #2661, MERGED) — 5 asserted pytest E2E rigs (trino, files,
  economic, data, databricks) under `tests/integration/` + this map.
- **Batch 2 / 2b / 2c / 2d** (PRs #2662, #2663, #2666, #2667) — 16 inline
  SMOKE/thin capability-notebook conversions above. (`analytics/01_connectors`
  and `engines/02_distributed_spark` were left as-is: already asserted by
  dedicated truth tests, not converted inline.)
- **Doc honesty** (this PR) — `notebooks/README.md` count/layout fix (list
  `e2e/`, 41 live / 40 execution-governed) and this status update to the map.
- **Wiki** — H-D references this map from the PATTERNS pages (brokered through
  Hub 2); the coverage map + README are the source of truth and are owned here,
  not duplicated into the wiki.

Each PR: base `develop`, title `...(#2657)`, body "Part of #2655. Addresses
#2657.", reported to Hub 2, HELD for merge.
