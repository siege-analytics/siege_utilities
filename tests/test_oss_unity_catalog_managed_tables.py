"""Tests for siege_utilities.oss_unity_catalog.managed_tables (#2262).

Catalog-managed Delta table registration against the OSS UC v0.8.0 Delta
coordinated-commit API (``api/delta.yaml``). Pure-payload tests run with
no network; the REST helper test uses a MagicMock session so no socket is
opened. Also pins the v0.8.0 external-table format decision (ICEBERG stays
excluded).
"""

from unittest.mock import MagicMock

import pytest
import requests

from siege_utilities.oss_unity_catalog import (
    SUPPORTED_DATA_SOURCE_FORMATS,
    SUPPORTED_DELTA_TABLE_TYPES,
    build_managed_delta_table_payload,
    build_uniform_metadata,
    register_managed_delta_table,
)


# ---- v0.8.0 format decision (external endpoint) -----------------------------


def test_iceberg_is_not_a_supported_external_format():
    """UC v0.8.0 intentionally excludes ICEBERG from CreateTableRequest."""
    assert "ICEBERG" not in SUPPORTED_DATA_SOURCE_FORMATS
    # The allowed set is exactly the v0.8.0 enum minus ICEBERG (2).
    assert SUPPORTED_DATA_SOURCE_FORMATS == frozenset(
        {"DELTA", "CSV", "JSON", "AVRO", "PARQUET", "ORC", "TEXT"}
    )


def test_delta_table_types():
    assert SUPPORTED_DELTA_TABLE_TYPES == frozenset({"MANAGED", "EXTERNAL"})


# ---- Managed Delta payload builder ------------------------------------------


def _minimal_columns():
    return [
        {"name": "id", "type": "long", "nullable": False},
        {"name": "amount", "type": "decimal(10,2)"},
    ]


def _minimal_protocol():
    return {"min_reader_version": 3, "min_writer_version": 7}


def _build_minimal(**overrides):
    kwargs = dict(
        name="sales",
        location="s3://bucket/warehouse/main/default/sales",
        columns=_minimal_columns(),
        protocol=_minimal_protocol(),
        properties={},
        last_commit_timestamp_ms=1_700_000_000_000,
    )
    kwargs.update(overrides)
    return build_managed_delta_table_payload(**kwargs)


def test_managed_payload_shape_minimal():
    payload = _build_minimal()
    assert payload["name"] == "sales"
    assert payload["location"] == "s3://bucket/warehouse/main/default/sales"
    assert payload["table-type"] == "MANAGED"  # default + kebab-case wire key
    assert payload["last-commit-timestamp-ms"] == 1_700_000_000_000
    assert payload["properties"] == {}
    # columns wrapped into a DeltaStructType
    assert payload["columns"]["type"] == "struct"
    fields = payload["columns"]["fields"]
    assert len(fields) == 2
    assert fields[0] == {
        "name": "id",
        "type": "long",
        "nullable": False,
        "metadata": {},
    }
    assert fields[1]["nullable"] is True  # default
    # protocol translated to kebab-case
    assert payload["protocol"] == {"min-reader-version": 3, "min-writer-version": 7}
    assert "comment" not in payload
    assert "partition-columns" not in payload
    assert "uniform" not in payload


def test_managed_payload_optional_fields():
    payload = _build_minimal(
        table_type="external",  # case-insensitive
        comment="Sales fact",
        partition_columns=["id"],
        protocol={
            "min_reader_version": 3,
            "min_writer_version": 7,
            "reader_features": ["deletionVectors"],
            "writer_features": ["deletionVectors", "invariants"],
        },
        properties={"delta.enableDeletionVectors": "true"},
    )
    assert payload["table-type"] == "EXTERNAL"
    assert payload["comment"] == "Sales fact"
    assert payload["partition-columns"] == ["id"]
    assert payload["protocol"]["reader-features"] == ["deletionVectors"]
    assert payload["protocol"]["writer-features"] == ["deletionVectors", "invariants"]
    assert payload["properties"] == {"delta.enableDeletionVectors": "true"}


def test_managed_payload_complex_column_type_passthrough():
    payload = _build_minimal(
        columns=[
            {"name": "id", "type": "long"},
            {
                "name": "tags",
                "type": {"type": "array", "element-type": "string",
                         "contains-null": True},
            },
        ]
    )
    assert payload["columns"]["fields"][1]["type"] == {
        "type": "array",
        "element-type": "string",
        "contains-null": True,
    }


# ---- UniForm / Iceberg-REST awareness ---------------------------------------


def test_build_uniform_metadata_minimal():
    uni = build_uniform_metadata("s3://bucket/warehouse/main/default/sales/metadata/v1.json")
    assert uni == {
        "iceberg": {
            "metadata-location": "s3://bucket/warehouse/main/default/sales/metadata/v1.json"
        }
    }


