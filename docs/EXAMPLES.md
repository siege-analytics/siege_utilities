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

## Scope Rule

Examples are for demonstrations and integration guidance. Contributor-facing policy and operational workflow documentation should live in `docs/` and not inside ad hoc example markdown files.
