"""
Simple database configuration management for siege_utilities.
Handles database connection settings for Spark and other uses.
"""

import ipaddress
import json
import os
import pathlib
import logging
import re
from typing import Dict, Any
from urllib.parse import quote

from siege_utilities.files.secure_write import secure_write_text

__all__ = [
    'create_database_config',
    'create_spark_session_with_databases',
    'get_spark_database_options',
    'list_database_configs',
    'load_database_config',
    'save_database_config',
    'test_database_connection',
]

logger = logging.getLogger(__name__)

# Import logging functions from core logging module
try:
    from siege_utilities.core.logging import log_info, log_warning, log_error, log_debug
except ImportError:
    # Fallback if core logging not available yet
    def log_info(message): logger.info(message)
    def log_warning(message): logger.warning(message)
    def log_error(message): logger.error(message)
    def log_debug(message): logger.debug(message)


_ENV_VAR_RE = re.compile(r'^\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?$')


def _resolve_env_var(value: str) -> str:
    """Resolve ``$VAR`` or ``${VAR}`` references from the environment."""
    m = _ENV_VAR_RE.match(value)
    if m:
        env_name = m.group(1)
        resolved = os.environ.get(env_name)
        if resolved is None:
            raise EnvironmentError(
                f"Environment variable {env_name!r} is not set"
            )
        return resolved
    return value


def _is_env_ref(value: str) -> bool:
    """Return True if *value* is an env-var reference like ``$VAR`` or ``${VAR}``."""
    return bool(_ENV_VAR_RE.match(value))


_HOSTNAME_RE = re.compile(r'^[A-Za-z0-9._-]+$')


def _validate_host(host: Any) -> str:
    """Return a JDBC-safe host, validating instead of percent-encoding it.

    A host is an authority, not a path segment, so percent-encoding it (the old
    ``quote_plus``) both mangled IPv6 literals and still let characters like
    ``/ ? # @ & ; :`` smuggle extra URL components into the JDBC URL (for
    example a ``?socketFactory=...`` that overrides this config's TLS). Accept a
    hostname/IPv4 (``[A-Za-z0-9._-]``), a bracketed IPv6 literal (returned
    verbatim), or a bare IPv6 literal (returned bracketed); raise ``ValueError``
    for anything else. IPv6 zone IDs are not supported.
    """
    h = str(host)
    if _HOSTNAME_RE.fullmatch(h):
        return h
    literal = h[1:-1] if h.startswith('[') and h.endswith(']') else h
    if ':' in literal and '%' not in literal:
        try:
            ipaddress.IPv6Address(literal)
        except ipaddress.AddressValueError:
            raise ValueError("Invalid IPv6 host literal") from None
        return f'[{literal}]'
    raise ValueError(
        "Invalid database host: expected a hostname, IPv4 address, or "
        "(optionally bracketed) IPv6 literal with no URL-structural characters"
    )


def _validate_port(port: Any) -> int:
    """Return a JDBC-safe integer port in the range 1-65535."""
    error = "Invalid database port: expected an integer or 1 to 5 digits in range 1-65535"
    if isinstance(port, bool) or not isinstance(port, (int, str)):
        raise ValueError(error)
    if isinstance(port, str) and re.fullmatch(r'[0-9]{1,5}', port) is None:
        raise ValueError(error)
    validated = int(port)
    if not 1 <= validated <= 65535:
        raise ValueError(error)
    return validated


