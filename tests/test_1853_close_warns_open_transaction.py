"""#1853 — close() on a caller-owned connection discards uncommitted work.

The #1818 hostile review left open the question of whether a connector
``close()`` silently discarding a caller's uncommitted transaction is the right
long-term contract. The resolution (#1853): keep the discard — lifecycle of a
caller-driven transaction belongs to the caller — but make it **observable**.
``close()`` now logs a WARNING when it detects an open transaction, so the
discard is never silent, and documents the boundary explicitly.

These tests lock that observable-discard contract. The DuckDB and
MagicMock-backed PostGIS cases need no database server; the live PostGIS cases
run only when ``SIEGE_TEST_POSTGIS_DSN`` names a disposable database.
"""

import logging
from unittest.mock import MagicMock

import pytest

LOGGER_NAME = "siege_utilities.geo.spatial_transformations"
_WARN_MARKER = "open transaction"


def _warned(caplog):
    return any(
        _WARN_MARKER in record.getMessage() and record.levelno == logging.WARNING
        for record in caplog.records
    )


# --- DuckDB (no server required) --------------------------------------------


def test_duckdb_close_warns_on_open_caller_transaction(duck_connector, caplog):
    duck_connector.connection.execute("CREATE TABLE t (id INTEGER)")
    duck_connector.connection.execute("BEGIN TRANSACTION")
    duck_connector.connection.execute("INSERT INTO t VALUES (1)")
    caplog.set_level(logging.WARNING, logger=LOGGER_NAME)

    duck_connector.close()

    assert _warned(caplog), "close() must warn that uncommitted work is discarded"
    assert duck_connector.connection is None


def test_duckdb_close_silent_without_open_transaction(duck_connector, caplog):
    # Autocommit: every statement commits, so there is nothing to discard.
    duck_connector.connection.execute("CREATE TABLE t (id INTEGER)")
    duck_connector.connection.execute("INSERT INTO t VALUES (1)")
    caplog.set_level(logging.WARNING, logger=LOGGER_NAME)

    duck_connector.close()

    assert not _warned(caplog), "no open transaction -> no discard warning"
    assert duck_connector.connection is None


def test_duckdb_close_probe_error_does_not_mask_close():
    """A failed/aborted connection that raises while being probed still closes."""
    from siege_utilities.geo.spatial_transformations import DuckDBConnector

    connector = DuckDBConnector.__new__(DuckDBConnector)
    connection = MagicMock()
    connection.execute.side_effect = RuntimeError("connection is aborted")
    connector.connection = connection

    connector.close()  # must not raise

    connection.close.assert_called_once()
    assert connector.connection is None


# --- PostGIS helper (no server required, via MagicMock) ---------------------


@pytest.mark.parametrize("status_attr", ["TRANSACTION_STATUS_INTRANS", "TRANSACTION_STATUS_INERROR"])
def test_postgis_close_warns_when_transaction_open(status_attr, caplog):
    psycopg2 = pytest.importorskip("psycopg2")
    from siege_utilities.geo.spatial_transformations import PostGISConnector

    connector = PostGISConnector.__new__(PostGISConnector)
    connector.psycopg2 = psycopg2
    connection = MagicMock()
    connection.get_transaction_status.return_value = getattr(
        psycopg2.extensions, status_attr
    )
    connector.connection = connection
    caplog.set_level(logging.WARNING, logger=LOGGER_NAME)

    connector.close()

    assert _warned(caplog), f"{status_attr} must trigger the discard warning"
    connection.close.assert_called_once()
    assert connector.connection is None


def test_postgis_close_silent_when_idle(caplog):
    psycopg2 = pytest.importorskip("psycopg2")
    from siege_utilities.geo.spatial_transformations import PostGISConnector

    connector = PostGISConnector.__new__(PostGISConnector)
    connector.psycopg2 = psycopg2
    connection = MagicMock()
    connection.get_transaction_status.return_value = (
        psycopg2.extensions.TRANSACTION_STATUS_IDLE
    )
    connector.connection = connection
    caplog.set_level(logging.WARNING, logger=LOGGER_NAME)

    connector.close()

    assert not _warned(caplog), "IDLE connection has no uncommitted work to discard"
    connection.close.assert_called_once()


def test_postgis_close_probe_error_does_not_mask_close():
    psycopg2 = pytest.importorskip("psycopg2")
    from siege_utilities.geo.spatial_transformations import PostGISConnector

    connector = PostGISConnector.__new__(PostGISConnector)
    connector.psycopg2 = psycopg2
    connection = MagicMock()
    # A real driver signals a dead/aborted connection with a psycopg2 error or
    # OSError; the probe swallows exactly those and still closes.
    connection.get_transaction_status.side_effect = OSError("bad connection")
    connector.connection = connection

    connector.close()  # must not raise

    connection.close.assert_called_once()
    assert connector.connection is None


# --- live PostGIS (requires SIEGE_TEST_POSTGIS_DSN) -------------------------


@pytest.mark.postgis
def test_postgis_live_close_warns_on_open_caller_transaction(postgis_pair, caplog):
    connector, _observer, table = postgis_pair
    with connector.connection.cursor() as cursor:
        cursor.execute(f"INSERT INTO {table} VALUES (99, ST_SetSRID(ST_Point(0,0),4326))")
    caplog.set_level(logging.WARNING, logger=LOGGER_NAME)

    connector.close()

    assert _warned(caplog)
