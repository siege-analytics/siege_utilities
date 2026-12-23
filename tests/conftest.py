# ================================================================
# FILE: conftest.py
# ================================================================
"""
Shared pytest configuration and fixtures for siege-utilities tests.

The pytest_configure hook runs BEFORE any imports of siege_utilities,
setting environment variables that prevent paths.py from trying to
create directories that don't exist on the current platform.
"""
import pytest
import tempfile
import os
import sys
import shutil
from pathlib import Path
from unittest.mock import Mock

REPO_ROOT = Path(__file__).resolve().parents[1]

try:
    from hypothesis import settings as hyp_settings
    from hypothesis.database import DirectoryBasedExampleDatabase

    # Tests run in a per-test cwd (see _isolated_cwd), so the example database
    # needs an absolute home to keep replaying failures across runs.
    _hyp_db = DirectoryBasedExampleDatabase(str(REPO_ROOT / ".hypothesis" / "examples"))
    hyp_settings.register_profile("ci", max_examples=100, database=_hyp_db)
    hyp_settings.register_profile("dev", max_examples=50, database=_hyp_db)
    hyp_settings.register_profile("thorough", max_examples=1000, database=_hyp_db)
    hyp_settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "ci"))
except (ImportError, RuntimeError):
    pass

# Add the package to Python path for testing
sys.path.insert(0, os.path.abspath('.'))

# ================================================================
# EARLY HOOKS -- run before siege_utilities is imported
# ================================================================

# Module-level temp base so pytest_configure and pytest_unconfigure can share it.
_TEMP_BASE = None
_SAVED_HOME_ENV = {}

# Tool state the suite needs from the real home: the DuckDB extensions CI
# prepares, Java/Spark discovery (siege_utilities/testing/environment.py), the
# Spark jar caches, git identity, and the Jupyter kernels CI registers with
# `ipykernel install --user` (Linux and macOS data dirs). Everything else in
# HOME starts empty (#1693).
_HOME_PASSTHROUGH = (
    '.duckdb', '.sdkman', 'spark', 'hadoop', '.ivy2', '.m2', '.gitconfig', '.config/git',
    '.local/share/jupyter', 'Library/Jupyter',
)


def _isolate_home(base: str) -> None:
    """Point HOME at an empty directory so library defaults under Path.home() stay out of it.

    pytest-django imports parts of siege_utilities before this runs; none of
    them read Path.home() at import time, and anything imported later sees
    the isolated HOME.
    """
    # xdist workers inherit the parent's isolated HOME; keep the original.
    real_home = Path(os.environ.get('SIEGE_TEST_REAL_HOME') or Path.home())
    fake_home = Path(base) / 'home'
    fake_home.mkdir()
    for name in _HOME_PASSTHROUGH:
        source = real_home / name
        if source.exists():
            link = fake_home / name
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(source, target_is_directory=source.is_dir())
    for var in ('HOME', 'USERPROFILE', 'SIEGE_TEST_REAL_HOME'):
        _SAVED_HOME_ENV[var] = os.environ.get(var)
    os.environ['SIEGE_TEST_REAL_HOME'] = str(real_home)
    os.environ['HOME'] = str(fake_home)
    if sys.platform == 'win32':
        os.environ['USERPROFILE'] = str(fake_home)


def _restore_home() -> None:
    for var, value in _SAVED_HOME_ENV.items():
        if value is None:
            os.environ.pop(var, None)
        else:
            os.environ[var] = value
    _SAVED_HOME_ENV.clear()


# Test-run controls (database targets, credentials file, the real home). CI
# sets these and the library never reads them.
_SIEGE_TEST_CONTROL_PREFIXES = ('SIEGE_TEST_', 'SIEGE_UTILITIES_TEST_PG_DSN')
_SAVED_SIEGE_ENV = {}


def _drop_inherited_siege_env() -> None:
    """Unset every inherited SIEGE_* variable except the test-run controls.

    The library reads SIEGE_<NAME> for every setting (conf/__init__.py) and
    honours SIEGE_USER_CONFIG_DIR, SIEGE_SETTINGS_FILE and other directory
    overrides, so anything inherited from the developer's shell would point
    the suite at their real config (#1717). pytest_configure sets the
    variables the suite needs afterwards.
    """
    for var in [v for v in os.environ if v.startswith('SIEGE_')]:
        if var.startswith(_SIEGE_TEST_CONTROL_PREFIXES):
            continue
        _SAVED_SIEGE_ENV[var] = os.environ.pop(var)