def create_database_config(name: str, connection_type: str, host: str, port: int,
                           database: str, username: str, password: str, **kwargs) -> Dict[str, Any]:
    """
    Create a database connection configuration.

    Args:
        name: Friendly name for the connection
        connection_type: Database type (postgres, mysql, oracle, etc.)
        host: Database host
        port: Database port in range 1-65535. Annotated ``int`` to keep the
            4.x public signature; a string of 1 to 5 ASCII digits (as read
            from config files) is also accepted at runtime. Anything else
            raises ``ValueError``.
        database: Database name
        username: Username
        password: Password
        **kwargs: Additional connection parameters

    Returns:
        Database configuration dictionary

    Example:
        >>> import siege_utilities  # doctest: +SKIP
        >>> db_config = siege_utilities.create_database_config(  # doctest: +SKIP
        ...     "analytics_db",
        ...     "postgres",
        ...     "localhost",
        ...     5432,
        ...     "analytics",
        ...     "user",
        ...     "password"
        ... )
    """

    # Hosts are authorities, not path segments: validate (never encode) so an
    # IPv6 literal stays usable and URL-structural characters cannot inject
    # extra JDBC URL components. Only the database path segment is encoded.
    safe_host = _validate_host(host)
    safe_port = _validate_port(port)
    safe_db = quote(str(database), safe='')

    jdbc_urls = {
        'postgres': f"jdbc:postgresql://{safe_host}:{safe_port}/{safe_db}",
        'mysql': f"jdbc:mysql://{safe_host}:{safe_port}/{safe_db}",
        'oracle': f"jdbc:oracle:thin:@{safe_host}:{safe_port}:{safe_db}",
        'sqlserver': f"jdbc:sqlserver://{safe_host}:{safe_port};databaseName={safe_db}"
    }

    jdbc_drivers = {
        'postgres': 'org.postgresql.Driver',
        'mysql': 'com.mysql.cj.jdbc.Driver',
        'oracle': 'oracle.jdbc.driver.OracleDriver',
        'sqlserver': 'com.microsoft.sqlserver.jdbc.SQLServerDriver'
    }

    config = {
        'name': name,
        'connection_type': connection_type,
        'host': host,
        'port': port,
        'database': database,
        'username': username,
        'password': password,  # Note: In production, this should be encrypted
        'jdbc_url': jdbc_urls.get(connection_type.lower(), f"jdbc:{connection_type}://{safe_host}:{safe_port}/{safe_db}"),
        'jdbc_driver': jdbc_drivers.get(connection_type.lower(), f"com.{connection_type}.jdbc.Driver"),
        'connection_params': {
            'ssl_mode': kwargs.get('ssl_mode'),
            'timeout': kwargs.get('timeout', 30),
            'pool_size': kwargs.get('pool_size', 5)
        },
        'spark_options': {
            'fetchsize': kwargs.get('fetchsize', '1000'),
            'batchsize': kwargs.get('batchsize', '10000')
        }
    }

    # Add any additional custom parameters
    for key, value in kwargs.items():
        if key not in ['ssl_mode', 'timeout', 'pool_size', 'fetchsize', 'batchsize']:
            config['connection_params'][key] = value

    log_info(f"Created database config: {name} ({connection_type})")
    return config


def save_database_config(config: Dict[str, Any], config_directory: str = "config") -> str:
    """
    Save database configuration to a private JSON file.

    The legacy default is CWD-relative config/. On shared hosts pass a private
    per-user config_directory; custom connection parameters can contain secrets.
    Plaintext passwords become ``${DB_<NORMALIZED_NAME>_PASSWORD}`` references.
    Non-ASCII-identifier characters in the name become underscores, and the
    chosen environment variable is logged. Names can normalize to the same
    variable; supply an explicit ``${VAR}`` reference to distinguish them.

    Args:
        config: Database configuration dictionary
        config_directory: Directory to save config files

    Returns:
        Path to saved config file

    Example:
        >>> db_config = create_database_config("my_db", "postgres", "localhost", 5432, "testdb", "user", "pass")  # doctest: +SKIP
        >>> file_path = siege_utilities.save_database_config(db_config)  # doctest: +SKIP
    """

    config_dir = pathlib.Path(config_directory)

    db_name = config['name']
    if not db_name or '/' in db_name or '\\' in db_name or '..' in db_name:
        raise ValueError(f"Invalid database name for filename: {db_name!r}")
    config_file = config_dir / f"database_{db_name}.json"

    safe_config = dict(config)
    password = safe_config.get('password', '')
    if password and not _is_env_ref(str(password)):
        env_name = f"DB_{re.sub(r'[^A-Za-z0-9_]', '_', db_name).upper()}_PASSWORD"
        # Two distinct config names can normalize to the same password variable
        # (e.g. "analytics-db" and "analytics_db" both -> DB_ANALYTICS_DB_PASSWORD).
        # Saving one whose variable collides with an already-saved config would
        # make them silently share a single secret, so refuse it (#2018 item 2).
        if config_dir.is_dir():
            for existing in sorted(config_dir.glob("database_*.json")):
                try:
                    other = json.loads(existing.read_text(encoding='utf-8'))
                except (OSError, ValueError):
                    continue
                other_name = other.get('name')
                if not other_name or other_name == db_name:
                    continue
                other_env = (
                    f"DB_{re.sub(r'[^A-Za-z0-9_]', '_', str(other_name)).upper()}_PASSWORD"
                )
                if other_env == env_name:
                    raise ValueError(
                        f"Config name {db_name!r} maps to password variable "
                        f"{env_name}, which already backs config {other_name!r}; "
                        "the two would share one secret. Rename one, or supply an "
                        "explicit ${VAR} reference to distinguish them."
                    )
        log_warning(
            f"Plaintext password replaced with env var reference ${{{env_name}}}. "
            f"Set this variable in your environment before loading the config."
        )
        safe_config['password'] = f"${{{env_name}}}"

    secure_write_text(config_file, json.dumps(safe_config, indent=2))

    log_info(f"Saved database config to: {config_file}")
    return str(config_file)


