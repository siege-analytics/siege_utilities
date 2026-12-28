# siege_utilities notebooks

Capability-focused demos, organized by what a user is trying to do rather than
by module tree. Each notebook opens with a standard `What this shows / Why it
matters / Prereqs / Next` header and ends with a `## Related` footer pointing
at source, tests, and architectural decisions.

## Running example — two Siege Analytics partner firms

The notebooks tell a single story threaded through two partner firms of Siege
Analytics. A first-time reader sees how the library's modules compose end-to-end
for realistic work. The current repository has 41 live notebooks: 40
execution-governed canonical notebooks plus one markdown-only schematic
(`spatial/06_geodjango`); #1227 has no remaining legacy live notebook
rewrite/archive backlog.

- **ElectInfo** ([elect.info](https://elect.info)) — political / civic analytics. Owns the spatial,
  redistricting, survey, FEC / campaign-finance, engine-scaling, PDF reporting,
  and statistics-primitives notebooks.
- **Masai Interactive** ([masaiinteractive.com](https://masaiinteractive.com)) — web / social analytics.
  Owns the external-connector, GA end-to-end, and slides / Google Workspace
  delivery notebooks.

Both firms ship as predefined branding templates in
`siege_utilities/reporting/client_branding.py` (`elect_info` and
`masai_interactive`); `foundations/02_profiles_branding.ipynb` registers both
explicitly and proves the wire-up by rendering the same chart under each brand.

Spatial and other larger datasets are **not committed** to the repo — each
notebook that needs one calls `siege_utilities.cache.ensure_sample_dataset`,
which downloads on first run into `~/.cache/siege_utilities/notebooks/` (or
wherever `SIEGE_UTILITIES_CACHE_DIR` points).

## Layout

```
notebooks/
  foundations/   config, profiles, branding — everything else depends on these
  spatial/       geographies, geocoding, maps, spatial joins, GeoDjango
  reports/       chart gallery + PDF, slides (PPTX & Google), polling/survey
  analytics/     external data connectors, GA end-to-end
  engines/       pandas ↔ DuckDB ↔ Spark ↔ Databricks, statistics primitives
  e2e/           cross-subsystem end-to-end rigs, truth-pinned (#2539)
  acceptance/    installed-wheel release-seam acceptance rig
  playground/    pure/offline public API consumer-contract notebooks
  archive/       retired / superseded notebooks — not part of CI
```

## Canonical demos

### `foundations/`
| File | Capability |
|---|---|
| [`01_configuration.ipynb`](./foundations/01_configuration.ipynb) | Hydra + Pydantic config, env handling |
| [`02_profiles_branding.ipynb`](./foundations/02_profiles_branding.ipynb) | Users, clients, Actor model, branding (consolidates Person/Actor + branding deep-dive) |
| [`entity_identification.ipynb`](./foundations/entity_identification.ipynb) | Deterministic donor/customer deduplication with normalized names and UUID5 identifiers |
| [`file_operations_and_security.ipynb`](./foundations/file_operations_and_security.ipynb) | Atomic writes, path traversal checks, and safe shell-command handling |

### `spatial/`
| File | Capability |
|---|---|
| [`01_boundaries.ipynb`](./spatial/01_boundaries.ipynb) | Census TIGER + demographics + GADM (consolidates 3 notebooks) |
| [`02_geocoding.ipynb`](./spatial/02_geocoding.ipynb) | Census geocoder + SpatiaLite cache |
| [`03_choropleth_maps.ipynb`](./spatial/03_choropleth_maps.ipynb) | Choropleth / bivariate / flow |
| [`04_redistricting.ipynb`](./spatial/04_redistricting.ipynb) | RDH + VTD routing |
| [`05_multi_source_joins.ipynb`](./spatial/05_multi_source_joins.ipynb) | Cross-source spatial joins (dirty-data canonical) |
| [`06_geodjango.ipynb`](./spatial/06_geodjango.ipynb) | GeoDjango + PostGIS |
| [`07_natural_language_to_geometry.ipynb`](./spatial/07_natural_language_to_geometry.ipynb) | Natural-language spatial filters resolved to fixture geometry and GeoPandas handoff |

### `reports/`
| File | Capability |
|---|---|
| [`01_charts_and_pdf.ipynb`](./reports/01_charts_and_pdf.ipynb) | ChartGenerator gallery + ReportLab PDF (consolidates PDF features) |
| [`02_slides_pptx_and_google.ipynb`](./reports/02_slides_pptx_and_google.ipynb) | `Argument` → PowerPoint + Google Slides (consolidates Workspace notebook) |
| [`03_polling_survey_analysis.ipynb`](./reports/03_polling_survey_analysis.ipynb) | Survey pipeline end-to-end incl. `WaveSet.compare_chain` |
| [`04_survey_full_showcase.ipynb`](./reports/04_survey_full_showcase.ipynb) | Survey TableTypes and branded multi-section PDF showcase |

### `config/`
| File | Capability |
|---|---|
| [`credential_management.ipynb`](./config/credential_management.ipynb) | Credential backend discovery and missing-credential handling without real secrets |

### `playground/`
| File | Capability |
|---|---|
| [`00_public_api_contracts.ipynb`](./playground/00_public_api_contracts.ipynb) | Public import shape, geocoding core contracts, and optional-dependency introspection |
| [`01_geocoding_data_quality.ipynb`](./playground/01_geocoding_data_quality.ipynb) | Fixture-backed Census/Nominatim/cache geocoding data-quality contracts |

### `analytics/`
| File | Capability |
|---|---|
| [`01_connectors.ipynb`](./analytics/01_connectors.ipynb) | External analytics source zoo (GA, Facebook, Snowflake) |
| [`02_ga_end_to_end.ipynb`](./analytics/02_ga_end_to_end.ipynb) | Offline fixed-date GA demo: synthetic fixture rendered to a PDF report |
| [`03_social_media_analytics.ipynb`](./analytics/03_social_media_analytics.ipynb) | Social media fixture analytics and report payload assembly |
| [`04_crm_pipeline.ipynb`](./analytics/04_crm_pipeline.ipynb) | CRM pipeline deduplication, geographic preparation, and write-back planning |
| [`05_crm_sales_reports.ipynb`](./analytics/05_crm_sales_reports.ipynb) | CRM sales reporting fixtures, charts, and report planning |
| [`06_forecast_accuracy.ipynb`](./analytics/06_forecast_accuracy.ipynb) | Forecast accuracy scorecard (MAPE, bias, per-category breakdown) via `ForecastAnalyzer` |

### `distributed/`
| File | Capability |
|---|---|
| [`01_hdfs_operations.ipynb`](./distributed/01_hdfs_operations.ipynb) | HDFS config factories + operations handle + content addressing, exercised offline (local/cluster call-shape symmetry) |

### `trino/`
| File | Capability |
|---|---|
| [`01_federation_views.ipynb`](./trino/01_federation_views.ipynb) | Trino federation `CREATE VIEW` SQL generation over a PostgreSQL source (OSS UC analog), with allow-list identifier safety, offline |

### `engines/`
| File | Capability |
|---|---|
| [`01_multi_engine_dataframes.ipynb`](./engines/01_multi_engine_dataframes.ipynb) | pandas / DuckDB / Spark via one abstraction |
| [`02_distributed_spark.ipynb`](./engines/02_distributed_spark.ipynb) | Spark + Sedona at scale |
| [`03_databricks_geo.ipynb`](./engines/03_databricks_geo.ipynb) | Databricks bridges, LakeBase, Unity Catalog (no Sedona) |
| [`04_statistics_primitives.ipynb`](./engines/04_statistics_primitives.ipynb) | MOE propagation, NAICS/SOC crosswalks, cross-tab primitive |

## Old path → new path

If you have a bookmark or external link pointing at the old flat numbering, this is where it went:

| Old | New |
|---|---|
| `01_Configuration_System_Demo` | `foundations/01_configuration` |
| `02_Create_User_Client_Profiles` | `foundations/02_profiles_branding` |
| `03_Person_Actor_Architecture` | merged into `foundations/02_profiles_branding` |
| `04_Spatial_Data_Census_Boundaries` | `spatial/01_boundaries` |
| `05_Choropleth_Maps` | `spatial/03_choropleth_maps` |
| `06_Report_Generation` | `reports/01_charts_and_pdf` |
| `07_Geocoding_Address_Processing` | `spatial/02_geocoding` |
| `08_Sample_Data_Generation` | dissolved — utility; sample generators inlined where used |
| `09_Analytics_Connectors` | `analytics/01_connectors` |
| `10_Profile_Branding_Testing` | merged into `foundations/02_profiles_branding` |
| `11_ReportLab_PDF_Features` | merged into `reports/01_charts_and_pdf` |
| `12_PowerPoint_Generation` | `reports/02_slides_pptx_and_google` |
| `13_GeoDjango_Integration` | `spatial/06_geodjango` |
| `14_GA_Analytics_Report` | `analytics/02_ga_end_to_end` |
| `15_Census_Demographics_Integration` | merged into `spatial/01_boundaries` |
| `16_Spark_Distributed_Operations` | `engines/02_distributed_spark` |
| `17_Developer_Tooling` | `archive/` (meta, not a library demo) |
| `18_Google_Workspace` | merged into `reports/02_slides_pptx_and_google` |
| `19_NLRB_Data_Integration` | `archive/` (narrow) |
| `20_Multi_Source_Spatial_Tabulation` | `spatial/05_multi_source_joins` |
| `21_Enterprise_Onboarding_Presentation` | `archive/` (marketing, not a demo) |
| `22_Temporal_Political_Models` | `archive/` (superseded by `WaveSet`) |
| `23_Redistricting_Analysis` | `spatial/04_redistricting` |
| `24_DuckDB_Engine_Abstraction` | `engines/01_multi_engine_dataframes` |
| `25_SpatiaLite_Cache_Geocoding` | merged into `spatial/02_geocoding` |
| `26_International_Boundaries_GADM` | merged into `spatial/01_boundaries` |
| `27_Advanced_Census_MOE_NAICS` | `engines/04_statistics_primitives` |
| `28_Polling_Survey_Analysis` | `reports/03_polling_survey_analysis` |

### `economic/`
| File | Capability |
|---|---|
| [`economic_data_irs_bls.ipynb`](./economic/economic_data_irs_bls.ipynb) | IRS SOI and BLS QCEW parsing with deterministic fixture data and provenance/grain notes |

### `git/`
| File | Capability |
|---|---|
| [`repo_analysis.ipynb`](./git/repo_analysis.ipynb) | Repository status, branch, and commit analysis against a temporary fixture repo |

### `e2e/`

Cross-subsystem end-to-end rigs. Each executes green in a CI notebook-governance
lane and carries **real asserted outcomes** (not smoke/exists), and each is
pinned against decay by a paired `tests/test_2539_e2e_<name>_notebook_truth.py`
(the #1676 claim/code-drift gate). See [`e2e/COVERAGE_MAP.md`](./e2e/COVERAGE_MAP.md)
for the full subsystem → rig map.

| File | CI lane | Workflow it proves end-to-end |
|---|---|---|
| [`01_geo_composition_chain.ipynb`](./e2e/01_geo_composition_chain.ipynb) | geo | address → geocoder → GEOID → boundary join → areal overlay → choropleth |
| [`02_engine_parity_pipeline.ipynb`](./e2e/02_engine_parity_pipeline.ipynb) | spark | one analysis computed identically across pandas / DuckDB / Spark |
| [`03_connector_to_report.ipynb`](./e2e/03_connector_to_report.ipynb) | pure | CRM connector → DataFrame → author-once report in many formats |
| [`04_census_classify.ipynb`](./e2e/04_census_classify.ipynb) | pure | education ingest → urbanicity classify → address-weighted distribution |
| [`05_survey_to_banner_book.ipynb`](./e2e/05_survey_to_banner_book.ipynb) | pure | survey waves → longitudinal tracker → banner-book report |
| [`06_redistricting_temporal.ipynb`](./e2e/06_redistricting_temporal.ipynb) | pure | which redistricting plan applied when, on which Census vintage |
| [`07_identifiers_fuzzy_seam.ipynb`](./e2e/07_identifiers_fuzzy_seam.ipynb) | pure | multi-vendor precinct seam: canonicalize → identity → fuzzy score |
| [`08_political_schema_fixture.ipynb`](./e2e/08_political_schema_fixture.ipynb) | pure | political schema DDL shape + fixture-backed read path |

## Governance status

All 41 live notebooks are listed in hygiene governance; 40 are in execution
groups and `spatial/06` is a markdown-only schematic (#1671). No legacy live
notebook backlog remains.

Run `python3 scripts/check_notebook_inventory.py --json` for the current
machine-readable inventory and `--check` to guard missing references and local
home-path leaks.

## Running notebooks

```bash
# Install the library editable plus all extras:
uv pip install -e '.[all,dev]'

# Execute a notebook headlessly against the project venv:
uv run jupyter nbconvert \
    --to notebook --execute --inplace \
    --ExecutePreprocessor.kernel_name=siege-utilities-venv \
    notebooks/reports/03_polling_survey_analysis.ipynb
```

## Archive

Notebooks in [`archive/`](./archive/) are retained for historical reference
only. They are not part of the `pytest --nbmake` gate and may reference
deprecated APIs. See [`archive/README.md`](./archive/README.md) for the retirement rationale.

## See also

- [`docs/NOTEBOOKS.md`](../docs/NOTEBOOKS.md) — inventory + consolidation history
- [`docs/INTENT.md`](../docs/INTENT.md) — per-module purpose catalogue
- [`docs/ARCHITECTURE.md`](../docs/ARCHITECTURE.md) — layered model the notebooks exercise
