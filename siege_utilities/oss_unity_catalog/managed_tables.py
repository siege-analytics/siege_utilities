"""Catalog-managed Delta table registration for OSS Unity Catalog (v0.8.0).

OSS Unity Catalog grew a dedicated **Delta coordinated-commit API** in
v0.5.0 (``api/delta.yaml``) that is distinct from the external-table
endpoint in :mod:`siege_utilities.oss_unity_catalog.external_tables`.
Where the external-table endpoint only records "a table exists at this
location in this format", the Delta API is spoken by a *Delta client*
that has already written version 0 of the table and now registers it with
the catalog, which thereafter coordinates commits.

This module exposes catalog-**managed** Delta registration as an option
alongside external-table registration. SW's ratified path remains external
tables; managed is offered as a choice for callers that want UC to own the
commit log.

Scope / faithfulness
--------------------
Verified against the OSS UC **v0.8.0** OpenAPI (``api/delta.yaml``,
``DeltaCreateTableRequest`` on
``POST /api/2.1/unity-catalog/delta/v1/catalogs/{catalog}/schemas/{schema}/tables``).
Like its external-table sibling this is a **pure payload builder** —
mock-friendly, no hard server dependency. The wire payload uses the proto's
kebab-case field names (``table-type``, ``last-commit-timestamp-ms`` …);
the Python API takes pythonic snake_case and translates.

Iceberg REST / UniForm interop
------------------------------
UC's Delta API "is meant to be used by Delta clients, not Iceberg clients,
and co-exists with the fully IRC-compatible APIs for Iceberg clients to
access UniForm and DBI tables" (v0.8.0 ``delta.yaml``). A managed Delta
table becomes visible to Iceberg readers over UC's **native Iceberg REST
Catalog** interface (v0.7.0) ONLY when it carries **UniForm** conversion
metadata. Pass :func:`build_uniform_metadata` as ``uniform=`` to register
the table UniForm-enabled. Federation to a foreign RDBMS is a separate
concern — see :mod:`siege_utilities.trino.federation`.

See SU#521 (umbrella), SU#519 (root context) and #2262 (v0.8.0 bump).
"""

from __future__ import annotations

from typing import Any, Mapping

import requests

from siege_utilities.core.sql_safety import validate_sql_identifier

__all__ = [
    'SUPPORTED_DELTA_TABLE_TYPES',
    'build_uniform_metadata',
    'build_managed_delta_table_payload',
    'register_managed_delta_table',
]

# Delta table types accepted by the UC v0.8.0 Delta API ``DeltaTableType``
# enum. MANAGED = UC owns the commit log and storage lifecycle; EXTERNAL =
# a Delta table whose files UC does not own but whose commits it still
# coordinates (distinct from the non-Delta external-table endpoint in
# :mod:`siege_utilities.oss_unity_catalog.external_tables`).
SUPPORTED_DELTA_TABLE_TYPES: frozenset[str] = frozenset({"MANAGED", "EXTERNAL"})


def build_uniform_metadata(
    iceberg_metadata_location: str,
    *,
    converted_delta_version: int | None = None,
    converted_delta_timestamp_ms: int | None = None,
    base_converted_delta_version: int | None = None,
) -> dict[str, Any]:
    """Build the ``uniform`` block of a managed Delta registration.

    UniForm conversion metadata marks the table as readable over BOTH the
    Delta API and UC's native Iceberg REST Catalog. The engine writes the
    Iceberg metadata file at ``iceberg_metadata_location`` *before*
    registration; this builder only records where it put it.

    Args:
        iceberg_metadata_location: Absolute URI of the Iceberg metadata
            file the engine generated for this table version.
        converted_delta_version: Delta version that was converted to
            Iceberg, if known.
        converted_delta_timestamp_ms: Conversion timestamp, epoch ms.
        base_converted_delta_version: Delta version used as the base for
            an incremental conversion, if applicable.

    Returns:
        A dict shaped as the proto's ``DeltaUniformMetadata`` (kebab-case
        keys under an ``"iceberg"`` object), ready to pass as ``uniform=``
        to :func:`build_managed_delta_table_payload`.

    Raises:
        ValueError: ``iceberg_metadata_location`` is empty.
    """
    if not isinstance(iceberg_metadata_location, str) or not iceberg_metadata_location:
        raise ValueError("iceberg_metadata_location must be a non-empty string")

    iceberg: dict[str, Any] = {"metadata-location": iceberg_metadata_location}
    if converted_delta_version is not None:
        iceberg["converted-delta-version"] = int(converted_delta_version)
    if converted_delta_timestamp_ms is not None:
        iceberg["converted-delta-timestamp"] = int(converted_delta_timestamp_ms)
    if base_converted_delta_version is not None:
        iceberg["base-converted-delta-version"] = int(base_converted_delta_version)
    return {"iceberg": iceberg}


