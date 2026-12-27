# Examples Index

Canonical runnable examples are kept with package code.

## Primary Examples

- `siege_utilities/examples/enhanced_features_demo.py`
- `siege_utilities/reporting/examples/comprehensive_mapping_example.py`
- `siege_utilities/reporting/examples/bivariate_choropleth_example.py`
- `siege_utilities/reporting/examples/ga_geographic_analysis.py`
- `siege_utilities/reporting/examples/google_analytics_report_example.py`

## Primary Notebooks

The notebooks are organized into topical subdirectories under `notebooks/`.
Canonical entry points by capability:

- **Reporting / charts / PDF:** `notebooks/reports/01_charts_and_pdf.ipynb`
- **Slides + Google Workspace:** `notebooks/reports/02_slides_pptx_and_google.ipynb`
- **Geocoding (Census batch, cache, quality flags):** `notebooks/spatial/02_geocoding.ipynb`
- **Boundary retrieval + choropleth:** `notebooks/spatial/01_boundaries.ipynb`, `notebooks/spatial/03_choropleth_maps.ipynb`
- **Multi-source spatial joins:** `notebooks/spatial/05_multi_source_joins.ipynb`
- **Natural-language geometry parsing:** `notebooks/spatial/07_natural_language_to_geometry.ipynb`
- **Analytics connectors (GA, Facebook, Snowflake):** `notebooks/analytics/01_connectors.ipynb` and siblings
- **Configuration + credentials:** `notebooks/foundations/01_configuration.ipynb`, `notebooks/config/credential_management.ipynb`

See `notebooks/README.md` for the full index.

## Execution

Run examples from repository root:

```bash
python -m siege_utilities.examples.enhanced_features_demo
python -m siege_utilities.reporting.examples.bivariate_choropleth_example
python -m siege_utilities.reporting.examples.ga_geographic_analysis
python -m siege_utilities.reporting.examples.google_analytics_report_example
```

The reporting demos require the `reporting` extra and use sample data without
credentials or boundary downloads. Their illustrative polygons are synthetic.

## Spatial write-mode and CRS preservation (#1844)

