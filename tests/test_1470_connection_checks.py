"""#1470: the database connection-check helpers return their documented result.

test_database_connection returns a bool and verify_connection_profile a
result dict for success or any connection failure, instead of raising.
No live server is needed: a refused localhost port stands in for an
unreachable database, and sqlite:// for a reachable one.
"""

from unittest.mock import MagicMock

import pytest

sqlalchemy = pytest.importorskip("sqlalchemy")
from sqlalchemy.exc import OperationalError  # noqa: E402

from siege_utilities.config import connections, databases  # noqa: E402

# Port 1 on localhost is refused immediately; nothing listens there. The
# driver is explicit: SQLAlchemy 2.1 defaults postgresql:// to psycopg 3.
UNREACHABLE_PG = "postgresql+psycopg2://fixture-user:fixture-pass@127.0.0.1:1/fixture_db"
PASSWORD = "p@ss:w/rd%"  # every character a URL would otherwise mangle


def _saved_db(tmp_path, monkeypatch, *, port=1, password=PASSWORD):
    config = databases.create_database_config(
        "fixture_db", "postgres", "127.0.0.1", port, "fixture_db",
        "fixture-user", password,
    )
    databases.save_database_config(config, str(tmp_path))
    monkeypatch.setenv("DB_FIXTURE_DB_PASSWORD", password)
    return config


def test_database_connection_returns_false_for_an_unreachable_server(tmp_path, monkeypatch):
    pytest.importorskip("psycopg2")
    _saved_db(tmp_path, monkeypatch)

    assert databases.test_database_connection("fixture_db", str(tmp_path)) is False


def test_database_connection_encodes_credentials_exactly_once(tmp_path, monkeypatch):
    _saved_db(tmp_path, monkeypatch)
    engine = MagicMock()
    create_engine = MagicMock(return_value=engine)
    monkeypatch.setattr(sqlalchemy, "create_engine", create_engine)

    assert databases.test_database_connection("fixture_db", str(tmp_path)) is True

    url = create_engine.call_args.args[0]
    assert url.username == "fixture-user"
    assert url.password == PASSWORD
    assert url.host == "127.0.0.1" and url.port == 1 and url.database == "fixture_db"
    # The rendered URL parses back to the same password: encoded once.
    assert sqlalchemy.engine.make_url(url.render_as_string(hide_password=False)).password == PASSWORD
    engine.dispose.assert_called_once()


def test_database_connection_disposes_the_engine_when_connecting_fails(tmp_path, monkeypatch):
    _saved_db(tmp_path, monkeypatch)
    engine = MagicMock()
    engine.connect.side_effect = OperationalError("SELECT 1", {}, Exception("refused"))
    monkeypatch.setattr(sqlalchemy, "create_engine", MagicMock(return_value=engine))

    assert databases.test_database_connection("fixture_db", str(tmp_path)) is False
    engine.dispose.assert_called_once()


def _saved_profile(tmp_path, connection_string):
    profile = connections.create_connection_profile(
        "fixture", "database", {"connection_string": connection_string},
    )
    connections.save_connection_profile(profile, str(tmp_path))
    return profile["connection_id"]


def test_verify_connection_profile_succeeds_for_sqlite(tmp_path):
    connection_id = _saved_profile(tmp_path, "sqlite://")

    result = connections.verify_connection_profile(connection_id, str(tmp_path))

    assert result["success"] is True
    assert result["error"] is None


def test_verify_connection_profile_reports_an_unreachable_server(tmp_path):
    pytest.importorskip("psycopg2")
    connection_id = _saved_profile(tmp_path, UNREACHABLE_PG)

    result = connections.verify_connection_profile(connection_id, str(tmp_path))

    assert result["success"] is False
    assert result["error"]
    assert "fixture-pass" not in result["error"]


def test_verify_connection_profile_disposes_the_engine_when_connecting_fails(tmp_path, monkeypatch):
    connection_id = _saved_profile(tmp_path, "sqlite://")
    engine = MagicMock()
    engine.connect.side_effect = OperationalError("SELECT 1", {}, Exception("refused"))
    monkeypatch.setattr(sqlalchemy, "create_engine", MagicMock(return_value=engine))

    result = connections.verify_connection_profile(connection_id, str(tmp_path))

    assert result["success"] is False
    assert "refused" in result["error"]
    engine.dispose.assert_called_once()