def _restore_siege_env() -> None:
    for var in [v for v in os.environ if v.startswith('SIEGE_')]:
        if not var.startswith(_SIEGE_TEST_CONTROL_PREFIXES):
            os.environ.pop(var)
    os.environ.update(_SAVED_SIEGE_ENV)
    _SAVED_SIEGE_ENV.clear()


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    """Set up temp directories and disable auto-init BEFORE siege_utilities imports."""
    global _TEMP_BASE
    _TEMP_BASE = tempfile.mkdtemp(prefix='siege_test_')
    _drop_inherited_siege_env()
    _isolate_home(_TEMP_BASE)

    # Prevent paths.py from auto-creating real directories
    os.environ['SIEGE_AUTO_INIT_DIRS'] = 'false'

    # Point all path env vars into the isolated HOME so the suite's I/O stays
    # inside the sandbox. (config.paths._env_path honours explicit operator
    # paths wherever they resolve as of #1547; keeping them under HOME here is
    # about test isolation, not the guard.)
    _subdirs = {
        'SIEGE_UTILITIES': 'siege_utilities',
        'SIEGE_UTILITIES_TEST': 'siege_utilities_test',
        'SIEGE': 'siege_analytics',
        'SIEGE_CACHE': 'cache',
        'SPARK_CACHE': 'spark_cache',
        'SIEGE_TEMP': 'temp',
        'SIEGE_OUTPUT': 'output',
        'SIEGE_REPORTS': 'output/reports',
        'SIEGE_CHARTS': 'output/charts',
        'SIEGE_MAPS': 'output/maps',
        'SIEGE_DATA': 'data',
        'CENSUS_DATA': 'data/census',
        'NCES_DATA': 'data/nces',
        'SAMPLE_DATA': 'data/samples',
        'SIEGE_CONFIG': 'config',
        'SIEGE_LOG_DIR': 'logs',
        'SIEGE_BACKUP': 'backups',
    }
    for env_var, subdir in _subdirs.items():
        path = os.path.join(_TEMP_BASE, 'home', subdir)
        os.makedirs(path, exist_ok=True)
        os.environ[env_var] = path


def pytest_unconfigure(config):
    """Clean up the temp directory tree and reset singletons after the session."""
    global _TEMP_BASE
    _restore_home()
    _restore_siege_env()
    if _TEMP_BASE and os.path.isdir(_TEMP_BASE):
        # Unlink the HOME passthrough symlinks first so cleanup can never
        # reach into the real home they point at.
        for dirpath, dirnames, filenames in os.walk(_TEMP_BASE):
            for name in dirnames + filenames:
                entry = os.path.join(dirpath, name)
                if os.path.islink(entry):
                    os.unlink(entry)
        shutil.rmtree(_TEMP_BASE, ignore_errors=True)
    _TEMP_BASE = None

    # Reset Settings singleton so it doesn't leak between test runs
    from siege_utilities.conf import Settings
    Settings._reset()


@pytest.fixture(autouse=True, scope='session')
def _siege_test_directories():
    """Ensure the standard directory tree exists under the temp base.

    Runs once per session after pytest_configure has set up the env vars.
    """
    base = os.environ.get('SIEGE_UTILITIES', '')
    if base:
        for subdir in ['config', 'data', 'logs', 'output', 'cache']:
            os.makedirs(os.path.join(base, subdir), exist_ok=True)
    yield