`spatial_transformations` writes are **non-destructive by default**: the
`if_exists` argument defaults to `'fail'`, so writing to a table that already
exists raises rather than silently overwriting or appending (#1818/#1586). Pass
`if_exists='replace'` to overwrite deliberately, or `'append'` to add rows.

### DuckDB (in-process)

```python
from siege_utilities.geo.spatial_transformations import SpatialDataTransformer

t = SpatialDataTransformer()
t.convert_format(gdf, "duckdb", db_path="spatial.duckdb", table_name="places")
# Non-destructive default: this raises ValueError ("already exists") —
# the first table is untouched.
t.convert_format(gdf2, "duckdb", db_path="spatial.duckdb", table_name="places")
# Overwrite deliberately:
t.convert_format(gdf2, "duckdb", db_path="spatial.duckdb",
                 table_name="places", if_exists="replace")
```

> **DuckDB CRS caveat (#2036, open):** the DuckDB conversion path stores geometry
> as WKT only and does **not** record the CRS, so a round-trip reads back
> `crs=None`. Re-apply the CRS on read, or use the PostGIS path below when CRS
> round-tripping matters. Executed coverage:
> `tests/test_1844_spatial_write_mode_duckdb.py`.

### PostGIS (live server)

```python
from siege_utilities.geo.spatial_transformations import PostGISConnector

conn = PostGISConnector("postgresql://.../gis")
conn.upload_spatial_data(gdf, "places", if_exists="fail")      # default; refuses an existing table
conn.upload_spatial_data(gdf2, "places", if_exists="replace")  # overwrite (rolls back on failure)
back = conn.download_spatial_data("places", geom_col="geometry")
# PostGIS preserves the CRS: to_postgis writes the SRID, download reads it back.
assert back.crs.to_epsg() == gdf.crs.to_epsg()
```

PostGIS write-mode and CRS preservation are **documented** here rather than
executed in CI: `upload_spatial_data` → `to_postgis` needs the `[geo]` extra's
`geoalchemy2`, which is not installed in the governance or test-postgis lanes
(the test-postgis lane is GeoDjango/psycopg2-based). CRS preservation is a real
PostGIS behaviour — `to_postgis` writes the SRID and `download_spatial_data`
reads it back — just not lane-executed here. The executed write-mode proof is
the DuckDB test above; see also the live PostGIS transaction/CRS coverage in
`tests/test_1818_spatial_review_postgis.py`.

## ACS-safe crosswalk chaining (#2128)

When you cross a dataset through more than one crosswalk (for example decennial
2010→2020 then CT's 2020→2022 planning-region recode), chaining `apply_crosswalk`
by hand **understates** the ACS margin of error: the second call treats the
pieces a split produced as independent and combines their MOEs by
root-sum-of-squares, when within one original source they are perfectly
correlated and must add linearly (a 50/50 split rejoined gives 7.071 instead of
10). `apply_crosswalk_chain` composes per-original-source lineage over the whole
chain and applies the Census MOE rule once — linearly within an original source,
RSS across sources.

```python
from siege_utilities.geo.crosswalk import apply_crosswalk_chain

# crosswalks are applied left-to-right as an ordered chain
result = apply_crosswalk_chain(
    df,
    [crosswalk_2010_to_2020, crosswalk_2020_to_2022],
    geoid_column="GEOID",
    value_columns=["population", "households"],
)
```

Apply a single crosswalk with `apply_crosswalk` / `CrosswalkProcessor.transform`;
their docstrings note the manual-chaining MOE limitation and point here. See the
Connecticut 2020→2022 planning-region crosswalk in `docs/MIGRATING_TO_9.md`.

## Re-branding one authored report (#2268/#2298)

`ReportGenerator.rebrand(...)` and `PowerPointGenerator.rebrand(...)` re-apply a
theme / branding on an **existing** generator so the same authored content
renders under another client's brand without reconstructing the generator — the
"one authored report → many branded outputs" path. `theme` is keyword-only;
`rebrand` returns the same generator with the new branding applied.

```python
from siege_utilities.reporting import ReportGenerator, PowerPointGenerator

report = ReportGenerator(branding_config=acme_branding)
report.create_analytics_report(report_data)          # rendered as ACME

# Same content, a different client's brand — no reconstruction:
report.rebrand(theme=globex_theme)
report.create_analytics_report(report_data)          # now rendered as Globex

deck = PowerPointGenerator(theme=acme_theme)
deck.rebrand(theme=globex_theme)                      # theme=None clears to unbranded
```

## elect.info branded PDF reports (#1165)

elect.info reports use the bundled `elect_info` branding profile (Civic pine:
paper `#eceee8`, ink `#1a1c19`, pine `#3c5a3a`, water `#2f6b7a`; Source Serif 4 /
Libre Franklin / Source Code Pro). Select it by client name — the profile is
token-backed (`reporting/theming/tokens/elect_info.theme.json`) and the civic
fonts are vendored in the package, so the PDF renders in the elect.info look, not
a Siege or Hillcrest template, with no Helvetica fallback.

```python
from siege_utilities.reporting import ReportGenerator

report = ReportGenerator(client_name="elect_info")     # Civic pine + Franklin faces
content = report.create_comprehensive_report(title="elect.info briefing")
report.add_text_section(content, title="Summary",
                        text_content="As of: 2026-01-01 | Vintage: 2020\n\n…")
report.generate_pdf_report(content, "briefing.pdf")
```

A PDF is a composed document, not a DataFrame dump: `save_tabular` / `save_spatial`
deliberately do not emit PDF (csv/parquet/gpkg/geojson/shp only).

## Scope Rule

Examples are for demonstrations and integration guidance. Contributor-facing policy and operational workflow documentation should live in `docs/` and not inside ad hoc example markdown files.