def _build_delta_field(column: Mapping[str, Any], index: int) -> dict[str, Any]:
    """Validate one column and return a ``DeltaStructField`` dict.

    Required keys: ``name``, ``type``. ``type`` is a Delta data type — a
    bare string for primitives (``"long"``, ``"string"``,
    ``"decimal(10,2)"``) or a dict for complex types (``array`` / ``map``
    / ``struct``), passed through verbatim. Optional: ``nullable``
    (default True) and ``metadata`` (dict; the proto requires the key, so
    it defaults to ``{}``).
    """
    if not isinstance(column, Mapping):
        raise TypeError(
            f"columns[{index}] must be a Mapping; got {type(column).__name__}"
        )
    name = column.get("name")
    col_type = column.get("type")
    if not isinstance(name, str) or not name:
        raise ValueError(f"columns[{index}].name must be a non-empty string")
    if col_type is None or (isinstance(col_type, str) and not col_type):
        raise ValueError(f"columns[{index}].type must be a non-empty Delta data type")
    validate_sql_identifier(name, f"columns[{index}].name")

    metadata = column.get("metadata", {})
    if not isinstance(metadata, Mapping):
        raise TypeError(
            f"columns[{index}].metadata must be a Mapping; got "
            f"{type(metadata).__name__}"
        )

    return {
        "name": name,
        "type": col_type,
        "nullable": bool(column.get("nullable", True)),
        "metadata": dict(metadata),
    }