def load_database_config(db_name: str, config_directory: str = "config") -> Dict[str, Any]:
    """
    Load database configuration from JSON file.

    Args:
        db_name: Database configuration name to load
        config_directory: Directory containing config files

    Returns:
        Database configuration dictionary.

    Raises:
        FileNotFoundError: If the database config file does not exist.
        json.JSONDecodeError: If the file contains invalid JSON.
        OSError: If the file cannot be read or a referenced env var is unset.
        ValueError: If a password uses an invalid ``${...}`` env-var reference.

    Example:
        >>> db_config = siege_utilities.load_database_config("analytics_db")  # doctest: +SKIP
        >>> print(f"Database: {db_config['database']}")  # doctest: +SKIP
    """

    config_file = pathlib.Path(config_directory) / f"database_{db_name}.json"

    if not config_file.exists():
        raise FileNotFoundError(f"Database config not found: {config_file}")

    with open(config_file, 'r', encoding='utf-8') as f:
        config = json.load(f)

    for key in ('username', 'password'):
        val = config.get(key, '')
        if isinstance(val, str) and _is_env_ref(val):
            if key == 'password' and not val.startswith('${'):
                # An UNBRACED reference like `$ecretX` is indistinguishable from a
                # literal password a user typed. _resolve_env_var names the missing
                # variable, which here equals the password-shaped value, so an
                # unset one would leak it. Suppress the name; braced `${VAR}` refs
                # (the managed convention) still name the variable below so an
                # operator can set it (#2018 item 3).
                try:
                    config[key] = _resolve_env_var(val)
                except EnvironmentError:
                    raise ValueError(
                        f"Password for config {db_name!r} is an unset "
                        "environment-variable reference; set the variable, or use "
                        "an explicit ${VAR} reference (the value is not echoed)."
                    ) from None
            else:
                config[key] = _resolve_env_var(val)
        elif key == 'password' and isinstance(val, str) and val.startswith('${') and val.endswith('}'):
            # Do not echo the rejected value: a hand-written legacy file may put
            # a plaintext secret in a ${...}-shaped password, and the exception
            # text must not leak it.
            raise ValueError(
                f"Invalid password environment variable reference in config "
                f"{db_name!r}; use a variable name containing only ASCII letters, "
                "digits and underscores, starting with a letter or underscore"
            )

    log_info(f"Loaded database config: {db_name}")
    return config


