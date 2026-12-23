"""
Databricks and LakeBase utilities for siege_utilities.

**Why this package is a sibling to `distributed/`, not a child.**

`distributed/` holds vendor-agnostic PySpark + HDFS utilities that work on any
Spark cluster (EMR, Dataproc, self-hosted). `databricks/` holds Databricks-only
SDK features (Unity Catalog, LakeBase, workspace auth, secrets, DBFS, job-run
URL construction for Asset Bundles) that only make sense inside a Databricks
workspace.

The split is **load-bearing** because Azure Databricks lacks Apache Sedona and
the C-library stack that GeoPandas / Shapely / Fiona need. ``dataframe_bridge.py``
is the workaround — Spark ↔ pandas and Spark ↔ GeoPandas bridges that let
geospatial work happen in environments where the usual stack is not installable.

Don't merge these modules. A future reader "DRY"-ing them together will
re-create a problem we already solved.

See also: `docs/INTENT.md` (D4), `docs/adr/` (architecture decisions).
"""

import importlib
import sys

# Submodules load on first attribute access via PEP 562 ``__getattr__`` (#1616).
# The eager imports this previously used pulled pandas/geopandas (via
# ``dataframe_bridge``) and databricks-sdk/pyspark (via ``auth`` / ``secrets`` /
# ``session``) just to reach the pure-Python LakeBase string helpers
# (``build_jdbc_url``, ``parse_conninfo``, …), so those could not be imported on
# a minimal (or ``[databricks]``-without-pandas) install. Lazy loading keeps
# every public name resolvable (``from siege_utilities.databricks import X``
# still works) while deferring the heavy modules until a name that needs them is
# accessed.
_LAZY_IMPORTS = {
    # pure-Python LakeBase helpers (importable with no extras)
    "build_jdbc_url": ".lakebase",
    "build_lakebase_psql_command": ".lakebase",
    "build_pgpass_entry": ".lakebase",
    "parse_conninfo": ".lakebase",
    # job-run URL / Unity-Catalog SQL builders
    "build_databricks_run_url": ".artifacts",
    # Canonical import path post-SU#519 rename. The old .unity_catalog module
    # remains as a deprecation shim re-exporting these same symbols; importing
    # this package does NOT trigger the shim's DeprecationWarning.
    "build_foreign_table_sql": ".lakehouse_federation",
    "build_schema_and_table_sync_sql": ".lakehouse_federation",
    # heavy components (databricks-sdk / pyspark / pandas), loaded on first access
    "get_workspace_client": ".auth",
    "geopandas_to_spark": ".dataframe_bridge",
    "pandas_to_spark": ".dataframe_bridge",
    "spark_to_geopandas": ".dataframe_bridge",
    "spark_to_pandas": ".dataframe_bridge",
    "ensure_secret_scope": ".secrets",
    "get_runtime_secret": ".secrets",
    "put_secret": ".secrets",
    "runtime_secret_exists": ".secrets",
    "get_active_spark_session": ".session",
    "get_dbutils": ".session",
}

__all__ = sorted(_LAZY_IMPORTS)


def __getattr__(name):
    module_path = _LAZY_IMPORTS.get(name)
    if module_path is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod = importlib.import_module(module_path, __name__)
    value = getattr(mod, name)
    setattr(sys.modules[__name__], name, value)
    return value


def __dir__():
    return sorted(set(list(globals().keys()) + list(_LAZY_IMPORTS.keys())))
