What's New in 9.0
=================

9.0.0 is primarily a **re-architecture and hardening** release. Most of it is
additive — new seams that make the library easier to compose — plus a small
number of genuine breaking changes. The full upgrade guide lives in
``docs/MIGRATING_TO_9.md`` in the repository; this page summarises the
user-facing highlights.

Importing without heavy extras
------------------------------

The top-level package is **lazily loaded** (PEP 562 ``__getattr__``): importing
``siege_utilities`` pulls in only core logging, settings and string utilities —
no pandas, numpy, geopandas, reportlab or any other heavy dependency. Those are
imported on first *access* of a symbol that needs them, so the package is safe
to import in a Lambda, a notebook, or a minimal container.

.. code-block:: python

   import siege_utilities as su          # core-only; no heavy deps required

   su.log_info("Ready.")                 # works with nothing but the core install

A symbol whose implementation needs an extra raises a clear
``ModuleNotFoundError`` **when you touch it**, naming the missing package — the
error is deferred, never swallowed.

``ReportSpec``: one authored report, many formats
-------------------------------------------------

``ReportSpec`` (``siege_utilities.reporting.ReportSpec``) lets a single authored
spec render to **HTML, CSV/XLSX, PDF and PPTX** without re-authoring the content
for each generator.

.. code-block:: python

   from siege_utilities.reporting import ReportSpec
   from siege_utilities.reporting.pages.page_models import Argument, TableType

   spec = ReportSpec(
       title="Vote Intent by Region",
       client_name="Siege Analytics",
       arguments=[Argument(headline="Regional split",
                           narrative="Democratic share is strongest in the North.",
                           table=my_dataframe,
                           table_type=TableType.CROSS_TAB)],
   )

   html = spec.to_html()                  # standalone branded HTML string
   spec.to_pdf("report.pdf")              # writes the PDF at the given path (returns the path)
   pptx_path = spec.to_pptx()             # writes a PPTX via PowerPointGenerator (returns a Path)
   csv_bytes = spec.to_tabular("csv")     # bytes; or "xlsx"

The adapters sit on top of the untouched ``render_html_report`` /
``export_arguments`` / ``ReportGenerator`` / ``PowerPointGenerator`` contracts,
so existing callers of those are unaffected — reach for ``ReportSpec`` only when
one spec should fan out to several formats. ``theme`` is a render-time choice on
every format.

Pluggable DataFrame executors
-----------------------------

``siege_utilities.engines`` exposes a registration seam so a downstream project
can add a custom executor **without** editing the built-in ``Engine`` enum or
``dataframe_engine.py``:

.. code-block:: python

   from siege_utilities.engines import (
       register_engine, unregister_engine, available_engines, get_engine,
   )

   available_engines()                       # ['duckdb', 'pandas', 'postgis', 'spark']

   register_engine("delta", MyDeltaEngine)   # MyDeltaEngine subclasses DataFrameEngine
   engine = get_engine("delta")

``register_engine`` validates that the class is a ``DataFrameEngine`` subclass
and refuses to shadow a built-in name; ``get_engine`` resolves a registered
custom name after the built-ins.

``query()`` vs ``query_to_pandas()``
------------------------------------

Every ``DataFrameEngine`` now has a normalized query contract:

- ``engine.query(sql)`` returns the engine's **native** DataFrame (a pandas
  frame for the pandas engine, a Spark DataFrame for Spark, and so on) — use it
  when you want to stay on the engine and keep composing.
- ``engine.query_to_pandas(sql)`` runs ``query()`` and returns an **eager**
  ``pandas.DataFrame`` — use it when you need a materialized pandas frame
  regardless of which engine produced it.

If you previously relied on ``query()`` returning pandas from a non-pandas
engine, switch that call site to ``query_to_pandas()``.

Breaking changes from 8.0.0
---------------------------