def get_spark_database_options(db_name: str, config_directory: str = "config") -> Dict[str, str]:
    """
    Get Spark-compatible options for database connection.

    Non-None connection parameters are forwarded as string-valued JDBC options.
    For PostgreSQL, ``ssl_mode`` is mapped to the driver's ``sslmode`` property,
    and any spelling of either alias (for example ``SSLMODE`` or ``sslMode``),
    in connection parameters or in ``spark_options``, is treated as the same TLS
    request and reaches the driver as ``sslmode``. The same TLS mode in both
    sections is one request; differing TLS modes raise. Other connection
    parameters take precedence over duplicate ``spark_options``.
    Every spelling of ``url``, ``driver``, ``user`` and ``password`` in
    ``spark_options`` or connection parameters is replaced by the configured
    value.

    Args:
        db_name: Database configuration name
        config_directory: Directory containing config files

    Returns:
        Dictionary of Spark options.

    Raises:
        FileNotFoundError: If the database config does not exist.
        KeyError: If the config is missing required keys.
        ValueError: If TLS parameters conflict, ssl_mode is unsupported, or two
            option keys differ only by case.

    Example:
        >>> spark_options = siege_utilities.get_spark_database_options("analytics_db")  # doctest: +SKIP
        >>> df = spark.read.format("jdbc").options(**spark_options).option("dbtable", "users").load()  # doctest: +SKIP
    """

    config = load_database_config(db_name, config_directory)

    required_keys = ('jdbc_url', 'jdbc_driver', 'username', 'password')
    missing = [k for k in required_keys if k not in config]
    if missing:
        raise KeyError(
            f"Database config {db_name!r} missing required keys: {missing}"
        )

    raw_spark_options = dict(config.get('spark_options') or {})

    is_postgres = (config.get('connection_type') or '').lower() == 'postgres'
    connection_params = config.get('connection_params') or {}
    # Spark matches option keys case-insensitively (the last one wins) but hands
    # the surviving key to the driver in its own case, and pgjdbc only reads the
    # exact lower-case `sslmode`. Any spelling of the TLS alias is therefore the
    # same request for PostgreSQL.
    tls_aliases = ('ssl_mode', 'sslmode')

    def _is_tls_alias(option_name: str) -> bool:
        return option_name == 'ssl_mode' or (is_postgres and option_name.lower() in tls_aliases)

    def _is_postgres_tls_alias(option_name: str) -> bool:
        return is_postgres and option_name.lower() in tls_aliases

    # The stored spark_options section is one more place a TLS mode can be
    # written, so its PostgreSQL aliases join the same conflict check and reach
    # the driver as `sslmode`; a weaker value in one section must not replace a
    # stricter value in the other without an error.
    requested_tls = {
        str(value) for key, value in connection_params.items()
        if value is not None and _is_tls_alias(key)
    } | {
        str(value) for key, value in raw_spark_options.items()
        if value is not None and _is_postgres_tls_alias(key)
    }
    if len(requested_tls) > 1:
        raise ValueError("Conflicting ssl_mode and sslmode connection parameters")
    spark_options: Dict[str, str] = {}
    for key, value in raw_spark_options.items():
        if not _is_postgres_tls_alias(key):
            spark_options[key] = value
        elif value is not None:
            spark_options['sslmode'] = str(value).lower() if isinstance(value, bool) else str(value)
        else:
            # A null alias carries no request, so it must not erase a mode
            # already read from another spelling earlier in the section.
            spark_options.setdefault(key, value)
    # timeout/pool_size are create_database_config defaults kept as config
    # metadata, but none of the supported JDBC drivers (PostgreSQL, MySQL,
    # mssql-jdbc, Oracle thin) define options by those names, so forwarding them
    # as JDBC options is inert and misleading. Drop them; a driver-specific
    # timeout belongs in spark_options under the driver's own option name
    # (#2018 item 1).
    _NON_JDBC_PARAMS = {"timeout", "pool_size"}
    for key, value in connection_params.items():
        if value is None:
            continue
        if key in _NON_JDBC_PARAMS:
            continue
        if _is_tls_alias(key):
            if not is_postgres:
                # Forwarding the literal key `ssl_mode` is silently ignored by
                # Connector/J (`sslMode`), mssql-jdbc (`encrypt`) and the Oracle
                # thin driver, which would leave the requested TLS mode
                # ineffective. Fail closed rather than mis-map a security
                # setting; set the driver's own option in spark_options instead.
                raise ValueError(
                    f"ssl_mode is not supported for connection_type "
                    f"{config.get('connection_type')!r}; set the driver's own "
                    f"TLS option in the config's spark_options instead of ssl_mode"
                )
            option_key = 'sslmode'
        else:
            option_key = key
        spark_options[option_key] = str(value).lower() if isinstance(value, bool) else str(value)

    # Core connection keys are authoritative and set LAST, so neither
    # spark_options nor connection_params can shadow url/driver/user/password
    # (a param named e.g. `url` must not redirect the connection). Spark folds
    # option-key case, so `URL` or `Driver` would replace the keys set below:
    # drop every spelling of a core key, and refuse two keys that differ only
    # by case because Spark would silently keep just one of them.
    core_keys = ('url', 'driver', 'user', 'password')
    for key in [k for k in spark_options if k.lower() in core_keys]:
        del spark_options[key]
    folded: Dict[str, str] = {}
    for key in spark_options:
        other = folded.setdefault(key.lower(), key)
        if other != key:
            raise ValueError(
                f"Option keys {other!r} and {key!r} differ only by case; "
                "Spark would keep one and drop the other"
            )
    spark_options['url'] = config['jdbc_url']
    spark_options['driver'] = config['jdbc_driver']
    spark_options['user'] = config['username']
    spark_options['password'] = config['password']

    log_info(f"Retrieved Spark options for database: {db_name}")
    return spark_options


