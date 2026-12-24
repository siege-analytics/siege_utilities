"""Regression coverage for loading stored database connections (#1490)."""

from pathlib import Path
import re

import pytest
import yaml
from pydantic import SecretStr, ValidationError

from siege_utilities.config.models.database_connection import DatabaseConnection


DEFAULT_POSTGRES = {
    "name": "default_postgres",
    "connection_type": "postgresql",
    "host": "localhost",
    "port": 5432,
    "database": "siege_analytics",
    "username": "postgres",
    "password": "password",
    "ssl_enabled": True,
    "connection_timeout": 30,
    "max_connections": 10,
}
DEFAULT_DUCKDB = {
    "name": "default_duckdb",
    "connection_type": "duckdb",
    "host": "localhost",
    "port": 0,
    "database": "siege_analytics.duckdb",
    "username": "",
    "password": "",
    "ssl_enabled": False,
    "connection_timeout": 30,
    "max_connections": 1,
}
CONFIG_DIR = Path(__file__).resolve().parents[1] / "siege_utilities" / "configs"


@pytest.mark.parametrize("entry", [DEFAULT_POSTGRES, DEFAULT_DUCKDB],
                         ids=["default_postgres", "default_duckdb"])
def test_shipped_default_connections_construct(entry):
    defaults = yaml.safe_load(
        (CONFIG_DIR / "default" / "database_connections.yaml").read_text()
    )
    assert entry in defaults["connections"]
    connection = DatabaseConnection(**entry)
    assert connection.name == entry["name"]
    assert isinstance(connection.password, SecretStr)
    assert connection.password.get_secret_value() == entry["password"]


@pytest.mark.parametrize("connection_type", ["postgresql", "mysql"])
@pytest.mark.parametrize("host,expected", [
    ("::1", "[::1]"),
    ("2001:db8::1", "[2001:db8::1]"),
    ("[::1]", "[::1]"),
    ("LOCALHOST", "localhost"),
])
def test_ipv6_and_localhost(connection_type, host, expected):
    connection = DatabaseConnection(**dict(
        DEFAULT_POSTGRES, connection_type=connection_type, host=host,
        password="ValidPass123", ssl_enabled=False,
    ))
    assert connection.host == ("localhost" if host == "LOCALHOST" else host)
    assert connection.get_connection_string() == (
        f"{connection_type}://postgres:ValidPass123@{expected}:5432/siege_analytics"
    )


@pytest.mark.parametrize("connection_type", ["duckdb", "sqlite"])
@pytest.mark.parametrize("database", [
    "data/analytics.db",
    "/data/client_a/analytics.duckdb",
    "./data with spaces/analytics-2026.db",
    "data/" + "archive/" * 8 + "analytics.db",
    r"C:\data\analytics.db",
    ":memory:",
])
@pytest.mark.parametrize("server_fields", [
    {},
    {"host": "", "port": 0, "username": "", "password": ""},
])
def test_file_connections_accept_paths_without_server_fields(
    connection_type, database, server_fields,
):
    connection = DatabaseConnection(
        name="local", connection_type=connection_type, database=database,
        **server_fields,
    )
    assert connection.get_connection_string() == f"{connection_type}:///{database}"
    assert connection.host == connection.username == ""
    assert connection.port == 0
    assert isinstance(connection.password, SecretStr)
    assert connection.password.get_secret_value() == ""


@pytest.mark.parametrize("password", [
    "password", "12345678", "qwerty123", "lowercase1", "UPPERCASE1",
    "NoDigitsHere", "x", "token-" + "a" * 800,
])
def test_stored_passwords_load_and_reload_without_strength_policy(password):
    connection = DatabaseConnection(**dict(DEFAULT_POSTGRES, password=password))
    restored = DatabaseConnection.model_validate(connection.model_dump())
    assert restored.password.get_secret_value() == password
    assert repr(SecretStr(password)) in repr(restored)


@pytest.mark.parametrize("connection_type", ["postgresql", "mysql"])
@pytest.mark.parametrize("field,empty,message", [
    ("host", "", "Server host must not be empty"),
    ("port", 0, "Server port must be greater than or equal to 1"),
    ("username", "", "String should have at least 1 character for server username"),
    ("password", "", "Server password must not be empty"),
])
@pytest.mark.parametrize("omit", [False, True])
def test_server_connections_require_server_fields(connection_type, field, empty, message, omit):
    # Each empty/omitted server field raises its own specific message, so a
    # different validator rejecting the same input would not satisfy the test.
    data = dict(DEFAULT_POSTGRES, connection_type=connection_type, password="ValidPass123")
    if omit:
        del data[field]
    else:
        data[field] = empty
    with pytest.raises(ValidationError, match=re.escape(message)):
        DatabaseConnection(**data)


