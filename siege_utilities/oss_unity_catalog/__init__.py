"""Helpers for the open-source Unity Catalog implementation (unitycatalog.io).

OSS Unity Catalog is the open-source reference catalog server published
at https://github.com/unitycatalog/unitycatalog (Docker image
``unitycatalog/unitycatalog``). It exposes a REST API for catalog /
schema / table metadata management. Unlike Databricks-managed Unity
Catalog it has no native query federation primitive — for live
federation to a foreign RDBMS see :mod:`siege_utilities.trino.federation`.

This package tracks the OSS UC **v0.8.0** API (2026-12) and exposes two
registration surfaces:

* :mod:`siege_utilities.oss_unity_catalog.external_tables` — external
  (non-managed) tables registered against
  ``POST /api/2.1/unity-catalog/tables``. Metadata only; UC does not own
  the files. This is SW's ratified path.
* :mod:`siege_utilities.oss_unity_catalog.managed_tables` — catalog-managed
  Delta tables registered against the Delta coordinated-commit API
  (``POST /api/2.1/unity-catalog/delta/v1/catalogs/{catalog}/schemas/{schema}/tables``,
  v0.5.0+). Offered as an option, with UniForm metadata support so the
  table is also reachable over UC's native Iceberg REST Catalog (v0.7.0+).

Native Iceberg registration uses UC's Iceberg REST Catalog interface, not
either endpoint above.

Filed under SU#521 (umbrella) following the SU#519 rename of the
Databricks-only helper; bumped to v0.8.0 under #2262.
"""

from .external_tables import (
    SUPPORTED_DATA_SOURCE_FORMATS,
    build_external_table_payload,
    register_external_table,
)
from .managed_tables import (
    SUPPORTED_DELTA_TABLE_TYPES,
    build_managed_delta_table_payload,
    build_uniform_metadata,
    register_managed_delta_table,
)

__all__ = [
    "SUPPORTED_DATA_SOURCE_FORMATS",
    "build_external_table_payload",
    "register_external_table",
    "SUPPORTED_DELTA_TABLE_TYPES",
    "build_uniform_metadata",
    "build_managed_delta_table_payload",
    "register_managed_delta_table",
]