@pytest.fixture(autouse=True)
def _isolated_cwd(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run each test from an empty directory of its own.

    Library defaults such as Path.cwd() / "reports" otherwise land in the
    checkout (#1693). This is a sibling of tmp_path, not tmp_path itself, so
    tests that assert on their tmp_path contents are unaffected.
    """
    monkeypatch.chdir(tmp_path_factory.mktemp("cwd"))


@pytest.fixture
def api_credentials():
    """Load connector API credentials from a developer-local YAML file.

    Looked up at ``~/.siege-test-credentials.yaml`` (or the path in the
    ``SIEGE_TEST_CREDENTIALS`` env var). When the file is absent, tests
    decorated with ``@pytest.mark.requires_api_key`` and consuming this
    fixture are skipped -- credentials are developer-local, not in CI.
    CI runs the mock unit tests; the live-API path is opt-in via
    ``pytest -m requires_api_key``.

    Returns the parsed dict; individual connectors look up their own
    sub-keys (e.g. ``creds["snowflake"]["account"]``) and skip if
    their section is missing.
    """
    import yaml  # local import -- yaml is in extras_require, not core

    # HOME points at the isolated test home, so look in the real one.
    real_home = os.environ.get("SIEGE_TEST_REAL_HOME") or os.path.expanduser("~")
    path = os.environ.get("SIEGE_TEST_CREDENTIALS") or os.path.join(
        real_home, ".siege-test-credentials.yaml"
    )
    if not os.path.exists(path):
        pytest.skip(
            f"requires_api_key: no credentials file at {path}. "
            "Create one with the per-connector keys you want to exercise; "
            "see docs/testing/sprint-b-credentials.md for the schema."
        )
    with open(path) as f:
        try:
            return yaml.safe_load(f) or {}
        except yaml.YAMLError as exc:
            # A malformed creds file is a configuration error; failing
            # makes it visible. The previous behaviour (silent skip)
            # let CI stay green with the live-API smoke runs silently
            # never executing.
            pytest.fail(
                f"requires_api_key: credentials file at {path} is not "
                f"valid YAML: {exc}. Fix the syntax and re-run."
            )


@pytest.fixture(scope="session")
def real_spark_session():
    """Real SparkSession for cross-engine property tests.

    Skips the requesting test cleanly when pyspark isn't installed.
    Session-scoped so the JVM startup cost (5-10 seconds) only happens
    once per pytest run; tests share the session.

    Pins PYSPARK_PYTHON and PYSPARK_DRIVER_PYTHON to the running
    interpreter so Spark workers don't pick up a different Python off
    the PATH and fail with PYTHON_VERSION_MISMATCH. This bites pyenv
    setups where homebrew's python3.14 is first on PATH but the
    driver runs under pyenv's python3.11.
    """
    pytest.importorskip("pyspark")
    os.environ.setdefault("PYSPARK_PYTHON", sys.executable)
    os.environ.setdefault("PYSPARK_DRIVER_PYTHON", sys.executable)
    import shutil
    import tempfile
    from pyspark.sql import SparkSession

    # Point the Spark SQL warehouse at a temp dir so the session does not
    # write spark-warehouse/ into the checkout (the test-litter guard fails on
    # leftover paths). newSession() inherits this SparkContext config.
    warehouse_dir = tempfile.mkdtemp(prefix="su_spark_warehouse_")
    spark = (
        SparkSession.builder
        .appName("siege_utilities_property_tests")
        .master("local[2]")
        .config("spark.sql.shuffle.partitions", "2")
        .config("spark.default.parallelism", "2")
        .config("spark.driver.memory", "1g")
        .config("spark.ui.showConsoleProgress", "false")
        .config("spark.sql.warehouse.dir", warehouse_dir)
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("ERROR")
    yield spark
    spark.stop()
    shutil.rmtree(warehouse_dir, ignore_errors=True)


@pytest.fixture
def mock_spark_session():
    """Mock Spark session for distributed computing tests."""
    mock_spark = Mock()
    mock_spark.sparkContext.setLogLevel = Mock()
    mock_spark.read.parquet = Mock(return_value=Mock())
    mock_spark.createDataFrame = Mock(return_value=Mock())
    mock_spark.sql = Mock(return_value=Mock())
    # Builder pattern for create_spark_session tests
    mock_spark.builder = Mock()
    mock_spark.builder.appName.return_value = mock_spark.builder
    mock_spark.builder.master.return_value = mock_spark.builder
    mock_spark.builder.config.return_value = mock_spark.builder
    mock_spark.builder.getOrCreate.return_value = mock_spark
    # Conf for Sedona settings
    mock_spark.conf = Mock()
    mock_spark.conf.set = Mock()
    return mock_spark


# ----------------------------------------------------------------
# Spatial connector fixtures shared by the #1414 / #1818 modules.
# Imports stay inside the fixtures so collecting unrelated tests never
# needs DuckDB, psycopg2 or GeoPandas.
# ----------------------------------------------------------------


@pytest.fixture
def duck_connector():
    """An in-memory DuckDBConnector, closed at teardown."""
    duckdb = pytest.importorskip("duckdb")
    from siege_utilities.geo.spatial_transformations import DuckDBConnector

    connector = DuckDBConnector.__new__(DuckDBConnector)
    connector.connection = duckdb.connect(":memory:")
    yield connector
    connector.close()


@pytest.fixture
def postgis_pair():
    """Connector, autocommit observer and a fresh table in a disposable database.

    Skips unless ``SIEGE_TEST_POSTGIS_DSN`` (or ``SIEGE_UTILITIES_TEST_PG_DSN``)
    names a disposable PostGIS database. Yields ``(connector, observer, table)``
    where *table* is a schema-qualified ``places (id INTEGER, geometry geometry)``
    table; the schema is dropped at teardown.
    """
    from uuid import uuid4

    psycopg2 = pytest.importorskip("psycopg2")
    dsn = os.environ.get("SIEGE_TEST_POSTGIS_DSN") or os.environ.get("SIEGE_UTILITIES_TEST_PG_DSN")
    if not dsn:
        pytest.skip("Set SIEGE_TEST_POSTGIS_DSN to a disposable PostGIS database")
    from siege_utilities.geo.spatial_transformations import PostGISConnector

    observer = psycopg2.connect(dsn, connect_timeout=30)
    observer.autocommit = True
    connector = PostGISConnector(dsn)
    schema = "review_1818_" + uuid4().hex
    with observer.cursor() as cursor:
        cursor.execute(f'CREATE SCHEMA "{schema}"')
        cursor.execute(f'CREATE TABLE "{schema}".places (id INTEGER, geometry geometry)')
    try:
        yield connector, observer, f'"{schema}".places'
    finally:
        connector.close()
        with observer.cursor() as cursor:
            cursor.execute(f'DROP SCHEMA "{schema}" CASCADE')
        observer.close()


@pytest.fixture
def volatile_insert(postgis_pair):
    """A volatile SELECT that inserts a row as a side effect.

    Yields ``(connector, observer, table, query)``.
    """
    connector, observer, table = postgis_pair
    function = table.rsplit(".", 1)[0] + ".record_point"
    with observer.cursor() as cursor:
        cursor.execute(
            f"CREATE FUNCTION {function}() RETURNS geometry LANGUAGE plpgsql VOLATILE AS $$ "
            f"BEGIN INSERT INTO {table} VALUES (8, ST_SetSRID(ST_Point(3,4),4326)); "
            "RETURN ST_SetSRID(ST_Point(3,4),4326); END $$"
        )
    return connector, observer, table, f"SELECT 8 AS id, {function}() AS geometry"


# --- siege_utilities logger-state isolation (#2055) --------------------------
# A test that leaves the shared ``siege_utilities`` logger mutated — its level,
# its handler set, or the LoggerManager default name — silences later library
# log records under the suite's CRITICAL root, so no-echo / no-secret
# assertions in OTHER tests pass with zero records (#2055). This autouse fixture
# snapshots that state before each test and RESTORES it afterwards, so every
# test runs against a clean logger regardless of order — structurally
# eliminating the cross-test contamination rather than only detecting it.
# Restored mutations are recorded and printed in the terminal summary
# (non-failing) so leaking tests stay visible for future cleanup.
#
# The LoggerManager is read lazily from ``sys.modules`` so this file never
# imports siege_utilities at collection time (see the pytest_configure note).
import contextlib as _guard_contextlib
import logging as _guard_logging

_LOGGER_ISOLATION_LEAKS = []


def _siege_logger_snapshot():
    manager = sys.modules.get("siege_utilities.core.logging")
    default_name = getattr(
        getattr(manager, "_logger_manager", None), "_default_name", "siege_utilities")
    logger = _guard_logging.getLogger("siege_utilities")
    return logger.level, tuple(logger.handlers), default_name


def _restore_siege_logger(snapshot):
    level, handlers, default_name = snapshot
    logger = _guard_logging.getLogger("siege_utilities")
    logger.setLevel(level)
    logger.handlers[:] = list(handlers)
    manager = sys.modules.get("siege_utilities.core.logging")
    if getattr(manager, "_logger_manager", None) is not None:
        manager._logger_manager._default_name = default_name


@_guard_contextlib.contextmanager
def _siege_logger_isolation():
    """Restore the siege_utilities logger (level, handlers, default name) on exit."""
    before = _siege_logger_snapshot()
    try:
        yield
    finally:
        if _siege_logger_snapshot() != before:
            _restore_siege_logger(before)


@pytest.fixture
def siege_logger_isolation():
    """Expose the isolation context manager the autouse guard uses (for its selftest)."""
    return _siege_logger_isolation


@pytest.fixture(autouse=True)
def _guard_siege_logger_state(request):
    before = _siege_logger_snapshot()
    yield
    after = _siege_logger_snapshot()
    if after != before:
        _LOGGER_ISOLATION_LEAKS.append((
            request.node.nodeid,
            (before[0], len(before[1]), before[2]),
            (after[0], len(after[1]), after[2]),
        ))
        _restore_siege_logger(before)


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    if _LOGGER_ISOLATION_LEAKS:
        terminalreporter.write_line(
            "[siege-logger-isolation] restored the siege_utilities logger after "
            f"{len(_LOGGER_ISOLATION_LEAKS)} test(s) that left it mutated "
            "(level, handlers, name) — visible for future cleanup (#2055):")
        for nodeid, before_summary, after_summary in _LOGGER_ISOLATION_LEAKS:
            terminalreporter.write_line(
                f"  {nodeid}: {before_summary} -> {after_summary}")