def test_database_connection(db_name: str, config_directory: str = "config") -> bool:
    """
    Test database connection (basic connectivity check).

    Args:
        db_name: Database configuration name
        config_directory: Directory containing config files

    Returns:
        True if connection successful, False otherwise

    Example:
        >>> if siege_utilities.test_database_connection("analytics_db"):  # doctest: +SKIP
        ...     print("Database connection successful!")
    """

    config = load_database_config(db_name, config_directory)

    try:
        from sqlalchemy import create_engine, text
        from sqlalchemy.engine import URL
        from sqlalchemy.exc import SQLAlchemyError
    except ImportError:
        log_warning("SQLAlchemy not available for connection testing")
        log_info("Install with: pip install sqlalchemy")
        return False

    drivernames = {'postgres': 'postgresql', 'mysql': 'mysql+pymysql'}
    try:
        connection_type = config['connection_type'].lower()
        drivername = drivernames.get(connection_type)
        if drivername is None:
            log_warning(f"Connection test not implemented for {connection_type}")
            return False

        # URL.create encodes each credential exactly once (#1470).
        host = str(config['host'])
        if host.startswith('[') and host.endswith(']'):
            host = host[1:-1]
        url = URL.create(
            drivername,
            username=str(config['username']),
            password=str(config['password']),
            host=host,
            port=int(config['port']),
            database=str(config['database']),
        )
        engine = create_engine(url)
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1")).fetchone()
        finally:
            engine.dispose()

        log_info(f"Database connection test successful: {db_name}")
        return True

    except ImportError as e:
        # create_engine imports the dialect's driver (e.g. psycopg2, pymysql).
        log_warning(f"Database driver not available for {db_name}: {e}")
        return False
    except SQLAlchemyError as e:
        log_error(f"Database connection test failed for {db_name}: {e}")
        return False
    except (OSError, KeyError, TypeError, ValueError) as e:
        log_error(f"Database connection test failed for {db_name}: {e}")
        return False


def list_database_configs(config_directory: str = "config") -> list:
    """
    List all available database configurations.

    Args:
        config_directory: Directory containing config files

    Returns:
        List of dictionaries with database info

    Example:
        >>> databases = siege_utilities.list_database_configs()  # doctest: +SKIP
        >>> for db in databases:  # doctest: +SKIP
        ...     print(f"{db['name']}: {db['connection_type']}")
    """

    config_dir = pathlib.Path(config_directory)

    if not config_dir.exists():
        log_warning("Config directory does not exist")
        return []

    databases = []

    for config_file in config_dir.glob("database_*.json"):
        try:
            with open(config_file, 'r', encoding='utf-8') as f:
                config = json.load(f)

            databases.append({
                'name': config['name'],
                'connection_type': config['connection_type'],
                'host': config['host'],
                'database': config['database'],
                'config_file': str(config_file)
            })

        except (OSError, json.JSONDecodeError, KeyError) as e:
            log_error(f"Error reading database config {config_file}: {e}")

    log_info(f"Found {len(databases)} database configurations")
    return databases


# Security version floors (#1483/#2035). pgjdbc 42.7.15 is the documented patched
# version for the 2026-11-23 advisory batch. The low-severity GHSA-hcjv-f5jh-r55v
# affects pgjdbc <= 42.7.14, so this >= 42.7.15 pin is already past the affected
# range (re-checked 2026-12-25, #2035 item 4: cve.now names 42.7.15 as the fix,
# while the GitHub advisory still lists no explicit patched version — the sources
# conflict and it is low severity; either way the >= 42.7.15 floor below clears
# the affected range, and there is no higher pgjdbc version to bump to). The
# mysql-connector-j 26.10.0 floor is listed as the fix for CVE-2026-101768
# (affected <=26.7.0) by third-party advisory trackers; see
# docs/testing/self-review-1483.md for the citation and provenance caveat.
_DEFAULT_JDBC_PACKAGES = {
    'postgres': 'org.postgresql:postgresql:42.7.15',
    'mysql': 'com.mysql:mysql-connector-j:26.10.0',
    'oracle': 'com.oracle.database.jdbc:ojdbc8:23.26.3.0.0',
}