def _build_protocol(protocol: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and translate the Delta ``protocol`` block.

    Accepts pythonic snake_case keys (``min_reader_version``,
    ``min_writer_version``, optional ``reader_features`` /
    ``writer_features``) and emits the proto's kebab-case ``DeltaProtocol``.
    """
    if not isinstance(protocol, Mapping):
        raise TypeError(
            f"protocol must be a Mapping; got {type(protocol).__name__}"
        )
    try:
        min_reader = protocol["min_reader_version"]
        min_writer = protocol["min_writer_version"]
    except KeyError as exc:
        raise ValueError(
            "protocol must include 'min_reader_version' and "
            "'min_writer_version'"
        ) from exc

    out: dict[str, Any] = {
        "min-reader-version": int(min_reader),
        "min-writer-version": int(min_writer),
    }
    reader_features = protocol.get("reader_features")
    if reader_features is not None:
        out["reader-features"] = [str(f) for f in reader_features]
    writer_features = protocol.get("writer_features")
    if writer_features is not None:
        out["writer-features"] = [str(f) for f in writer_features]
    return out


def build_managed_delta_table_payload(
    name: str,
    location: str,
    columns: list[Mapping[str, Any]],
    protocol: Mapping[str, Any],
    properties: Mapping[str, str],
    last_commit_timestamp_ms: int,
    *,
    table_type: str = "MANAGED",
    comment: str | None = None,
    partition_columns: list[str] | None = None,
    uniform: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a ``DeltaCreateTableRequest`` payload (UC v0.8.0 Delta API).

    Target endpoint::

        POST /api/2.1/unity-catalog/delta/v1/catalogs/{catalog}/schemas/{schema}/tables

    The caller (a Delta client) writes version 0 of the table first, then
    registers it here. This is a pure payload builder — it opens no socket.

    Args:
        name: Table name.
        location: Absolute storage URI (e.g.
            ``"s3://bucket/warehouse/catalog/schema/sales"``). Required by
            the proto for both MANAGED and EXTERNAL Delta tables.
        columns: Ordered column specs. Each entry is a Mapping with
            ``name`` (str) and ``type`` (a Delta data type: a bare string
            for primitives like ``"long"`` / ``"decimal(10,2)"``, or a
            ``array``/``map``/``struct`` dict). Optional per-column:
            ``nullable`` (default True) and ``metadata`` (dict). Wrapped
            into the proto's ``DeltaStructType``
            (``{"type": "struct", "fields": [...]}``).
        protocol: Delta protocol block — a Mapping with
            ``min_reader_version`` and ``min_writer_version`` (ints) and
            optional ``reader_features`` / ``writer_features`` lists.
        properties: Delta table properties (key/value strings). Required
            by the proto; pass ``{}`` for none.
        last_commit_timestamp_ms: Epoch-ms timestamp of version 0 (the
            commit the client wrote before calling this endpoint).
        table_type: ``"MANAGED"`` (default) or ``"EXTERNAL"`` — one of
            :data:`SUPPORTED_DELTA_TABLE_TYPES`. Case-insensitive on input.
        comment: Optional table description.
        partition_columns: Optional list of partition column names.
        uniform: Optional UniForm conversion metadata (see
            :func:`build_uniform_metadata`). When present the table is
            registered UniForm-enabled, so Iceberg clients can read it over
            UC's native Iceberg REST Catalog.

    Returns:
        Plain dict ready for ``requests.post(..., json=payload)``, using
        the proto's kebab-case field names.

    Raises:
        ValueError: identifier failed allow-list, ``table_type`` invalid,
            a required field is empty/missing, or a column spec is
            malformed.
        TypeError: a column entry, ``protocol`` or a ``metadata`` block is
            not a Mapping.
    """
    validate_sql_identifier(name, "name")

    ttype = table_type.upper()
    if ttype not in SUPPORTED_DELTA_TABLE_TYPES:
        raise ValueError(
            f"table_type={table_type!r} not in "
            f"{sorted(SUPPORTED_DELTA_TABLE_TYPES)}"
        )

    if not isinstance(location, str) or not location:
        raise ValueError("location must be a non-empty string")

    if not isinstance(columns, list) or not columns:
        raise ValueError("columns must be a non-empty list")

    if not isinstance(properties, Mapping):
        raise TypeError(
            f"properties must be a Mapping; got {type(properties).__name__}"
        )

    fields = [_build_delta_field(c, i) for i, c in enumerate(columns)]

    payload: dict[str, Any] = {
        "name": name,
        "location": location,
        "table-type": ttype,
        "columns": {"type": "struct", "fields": fields},
        "protocol": _build_protocol(protocol),
        "properties": {str(k): str(v) for k, v in properties.items()},
        "last-commit-timestamp-ms": int(last_commit_timestamp_ms),
    }
    if comment is not None:
        payload["comment"] = comment
    if partition_columns:
        payload["partition-columns"] = [str(c) for c in partition_columns]
    if uniform is not None:
        if not isinstance(uniform, Mapping):
            raise TypeError(
                f"uniform must be a Mapping; got {type(uniform).__name__}"
            )
        payload["uniform"] = dict(uniform)
    return payload


def register_managed_delta_table(
    uc_base_url: str,
    catalog: str,
    schema: str,
    payload: Mapping[str, Any],
    *,
    auth_token: str | None = None,
    timeout: float = 30.0,
    session: requests.Session | None = None,
) -> dict[str, Any]:
    """POST ``payload`` to the UC v0.8.0 Delta ``createTable`` endpoint.

    Thin convenience wrapper around :func:`requests.post`, symmetric with
    :func:`siege_utilities.oss_unity_catalog.external_tables.register_external_table`.
    Builds the URL::

        {uc_base_url}/api/2.1/unity-catalog/delta/v1/catalogs/{catalog}/schemas/{schema}/tables

    Callers who manage their own HTTP client should build the payload with
    :func:`build_managed_delta_table_payload` and POST it themselves.

    Args:
        uc_base_url: Base URL of the OSS UC server (trailing slashes
            tolerated).
        catalog: Existing UC catalog name.
        schema: Existing UC schema within ``catalog``.
        payload: A dict in the shape produced by
            :func:`build_managed_delta_table_payload`.
        auth_token: Optional bearer token (``Authorization: Bearer …``).
        timeout: Per-request timeout in seconds.
        session: Optional :class:`requests.Session` for connection pooling.

    Returns:
        Parsed JSON response (a ``DeltaLoadTableResponse``).

    Raises:
        ValueError: ``catalog`` or ``schema`` failed the identifier
            allow-list.
        requests.HTTPError: non-2xx response (via ``raise_for_status``).
    """
    validate_sql_identifier(catalog, "catalog")
    validate_sql_identifier(schema, "schema")

    url = (
        uc_base_url.rstrip("/")
        + f"/api/2.1/unity-catalog/delta/v1/catalogs/{catalog}"
        + f"/schemas/{schema}/tables"
    )
    headers = {"Content-Type": "application/json"}
    if auth_token:
        headers["Authorization"] = f"Bearer {auth_token}"
    poster = session.post if session is not None else requests.post
    response = poster(url, json=dict(payload), headers=headers, timeout=timeout)
    response.raise_for_status()
    return response.json()
