"""Regression tests for #1606 — LakeBase connection builders.

Two defects:
  * the ``user`` allow-list (``^[A-Za-z_][A-Za-z0-9_-]*$``) rejects real
    LakeBase identity role names: an email (``alice@example.com``) or a
    service-principal UUID (``8d3f1a2b-...``, starts with a digit, has no
    leading letter);
  * the ``host`` allow-list accepts an embedded ``:port`` while the builders
    also append ``:{port}``, so a ``host:port`` value yields a doubled port in
    the JDBC URL and the psql conninfo.
"""
import pytest

from siege_utilities.databricks.lakebase import (
    build_lakebase_psql_command,
    build_pgpass_entry,
    build_jdbc_url,
)


# --- identity role names are accepted ---------------------------------------

def test_email_user_accepted_in_psql_command():
    cmd = build_lakebase_psql_command(
        "db.example.com", "alice@example.com", "mydb", 5432, "require"
    )
    assert "user=alice@example.com" in cmd


def test_service_principal_uuid_user_accepted():
    uuid_user = "8d3f1a2b-4c5d-6e7f-8a9b-0c1d2e3f4a5b"
    cmd = build_lakebase_psql_command(
        "db.example.com", uuid_user, "mydb", 5432, "require"
    )
    assert f"user={uuid_user}" in cmd


def test_email_user_accepted_in_pgpass():
    entry = build_pgpass_entry("h", 5432, "d", "alice@example.com", "pw")
    assert entry == "h:5432:d:alice@example.com:pw"


# --- a space / injection in user is still rejected --------------------------

def test_user_with_space_still_rejected():
    with pytest.raises(ValueError):
        build_lakebase_psql_command(
            "db.example.com", "bad user", "mydb", 5432, "require"
        )


# --- host with embedded port is rejected (no doubled port) ------------------

def test_jdbc_url_rejects_host_with_embedded_port():
    with pytest.raises(ValueError):
        build_jdbc_url("db.example.com:5432", "mydb", 5432)


def test_psql_command_rejects_host_with_embedded_port():
    with pytest.raises(ValueError):
        build_lakebase_psql_command(
            "db.example.com:5432", "usr", "mydb", 5432, "require"
        )
