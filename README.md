# Siege Utilities

[![Python 3.11–3.14](https://img.shields.io/badge/python-3.11--3.14-blue.svg)](https://www.python.org/downloads/)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](LICENSE)
[![Documentation](https://img.shields.io/badge/docs-GitHub%20Pages-blue)](https://siege-analytics.github.io/siege_utilities/)

`siege_utilities` is the shared utilities library behind Siege Analytics workflows:

**Releases:** [GitHub releases](https://github.com/siege-analytics/siege_utilities/releases) · [PyPI](https://pypi.org/project/siege-utilities/) · [Changelog and migration notes](https://github.com/siege-analytics/siege_utilities/blob/main/CHANGELOG.md). The changelog's **BREAKING** sections describe breaking changes, most with a migration note; read them before upgrading across a major version.

- Geospatial + GeoDjango boundary/data services (`[geo]` uses compatible wheels without system GDAL; source builds of Fiona/Rasterio, or installed Pyogrio, require libgdal; `[geodjango]` PostGIS; `[gdal]` native OSGeo bindings)
- Census API, dataset selection, PL 94-171 and crosswalk tooling
- Isochrone analysis with configurable CRS and domain exceptions
- Multi-engine DataFrames: the same operations on pandas, DuckDB, Spark and PostGIS (`engines/`)
- Distributed and platform integrations: Spark/HDFS helpers (`distributed/`), the Databricks bridge (`databricks/`), Trino and Unity Catalog
- Analytics and CRM connectors: Google Analytics, Facebook, Snowflake, Google Workspace write APIs (Sheets, Docs, Slides, Drive) with multi-account management, and Salesforce, HubSpot, Zoho and Microsoft Dynamics 365 (`connectors/`)
- Domain packages for political, economic, education and survey (RIM weighting) data
- Configuration, profile and credential management
- Reporting: charts, maps, branded PDF reports and PowerPoint

## Related: Siege Analytics ZSH Configuration

`siege_utilities` works alongside [`siege_analytics_zshrc`](https://github.com/dheerajchand/siege_analytics_zshrc) — a modular ZSH configuration system for data engineering environments. Together they form a two-part toolchain:

- **siege_utilities** — Python library: geospatial, reporting, analytics, Django models, distributed computing
- **siege_analytics_zshrc** — Shell environment: Java/Spark/Hadoop/Python version management, credential handling, cluster connectivity

They are designed to work together (the ZSH config sets up `SPARK_HOME`, `JAVA_HOME`, pyenv, and credential paths that siege_utilities expects) but each can be used independently. You don't need the ZSH config to use the Python library, and vice versa.

## Python Version Support

| Version | Status | CI |
|---------|--------|-----|
| 3.11 | **Fully supported** (floor) | Required pass |
| 3.12 | **Fully supported** | Required pass |
| 3.13 | **Supported** | Runs in CI; a failure fails the run but is not a required check |
| 3.14 | **Experimental** | Runs in CI with `continue-on-error` while its native stack (numba, Apache Sedona, PySpark wheels) stabilizes |

The library requires Python 3.11+. With compatible binary wheels, the `[geo]` extra installs its geospatial dependencies without system GDAL. It includes GeoPandas, Shapely, Fiona, PyProj and Rasterio through Tobler; Pyogrio availability depends on the resolved GeoPandas version. If pip must build Fiona or Rasterio from source (or Pyogrio when installed), install the matching system `libgdal` development files first. The native OSGeo bindings (`from osgeo import gdal`) are a separate opt-in `[gdal]` extra that requires a system libgdal matching the wheel version (see [Installation Options](#installation-options)). GeoDjango/PostGIS (`[geodjango]`) loads the system libgdal at runtime.

## Install

See [Installation Options](#installation-options) for all supported install commands, or use the table below to find the right extras for your workflow.

### Getting Started by Use Case

Not sure which extras you need? Find your use case below. Each `pip install`
command pulls exactly the dependencies that use case requires — nothing more.
Extras are defined in `pyproject.toml`; this table is a curated subset of the
most common combinations.

| Use Case | Install Command | What You Get |
|----------|----------------|--------------|
| **Geocoding + Demographics + Maps** | `pip install siege-utilities[geo,reporting,data]` | Census geocoder, geopandas, matplotlib, folium, plotly, pandas, numpy |
| **Survey Analysis + Reports** | `pip install siege-utilities[survey,reporting,data]` | RIM weighting (weightipy), chart generation, PDF/PPTX export, pandas |
| **Analytics Connectors** | `pip install siege-utilities[analytics,data]` | Google Analytics, Facebook, Snowflake, pandas |
| **CRM Connectors** | `pip install siege-utilities[crm]` | Salesforce, HubSpot, Zoho and Microsoft Dynamics 365 connectors (MSAL for Dynamics), pandas |
| **Multi-Engine DataFrames (local)** | `pip install siege-utilities[performance]` | DuckDB backend for fast local analytics |
| **Multi-Engine DataFrames (cluster)** | `pip install siege-utilities[distributed]` | PySpark + Apache Sedona for distributed spatial processing |
| **GeoDjango Spatial Platform** | `pip install siege-utilities[geo,geodjango,data]` | Full spatial models, services, management commands, PostGIS |
| **Project Configuration** | `pip install siege-utilities[config-extras]` | Hydra + hydra-zen + OmegaConf structured configs |
| **Database Pipelines** | `pip install siege-utilities[database,data]` | SQLAlchemy, psycopg2, pandas, numpy |
| **Web Scraping + Data** | `pip install siege-utilities[web,data]` | BeautifulSoup, lxml, pandas |

Combine any extras freely: `pip install siege-utilities[geo,reporting,data,survey]`.
For a full install with everything: `pip install siege-utilities[all]`.

## Quick Usage

```python
import siege_utilities as su

su.log_info("Ready.")
recommendations = su.select_census_datasets("demographics", "tract")
```

Importing `siege_utilities` pulls in only the core (logging, settings, string
utilities) — heavy dependencies load lazily on first use, so the package is
safe to import with nothing but the core install. See
[`docs/MIGRATING_TO_9.md`](docs/MIGRATING_TO_9.md) for importing without heavy
extras, the 9.0.0 composition seams (`ReportSpec`, pluggable DataFrame
executors, `query()` / `query_to_pandas()`), and breaking changes when
upgrading from 8.0.0.

## Error Handling

`siege_utilities` follows a **fail-loud-over-silent-swallow** policy: when a
function cannot deliver its documented output, it raises a typed exception
rather than returning `None`, `False`, or an empty container that looks like
a legitimate "no result." This distinguishes real failures from expected
empty-input paths and prevents silent data corruption in downstream
pipelines.

Key exception types by subsystem:

| Subsystem | Exception | Parent | Raised When |
|-----------|-----------|--------|-------------|
| reporting (top-level) | `ReportingConfigError` | `RuntimeError` | export / import config fails |
| reporting.chart_types | `UnknownChartTypeError` | `LookupError` | chart type not in registry |
| reporting.chart_types | `ChartParameterError` | `ValueError` | required params missing / bad |
| reporting.chart_types | `ChartCreationError` | `RuntimeError` | `create_function` failed |
| reporting.client_branding | `ClientBrandingNotFoundError` | `LookupError` | named client has no config |
| reporting.client_branding | `ClientBrandingError` | `RuntimeError` | I/O or YAML parse failure |
| reporting.client_branding | `BrandingConfigError` | `ValueError` | a branding entry has the wrong shape (e.g. `page_margins.left`) |
| reporting.client_branding | `BrandingColorError` | `BrandingConfigError` | a branding `colors` entry is not a readable colour |
| reporting.report_generator | `TableRowTooTallError` | `ValueError` | a table row is taller than a page and cannot be split; no PDF is written |
| geo.census_geocoder | `CensusGeocodeError` | `RuntimeError` | Census API/network failure |
| geo.spatial_data | `SpatialDataError` | `RuntimeError` | portal dataset / OSM failure |
| geo.boundary_result | `BoundaryRetrievalError` (+ 6 subclasses) | `SiegeGeoError` | boundary lookup problems |
| geo.crosswalk | `CrosswalkUnavailable` | `ValueError` | no crosswalk configured for a requested year pair or geography |

All new exceptions use `raise ... from e` chaining — inspect `exc.__cause__`
to see the underlying error. Most of these types subclass `ValueError`,
`LookupError` or `RuntimeError`, so broad existing handlers for those
continue to work. `BoundaryRetrievalError` derives from `SiegeGeoError` →
`SiegeError` → `Exception`; catch it, or `SiegeError`, directly.

See [`docs/FAILURE_MODES.md`](docs/FAILURE_MODES.md) for the catalog of
silent-swallow patterns this library has eliminated and the migration
guidance for callers that relied on the old return-value behavior.

## Git helper requirements

Branch operations and workflows require Git 2.23 or newer and use `git switch`.
Branch and remote validators reject leading hyphens, `HEAD`, `@`, bare names
containing dots (such as `README.md`), and bare names matching files or directories
in `repo_path`. Standalone validators accept an optional `repo_path`, defaulting
to the current directory. Use names such as `main`, `hotfix-3`, `feature/x`, or
`release/1.2`; slash-namespaced branches remain valid even when a worktree path
has the same spelling.

All branch arguments, including workflow base and target branches, are validated
before any git command runs. `switch_branch` requires an exact local ref or an
exact `origin` remote-tracking ref and raises `ValueError` when neither exists.
It never falls back to restoring a path. Unsafe names raise `GitSecurityError`,
except that `create_feature_branch` retains `ValueError` for an invalid new name.

## Import Philosophy

This project intentionally favors convenience access patterns, including broad function availability from the package surface. That is a design choice, not an accident.

Contributor rule: convenience imports are acceptable in explicit API-aggregation surfaces, but implementation modules should prefer explicit imports to avoid hidden collisions and reduce regression risk.

## Contributor Requirements

Every PR must include:

- Tests for changed behavior (and regression test for bug fixes)
- Documentation updates
- Notebook updates when user-facing workflows or APIs change
- CodeRabbit feedback addressed for correctness/regression/API-risk findings
- Required CI/PR checks green (including CodeRabbit status once enabled)

### Pre-PR Validation Commands

```bash
# Test naming/location hygiene
python scripts/check_test_file_hygiene.py

# API contract tooling regression check
python scripts/contracts/generate_public_api_contract.py --output /tmp/contract_candidate.json
python scripts/contracts/compare_public_api_contracts.py \
  --baseline /tmp/contract_baseline.json \
  --candidate /tmp/contract_candidate.json \
  --release-impact <patch|minor|major> \
  --allowlist scripts/contracts/contract_allowlist.json

# Contract-tool unit tests
python -m pytest -q --no-cov tests/test_api_contract_tools.py
```

If a PR intentionally adds public API symbols, classify as `minor` and update
`scripts/contracts/contract_allowlist.json` in the same PR.

See:

- `docs/policies/CODING_STYLE.md`
- `docs/policies/PR_REVIEW_RUBRIC.md`
- `docs/policies/CHANGE_CLASSIFICATION_AND_RELEASE_POLICY.md`
- `docs/policies/CONTRIBUTOR_GOVERNANCE.md`
- `RELEASING.md`
- `docs/RELEASE_LINEAGE.md`
- `docs/EXAMPLES.md`
- `docs/ISOCHRONES_AND_WKLS.md`
- `docs/MANAGED_ENVIRONMENTS.md`
- `docs/INTENT.md` — per-module purpose + divergence catalog (ELE-2416)
- `docs/FAILURE_MODES.md` — cross-cutting anti-pattern catalog (ELE-2418)
- `docs/TEST_UPGRADES.md` — test-quality patterns and coverage scorecard (ELE-2419)
- `docs/ARCHITECTURE.md` + `docs/adr/` — three-layer model and ADRs (ELE-2417)
- `docs/NOTEBOOKS.md` — notebook inventory and consolidation plan (ELE-2421)
- `docs/MIGRATING_TO_9.md` — upgrading from 8.0.0: import-without-extras, the `ReportSpec` / executor-registration / `query()` seams, and 9.0.0 breaking changes

## External Contributor Workflow

Use this path when contributing from a fork:

1. Fork this repository on GitHub, then clone your fork:

```bash
git clone https://github.com/<your-user>/siege_utilities.git
cd siege_utilities
git remote add upstream https://github.com/siege-analytics/siege_utilities.git
```

2. Create and activate a local virtual environment, then install from the cloned repo:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

3. Validate notebooks and notebook outputs:

```bash
python -m pytest -q --no-cov tests/test_notebook_hygiene.py
```

If your change updates user-facing workflows or APIs, update the impacted notebooks and ensure `notebooks/output/` artifacts remain reviewable.

4. Open an issue in `siege-analytics/siege_utilities` describing the change for merge review, link your fork branch/PR, and include:
- Reproduction or motivation
- Proposed change scope
- Test evidence
- Documentation and notebook updates

## GeoDjango Integration

A spatial data platform of boundary, demographic, crosswalk, redistricting and political models, with population services and management commands to load them.

### Model Hierarchy

Abbreviated; the full set is in `siege_utilities/geo/django/models/`.

```
TemporalGeographicFeature (abstract — no geometry)
├── TemporalBoundary (abstract — MultiPolygon)
│   ├── CensusTIGERBoundary (abstract — GEOID + TIGER metadata)
│   │   ├── State, County, Tract, BlockGroup, Block, Place, ZCTA
│   │   ├── CongressionalDistrict, CBSA, UrbanArea, PUMA, TribalArea, CountySubdivision
│   │   ├── StateLegislativeUpper, StateLegislativeLower, VTD, Precinct
│   │   ├── SchoolDistrictElementary, Secondary, Unified
│   │   ├── Special districts (fire, water, hospital, library, cemetery, mosquito, other)
│   │   └── PlanDistrict (redistricting plans)
│   ├── GADMBoundary → GADMCountry, GADMAdmin1-5
│   ├── NLRBRegion, FederalJudicialDistrict
│   └── NCESLocaleBoundary, TimezoneGeometry, IsochroneResult
├── TemporalLinearFeature (abstract — MultiLineString)
├── TemporalPointFeature (abstract — Point)
│   └── SchoolLocation
└── SpatioTemporalEvent

Non-geometry models: DemographicSnapshot, DemographicTimeSeries, TemporalCrosswalk,
boundary intersections (County×CD, VTD×CD, Tract×CD), RedistrictingPlan,
CongressionalTerm, Seat, Race, and NLRB case records.
```

### Spatial Queries

```python
from django.contrib.gis.geos import Point
from siege_utilities.geo.django.models import Tract, County, State

# Find tract containing a point
point = Point(-122.4194, 37.7749, srid=4326)
tract = Tract.objects.containing_point(point).for_year(2020).first()

# Nearest boundaries within distance (meters)
nearby = County.objects.nearest(point, max_distance_m=50_000)

# Temporal + spatial filtering
counties_2020 = County.objects.for_state("06").for_year(2020)
```

### Management Commands

```bash
# Census TIGER/Line boundaries
python manage.py populate_boundaries --year 2020 --type county --state CA

# Demographics from ACS (--variables takes a group: total_population,
# demographics_basic, race_ethnicity, income, education, poverty, housing or all;
# the Census API key comes from CENSUS_API_KEY)
python manage.py populate_demographics --year 2020 --type tract --state CA --variables income

# PL 94-171 redistricting data
python manage.py populate_pl_demographics --year 2020 --state CA

# Boundary crosswalks (2010 → 2020)
python manage.py populate_crosswalks --source-year 2010 --target-year 2020 --type tract

# NCES locale boundaries, school locations and district enrichment
python manage.py populate_nces --year 2020 --action all

# NLRB region boundaries
python manage.py populate_nlrb_regions --year 2024

# Timezone boundaries (from timezone-boundary-builder)
python manage.py populate_timezones --file timezones.geojson --year 2024

# NCES urbanicity codes for tracts
python manage.py classify_urbanicity --year 2020 --state CA

# Congressional terms (1st Congress through --through, default 119)
python manage.py populate_congressional_terms

# Recompute save()-derived fields on rows inserted with bulk_create
python manage.py backfill_derived_fields --dry-run

# Stage TIGER boundaries on S3 for Spark broadcast joins (needs the [s3] and
# [geo] extras; --dry-run skips bucket creation and uploads but still builds
# the S3 client)
python manage.py stage_boundaries_s3 --year 2020 --type county --dry-run
```

Run `python manage.py <command> --help` for every option.

### Services

| Service | Purpose |
|---------|---------|
| `BoundaryPopulationService` | Load TIGER/Line shapefiles into boundary models |
| `DemographicPopulationService` | Fetch ACS/Decennial data into DemographicSnapshot |
| `CrosswalkPopulationService` | Build boundary change crosswalks between vintages |
| `TimeseriesService` | Auto-populate DemographicTimeSeries from snapshots |
| `DemographicRollupService` | Aggregate child geographies to parents (GEOID or crosswalk) |
| `UrbanicityClassificationService` | Classify tracts by NCES urbanicity codes |
| `NCESPopulationService` | Load school districts, locales, and school locations |
| `NLRBPopulationService` | Populate NLRB region boundaries |
| `TimezonePopulationService` | Load IANA timezone geometries from GeoJSON |
| `IsochroneComputeService` | Compute isochrones through external providers and cache them in PostGIS |
| `RDHLoaderService` | Load Redistricting Data Hub plans into the redistricting models |

### Demographics & Rollups

```python
from siege_utilities.geo.django.models import DemographicSnapshot, DemographicTimeSeries
from siege_utilities.geo.django.services import DemographicRollupService

# Query demographics
snapshots = DemographicSnapshot.objects.filter(
    content_type__model='tract',
    dataset='acs5',
    year=2020,
)

# Roll up tract data to county level.
# Pick an operation valid for the variable: count/total variables are
# additive, so sum them; a median, rate or percentage is NOT additive and
# must use a population-weighted average instead of a meaningless sum.
svc = DemographicRollupService()

# Total population (B01003_001E) is a count -> sum.
population = svc.rollup(
    source_level='tract',
    target_level='county',
    year=2020,
    variables=['B01003_001E'],
    operation='sum',
    state_fips='06',
    min_coverage=0.8,  # warn if <80% of child geographies have data
)

# Median household income (B19013_001E) is not additive -> population-weighted
# average (summing medians across tracts gives a meaningless number).
median_income = svc.rollup(
    source_level='tract',
    target_level='county',
    year=2020,
    variables=['B19013_001E'],
    operation='weighted_avg',
    state_fips='06',
)

# Crosswalk-aware rollup (handles boundary changes)
results = svc.rollup(
    source_level='tract',
    target_level='county',
    year=2020,
    variables=['B01003_001E'],
    crosswalk_year=2010,  # map 2010 tracts to 2020 counties via crosswalk
)
```

## Census Data Intelligence

Consolidated Census metadata registry with intelligent dataset selection.

```python
from siege_utilities.config.census_registry import (
    SurveyType, GeographyLevel, resolve_geographic_level,
    VARIABLE_GROUPS, CANONICAL_GEOGRAPHIC_LEVELS,
)
from siege_utilities.geo import quick_census_selection

# Resolve geography aliases
level = GeographyLevel("congressional_district")  # resolves alias → "cd"

# Quick selection for analysis
result = quick_census_selection("business", "county")
print(f"Use {result['recommendations']['primary_recommendation']['dataset']}")

# Census API with caching
from siege_utilities.geo import CensusAPIClient

client = CensusAPIClient(cache_backend='django')  # needs configured Django settings; default: 'parquet'
data = client.fetch_data(
    variables=['B19013_001E'],
    year=2020,
    dataset='acs5',
    geography='tract',
    state_fips='06',
)
```

## Census API Client

Direct access to Census Bureau data with built-in caching and rate limiting.

```python
from siege_utilities.geo import CensusAPIClient

client = CensusAPIClient(api_key="your-key")

# ACS 5-Year estimates (margins of error are added unless include_moe=False)
median_income = client.fetch_data(
    variables=['B19013_001E', 'B01003_001E'],
    year=2020,
    dataset='acs5',
    geography='county',
    state_fips='06',
)

# PL 94-171 redistricting data
from siege_utilities.geo.census_files.pl_downloader import PLFileDownloader

downloader = PLFileDownloader()
pl_data = downloader.get_data("CA", year=2020, geography='tract')
```

## Hydra + Pydantic Configuration

Requires the `[config-extras]` extra.

```python
from siege_utilities.config import HydraConfigManager

with HydraConfigManager() as manager:
    user_profile = manager.load_user_profile()
    branding = manager.load_branding_config("client_a")
    db_connections = manager.load_database_connections("client_a")
```

## Reporting & Visualization

```python
from siege_utilities.reporting import ReportGenerator

brand = {"colors": {"primary": "#13293D", "secondary": "#2A628F", "text_color": "#1B1B1B"}}
report_gen = ReportGenerator("Demo Company", branding_config=brand)

report = report_gen.create_comprehensive_report(title="Analytics Summary")
report = report_gen.add_text_section(report, "Overview", "Report summary.")
report = report_gen.add_table_section(
    report, "Largest counties",
    [["Harris", 4731145], ["Travis", 1290188]],
    headers=["County", "Population"],
)
report_gen.generate_pdf_report(report, output_path="report.pdf")
```

A branded report draws the header, footer and page numbers on every page,
uses the brand margins and colours its tables; wide tables are fitted to the
page. `branding_config=None` (the default) looks the branding up by
`client_name`, and `branding_config={}` gives an unbranded report.
`ReportGenerator` creates its `output_dir` (default `./reports`) and the
branding directory `~/.siege_utilities/branding` when it is constructed; the
PDF goes to `output_path`. Logo URLs in
the branding are downloaded only with `fetch_remote_assets=True`; by default a
PDF build makes no network calls. `AnalyticsReportGenerator` and
`SocialMediaReportGenerator` take the same two arguments and return the path of
the PDF they write; PowerPoint decks come from `PowerPointGenerator`.

**Capabilities**: 7+ map types (choropleth, marker, 3D, heatmap, cluster, flow), branded PDF reports with TOC, PowerPoint generation, GA geographic analysis with Census demographic joins.

## Function Categories

Main packages; the smaller `admin` (profile locations) and `data` (statistics primitives) packages are not listed.

| Category | Package | Description | Extras |
|----------|---------|-------------|--------|
| **Core** | `core` | Logging, strings, basic utils | none |
| **Config** | `config`, `conf` | Database, project, client and credential setup | none (`[config-extras]` for Hydra, `[credentials]` for keyring) |
| **Files** | `files` | File ops, paths, remote downloads | none (`[data]` for tabular file formats) |
| **Geo** | `geo` | Census data, boundaries, geocoding, isochrones, spatial ops, GeoDjango | `[geo]`, `[geodjango]` |
| **Engines** | `engines` | One DataFrame API over pandas, DuckDB, Spark and PostGIS | `[data]`, `[performance]`, `[distributed]`, `[database]` plus `[geo]` for PostGIS |
| **Distributed** | `distributed`, `databricks` | Spark/HDFS helpers, Databricks bridge | `[distributed]`, `[databricks]` |
| **Federation** | `trino`, `oss_unity_catalog` | Trino federation SQL builders; external-table registration for open-source Unity Catalog | none |
| **Analytics** | `analytics` | Google Analytics, Workspace (Sheets/Docs/Slides), Facebook, Snowflake | `[analytics]` |
| **CRM** | `connectors` | Salesforce, HubSpot, Zoho, Microsoft Dynamics 365 | `[crm]` |
| **Reporting** | `reporting` | Charts, maps, branded PDF reports, PowerPoint | `[reporting]` |
| **Survey** | `survey` | RIM weighting and survey reports | `[survey]` |
| **Domain data** | `political`, `economic`, `education`, `reference` | Political, economic and education data primitives and reference lookups | `[data]` for the economic, education and sample-data readers |
| **Identifiers** | `identifiers` | Deterministic UUID5 identifiers and name, address and phone normalization | none |
| **Schema** | `schema` | Schema migration runner | `[schema]` |
| **Git** | `git` | Branch ops, commit management | none |
| **Development** | `development`, `testing`, `hygiene` | Architecture analysis, test environment setup, docstring generation | none |

## Installation Options

```bash
# Core only (pyyaml, requests, httpx, tqdm, pydantic)
pip install siege-utilities

# Add extras for what you need
pip install siege-utilities[geo]              # usually no system GDAL with compatible wheels; Fiona/Rasterio source builds need it
pip install siege-utilities[geodjango]        # geo use + Django, DRF, PostGIS (system libgdal at runtime)
pip install siege-utilities[data]             # pandas, numpy, openpyxl, pyarrow, faker, scipy
pip install siege-utilities[reporting]        # matplotlib, seaborn, folium, plotly, reportlab
pip install siege-utilities[analytics]        # Google auth + API client, GA4 data/admin, Facebook Business, Snowflake, pandas
pip install siege-utilities[crm]              # Salesforce, HubSpot, Zoho, Dynamics 365 connectors (MSAL, pandas)
pip install siege-utilities[distributed]      # PySpark, Apache Sedona
pip install siege-utilities[databricks]       # Databricks SDK, PySpark
pip install siege-utilities[performance]      # DuckDB backend
pip install siege-utilities[config-extras]    # Hydra, hydra-zen, omegaconf
pip install siege-utilities[web]              # BeautifulSoup, lxml
pip install siege-utilities[database]         # SQLAlchemy, psycopg2
pip install siege-utilities[schema]           # psycopg 3 for the schema migration runner
pip install siege-utilities[survey]           # weightipy RIM weighting
pip install siege-utilities[all]              # Broad convenience set; omits [gdal], [wkls], [schema], [survey], [credentials], [notebooks], [dev], plus two [geo] dependencies

# Further extras: [h3], [s2], [wkls], [etter], [3d], [credentials], [s3],
# [notebooks], [dev]; see [project.optional-dependencies] in pyproject.toml.

# Native OSGeo bindings (only if you import `osgeo` directly) — pin to your
# system libgdal; this is the path CI exercises. A bare [geo,gdal] resolves
# the newest gdal in >=3.6,<4 and fails to build against an older libgdal.
sudo apt-get install -y gdal-bin libgdal-dev   # or: brew install gdal
pip install siege-utilities[geo]
pip install "gdal==$(gdal-config --version)"

# Combine extras
pip install siege-utilities[data,geo,reporting]

# Development
git clone https://github.com/siege-analytics/siege_utilities.git
cd siege_utilities
pip install -e ".[all,dev]"
```

## Testing

More than 9,000 test functions across all modules (before parametrization).

```bash
# Full suite
python -m pytest tests/ -v

# By marker
python -m pytest tests/ -m core
python -m pytest tests/ -m geo
python -m pytest tests/ -m "not requires_gdal"

# Quick smoke test
python -m pytest tests/ --tb=short -q
```

## Architecture

Main packages; see [`docs/ARCHITECTURE.md`](https://github.com/siege-analytics/siege_utilities/blob/main/docs/ARCHITECTURE.md) for the layer model.

```
siege_utilities/
├── config/              # Census registry, Hydra/Pydantic configs, client and credential management
│   ├── census_registry.py   # Single source of truth for Census metadata
│   └── ...
├── geo/                 # Geospatial: Census API, GEOID utils, geocoding, isochrones, spatial ops
│   ├── census_api_client.py
│   ├── census_files/    # PL 94-171, TIGER/Line downloaders
│   └── django/          # GeoDjango integration
│       ├── models/      # Boundary, demographic, crosswalk, redistricting and political models
│       ├── services/    # Population services
│       ├── management/  # Management commands
│       ├── managers/    # Custom querysets (containing_point, nearest, for_year)
│       └── serializers/ # DRF GeoJSON serializers
├── engines/             # One DataFrame API over pandas, DuckDB, Spark and PostGIS
├── distributed/         # Spark and HDFS helpers
├── databricks/          # Databricks auth, sessions, Unity Catalog, Lakebase, DataFrame bridge
├── trino/, oss_unity_catalog/   # Trino federation SQL builders, open-source Unity Catalog table registration
├── connectors/          # Salesforce, HubSpot, Zoho, Dynamics 365 CRM connectors
├── analytics/           # GA4, Google Workspace (Sheets/Docs/Slides), Facebook, Snowflake
├── reporting/           # Branded PDF, PowerPoint, charts, maps, GA reports
├── survey/              # RIM weighting and survey reports
├── political/, economic/, education/, reference/   # Domain data primitives
├── identifiers/         # Deterministic UUID5 identifiers, name/address/phone normalization
├── hygiene/             # Docstring generation for this package
├── schema/              # Schema migration runner
├── files/               # File operations, hashing, remote downloads
├── git/                 # Branch and commit helpers
├── core/                # Logging, string utilities
└── development/         # Architecture analysis, package management
```

## Documentation

Three layers, each answering a different question:

- **[GitHub Wiki](https://github.com/siege-analytics/siege_utilities/wiki)** — the
  **narrative, architecture and pattern** companion. Start at the
  [Home](https://github.com/siege-analytics/siege_utilities/wiki) page for the
  composition-chain overview, then
  [Architecture Overview](https://github.com/siege-analytics/siege_utilities/wiki/Architecture-Overview)
  and [Design Decisions](https://github.com/siege-analytics/siege_utilities/wiki/Design-Decisions)
  for *why* the library is shaped the way it is, the domain how-to guides
  (Geocoding, Census, Engines, Reporting, Survey, Political), and the
  [Patterns](https://github.com/siege-analytics/siege_utilities/wiki/Patterns)
  recipes for building common end-to-end tasks.
- **[Sphinx / API Reference](https://siege-analytics.github.io/siege_utilities/)** —
  the generated reference layer (every public symbol); source under `docs/`,
  with architecture decisions recorded in `docs/adr/` and the upgrade guide in
  [`docs/MIGRATING_TO_9.md`](docs/MIGRATING_TO_9.md).
- **Notebooks** — runnable, asserted examples organized by capability (not by
  module tree); see [`notebooks/README.md`](notebooks/README.md) for the map.
  Every live notebook is under the notebook hygiene checks; run
  `python3 scripts/check_notebook_inventory.py --json` for the authoritative
  live/archived inventory and execution list.

## Contributing

See **[CONTRIBUTING.md](CONTRIBUTING.md)** for the full guide: fork, clone, install locally, run tests, and submit a PR.

Quick version:

```bash
git clone https://github.com/<your-user>/siege_utilities.git
cd siege_utilities
python3.11 -m venv .venv && source .venv/bin/activate
pip install -e ".[all,dev]"
python -m pytest tests/ -v
```

## License

`siege_utilities` is licensed under the [Apache License, Version 2.0](LICENSE).
See [`NOTICE`](NOTICE) for the copyright notice and
[`LICENSES/wkls.md`](LICENSES/wkls.md) for third-party attribution.

Releases 1.0.0 through 3.8.1 were published under the MIT License, and
releases 3.8.2 through 5.0.0 under AGPL-3.0-only OR the Siege Analytics
commercial license (effective March 6, 2026). Every published release keeps
the terms it was published under. Apache-2.0 applies to the current
development revision and to every release after 5.0.0. See
[`docs/LICENSE_MODEL.md`](docs/LICENSE_MODEL.md).

---

**Siege Utilities**: Spatial Intelligence, In Python.
