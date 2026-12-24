# Cross-backend engine invariants

The `DataFrameEngine` premise -- consumer code should not branch on backend -- is unverified. `PandasEngine`, `DuckDBEngine`, `SparkEngine`, and `PostGISEngine` diverge in edge cases: empty inputs, NaN propagation, sort stability, identifier validation. This doc pins down what *must* be the same and what is allowed to differ.

## How to read this doc

Each operation has:

- **Required input shape** -- what the caller is responsible for providing.
- **Required output shape** -- what the engine guarantees in return.
- **Tolerances** -- where each engine is allowed to differ, with the rationale.
- **Open question** -- anything still TBD.

The granularity is operation-level, not backend-level. If an engine can't meet an invariant, that's a bug fix, not a reason to weaken the invariant.

## Universal invariants (apply to every operation)

1. **Empty input → empty output, never raise.** A 0-row DataFrame in must yield a 0-row DataFrame out, with the correct schema. Engines that currently raise on empty input (Spark's groupby occasionally) are bugs. PostGISEngine aggregations on empty input now return a 0-row frame with the correct schema (verified driver-side), matching PandasEngine.
2. **Schema invariance.** Output column names + dtypes are reproducible from `(operation, input_schema)`. No engine may add a backend-specific metadata column.
3. **No silent NaN coercion across backends.** If pandas produces `NaN`, the other engines must produce their backend-native missing value (`None` for DuckDB/PostGIS, `null` for Spark), and `to_pandas()` must round-trip it back to `NaN`.
4. **Identifier validation at the engine boundary.** _Aspiration, not current behavior._ Today only the upload/DDL paths in `SnowflakeConnector` and `spatial_transformations` call `validate_sql_identifier`; the engine-level operations (`groupby_agg`, `filter`, `join`) do not. Listed here so property-test work can pin the invariant once the engines route through validation.

## Per-operation invariants

### `read_csv(path, *, schema=None)`

- **Input:** UTF-8 CSV file at *path*. Optional `schema` dict `{column: dtype}` with dtype in `str`/`string`/`int`/`float`/`bool`; every engine honours it, coercing the named columns at parse time (#1546). This is the supported way to get **identical** results across engines for ID columns: `schema={"zip": "str"}` keeps `02134` a string on Pandas, DuckDB and Spark alike. Columns not named keep each backend's own inference.
- **Output:** DataFrame with header row as columns, all subsequent rows as data.
- **Tolerance (only when no `schema` is given for a column):**
  - Pandas infers numeric columns, so a leading-zero ID column (`02134`, `01001`) becomes an integer and loses the zeros. DuckDB's auto-detection keeps such columns as strings. Spark reads every column as a string (its native `inferSchema=False`, which this engine now respects instead of forcing `True`, #1546). Because these differ, **pass `schema` for any column whose exact type matters** — especially ZIP/FIPS/GEOID keys used in later joins.
  - Spark may infer numeric columns as `LongType` where pandas picks `Int64` -- equivalent under `to_pandas()`.
  - PostGIS reads via `COPY FROM`; identifier rules apply.
- **Open question:** behavior on malformed UTF-8 -- fail fast vs. replace.

### `read_parquet(path)`

- **Input:** Parquet file at *path* (single-file or directory of part-files).
- **Output:** DataFrame with the parquet schema.
- **Tolerance:** none -- parquet is self-describing. Divergences are bugs.

### `groupby_agg(by, agg_dict)`

- **Input:** `by` is a column or list of columns; `agg_dict` maps `column -> agg_name` where `agg_name` is one of `sum`, `mean`, `avg` (synonym for `mean`), `count`, `min`, `max`, `first`, `last`, `stddev`, `variance`, `approx_count_distinct`. Unknown names raise `ValueError` on every engine; the shared `_SUPPORTED_AGG_NAMES` constant in `dataframe_engine.py` is the source of truth.
- **Output:** One row per unique `by` tuple, including tuples with NULL keys (pandas `dropna=False`, matching SQL/Spark), with one column per `agg_dict` entry. The output column name **equals the input column name** (pandas `df.groupby(...).agg({col: fn}).reset_index()` convention -- the aggregated value replaces the original column with no suffix). Non-pandas engines must match this, not append `_{agg_name}`. Plus the `by` columns.
- **Tolerance:**
  - Sort order is not guaranteed. Callers that need ordering must call `.sort_values()` themselves. Tests compare row contents as a multiset, not a list.
  - `sum`, `mean`/`avg`, `min`, and `max` ignore missing values and return NULL (NaN/NA in pandas) when a group has no non-null values. `count` excludes missing values and returns 0 for an all-null group. A partially-null group sums its non-null values; a genuine zero sum remains 0. These rules also apply to NULL-key groups and match SQL/Spark NULL semantics. Spark inputs must represent missing values as SQL NULL; IEEE NaN in a Spark numeric column is a distinct value.
  - **Residual `first`/`last` difference (#1454):** PandasEngine, DuckDBEngine, and PostGISEngine aggregate in pandas and return the first/last non-null value in the supplied frame's row order, or a missing value for an all-null group. This is deterministic for a fixed input order. SparkEngine uses `F.first`/`F.last` with `ignorenulls=False`, so it includes NULLs and has no guaranteed encounter order after a shuffle. SQL `first`/`last` behavior depends on the backend and explicit ordering/null-handling options; DuckDB SQL includes NULLs by default. Cross-engine `first`/`last` parity is not guaranteed by this API, which has no ordering parameter; SparkEngine is unchanged by #1454.
- All four engines call the shared `_validate_agg_names` at the top of `groupby_agg`; unknown names raise `ValueError`, and an empty `agg_dict` raises `ValueError` with the same shape.

### `filter(condition)`

- **Input:** boolean Series or expression string.
- **Output:** DataFrame containing only rows where `condition` is True.
- **Tolerance:** NaN in the condition is treated as False on every backend. (PostGIS treats it as `UNKNOWN` natively; the engine must coerce to False before applying.)

### `join(other, on, how)`

- **Input:** another DataFrame; `on` is column or list; `how ∈ {inner, left, right, outer}`.
- **Output:** Join semantics per `how`. A non-key column present on both sides is renamed with pandas' default `_x` / `_y` suffixes on every engine. The Pandas, DuckDB and PostGIS engines get this from `merge`; the Spark engine renames the colliding non-key columns to `_x` / `_y` before the join (its raw join would otherwise leave two identically named columns), so every engine produces the same names -- #1546. (The separate `spatial_join` operation uses `_left` / `_right`; see its section.)
- **Tolerance:**
  - Row order on `outer` is not guaranteed.
  - PostGIS may not support arbitrary join keys (must be indexable); the engine raises `NotImplementedError` on the unsupported key types rather than silently coercing.
- **Open question:** what is the canonical behavior when the same join key has duplicates on both sides? Pandas cross-product; Spark same; PostGIS same. Confirm and pin.

### `spatial_join(other, predicate)`

- **Input:** two GeoDataFrames; `predicate ∈ {intersects, contains, within}`.
- **Output:** rows from the left side, joined with the matching rows from the right side, indexed by `(left_idx, right_idx)`.
- **Tolerance:**
  - **Relation semantics modes** (BOUNDED / HALFPLANE / CONTAINS_CENTROID) are an explicit parameter; engines must respect it identically.
  - Sort order is not guaranteed.
- **Caller-aligned CRS contract.** Both inputs must already be in the same CRS at call time. A shared check raises `ValueError` before the join when both inputs have known, different CRS. Pandas checks the GeoDataFrames it joins; DuckDB and PostGIS check the inputs as passed, before converting frames without CRS metadata; Spark checks explicit frame `crs` attributes when available. Missing or `None` CRS remains allowed, and a frame without CRS metadata (a pandas frame of WKT, a DuckDB query result) counts as unknown. Known CRS values are compared as coordinate reference systems, not as raw values: with pyproj installed (the `geo` extra), `"EPSG:4326"`, `"epsg:4326"`, `4326` and the equivalent pyproj `CRS` are the same CRS, while axis order still matters (`OGC:CRS84` is not `EPSG:4326`) and a value pyproj cannot parse never matches. Without pyproj, values are compared literally, and a warning is logged when they differ. WKT geometry carries no CRS metadata. That is a limitation of the format, and the engines do not infer a CRS from it: DuckDB and PostGIS stamp the configured default CRS on WKT inputs they convert, after the check, and Spark's WKT conversion does not preserve CRS metadata. A data column named `crs` is not metadata. Callers must align such coordinates themselves. Engines do not reproject inputs. The convenience methods that delegate to `spatial_join` inherit the check (#1619). A CRS recorded per geometry column in a DuckDB frame's pandas attrs is not read by the check, so such a frame counts as unknown. On the Pandas, DuckDB and PostGIS engines, `multi_assign` checks every boundary layer against points with a known CRS; points without CRS metadata stay unknown for every layer, and a layer without frame-level CRS metadata is not compared against points in another known CRS: whatever CRS conversion gives it is removed when it differs from the points' (#1898, #1852). Spark `assign_boundaries` and `multi_assign` do not delegate to `spatial_join` and do not check (#1896).

### `to_geodataframe(geometry_column="geometry")`

- **Input:** DataFrame with a column of either WKT strings or GeoJSON dicts.
- **Output:** GeoDataFrame with that column converted to shapely geometries.
- **Tolerance:**
  - Missing column → `ValueError` with the column name in the message.
  - Mixed-type column (some WKT, some GeoJSON) → `ValueError`, not silent partial conversion.
- All four engines must raise `ValueError` when the column is missing. PandasEngine already does (`dataframe_engine.py:646`). Pin the others with property tests.

### `index_points(grid, resolution)` / `index_polygon(grid, resolution)`

- **Input:** GeoDataFrame; `grid ∈ {h3, s2}`; `resolution` int.
- **Output:** Original frame + an `{grid}_id` column (e.g. `h3_id` string or `s2_id` int64).
- **Tolerance:**
  - **`index_points`**: one cell ID per row. Deterministic across backends.
  - **`index_polygon`**: zero, one, or many cell IDs per row (the polygon may overlap multiple cells). Output is a new row per `(input_row, cell_id)` pair. Number of cells per input row must match across backends within a `±1` tolerance at cell boundaries (this is the H3/S2 library's edge-case difference; pin the tolerance, don't try to eliminate it).

## Engine-bypass exemptions (#2323)

`#2297` established the `DataFrameEngine.query()` return-type contract and the engine-agnostic `query_to_pandas()` path. `#2323` then reviewed the call sites that reach a backend *without* going through `engine.query()` — raw DB-API cursors and native Spark `.toPandas()`/`.collect()` — to either route them through the engine or consciously exempt them. The premise under review is the universal one at the top of this doc: *consumer code should not branch on backend.*

A site is a **genuine consumer** (route it) only if it is backend-agnostic logic that would otherwise branch on, or hard-code, a specific backend. A site is a **legitimate exemption** (document it here, do not route) when routing through `DataFrameEngine` would be *circular* or a *regression*. Every site `#2323` listed was traced and resolved to an exemption; each rationale is below. (Sites are named by symbol, not line number, deliberately — line references rot.)

**The key finding of this trace: none of the listed sites was actually a violation.** A duck-typed `.toPandas()` utility accepts *any* object exposing `.toPandas()`, which is *more* backend-agnostic than requiring a concrete `DataFrameEngine`, not less — so it already satisfies "don't branch on backend" better than routing would. Backend-internal cursors *are* the backends. `#2323` mis-identified compliant code as bypass violations; forcing an engine onto these sites would *remove* flexibility (a full engine instead of any `.toPandas()`-capable object) and *add* coupling to thin utilities — a net regression. The exemptions below are the correct end state, not a deferral.

### Backend-internal cursors — the connector *is* the backend

- **`geo/geocoding.py::GeocodeCache` (SQLite + `mod_spatialite`).** The cache is its own storage backend (`sqlite3.connect(db_path)` + `load_extension("mod_spatialite")`). Its reads are scalar/point lookups returning domain objects, not DataFrames: `get_geocode` → `SELECT … WHERE address_hash = ?` → `fetchone()` → `dict | None`; `get_geocodes_in_bbox` → `fetchall()` → `List[Dict]`; `stats` → `SELECT COUNT(*)`. There is **no SQLite/SpatiaLite engine** in the hierarchy (only Pandas/DuckDB/Spark/PostGIS). Routing a SpatiaLite point-lookup through `DuckDBEngine.query_to_pandas()` would be the wrong backend *and* a semantic mismatch — materialising a one-row DataFrame to read a scalar and losing the clean `None`-on-miss. The `#2196` DuckDB-2.0 `fetchone`-removal concern does **not** apply here: this is `sqlite3`, whose `fetchone` is stable.

- **`geo/spatial_transformations.py::PostGISConnector` / `::DuckDBConnector` raw cursors.** These classes *are* the PostGIS and DuckDB backends; their `.cursor().fetchone()/.fetchall()` calls are the backend's own driver access. Routing a backend's own cursor through the `DataFrameEngine` abstraction — which is implemented *on top of* these very drivers — is circular.

### Duck-typed `.toPandas()` materialisation utilities

- **`distributed/spark_utils.py::export_pyspark_df_to_excel`**, **`::print_debug_table`**, and **`databricks/dataframe_bridge.py::spark_to_pandas`.** Each calls `.toPandas()` on a passed-in object and is **duck-typed**: it works on anything exposing `.toPandas()` and requires no `pyspark` import. (Verified: `export_pyspark_df_to_excel(FakeSparkDF())` runs with pyspark absent, and `test_1707` exercises exactly this in the pyspark-free CI legs.) Routing them through `SparkEngine().to_pandas(df)` would add a **hard `pyspark` import** — `SparkEngine.__init__` imports pyspark and raises `ImportError` when absent — while calling the identical `df.toPandas()` underneath: a dependency regression and a narrower contract for zero decoupling benefit, since there is no backend branch to remove. `tests/test_2323_bypass_exemptions.py` pins this contract, so a future attempt to route them reds that test.

### Spark-API-coupled transforms

- **`distributed/spark_utils.py::pivot_summary_table_for_bools` / `::pivot_summary_with_metrics`.** These build Spark aggregation/pivot logic inline — `F.sum`/`F.when`, `DataFrame.pivot()`, null-safe (`eqNullSafe`) joins — then `.collect()`. Those Spark-specific pivot and null-safe-join semantics have no engine-agnostic equivalent in `DataFrameEngine`; routing would require reimplementing them and would change behaviour. They operate only on Spark DataFrames by contract.

### Rule for future call sites

Before adding a raw `.fetchone()`/`.fetchall()`/`.toPandas()`/`.collect()` call, ask: *is this backend-agnostic consumer logic, or is it the backend's own internals / a duck-typed utility?* Route the former through `engine.query()`/`query_to_pandas()`/`to_pandas()`; add the latter here with its rationale. A routing layer that merely re-wraps a backend's own driver call, or that hard-couples a duck-typed helper to one backend's import, is a regression — not convergence.

## Out of scope

- **Performance invariants.** Hot-path perf lives in `tests/perf/`; this doc is about correctness only.
- **API surface.** We're testing the existing public surface, not redesigning it. Anything that would require a new method on `DataFrameEngine` is out of scope.
- **Cross-engine optimization.** No "we will detect that PandasEngine and DuckDBEngine produce equivalent output and skip one" tricks. The point of property testing is to *find* divergences, not paper over them.