@pytest.mark.parametrize("connection_type", ["postgresql", "mysql"])
@pytest.mark.parametrize("port", [1, 65535])
def test_server_port_boundaries(connection_type, port):
    connection = DatabaseConnection(**dict(
        DEFAULT_POSTGRES, connection_type=connection_type, port=port,
    ))
    assert connection.port == port


def test_assignment_keeps_secrets_wrapped_and_validates_connection_type():
    connection = DatabaseConnection(**DEFAULT_POSTGRES)
    connection.password = "short"
    assert isinstance(connection.password, SecretStr)
    assert connection.password.get_secret_value() == "short"
    assert "short" not in repr(connection)
    local = DatabaseConnection(name="local", connection_type="sqlite", database="db")
    with pytest.raises(ValidationError, match="Server host"):
        local.connection_type = "postgresql"


@pytest.mark.parametrize("field,value,message", [
    ("name", "bad name!", None), ("connection_type", "oracle", None),
    ("host", "bad host", None), ("host", "2001:db8::invalid", None),
    ("host", "[::1", None), ("host", "[localhost]", None),
    ("port", -1, None), ("port", 65536, None),
    ("database", "1badname", None), ("database", "data/name.db", None),
    ("database", "a" * 51, "Server database name must have at most 50 characters"),
    ("database", "", None),
    ("username", "a" * 51, None), ("connection_timeout", 0, None),
    ("max_connections", 101, None), ("unknown_option", True, None),
])
def test_safe_constraints_remain(field, value, message):
    # The database-length case pins its message so a different validator
    # rejecting the same 51-character name would not satisfy the test.
    with pytest.raises(ValidationError, match=re.escape(message) if message else None):
        DatabaseConnection(**dict(DEFAULT_POSTGRES, password="ValidPass123", **{field: value}))


def test_hydra_loads_both_shipped_default_connections():
    pytest.importorskip("hydra")
    from siege_utilities.config.hydra_manager import HydraConfigManager

    with HydraConfigManager(config_dir=CONFIG_DIR) as manager:
        connections = manager.load_database_connections()
    assert [connection.name for connection in connections] == [
        "default_postgres", "default_duckdb",
    ]
    assert connections[0].password.get_secret_value() == "password"
    assert connections[1].get_connection_string() == "duckdb:///siege_analytics.duckdb"


def _state(connection):
    return connection.model_dump(), set(connection.model_fields_set)


# Exact-head review of 4116f50f (F1): the cross-field check runs after
# pydantic installs an assigned value, so a rejection must restore it.
@pytest.mark.parametrize("field,value", [
    ("host", ""), ("port", 0), ("username", ""), ("password", ""),
    ("database", "1starts_with_digit"), ("database", "a" * 51),
])
def test_rejected_server_assignment_leaves_connection_unchanged(field, value):
    connection = DatabaseConnection(**DEFAULT_POSTGRES)
    before = _state(connection)

    with pytest.raises(ValidationError):
        setattr(connection, field, value)

    assert _state(connection) == before
    assert isinstance(connection.password, SecretStr)


@pytest.mark.parametrize("connection_type", ["postgresql", "mysql"])
def test_rejected_file_to_server_switch_leaves_connection_unchanged(connection_type):
    connection = DatabaseConnection(name="lite", connection_type="sqlite", database="/tmp/app.db")
    before = _state(connection)

    with pytest.raises(ValidationError):
        connection.connection_type = connection_type

    assert _state(connection) == before
    assert connection.get_connection_string() == "sqlite:////tmp/app.db"


def test_field_level_rejection_leaves_connection_unchanged():
    connection = DatabaseConnection(**DEFAULT_POSTGRES)
    before = _state(connection)

    with pytest.raises(ValidationError):
        connection.host = "bad host!"

    assert _state(connection) == before


def test_accepted_assignment_still_applies_and_marks_field_set():
    connection = DatabaseConnection(name="lite", connection_type="sqlite", database="/tmp/app.db")

    connection.database = "/tmp/other.db"

    assert connection.database == "/tmp/other.db"
    assert "database" in connection.model_fields_set


def test_rejected_assignment_error_does_not_echo_the_password():
    connection = DatabaseConnection(**dict(DEFAULT_POSTGRES, password="S3cret-Sentinel"))

    with pytest.raises(ValidationError) as exc:
        connection.host = ""

    assert "S3cret-Sentinel" not in str(exc.value)
    assert "S3cret-Sentinel" not in repr(connection)
    assert connection.password.get_secret_value() == "S3cret-Sentinel"