def create_spark_session_with_databases(app_name: str = "SiegeAnalytics",
                                        database_names: list = None,
                                        config_directory: str = "config"):
    """
    Create Spark session configured for database access.

    Args:
        app_name: Spark application name
        database_names: List of database config names to prepare drivers for.
            None or an empty list adds no JDBC packages by default.
        config_directory: Directory containing config files

    Settings:
        ``conf.settings.SPARK_JDBC_PACKAGES`` replaces the complete package
        list when set to a list of Maven coordinates or a comma-separated
        string (also supported via ``SIEGE_SPARK_JDBC_PACKAGES``). An empty
        list or string disables package loading; None selects drivers from
        ``database_names`` using ``_DEFAULT_JDBC_PACKAGES``. An override skips
        database config loading and applies even without database names.
        Choose override versions compatible with your JVM and database.
        The default MySQL driver requires MySQL Server 8.4 or later; the
        Oracle 23.x driver supports Oracle Database 19c or later and retains
        the Java 8-compatible ``ojdbc8`` artifact.

    Returns:
        Configured Spark session

    Raises:
        ImportError: If PySpark is not available.
        ValueError: If a database config declares a ``connection_type`` for which
            no JDBC driver is registered. Supported types: ``postgres``, ``mysql``,
            ``oracle``. The error names the offending type so callers can either
            add a supported config or supply ``SPARK_JDBC_PACKAGES``.

    Example:
        >>> spark = siege_utilities.create_spark_session_with_databases(  # doctest: +SKIP
        ...     "Analytics App",
        ...     ["analytics_db", "staging_db"]
        ... )
        >>> from siege_utilities.conf import settings  # doctest: +SKIP
        >>> with settings.override(SPARK_JDBC_PACKAGES=[  # doctest: +SKIP
        ...     "org.postgresql:postgresql:42.7.15"
        ... ]):
        ...     spark = siege_utilities.create_spark_session_with_databases("Custom drivers")
    """

    try:
        from pyspark.sql import SparkSession
    except ImportError as e:
        raise ImportError(
            "PySpark is required for create_spark_session_with_databases. "
            "Install with: pip install pyspark"
        ) from e

    from siege_utilities.conf import settings

    builder = SparkSession.builder.appName(app_name)

    packages = []
    supported_connection_types = tuple(_DEFAULT_JDBC_PACKAGES)
    jdbc_packages = getattr(settings, 'SPARK_JDBC_PACKAGES', None)

    if jdbc_packages is not None:
        if isinstance(jdbc_packages, str):
            packages = [package.strip() for package in jdbc_packages.split(',') if package.strip()]
        else:
            packages = list(jdbc_packages)
    elif database_names:
        for db_name in database_names:
            config = load_database_config(db_name, config_directory)
            if 'connection_type' not in config:
                raise ValueError(
                    f"Database config {db_name!r} missing 'connection_type' key"
                )
            connection_type = config['connection_type'].lower()

            if connection_type in _DEFAULT_JDBC_PACKAGES:
                packages.append(_DEFAULT_JDBC_PACKAGES[connection_type])
            else:
                raise ValueError(
                    f"Unsupported connection_type {connection_type!r} for "
                    f"database {db_name!r}. Supported types: "
                    f"{', '.join(supported_connection_types)}. "
                    f"Previously this case silently loaded the PostgreSQL "
                    f"JDBC driver, which produced misleading connection "
                    f"errors at runtime."
                )

    if packages:
        builder = builder.config("spark.jars.packages", ",".join(packages))

    # Add some basic optimizations
    builder = builder.config("spark.sql.adaptive.enabled", "true")
    builder = builder.config("spark.sql.adaptive.coalescePartitions.enabled", "true")

    spark = builder.getOrCreate()
    log_info(f"Created Spark session: {app_name}")

    return spark