def test_build_uniform_metadata_full():
    uni = build_uniform_metadata(
        "s3://b/meta.json",
        converted_delta_version=5,
        converted_delta_timestamp_ms=1_700_000_000_001,
        base_converted_delta_version=4,
    )
    assert uni["iceberg"]["converted-delta-version"] == 5
    assert uni["iceberg"]["converted-delta-timestamp"] == 1_700_000_000_001
    assert uni["iceberg"]["base-converted-delta-version"] == 4


def test_build_uniform_metadata_rejects_empty_location():
    with pytest.raises(ValueError, match="iceberg_metadata_location"):
        build_uniform_metadata("")


def test_managed_payload_with_uniform_is_iceberg_rest_readable():
    uni = build_uniform_metadata("s3://b/meta.json")
    payload = _build_minimal(uniform=uni)
    assert payload["uniform"] == {"iceberg": {"metadata-location": "s3://b/meta.json"}}


# ---- Validation -------------------------------------------------------------


def test_managed_payload_rejects_bad_table_type():
    with pytest.raises(ValueError, match="table_type"):
        _build_minimal(table_type="VIRTUAL")


def test_managed_payload_rejects_empty_location():
    with pytest.raises(ValueError, match="location"):
        _build_minimal(location="")


def test_managed_payload_rejects_empty_columns():
    with pytest.raises(ValueError, match="columns"):
        _build_minimal(columns=[])


def test_managed_payload_rejects_identifier_injection():
    with pytest.raises(ValueError, match="name"):
        _build_minimal(name="sales; DROP TABLE x; --")


def test_managed_payload_rejects_column_bad_identifier():
    with pytest.raises(ValueError, match=r"columns\[0\]\.name"):
        _build_minimal(columns=[{"name": "id-1", "type": "long"}])


def test_managed_payload_rejects_column_without_type():
    with pytest.raises(ValueError, match=r"columns\[0\]\.type"):
        _build_minimal(columns=[{"name": "id"}])


def test_managed_payload_rejects_non_mapping_column():
    with pytest.raises(TypeError, match=r"columns\[0\]"):
        _build_minimal(columns=["not a dict"])


def test_managed_payload_rejects_protocol_without_versions():
    with pytest.raises(ValueError, match="min_reader_version"):
        _build_minimal(protocol={"min_reader_version": 3})


def test_managed_payload_rejects_non_mapping_properties():
    with pytest.raises(TypeError, match="properties"):
        _build_minimal(properties=["not a mapping"])


# ---- REST helper (mocked) ---------------------------------------------------


def test_register_managed_delta_table_posts_to_delta_v1_url():
    session = MagicMock(spec=requests.Session)
    response = MagicMock()
    response.json.return_value = {"metadata": {"table-type": "MANAGED"}}
    response.raise_for_status.return_value = None
    session.post.return_value = response

    payload = {"name": "sales"}
    result = register_managed_delta_table(
        uc_base_url="http://uc.internal:8080/",  # trailing slash stripped
        catalog="main",
        schema="default",
        payload=payload,
        session=session,
    )

    assert result == {"metadata": {"table-type": "MANAGED"}}
    args, kwargs = session.post.call_args
    assert args[0] == (
        "http://uc.internal:8080/api/2.1/unity-catalog/delta/v1/"
        "catalogs/main/schemas/default/tables"
    )
    assert kwargs["json"] == payload
    assert "Authorization" not in kwargs["headers"]
    assert kwargs["timeout"] == 30.0


def test_register_managed_delta_table_sets_bearer_auth():
    session = MagicMock(spec=requests.Session)
    response = MagicMock()
    response.json.return_value = {}
    response.raise_for_status.return_value = None
    session.post.return_value = response

    register_managed_delta_table(
        uc_base_url="http://uc.internal:8080",
        catalog="main",
        schema="default",
        payload={},
        auth_token="placeholder-token-not-a-real-secret",
        session=session,
    )
    _, kwargs = session.post.call_args
    assert kwargs["headers"]["Authorization"] == (
        "Bearer placeholder-token-not-a-real-secret"
    )


def test_register_managed_delta_table_rejects_identifier_injection():
    with pytest.raises(ValueError, match="catalog"):
        register_managed_delta_table(
            uc_base_url="http://uc.internal:8080",
            catalog="main; DROP",
            schema="default",
            payload={},
        )


def test_register_managed_delta_table_raises_on_http_error():
    session = MagicMock(spec=requests.Session)
    response = MagicMock()
    response.raise_for_status.side_effect = requests.HTTPError("409 Conflict")
    session.post.return_value = response

    with pytest.raises(requests.HTTPError, match="Conflict"):
        register_managed_delta_table(
            uc_base_url="http://uc.internal:8080",
            catalog="main",
            schema="default",
            payload={},
            session=session,
        )
