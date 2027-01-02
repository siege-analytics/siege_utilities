"""Mutation-hardening tests for config/models/database_connection.py (#2677, #2655).

Priority: get_connection_string (DSN construction) and the server-requirement
validators. A mutant that mis-builds a DSN, drops a server-field check, or
weakens the database-name length cap is a security/correctness regression.
"""

import pytest
import pydantic

pytestmark = pytest.mark.config

from siege_utilities.config.models.database_connection import DatabaseConnection


def pg(**kw) -> DatabaseConnection:
    base = dict(name="pgconn", connection_type="postgresql", host="db.example.com",
                port=5432, database="appdb", username="svc", password="s3cr3t-pw")
    base.update(kw)
    return DatabaseConnection(**base)


# ---------------------------------------------------------------------------
# DSN construction (get_connection_string) — per connection_type
# ---------------------------------------------------------------------------

def test_dsn_postgresql_structure_and_credentials():
    dsn = pg(ssl_enabled=True).get_connection_string()
    assert dsn == "postgresql://svc:s3cr3t-pw@db.example.com:5432/appdb?sslmode=require"


def test_dsn_postgresql_no_ssl():
    assert pg(ssl_enabled=False).get_connection_string() == \
        "postgresql://svc:s3cr3t-pw@db.example.com:5432/appdb"


def test_dsn_mysql_structure():
    # kills L225 Eq->Is on 'mysql'
    dsn = pg(connection_type="mysql", ssl_enabled=True).get_connection_string()
    assert dsn == "mysql://svc:s3cr3t-pw@db.example.com:5432/appdb?ssl=true"


def test_dsn_sqlite():
    # kills L228 Eq->Is/GtE on 'sqlite'
    c = DatabaseConnection(name="lite", connection_type="sqlite", database="/tmp/x.db")
    assert c.get_connection_string() == "sqlite:////tmp/x.db"


def test_dsn_duckdb():
    # kills L230 Eq->LtE/GtE on 'duckdb'
    c = DatabaseConnection(name="duck", connection_type="duckdb", database="/tmp/x.duckdb")
    assert c.get_connection_string() == "duckdb:////tmp/x.duckdb"


def test_dsn_quotes_special_characters_in_credentials():
    # quote_plus must escape ':' '@' '/' in user/password so the DSN is unambiguous.
    dsn = pg(username="user@corp", password="p@ss:w/rd").get_connection_string()
    assert "user%40corp" in dsn
    assert "p%40ss%3Aw%2Frd" in dsn


def test_dsn_ipv6_host_bracketed():
    dsn = pg(host="::1").get_connection_string()
    assert "@[::1]:5432/" in dsn


# ---------------------------------------------------------------------------
# server-requirement validators (RemoveDecorator + logic)
# ---------------------------------------------------------------------------

def test_server_requires_nonempty_host():
    with pytest.raises(pydantic.ValidationError):
        pg(host="")


def test_server_requires_port_ge_1():
    with pytest.raises(pydantic.ValidationError):
        pg(port=0)


def test_server_requires_username():
    with pytest.raises(pydantic.ValidationError):
        pg(username="")


def test_server_requires_password():
    with pytest.raises(pydantic.ValidationError):
        pg(password="")


def test_file_connection_allows_empty_server_fields():
    # sqlite/duckdb need no host/port/user/password
    c = DatabaseConnection(name="lite", connection_type="sqlite", database="/tmp/a.db")
    assert c.host == "" and c.port == 0 and c.username == ""


# ---------------------------------------------------------------------------
# database-name length cap on server types (both boundary sides)
# ---------------------------------------------------------------------------

def test_server_database_name_50_chars_accepted():
    name50 = "a" + "b" * 49  # 50 chars, valid pattern
    assert pg(database=name50).database == name50


def test_server_database_name_51_chars_rejected():
    with pytest.raises(pydantic.ValidationError):
        pg(database="a" + "b" * 50)  # 51 chars


def test_server_database_name_pattern_enforced():
    with pytest.raises(pydantic.ValidationError):
        pg(database="1bad")  # must start with a letter


def test_model_validator_rechecks_on_connection_type_reassignment():
    # L182: constructing as a file type skips server checks; flipping to a server
    # type must trigger the model-validator re-check (incl. the 50-char db cap).
    c = DatabaseConnection(name="x", connection_type="sqlite", database="a" + "b" * 60)
    with pytest.raises(pydantic.ValidationError):
        c.connection_type = "postgresql"


# ---------------------------------------------------------------------------
# field size / numeric bounds (both boundary sides)
# ---------------------------------------------------------------------------

