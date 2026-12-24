"""#2018: database-config follow-ups (timeout/pool_size, var collisions,
reference-like passwords, UnboundLocalError in test_database_connection)."""
import json

import pytest

from siege_utilities.config import databases as db
from siege_utilities.config.databases import (
    create_database_config,
    get_spark_database_options,
    load_database_config,
    save_database_config,
)


# --- item 1: timeout/pool_size are not forwarded as JDBC options -------------

@pytest.mark.parametrize("connection_type", ["postgres", "mysql", "custom"])
def test_timeout_and_pool_size_are_not_forwarded(connection_type, tmp_path):
    config = create_database_config(
        "p", connection_type, "localhost", 5432, "db", "user", "",
        timeout=99, pool_size=42, connectTimeout=12,
    )
    save_database_config(config, str(tmp_path))
    options = get_spark_database_options("p", str(tmp_path))
    assert "timeout" not in options
    assert "pool_size" not in options
    # A real, driver-recognised option is still forwarded.
    assert options["connectTimeout"] == "12"


# --- item 2: colliding password variable names are refused on save ----------

def test_colliding_password_variable_names_refused(tmp_path):
    save_database_config(
        create_database_config("analytics-db", "postgres", "h", 5432, "d", "u", "pw1"),
        str(tmp_path),
    )
    # "analytics_db" normalizes to the same DB_ANALYTICS_DB_PASSWORD variable.
    with pytest.raises(ValueError, match="share one secret"):
        save_database_config(
            create_database_config("analytics_db", "postgres", "h", 5432, "d", "u", "pw2"),
            str(tmp_path),
        )


def test_resaving_same_config_does_not_collide_with_itself(tmp_path):
    cfg = create_database_config("analytics-db", "postgres", "h", 5432, "d", "u", "pw1")
    save_database_config(cfg, str(tmp_path))
    # Idempotent re-save of the same name must not trip the collision guard.
    save_database_config(cfg, str(tmp_path))


# --- item 3: a reference-like password must not be echoed on load -----------

def test_unbraced_reference_like_password_is_not_echoed(tmp_path, monkeypatch):
    monkeypatch.delenv("ecretX", raising=False)
    (tmp_path / "database_legacy.json").write_text(
        json.dumps({"name": "legacy", "username": "u", "password": "$ecretX"})
    )
    with pytest.raises(ValueError) as exc:
        load_database_config("legacy", str(tmp_path))
    assert "ecretX" not in str(exc.value)


def test_braced_managed_reference_still_names_the_variable(tmp_path, monkeypatch):
    monkeypatch.delenv("DB_LEGACY_PASSWORD", raising=False)
    (tmp_path / "database_legacy.json").write_text(
        json.dumps({"name": "legacy", "username": "u", "password": "${DB_LEGACY_PASSWORD}"})
    )
    # A managed ${VAR} reference is safe to name so the operator can set it.
    with pytest.raises(EnvironmentError, match="DB_LEGACY_PASSWORD"):
        load_database_config("legacy", str(tmp_path))


# --- item 4: test_database_connection does not raise UnboundLocalError -------

def test_connection_test_returns_false_without_unbound_local(tmp_path, monkeypatch):
    # sqlalchemy is only in the `database` extra; skip where it is absent (e.g.
    # the geo-without-GDAL CI leg) rather than erroring on import.
    sqlalchemy = pytest.importorskip("sqlalchemy")
    save_database_config(
        create_database_config("c", "postgres", "localhost", 5432, "d", "u", "pw"),
        str(tmp_path),
    )
    # The plaintext password was stored as ${DB_C_PASSWORD}; provide it so load
    # succeeds and the connection body actually runs.
    monkeypatch.setenv("DB_C_PASSWORD", "pw")

    def _boom(*a, **k):
        from sqlalchemy.exc import OperationalError
        raise OperationalError("boom", None, Exception("no db"))

    monkeypatch.setattr(sqlalchemy, "create_engine", _boom)
    # Exercises the full body (URL.create, the old quote_plus site); must return
    # False cleanly rather than raise NameError/UnboundLocalError.
    assert db.test_database_connection("c", str(tmp_path)) is False