Coordinate vocabulary standardized to ``lat``/``lon``
  Coordinate columns and coordinate-column *parameters* are now canonical
  ``lat``/``lon`` library-wide (#2596, #2620), matching
  ``geocoding.get_coordinates`` and ``DataFrameEngine.load_points``. Output
  columns from ``geocode_results_to_dataframe``, the NCES school-location
  downloads and ``reference.sample_data`` are now ``lat``/``lon`` (were
  ``latitude``/``longitude``); the reporting-map methods and their
  ``chart_generator`` wrappers take ``lat_col``/``lon_col`` (flow maps
  ``origin_lat_col``/``origin_lon_col``/``dest_lat_col``/``dest_lon_col``). Two
  CI drift-guards keep emitters and parameters canonical. Scalar point
  arguments such as ``get_isochrone(latitude=…, longitude=…)`` are unaffected.

``SparkEngine.read_csv`` no longer infers schema
  ``SparkEngine.read_csv`` now defaults to ``inferSchema=False`` — every column
  reads as a string unless you pass ``inferSchema=True`` or a ``schema`` — so ID
  columns (ZIP/FIPS/GEOID) no longer silently lose their leading zeros (#1546,
  #2437). The ``read_csv(path, *, schema={col: dtype})`` invariant now behaves
  identically on Pandas, DuckDB and Spark.

``convert_spatial_format(..., "wkb")`` now writes GeoParquet
  ``convert_spatial_format(gdf, "wkb", ...)`` now writes GeoParquet (CRS
  preserved) instead of a pandas pickle named ``*.wkb`` (#1586, #1590); read it
  back with the new ``read_wkb_geoparquet(path)``. The old pickle output is not
  readable by the new reader (the unsafe-deserialization path is removed) — re-
  export affected files.

Salesforce connector output contracts
  ``SalesforceConnector.upsert_records`` writes nested cells as JSON on the Bulk
  path too (#2120); its Composite path **returns** an ``UpsertResult`` on a
  mid-run failure (keeping completed batches, recording the rest in ``errors``)
  rather than discarding them (#2095); and ``soql`` flattens relationship
  objects to dotted columns and unions columns across records (#2095).

``CredentialManager.available_backends`` resolved lazily
  External secret backends (``1password``, ``keychain``) are now detected on
  first access rather than at construction (#2134), so ``available_backends``
  may not be fully populated immediately after construction. Set
  ``SIEGE_UTILITIES_DISABLE_EXTERNAL_SECRET_BACKENDS`` to force them off.

PL 94-171 geo-header columns renamed
  The misspelled geographic-header fields ``CHAESSION`` / ``AIESSION`` /
  ``AESSION`` are renamed to their verified Census names ``CHARITER`` /
  ``AIANHH`` / ``AIHHTLI`` (#1944). ``get_pl_data`` and
  ``PLFileDownloader.get_data`` are affected; the parsed-cache schema is bumped
  (3 → 4). Read the corrected names. For one release the old names are still
  emitted as deprecated alias columns — pass ``include_deprecated_aliases=False``
  to get only the corrected names now; the aliases are removed next release.

``user_config`` module singleton removed
  ``from siege_utilities import user_config`` now raises ``AttributeError``
  (#1065, #1107). Call ``get_user_config()`` to resolve the config object at the
  point of use; ``UserConfigManager``, ``get_user_config`` and
  ``get_download_directory`` remain public.

Analytics Spark writers no longer overwrite by default
  ``FacebookBusinessConnector.save_as_spark`` and
  ``GoogleAnalyticsConnector.save_as_spark`` now default to
  ``mode='errorifexists'`` and validate the mode before any write (#2008); an
  existing path is no longer silently overwritten. Pass ``mode='overwrite'`` to
  restore the old behaviour.

``get_best_dataset_for_use_case``
  The ``time_sensitivity=`` argument is **gone** (it never enforced freshness);
  drop it, or pass ``time_period="2020-04-01"`` when you have a target date. The
  function now returns a **ranked** ``list[CensusDataset]`` rather than a dict —
  read ``ranked[0].dataset_id`` for the top recommendation.

Internal module relocations
  Several leaf modules moved during the import-hygiene work so that core and geo
  contract types live in dependency-free leaves. These are **internal** paths;
  the public API exported from ``siege_utilities`` and its subpackages is
  unchanged and is enforced by the public-API contract gate. If you imported a
  private (``_``-prefixed) or deep-internal module path directly, prefer the
  public re-export instead.

See the ``BREAKING`` sections of the
`changelog <https://github.com/siege-analytics/siege_utilities/blob/main/CHANGELOG.md>`_
and ``docs/MIGRATING_TO_9.md`` for the complete list.