def test_name_max_length_boundary():
    assert pg(name="a" * 50).name == "a" * 50
    with pytest.raises(pydantic.ValidationError):
        pg(name="a" * 51)


def test_host_max_length_boundary():
    assert pg(host="a" * 255).host == "a" * 255
    with pytest.raises(pydantic.ValidationError):
        pg(host="a" * 256)


def test_connection_timeout_default_and_bounds():
    assert pg().connection_timeout == 30
    assert pg(connection_timeout=1).connection_timeout == 1      # ge=1
    with pytest.raises(pydantic.ValidationError):
        pg(connection_timeout=0)
    assert pg(connection_timeout=300).connection_timeout == 300  # le=300
    with pytest.raises(pydantic.ValidationError):
        pg(connection_timeout=301)


def test_max_connections_default_and_bounds():
    assert pg().max_connections == 10
    assert pg(max_connections=1).max_connections == 1
    with pytest.raises(pydantic.ValidationError):
        pg(max_connections=0)
    assert pg(max_connections=100).max_connections == 100
    with pytest.raises(pydantic.ValidationError):
        pg(max_connections=101)


def test_port_upper_bound():
    assert pg(port=65535).port == 65535
    with pytest.raises(pydantic.ValidationError):
        pg(port=65536)


def test_password_not_echoed_on_validation_error():
    # an invalid *name* rejects; the (valid) password must not leak in the error.
    try:
        pg(name="bad name!", password="leaky-pw-SECRET")
    except pydantic.ValidationError as e:
        assert "leaky-pw-SECRET" not in str(e)
    else:
        pytest.fail("expected ValidationError")


# ---------------------------------------------------------------------------
# wave-2: remaining killable survivors
# ---------------------------------------------------------------------------

def test_hide_input_in_errors_suppresses_rejected_value():
    # kills L25 hide_input_in_errors True->False.
    bad = "bad db name WITH spaces!"
    try:
        pg(name=bad)
    except pydantic.ValidationError as e:
        assert bad not in str(e)
    else:
        pytest.fail("expected ValidationError")


def test_port_ge_zero_rejects_negative():
    # kills L48 port ge=0 -> ge=-1 (a file connection may use port 0, but never < 0).
    DatabaseConnection(name="lite", connection_type="sqlite", database="/tmp/a.db")  # port 0 OK
    with pytest.raises(pydantic.ValidationError):
        DatabaseConnection(name="lite", connection_type="sqlite", database="/tmp/a.db", port=-1)


def test_database_min_length_one_char_and_empty():
    # kills L53 min_length 1->2 (1-char server db name accepted) and 1->0 (empty file db rejected).
    assert pg(database="a").database == "a"
    with pytest.raises(pydantic.ValidationError):
        DatabaseConnection(name="lite", connection_type="sqlite", database="")


def test_username_max_length_boundary():
    # kills L58 username max_length 50->49.
    assert pg(username="a" * 50).username == "a" * 50
    with pytest.raises(pydantic.ValidationError):
        pg(username="a" * 51)


def test_ipv6_host_last_octet_significant():
    # kills L108 v[1:-1] -> v[1:-2]: a mapped-IPv6 whose final char is essential must
    # still validate ([1:-2] would truncate it to an invalid address).
    c = pg(host="[::ffff:192.168.0.1]")
    assert "@[::ffff:192.168.0.1]:" in c.get_connection_string()


def test_field_level_rejection_keeps_password_out_of_errors_username():
    # SECURITY: removing @field_validator('username') (L128) routes an empty-username
    # rejection to the model validator, which can capture the whole input (incl. the
    # stored password) in .errors()/.json(). The field-level check must keep it out.
    import json as _json
    try:
        DatabaseConnection(name="c", connection_type="postgresql", host="h",
                           port=5432, username="", password="REAL-SECRET-PW-1",
                           database="appdb")
    except pydantic.ValidationError as e:
        blob = str(e) + _json.dumps(e.errors(), default=str) + e.json()
        assert "REAL-SECRET-PW-1" not in blob
    else:
        pytest.fail("expected ValidationError")


def test_field_level_rejection_keeps_password_out_of_errors_database():
    # SECURITY: same for @field_validator('database') (L147) — a bad database name
    # must not drag the stored password into the error output.
    import json as _json
    try:
        DatabaseConnection(name="c", connection_type="postgresql", host="h",
                           port=5432, username="svc", password="REAL-SECRET-PW-2",
                           database="1badname")  # must start with a letter
    except pydantic.ValidationError as e:
        blob = str(e) + _json.dumps(e.errors(), default=str) + e.json()
        assert "REAL-SECRET-PW-2" not in blob
    else:
        pytest.fail("expected ValidationError")
