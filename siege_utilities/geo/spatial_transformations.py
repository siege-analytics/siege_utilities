"""
Spatial data transformation utilities for siege_utilities.
Provides format conversion and transformation capabilities using the core geospatial stack.
DuckDB support is included but optional for enhanced performance on large datasets.
"""

import json
import logging
import re
from pathlib import Path

try:
    import geopandas as gpd
    from pyproj.exceptions import CRSError as _CRSError
    from shapely.errors import ShapelyError as _ShapelyError
    _GEOPANDAS_AVAILABLE = True
except ImportError:
    gpd = None
    _ShapelyError = ValueError
    _CRSError = ValueError
    _GEOPANDAS_AVAILABLE = False
from typing import Iterator, Optional, Union

# Import existing library functions
from ..config.user_config import get_user_config
from ..conf import settings
from ..core._http import redact_secrets
from ..core._redaction import _RedactionFunnel

# Get logger for this module
log = logging.getLogger(__name__)

# Type aliases
FilePath = Union[str, Path]
GeoDataFrame = gpd.GeoDataFrame if _GEOPANDAS_AVAILABLE else None


# 9.0 (#2594): join the SiegeError hierarchy so `except SiegeError` catches geo failures.
from siege_utilities.exceptions import SiegeSpatialError  # noqa: E402


class SpatialQueryError(SiegeSpatialError, RuntimeError):
    """Raised when a spatial SQL query fails.

    Use the ``__cause__`` attribute (set via ``raise ... from e``) to
    inspect the underlying database exception.
    """


# SQL lexer fragments shared by the standard and backslash-aware lexers.
# PostgreSQL treats every byte >= 0x80 as an identifier character, so any
# non-ASCII code point -- including astral ones beyond U+FFFF -- continues an
# unquoted word or dollar-quote tag (F2). These are real characters in a plain
# string, not regex escape text, so the range covers U+0080..U+10FFFF.
_SQL_NON_ASCII = "\u0080-\U0010ffff"
_SQL_WORD_START = "A-Za-z_" + _SQL_NON_ASCII
_SQL_TAG_CHAR = "A-Za-z_0-9" + _SQL_NON_ASCII
_SQL_WORD_CHAR = "A-Za-z_0-9$" + _SQL_NON_ASCII
_SQL_E_STRING = r"[eE]'(?:[^'\\]|\\.|'')*'"
# F1: with standard_conforming_strings off, PostgreSQL honours backslash escapes
# inside a plain '...' string, so a \' can hide a statement boundary.
_SQL_PLAIN_STRING = r"'(?:[^']|'')*'"
_SQL_PLAIN_STRING_BACKSLASH = r"'(?:[^'\\]|\\.|'')*'"


def _sql_token_pattern(plain_string: str) -> re.Pattern[str]:
    """Build the SQL lexer; the two variants differ only in plain-string escapes."""
    return re.compile(
        r"(?P<space>\s+|--[^\n\r]*(?:\r\n|[\n\r]|$))|(?P<comment>/\*)|"
        f"(?P<string>{_SQL_E_STRING}|{plain_string})|"
        r'(?P<identifier>"(?:[^"]|"")*")|'
        f"(?P<dollar>\\$(?:[{_SQL_WORD_START}][{_SQL_TAG_CHAR}]*)?\\$)|"
        f"(?P<word>[{_SQL_WORD_START}][{_SQL_WORD_CHAR}]*)|(?P<symbol>.)",
        re.DOTALL,
    )


_SQL_TOKEN = _sql_token_pattern(_SQL_PLAIN_STRING)
_SQL_TOKEN_BACKSLASH = _sql_token_pattern(_SQL_PLAIN_STRING_BACKSLASH)


def _sql_tokens(query: str, backslash_escapes: bool = False) -> Iterator[tuple[str, str]]:
    """Yield actual lexemes, excluding whitespace and nested SQL comments.

    With *backslash_escapes* (PostgreSQL standard_conforming_strings off), a
    backslash inside a plain string is an escape, matching the server's lexer.
    """
    token_re = _SQL_TOKEN_BACKSLASH if backslash_escapes else _SQL_TOKEN
    offset = 0
    while offset < len(query):
        match = token_re.match(query, offset)
        kind, value = match.lastgroup, match.group()
        offset = match.end()
        if kind == 'comment':
            depth = 1
            while depth and offset < len(query):
                delimiter = re.search(r'/\*|\*/', query[offset:])
                if delimiter is None:
                    offset = len(query)
                    break
                depth += 1 if delimiter.group() == '/*' else -1
                offset += delimiter.end()
        elif kind == 'dollar':
            end = query.find(value, offset)
            offset = len(query) if end < 0 else end + len(value)
            yield 'string', query[match.start():offset]
        elif kind != 'space':
            yield kind, value


SqlLexeme = tuple[str, str]


def _postgis_has_dml(query: str, backslash_escapes: bool = False) -> bool:
    """Flag write keywords at any depth outside literals."""
    keywords = {'INSERT', 'UPDATE', 'DELETE', 'MERGE', 'CREATE', 'DROP', 'ALTER',
                'TRUNCATE', 'COPY', 'CALL', 'DO', 'GRANT', 'REVOKE'}
    return any(kind == 'word' and value.upper() in keywords
               for kind, value in _sql_tokens(query, backslash_escapes))


def _leading_word(query: str, backslash_escapes: bool = False) -> Optional[str]:
    """Return the query's first word lexeme, upper-cased, or ``None``.

    Comments, whitespace and symbols such as a leading ``(`` are skipped, so
    ``-- note`` + newline + ``SELECT`` and ``(SELECT ...)`` both classify as
    ``SELECT``.
    """
    for kind, value in _sql_tokens(query, backslash_escapes):
        if kind == 'word':
            return value.upper()
    return None


# An EXPLAIN option ``ANALYZE`` disables execution only with an explicit false
# boolean; bare ``ANALYZE`` or ``ANALYZE true/on/1`` runs the plan.
_EXPLAIN_ANALYZE_OFF = {'FALSE', 'OFF', 'NO', '0'}


def _explain_executes(query: str, backslash_escapes: bool = False) -> bool:
    """Whether an ``EXPLAIN`` statement actually RUNS its target (#1855).

    ``EXPLAIN ANALYZE <stmt>`` and ``EXPLAIN (ANALYZE [true]) <stmt>`` execute the
    target -- including its writes -- so they can modify data; a plain
    ``EXPLAIN <stmt>`` (or ``EXPLAIN (ANALYZE false) <stmt>``) only plans it and
    is read-only, even when the target carries write keywords (for example
    ``EXPLAIN INSERT ...``). Returns ``False`` for any query whose first word is
    not ``EXPLAIN`` (not this classifier's concern).

    Only the EXPLAIN OPTIONS are inspected -- the parenthesised ``( ... )`` list
    or the legacy leading ``ANALYZE``/``VERBOSE`` words -- never the target
    statement, so a column or alias named ``analyze`` cannot make a plan look
    like an execution.
    """
    tokens = [(k, v) for k, v in _sql_tokens(query, backslash_escapes)
              if k in ('word', 'symbol')]
    if not tokens or tokens[0][0] != 'word' or tokens[0][1].upper() != 'EXPLAIN':
        return False
    rest = tokens[1:]
    if rest and rest[0] == ('symbol', '('):
        # Parenthesised option list: scan to the matching ')', looking for an
        # ANALYZE that is not explicitly turned off.
        depth = 0
        for index, (kind, value) in enumerate(rest):
            if kind == 'symbol' and value == '(':
                depth += 1
            elif kind == 'symbol' and value == ')':
                depth -= 1
                if depth == 0:
                    break
            elif kind == 'word' and value.upper() == 'ANALYZE':
                nxt = rest[index + 1] if index + 1 < len(rest) else None
                if not (nxt and nxt[0] == 'word' and nxt[1].upper() in _EXPLAIN_ANALYZE_OFF):
                    return True
        return False
    # Legacy bare options: leading ANALYZE/VERBOSE words before the target.
    for kind, value in rest:
        if kind != 'word':
            break
        word = value.upper()
        if word == 'ANALYZE':
            return True
        if word == 'VERBOSE':
            continue
        break  # reached the target statement keyword
    return False


# Leading keywords that make a standalone statement a transaction-control
# statement (#1818 R6). COMMIT/ROLLBACK cover their PREPARED variants; ROLLBACK
# also covers ROLLBACK TO [SAVEPOINT] name.
_TRANSACTION_CONTROL_HEADS = {
    'BEGIN', 'END', 'ABORT', 'SAVEPOINT', 'COMMIT', 'ROLLBACK', 'RELEASE',
}


def _sql_statement_list(
    query: str,
    backslash_escapes: bool = False,
    postgres_atomic: bool = False,
) -> list[list[SqlLexeme]]:
    """Split a SQL string into non-empty statements on top-level ``;``.

    Uses :func:`_sql_tokens` so a ``;`` inside a string literal, quoted
    identifier, dollar-quoted body or comment does not split a statement.
    *backslash_escapes* selects the PostgreSQL standard_conforming_strings-off
    lexer. Each element is the statement's list of ``(kind, value)`` lexemes.

    With *postgres_atomic* (PostgreSQL only), a SQL-standard function body
    ``BEGIN ATOMIC ... END`` stays inside its ``CREATE [OR REPLACE]
    FUNCTION``/``PROCEDURE`` statement: its inner ``;`` do not split, and an
    ``END`` closes an open ``CASE`` expression before it closes the body. A body
    opens only in such a statement, outside parentheses, on ``BEGIN``
    immediately followed by ``ATOMIC``. Elsewhere ``begin atomic`` can be an
    ordinary column and alias (``SELECT begin atomic FROM t``), and treating it
    as a body would hide a following ``COMMIT`` from the batch guard.
    """
    statements, current = [], []
    words = []  # upper-cased words of the current statement
    paren_depth = 0
    atomic_depth = 0  # open BEGIN ATOMIC bodies
    case_depth = 0  # open CASE expressions inside a body
    previous = None  # previous lexeme of the current statement
    for kind, value in _sql_tokens(query, backslash_escapes):
        if kind == 'symbol' and value == ';' and not atomic_depth:
            if current:
                statements.append(current)
            current, words, paren_depth, previous = [], [], 0, None
            continue
        current.append((kind, value))
        if postgres_atomic:
            if kind == 'symbol' and value in '()':
                paren_depth += 1 if value == '(' else -1
            elif kind == 'word':
                word = value.upper()
                words.append(word)
                if (word == 'ATOMIC' and previous == ('word', 'BEGIN')
                        and not paren_depth and not atomic_depth
                        and _is_create_routine(words)):
                    atomic_depth = 1
                elif atomic_depth and word == 'CASE':
                    case_depth += 1
                elif atomic_depth and word == 'END':
                    if case_depth:
                        case_depth -= 1
                    else:
                        atomic_depth = 0
        previous = (kind, value.upper() if kind == 'word' else value)
    if current:
        statements.append(current)
    return statements


def _is_create_routine(words: list[str]) -> bool:
    """True if a statement's words start ``CREATE [OR REPLACE] FUNCTION|PROCEDURE``."""
    head = words[1:2] if words[:1] == ['CREATE'] else []
    if words[:3] == ['CREATE', 'OR', 'REPLACE']:
        head = words[3:4]
    return head in (['FUNCTION'], ['PROCEDURE'])


def _requires_no_transaction_block(statements: list[list[SqlLexeme]]) -> bool:
    """True for one PostgreSQL statement that cannot run in a transaction block.

    Covers ``VACUUM``, ``ALTER SYSTEM``, ``CREATE``/``DROP DATABASE``,
    ``CREATE``/``DROP TABLESPACE``, ``REINDEX DATABASE``/``SYSTEM`` and the
    concurrent forms ``CREATE [UNIQUE] INDEX CONCURRENTLY``, ``DROP INDEX
    CONCURRENTLY`` and ``REINDEX ... CONCURRENTLY``. A multi-statement batch never
    qualifies.
    """
    if len(statements) != 1:
        return False
    words = [value.upper() for kind, value in statements[0] if kind == 'word']
    if not words:
        return False
    prefixes = (
        ('VACUUM',), ('ALTER', 'SYSTEM'),
        ('CREATE', 'DATABASE'), ('DROP', 'DATABASE'),
        ('CREATE', 'TABLESPACE'), ('DROP', 'TABLESPACE'),
        ('REINDEX', 'DATABASE'), ('REINDEX', 'SYSTEM'),
        ('DROP', 'INDEX', 'CONCURRENTLY'),
        ('CREATE', 'INDEX', 'CONCURRENTLY'),
        ('CREATE', 'UNIQUE', 'INDEX', 'CONCURRENTLY'),
    )
    if any(tuple(words[:len(prefix)]) == prefix for prefix in prefixes):
        return True
    if words[0] == 'REINDEX':
        # REINDEX [ ( options ) ] { INDEX | TABLE | SCHEMA } CONCURRENTLY name
        for position, word in enumerate(words[1:], start=1):
            if word in {'INDEX', 'TABLE', 'SCHEMA'}:
                return words[position + 1:position + 2] == ['CONCURRENTLY']
    return False


def _transaction_control_kind(tokens: list[SqlLexeme]) -> Optional[str]:
    """Classify a single statement's leading keywords as transaction control.

    Returns the control label (``BEGIN``, ``END``, ``ABORT``, ``SAVEPOINT``,
    ``COMMIT``, ``ROLLBACK``, ``RELEASE``, ``START TRANSACTION`` or
    ``PREPARE TRANSACTION``) or ``None``. ``PREPARE name AS ...`` is NOT
    transaction control -- only ``PREPARE TRANSACTION`` is; ``START`` counts
    only before ``TRANSACTION`` (#1818 R6).
    """
    words = [value.upper() for kind, value in tokens if kind == 'word']
    if not words:
        return None
    head = words[0]
    if head in _TRANSACTION_CONTROL_HEADS:
        return head
    if head == 'START' and len(words) > 1 and words[1] == 'TRANSACTION':
        return 'START TRANSACTION'
    if head == 'PREPARE' and len(words) > 1 and words[1] == 'TRANSACTION':
        return 'PREPARE TRANSACTION'
    return None


def _is_standalone_recovery(
    statements: list[list[SqlLexeme]], controls: list[Optional[str]],
) -> bool:
    """True if the input is a single standalone recovery statement (#1818 R5).

    Recovery accepted in a failed (INERROR) transaction is a precisely
    recognized ``ROLLBACK``, ``ROLLBACK TO [SAVEPOINT] name`` or ``ABORT``.
    ``ROLLBACK PREPARED`` is two-phase control, not caller recovery.
    """
    if len(statements) != 1 or controls[0] is None:
        return False
    words = [value.upper() for kind, value in statements[0] if kind == 'word']
    head = words[0]
    if head == 'ABORT':
        return True
    if head == 'ROLLBACK':
        return not (len(words) > 1 and words[1] == 'PREPARED')
    return False


def _validate_output_crs(crs: object) -> None:
    """Reject an invalid output CRS before executing anything (#1818 R4a).

    A bad ``crs=`` must raise with zero side effects in every mode, rather than
    being silently ignored (6.0.0's behavior on writes).
    """
    if crs is None:
        return
    try:
        from pyproj import CRS as _PyprojCRS
        _PyprojCRS.from_user_input(crs)
    except Exception as e:
        raise SpatialQueryError(f"Invalid output CRS {crs!r}: {redact_secrets(str(e))}") from e

# Try to import DuckDB (optional)
try:
    import duckdb
    DUCKDB_AVAILABLE = True
    _DuckDBError = duckdb.Error
    log.info("DuckDB available for enhanced spatial operations")
except ImportError:
    DUCKDB_AVAILABLE = False
    _DuckDBError = Exception
    log.info("DuckDB not available - using standard geospatial stack")

# Conditional import for psycopg2 error base class (optional dependency)
try:
    from psycopg2 import Error as _Psycopg2Error
except ImportError:
    _Psycopg2Error = Exception


class SpatialDataTransformer:
    """Transform spatial data between different formats and coordinate systems."""
    
    def __init__(self):
        """Initialize the spatial data transformer."""
        self.user_config = get_user_config()


        # Supported output formats (using core geospatial stack + optional DuckDB)
        self.supported_formats = {
            'output': ['shp', 'geojson', 'gpkg', 'kml', 'gml', 'wkt', 'wkb', 'postgis']
        }
        
        # Add DuckDB if available
        if DUCKDB_AVAILABLE:
            self.supported_formats['output'].append('duckdb')
    
    def convert_format(self, gdf: GeoDataFrame, output_format: str, **kwargs) -> None:
        """
        Convert GeoDataFrame to different format.

        Args:
            gdf: Input GeoDataFrame
            output_format: Desired output format
            **kwargs: Additional format-specific parameters

        Raises:
            ValueError: If output_format is unsupported
            ImportError: If required dependency is not available
            OSError: If file write fails
        """
        if output_format == 'shp':
            self._convert_to_shapefile(gdf, **kwargs)
        elif output_format == 'geojson':
            self._convert_to_geojson(gdf, **kwargs)
        elif output_format == 'gpkg':
            self._convert_to_geopackage(gdf, **kwargs)
        elif output_format == 'kml':
            self._convert_to_kml(gdf, **kwargs)
        elif output_format == 'gml':
            self._convert_to_gml(gdf, **kwargs)
        elif output_format == 'wkt':
            self._convert_to_wkt(gdf, **kwargs)
        elif output_format == 'wkb':
            self._convert_to_wkb(gdf, **kwargs)
        elif output_format == 'postgis':
            self._convert_to_postgis(gdf, **kwargs)
        elif output_format == 'duckdb':
            if not DUCKDB_AVAILABLE:
                raise ImportError("DuckDB not available. Install with: pip install duckdb")
            self._convert_to_duckdb(gdf, **kwargs)
        else:
            raise ValueError(f"Unsupported output format: {output_format}")
    
    def _convert_to_shapefile(self, gdf: GeoDataFrame, **kwargs) -> None:
        """Convert to ESRI Shapefile format."""
        output_path = kwargs.get('output_path', 'output.shp')
        from siege_utilities.files.operations import atomic_write_shapefile
        atomic_write_shapefile(gdf, output_path)
        log.info(f"Successfully converted to Shapefile: {output_path}")

    def _convert_to_geojson(self, gdf: GeoDataFrame, **kwargs) -> None:
        """Convert to GeoJSON format."""
        output_path = kwargs.get('output_path', 'output.geojson')
        from siege_utilities.files.operations import atomic_write_path
        with atomic_write_path(output_path) as tmp:
            gdf.to_file(str(tmp), driver='GeoJSON')
        log.info(f"Successfully converted to GeoJSON: {output_path}")

    def _convert_to_geopackage(self, gdf: GeoDataFrame, **kwargs) -> None:
        """Convert to GeoPackage format."""
        output_path = kwargs.get('output_path', 'output.gpkg')
        from siege_utilities.files.operations import atomic_write_path
        with atomic_write_path(output_path) as tmp:
            gdf.to_file(str(tmp), driver='GPKG')
        log.info(f"Successfully converted to GeoPackage: {output_path}")

    def _convert_to_kml(self, gdf: GeoDataFrame, **kwargs) -> None:
        """Convert to KML format."""
        output_path = kwargs.get('output_path', 'output.kml')
        from siege_utilities.files.operations import atomic_write_path
        with atomic_write_path(output_path) as tmp:
            gdf.to_file(str(tmp), driver='KML')
        log.info(f"Successfully converted to KML: {output_path}")

    def _convert_to_gml(self, gdf: GeoDataFrame, **kwargs) -> None:
        """Convert to GML format."""
        output_path = kwargs.get('output_path', 'output.gml')
        from siege_utilities.files.operations import atomic_write_path
        with atomic_write_path(output_path) as tmp:
            gdf.to_file(str(tmp), driver='GML')
        log.info(f"Successfully converted to GML: {output_path}")

    @staticmethod
    def _write_crs_sidecar(output_path, crs) -> None:
        """Record *crs* in a ``<output_path>.crs`` sidecar (PROJ WKT).

        Text/CSV outputs cannot carry CRS metadata, so without this the
        round-trip silently loses the CRS (#1586). No sidecar is written
        when the frame has no CRS.
        """
        if crs is None:
            return
        from siege_utilities.files.operations import atomic_write_path
        with atomic_write_path(str(output_path) + '.crs') as tmp:
            tmp.write_text(crs.to_wkt(), encoding='utf-8')

    def _convert_to_wkt(self, gdf: GeoDataFrame, **kwargs) -> None:
        """Convert to WKT (Well-Known Text) CSV, with a CRS sidecar.

        The geometry column is written as WKT strings. Because CSV cannot
        carry CRS metadata, the CRS is recorded in a ``<output_path>.crs``
        sidecar so the round-trip is not silently CRS-less (#1586).
        """
        output_path = kwargs.get('output_path', 'output.wkt')
        from siege_utilities.files.operations import atomic_write_path
        wkt_data = gdf.copy()
        wkt_data['geometry'] = wkt_data.geometry.astype(str)
        with atomic_write_path(output_path) as tmp:
            wkt_data.to_csv(str(tmp), index=False)
        self._write_crs_sidecar(output_path, gdf.crs)
        log.info(f"Successfully converted to WKT: {output_path} (+ .crs sidecar)")

    def _convert_to_wkb(self, gdf: GeoDataFrame, **kwargs) -> None:
        """Write WKB-encoded geometry as GeoParquet.

        GeoParquet stores geometry as OGC Well-Known Binary in a standard,
        tool-readable container and preserves the CRS in the file's ``geo``
        metadata. Read it back with :func:`read_wkb_geoparquet` or
        ``geopandas.read_parquet``.

        .. versionchanged:: 8.1.0
            **BREAKING.** Previously wrote a *pandas pickle* named ``*.wkb``
            (not WKB, CRS dropped, unsafe to load from untrusted sources —
            #1586 / #1590). It now writes GeoParquet. Files produced by the
            old behaviour are intentionally **not** readable by the new
            reader; re-export them. See CHANGELOG.
        """
        output_path = kwargs.get('output_path', 'output.parquet')
        from siege_utilities.files.operations import atomic_write_path
        with atomic_write_path(output_path) as tmp:
            # geometry_encoding="WKB" is the GeoParquet default; pass it
            # explicitly so the "real WKB" guarantee does not depend on the
            # geopandas version's default.
            gdf.to_parquet(str(tmp), geometry_encoding="WKB")
        log.info(f"Successfully converted to WKB GeoParquet: {output_path}")

    def _convert_to_postgis(self, gdf: GeoDataFrame, **kwargs) -> None:
        """Convert to a loadable PostGIS SQL script (CREATE TABLE + INSERTs).

        Emits a ``CREATE TABLE IF NOT EXISTS`` carrying every attribute
        column plus a typed geometry column, then one ``INSERT`` per row
        with all columns and ``ST_GeomFromText(wkt, <epsg>)`` so the SRID is
        preserved. The table name is taken from the ``table_name`` kwarg
        (default ``spatial_table``) and identifier-validated (#1586; the
        geom-only / SRID-0 / hard-coded-table defect of #516 on the SQL-file
        path).
        """
        output_path = kwargs.get('output_path', 'output.sql')
        table_name = kwargs.get('table_name', 'spatial_table')

        from siege_utilities.core.sql_safety import (
            escape_sql_string_literal as escape_string_literal,
            validate_sql_identifier,
        )
        validate_sql_identifier(table_name, label="table name", allow_dotted=False)

        geom_name = gdf.geometry.name
        attr_cols = [c for c in gdf.columns if c != geom_name]
        for col in attr_cols + [geom_name]:
            validate_sql_identifier(str(col), label="column name", allow_dotted=False)

        epsg = gdf.crs.to_epsg() if gdf.crs is not None else None
        geom_type = f"geometry(Geometry, {epsg})" if epsg is not None else "geometry(Geometry)"

        col_defs = [f"{col} {_postgis_sql_type(gdf[col].dtype)}" for col in attr_cols]
        col_defs.append(f"{geom_name} {geom_type}")
        create_stmt = (
            f"CREATE TABLE IF NOT EXISTS {table_name} (\n    "
            + ",\n    ".join(col_defs)
            + "\n);"
        )

        column_list = ", ".join(attr_cols + [geom_name])

        # Vectorised row rendering — one Series.map per column, pandas string
        # concat across them. NOT iterrows (a hot-path regression guarded by
        # tests/perf/test_iterrows_regressions.py).
        geom_wkt = gdf.geometry.map(lambda g: escape_string_literal(g.wkt))
        if epsg is not None:
            geom_sql = "ST_GeomFromText('" + geom_wkt + f"', {epsg})"
        else:
            geom_sql = "ST_GeomFromText('" + geom_wkt + "')"
        rendered = [gdf[col].map(_postgis_sql_value) for col in attr_cols]
        rendered.append(geom_sql)
        values_joined = rendered[0].astype(str)
        for series in rendered[1:]:
            values_joined = values_joined + ", " + series.astype(str)
        insert_series = (
            f"INSERT INTO {table_name} ({column_list}) VALUES ("
            + values_joined
            + ");"
        )
        lines = [create_stmt] + insert_series.tolist()

        from siege_utilities.files.operations import atomic_write_path
        with atomic_write_path(output_path) as tmp:
            tmp.write_text('\n'.join(lines) + '\n', encoding='utf-8')

        log.info(f"Successfully generated PostGIS SQL: {output_path}")

    def _convert_to_duckdb(self, gdf: GeoDataFrame, **kwargs) -> None:
        """Convert to DuckDB format and save to database.

        The table records its source CRS in the table comment, in the same
        ``siege_utilities.crs.v1`` format the connector's ``upload_spatial_data``
        uses, so ``DuckDBConnector.download_spatial_data`` reads it back with the
        stored CRS instead of ``None`` (#2036). An append merges the incoming
        CRS into the table's existing CRS metadata.
        """
        db_path = kwargs.get('db_path')
        if db_path is None and self.user_config is not None:
            try:
                db_path = self.user_config.get_database_connection('duckdb')
            except (AttributeError, ValueError, KeyError, TypeError) as e:
                log.warning(f"user_config.get_database_connection('duckdb') failed: {e}")
        db_path = db_path or ':memory:'
        table_name = kwargs.get('table_name', 'spatial_data')
        if_exists = kwargs.get('if_exists', 'fail')
        if if_exists not in ('fail', 'replace', 'append'):
            raise ValueError(
                f"if_exists must be 'fail', 'replace' or 'append', got {if_exists!r}"
            )

        from siege_utilities.core.sql_safety import validate_sql_identifier as validate_identifier
        validate_identifier(table_name, label="table name", allow_dotted=False)

        with duckdb.connect(db_path) as con:
            df = gdf.copy()
            df['geometry_wkt'] = df.geometry.apply(lambda geom: geom.wkt)
            df = df.drop(columns=[gdf.geometry.name])
            # Fully drain the result (fetchall) before any further work on the
            # connection; a half-consumed result makes DuckDB raise
            # ResourceInUseException on the next register()/execute().
            table_exists = len(con.execute(
                "SELECT 1 FROM information_schema.tables WHERE table_name = ?",
                [table_name],
            ).fetchall()) > 0
            # The old code used CREATE TABLE IF NOT EXISTS, which silently
            # kept the existing rows and still logged success — a write that
            # never happened (#1586). Honour an explicit if_exists instead.
            if table_exists and if_exists == 'fail':
                raise ValueError(
                    f"DuckDB table {table_name!r} already exists in {db_path!r}; "
                    f"pass if_exists='replace' or if_exists='append'"
                )
            con.register("siege_upload_df", df)
            incoming_crs = gdf.crs.to_wkt() if gdf.crs is not None else None
            try:
                if if_exists == 'append' and table_exists:
                    prior_comment, stored = _duckdb_table_metadata(con, table_name)
                    con.execute(
                        f"INSERT INTO {table_name} SELECT * FROM siege_upload_df"
                    )
                    metadata = _merged_duckdb_crs_metadata(stored, gdf.crs, incoming_crs)
                    prior_comment = (prior_comment or '').split(_DUCKDB_CRS_COMMENT, 1)[0]
                else:
                    con.execute(
                        f"CREATE OR REPLACE TABLE {table_name} "
                        f"AS SELECT * FROM siege_upload_df"
                    )
                    metadata = [incoming_crs]
                    prior_comment = ''
                # Record the source CRS in the table comment so a CRS-aware read
                # (DuckDBConnector.download_spatial_data) recovers it instead of
                # reading the table back with CRS None (#2036). Same storage
                # format as the connector's upload path.
                from siege_utilities.core.sql_safety import escape_sql_string_literal

                comment = prior_comment + _DUCKDB_CRS_COMMENT + json.dumps(metadata)
                con.execute(
                    f"COMMENT ON TABLE {table_name} IS '{escape_sql_string_literal(comment)}'"
                )
            finally:
                try:
                    con.unregister("siege_upload_df")
                except (_DuckDBError, RuntimeError) as cleanup_exc:
                    log.warning(
                        "Failed to unregister siege_upload_df: %s",
                        cleanup_exc,
                    )

        log.info(f"Successfully uploaded to DuckDB table: {table_name}")


class PostGISConnector(_RedactionFunnel):
    """Handles PostGIS database connections and operations."""

    # The PostgreSQL connection string carries the password (URI or keyword
    # form); the redaction funnel value-redacts it out of any driver-exception
    # detail routed through ``self._redact`` (#2296). Key-based redaction in
    # ``redact_secrets`` additionally strips any ``password=``/``...:pw@`` form
    # the driver may echo.
    _SECRET_ATTRS = ("connection_string",)
    # Bounded TCP connect timeout (seconds); without it libpq waits on the OS
    # TCP timeout (~2 minutes) when a host accepts but stalls (#1572).
    _CONNECT_TIMEOUT = 30

    def __init__(self, connection_string: Optional[str] = None):
        """
        Initialize PostGIS connector.

        Args:
            connection_string: PostgreSQL connection string. When omitted,
                we look up the configured ``postgresql`` connection from
                the user-config. Missing settings raise ValueError; config
                errors propagate and connection failures raise ConnectionError.
        """
        self.user_config = get_user_config()

        if connection_string is None and self.user_config is not None:
            try:
                connection_string = self.user_config.get_database_connection('postgresql')
            except (AttributeError, ValueError, KeyError, TypeError) as e:
                raise ValueError("Could not load configured PostgreSQL connection") from e
        self.connection_string = connection_string

        self.psycopg2 = None
        self.connection = None
        if self.connection_string is None:
            raise ValueError("PostGISConnector: no connection_string and none configured")

        try:
            import psycopg2
            self.psycopg2 = psycopg2
            self.connection = psycopg2.connect(
                self.connection_string, connect_timeout=self._CONNECT_TIMEOUT
            )
            log.info("Successfully connected to PostGIS")
        except ImportError:
            raise ImportError("psycopg2 not available. Install with: pip install psycopg2-binary")
        except (_Psycopg2Error, OSError) as e:
            raise ConnectionError("Failed to connect to PostGIS") from e

    def close(self):
        """Close the database connection.

        .. note:: **Caller-owned uncommitted work is discarded on close
           (#1853 / #1818).** ``close()`` delegates to the driver
           ``connection.close()``; it does not commit or roll back first.
           The connector's own execute/upload paths always resolve the
           transactions they open, so any transaction still live at close
           time is caller work issued directly on :attr:`connection` (outside
           those paths). Closing discards that uncommitted work — this is the
           deliberate, documented contract: lifecycle of a caller-driven
           transaction belongs to the caller. Commit or roll back before
           calling ``close()`` (or before the context manager exits). When an
           open transaction is detected here the discard is logged at WARNING
           so it is never silent.
        """
        if self.connection is not None:
            self._warn_if_open_transaction()
            try:
                self.connection.close()
            except Exception as exc:
                log.warning("Failed to close PostGIS connection: %s", exc)
            self.connection = None

    def _warn_if_open_transaction(self):
        """Log a WARNING when closing a connection with an open transaction.

        PostgreSQL reports ``INTRANS`` (idle in transaction) or ``INERROR``
        (failed transaction) whenever a transaction is open with work that has
        been neither committed nor rolled back. Because the connector's own
        execute/upload paths always resolve their transactions, an open
        transaction at close time is caller-owned work that ``close()`` is
        about to discard — make that observable (#1853). Probing the status
        must never mask the close, so a driver error while reading it
        (``psycopg2.Error`` / ``OSError`` on a dead connection) is swallowed
        and treated as "nothing to warn about".
        """
        psycopg2 = getattr(self, "psycopg2", None)
        if psycopg2 is None:
            return
        try:
            status = self.connection.get_transaction_status()
        except (_Psycopg2Error, OSError):
            return
        ext = psycopg2.extensions
        if status in (ext.TRANSACTION_STATUS_INTRANS, ext.TRANSACTION_STATUS_INERROR):
            log.warning(
                "PostGISConnector.close(): connection has an open transaction "
                "(transaction_status=%s); uncommitted caller work will be "
                "discarded. Commit or roll back before closing (#1853).",
                status,
            )

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()

    def upload_spatial_data(self, gdf: GeoDataFrame, table_name: str, **kwargs) -> None:
        """
        Upload spatial data to PostGIS with all columns preserved.

        Uses geopandas.GeoDataFrame.to_postgis under the hood, which
        handles full-column writes (geometry + every attribute column) via
        SQLAlchemy + GeoAlchemy2. This is the canonical geopandas idiom
        for PostGIS upload.

        Pre-#516 behavior (replaced): the old implementation manually
        built `INSERT INTO {table} (geom) VALUES (...)` statements,
        dropping all tabular columns from the GeoDataFrame. Any caller
        passing attribute data got an empty-attribute table silently.

        Args:
            gdf: GeoDataFrame to upload (all columns including geometry).
            table_name: Target table name.
            **kwargs: Additional parameters:
                if_exists: How to handle existing table -- ``'fail'``
                    (default), ``'replace'``, or ``'append'``. Failed
                    replacements roll back the original table.
                schema: PostgreSQL schema name (default ``'public'``).

        Raises:
            RuntimeError: If no connection string is configured
            ImportError: If geoalchemy2 is not available
            SpatialQueryError: If the upload fails
        """
        if not self.connection_string:
            raise RuntimeError("No PostGIS connection_string available")

        if_exists = kwargs.get('if_exists', 'fail')
        schema = kwargs.get('schema', 'public')

        from siege_utilities.core.sql_safety import validate_sql_identifier as validate_identifier
        validate_identifier(schema, label="schema name", allow_dotted=False)
        validate_identifier(table_name, label="table name", allow_dotted=False)

        try:
            import geoalchemy2  # noqa: F401  -- presence-check; to_postgis needs it
        except ImportError as e:
            raise ImportError(
                "geoalchemy2 not available -- upload_spatial_data requires it "
                "for full-column writes. Install with: pip install 'siege_utilities[geo]'"
            ) from e

        try:
            from sqlalchemy import create_engine
            engine = create_engine(self.connection_string)
            try:
                # Keep DROP, CREATE and inserts in one transaction.
                with engine.begin() as connection:
                    gdf.to_postgis(
                        name=table_name,
                        con=connection,
                        schema=schema,
                        if_exists=if_exists,
                    )
            finally:
                engine.dispose()
            log.info(
                f"Successfully uploaded to PostGIS table: {schema}.{table_name} "
                f"({len(gdf)} rows, {len(gdf.columns)} columns)"
            )

        except Exception as e:
            # to_postgis surfaces failures as SQLAlchemy / psycopg2 / value
            # errors depending on the cause; wrap them all in the documented
            # SpatialQueryError (preserving the cause). The engine is already
            # disposed in the finally above.
            raise SpatialQueryError(f"Failed to upload to PostGIS: {self._redact(e)}") from e
    
    def download_spatial_data(self, table_name: str, *, crs: str | None = None, **kwargs) -> GeoDataFrame:
        """
        Download spatial data from PostGIS.

        Args:
            table_name: Source table name
            crs: Optional output CRS. Omit to keep the table's source SRID;
                there is no reprojection to a default, so a table without an
                SRID reads with CRS ``None``. Pass crs to reproject a known
                source; a source without an SRID is labelled with crs, with a
                warning, without reprojection.
            **kwargs: Additional parameters. Accepts ``geom_col``
                (default ``'geom'``) to specify the geometry column name.

        Returns:
            GeoDataFrame with spatial data, in the source CRS unless crs is
            given.

        Raises:
            SpatialQueryError: If the connection is unavailable or the
                query fails.
        """
        from siege_utilities.geo.crs import reproject_if_needed

        if not self.connection:
            raise SpatialQueryError("No PostGIS connection available")

        from siege_utilities.core.sql_safety import validate_sql_identifier as validate_identifier
        from psycopg2 import sql as _pg_sql
        # `allow_dotted=True` because the line below explicitly handles
        # schema-qualified names by splitting on '.'.
        validate_identifier(table_name, label="table name", allow_dotted=True)
        from psycopg2.extensions import TRANSACTION_STATUS_IDLE
        # read_postgis opens a transaction on a non-autocommit connection and
        # never ends it. End the one this call opened, so the next
        # execute_spatial_query does not mistake it for a caller transaction.
        opened_here = (
            self.connection.get_transaction_status() == TRANSACTION_STATUS_IDLE
            and not getattr(self.connection, "autocommit", False)
        )
        try:
            geom_col = kwargs.get('geom_col', 'geom')
            query = _pg_sql.SQL("SELECT * FROM {}").format(
                _pg_sql.Identifier(*table_name.split("."))
            )
            gdf = gpd.read_postgis(
                query.as_string(self.connection),
                self.connection,
                geom_col=geom_col,
            )
            log.info(f"Successfully downloaded from PostGIS: {table_name}")
            return reproject_if_needed(gdf, crs) if crs is not None else gdf

        except (_Psycopg2Error, _CRSError, OSError, ValueError, TypeError, AttributeError, KeyError) as e:
            raise SpatialQueryError(f"PostGIS download failed for {table_name}: {self._redact(e)}") from e
        finally:
            if opened_here:
                try:
                    self.connection.rollback()
                except (_Psycopg2Error, OSError) as rb_exc:
                    log.warning("Failed to end PostGIS read transaction: %s", rb_exc)
    
    def execute_spatial_query(self, query: str, *, crs: str | None = None, **kwargs) -> Union[GeoDataFrame, int]:
        """
        Execute a spatial SQL query.

        Row-returning statements, including CTEs and DML with RETURNING,
        produce a GeoDataFrame (without active geometry for tabular results).
        Other statements return an affected-row count, or -1 if unavailable.

        When this connector opened the connection and no caller transaction is
        active, every statement commits after decoding succeeds and rolls back
        on error. Under ``autocommit=True`` a single statement that PostgreSQL
        forbids inside a transaction block (``VACUUM``, ``CREATE INDEX
        CONCURRENTLY``, ``CREATE DATABASE`` and similar) runs directly instead.

        In a caller transaction, a statement whose first word is ``SELECT``
        never commits, even when it contains write tokens (``SELECT ... FOR
        UPDATE``, a volatile function call); leading comments and parentheses
        are skipped when finding that word. Any other statement containing write
        tokens commits the caller's transaction (as in 6.0.0). Savepoints
        isolate failures without rolling back the caller's transaction.

        With ``autocommit=True``, an explicit SQL ``BEGIN`` makes the
        transaction caller-owned: the connector never commits it, so issue your
        own ``COMMIT`` or ``ROLLBACK``. A standalone transaction-control
        statement runs as written; a batch mixing one with other statements is
        rejected before anything runs.

        The geometry column's CRS comes from the SRID of every returned row.
        Rows with SRID 0 (unknown) are returned with ``crs=None`` and a
        warning, never relabelled with the default CRS. A result whose rows
        carry different SRIDs (unknown 0 included) cannot be described by one
        CRS and raises ``SpatialQueryError``; transform the geometries to one
        SRID in the query.

        Pass the ``table=`` hint to attach a named table's declared CRS to a
        result whose geometry carries no SRID (#1851): ``table`` names an
        existing registered spatial table whose ``geometry_columns`` SRID is
        resolved through ``spatial_ref_sys`` and applied to the result,
        covering views, joins, aliases and empty results without parsing the
        SQL. The caller is responsible for the hint matching the result
        geometry. It raises if the table is missing, has no geometry metadata,
        or if the result already carries a known, conflicting SRID, or returns
        no geometry column (set ``geom_col=``) or no rows.

        Args:
            query: SQL query string
            crs: Optional output CRS. Omit to preserve the native SRID. With
                SRID 0 (unknown) geometries, ``crs`` is assigned to them, with a
                warning, without reprojection.
            **kwargs: Additional parameters. ``geom_col`` names the geometry
                column (default ``geometry``); ``table`` is the CRS hint above.

        Returns:
            GeoDataFrame for row-returning queries, int rowcount for others.

        Raises:
            SpatialQueryError: If the connection is unavailable, the query
                fails, the geometry cannot be decoded, or the result mixes
                SRIDs. The original exception is chained as ``__cause__``.
        """
        from siege_utilities.geo.crs import reproject_if_needed

        if not self.connection:
            raise SpatialQueryError("No PostGIS connection available")

        # R4(a): reject a bad output CRS before touching the connection.
        _validate_output_crs(crs)

        from psycopg2.extensions import (
            TRANSACTION_STATUS_INERROR,
            TRANSACTION_STATUS_INTRANS,
        )

        # F1: lex plain strings the way this connection does. With
        # standard_conforming_strings off, PostgreSQL honours backslash escapes
        # inside '...', so a \' can hide a statement boundary from a lexer that
        # assumes standard strings. The standard and backslash lexers differ ONLY
        # when a backslash is present, so read the live setting only then. Use the
        # cached server parameter (no query, so it is safe even in a failed
        # transaction) and fail closed if it is unknown rather than mis-lex.
        backslash_escapes = False
        if "\\" in query:
            scs = self.connection.get_parameter_status("standard_conforming_strings")
            scs = scs.strip().lower() if isinstance(scs, str) else ""
            if scs not in ("on", "off"):
                raise SpatialQueryError(
                    "Cannot determine standard_conforming_strings; refusing a "
                    "backslash-containing query to avoid mis-lexing string escapes."
                )
            backslash_escapes = scs == "off"

        # R6: classify statements before executing anything. A multi-statement
        # batch that mixes a transaction-control statement with other statements
        # is non-atomic on the normal path, so reject it with zero side effects.
        statements = _sql_statement_list(
            query, backslash_escapes=backslash_escapes, postgres_atomic=True,
        )
        controls = [_transaction_control_kind(statement) for statement in statements]
        if len(statements) > 1 and any(controls):
            raise SpatialQueryError(
                "Refusing a multi-statement batch that mixes a transaction-control "
                "statement with other statements; run them separately."
            )

        status = self.connection.get_transaction_status()
        caller_intrans = status == TRANSACTION_STATUS_INTRANS
        autocommit = bool(getattr(self.connection, "autocommit", False))

        # R5: a failed (INERROR) transaction is caller-owned. Raise before
        # executing anything except a precisely recognized standalone recovery
        # statement (ROLLBACK / ROLLBACK TO [SAVEPOINT] name / ABORT).
        if status == TRANSACTION_STATUS_INERROR and not _is_standalone_recovery(statements, controls):
            raise SpatialQueryError(
                "PostGIS connection is in a failed transaction; only a standalone "
                "ROLLBACK, ROLLBACK TO [SAVEPOINT] name, or ABORT is accepted until "
                "the caller recovers."
            )

        # R6: a standalone transaction-control statement runs directly, with no
        # savepoint wrapper and no connector finalization, and returns -1.
        if len(statements) == 1 and controls[0] is not None:
            control_cursor = None
            try:
                control_cursor = self.connection.cursor()
                control_cursor.execute(query)
                log.info("Executed PostGIS transaction-control statement")
                return -1
            except Exception as e:
                raise SpatialQueryError(f"PostGIS query failed: {self._redact(e)}") from e
            finally:
                if control_cursor is not None:
                    control_cursor.close()

        # R4(b): ownership is set by the transaction status before execution.
        #   INTRANS (incl. autocommit + an explicit SQL BEGIN): caller-owned; a
        #     savepoint isolates failure and the connector never finalizes.
        #   IDLE + autocommit=True: the connector establishes real ownership with
        #     SQL BEGIN/COMMIT/ROLLBACK (connection.commit()/rollback() do not end
        #     an explicit SQL transaction under autocommit).
        #   IDLE + autocommit=False: connector-owned via connection.commit()/rollback().
        #   IDLE + autocommit=True + one statement PostgreSQL forbids inside a
        #     transaction block (VACUUM, CREATE INDEX CONCURRENTLY, ...): runs
        #     directly, autocommitted by the server, as in 6.0.0.
        caller_owned = caller_intrans
        direct = (not caller_intrans) and autocommit and _requires_no_transaction_block(statements)
        sql_owned = (not caller_intrans) and autocommit and not direct
        conn_owned = (not caller_intrans) and (not autocommit)

        cursor = None
        savepoint = False
        began = False
        committed = False
        try:
            cursor = self.connection.cursor()
            if caller_owned:
                cursor.execute("SAVEPOINT siege_spatial_query")
                savepoint = True
            elif sql_owned:
                cursor.execute("BEGIN")
                began = True
            cursor.execute(query)
            if cursor.description is not None:
                result = gpd.GeoDataFrame(
                    cursor.fetchall(), columns=[column[0] for column in cursor.description],
                )
                geom_col = kwargs.get('geom_col', 'geometry')
                if geom_col in result.columns:
                    from shapely import get_srid

                    # Decode fetched rows without replaying INSERT ... RETURNING.
                    wkb = result[geom_col].map(
                        lambda value: bytes(value) if isinstance(value, memoryview) else value
                    )
                    geometry = gpd.GeoSeries.from_wkb(wkb)
                    non_null = geometry.dropna()
                    # Read every row's SRID (#1843): a frame carries one CRS,
                    # so rows with different SRIDs (unknown 0 included) cannot
                    # be labelled truthfully and are rejected.
                    srids = sorted({int(s) for s in get_srid(non_null.to_numpy())})
                    if len(srids) > 1:
                        raise ValueError(
                            f"PostGIS result mixes geometry SRIDs {srids}; a "
                            f"GeoDataFrame carries one CRS. Transform the geometries "
                            f"to one SRID in the query (ST_Transform / ST_SetSRID)."
                        )
                    srid = srids[0] if srids else 0
                    result = result.set_geometry(geometry.rename(geom_col))
                    if srid:
                        with self.connection.cursor() as crs_cursor:
                            crs_cursor.execute(
                                "SELECT auth_name, auth_srid FROM spatial_ref_sys WHERE srid = %s",
                                (srid,),
                            )
                            authority = crs_cursor.fetchone()
                        # Match read_postgis's EPSG fallback for an absent row.
                        source_crs = f"{authority[0]}:{authority[1]}" if authority else f"EPSG:{srid}"
                        result = result.set_crs(source_crs)
                    elif crs is None and len(non_null) and kwargs.get('table') is None:
                        # Unknown coordinates stay unknown (#1843): never
                        # relabelled with the default CRS.
                        log.warning(
                            "PostGIS geometries have SRID 0 (unknown CRS); returning "
                            "them with crs=None. Pass crs= to declare their CRS."
                        )
                    # CRS hint: attach the named table's declared CRS to a result
                    # whose geometry carries no SRID, without parsing the SQL, so
                    # views/joins/aliases/empty results get the source CRS. A
                    # result that already carries a known SRID must match (#1851).
                    hint_table = kwargs.get('table')
                    if hint_table is not None:
                        table_crs = _resolve_postgis_table_crs(
                            self.connection, hint_table, geom_col
                        )
                        if srid:
                            from pyproj import CRS as _HintCRS
                            if _HintCRS.from_user_input(result.crs) != _HintCRS.from_user_input(table_crs):
                                raise ValueError(
                                    f"table={hint_table!r} stored CRS {table_crs} conflicts "
                                    f"with the result geometry SRID {srid}"
                                )
                        else:
                            result = result.set_crs(table_crs, allow_override=True)
                    if crs is not None:
                        result = reproject_if_needed(result, crs)
                elif kwargs.get('table') is not None:
                    raise ValueError(
                        f"table={kwargs.get('table')!r} CRS hint requires the query to return "
                        f"the geometry column {geom_col!r}; pass geom_col= to name it"
                    )
            else:
                if kwargs.get('table') is not None:
                    raise ValueError(
                        f"table={kwargs.get('table')!r} CRS hint requires a row-returning "
                        "query; this statement reports only an affected-row count"
                    )
                result = cursor.rowcount
            if savepoint:
                cursor.execute("RELEASE SAVEPOINT siege_spatial_query")
                savepoint = False
            if caller_owned:
                # R1 Design A: on a caller-owned transaction, commit only a
                # non-SELECT statement that carries write tokens (as in 6.0.0).
                # A statement whose first word is SELECT (including FOR UPDATE /
                # FOR SHARE and volatile-function SELECT, after any leading comment
                # or parenthesis) is never committed here, so the caller keeps its
                # transaction and row locks. An EXPLAIN that only plans (no active
                # ANALYZE) is read-only even when its target carries write tokens
                # (e.g. EXPLAIN INSERT ...), so it is not committed either; an
                # EXPLAIN ANALYZE that actually runs the write still commits (#1855).
                leading = _leading_word(query, backslash_escapes)
                read_only_explain = (
                    leading == 'EXPLAIN'
                    and not _explain_executes(query, backslash_escapes)
                )
                if (leading != 'SELECT'
                        and not read_only_explain
                        and _postgis_has_dml(query, backslash_escapes)):
                    self.connection.commit()
            elif sql_owned:
                # Autocommit + connector-established BEGIN: end with SQL COMMIT;
                # connection.commit() would not close an explicit SQL transaction.
                cursor.execute("COMMIT")
                began = False
                committed = True
            elif conn_owned:
                self.connection.commit()
                committed = True
            log.info("Successfully executed PostGIS query")
            return result
        except Exception as e:
            # R8: an actually-owned transaction rolls back on ANY exception,
            # preserving the original error and its SpatialQueryError mapping. A
            # caller-owned (INTRANS/INERROR) transaction only rolls back and
            # releases the savepoint, never the caller's transaction.
            log.error(f"Failed to execute PostGIS query: {e}")
            if self.connection:
                try:
                    if savepoint:
                        cursor.execute("ROLLBACK TO SAVEPOINT siege_spatial_query")
                        cursor.execute("RELEASE SAVEPOINT siege_spatial_query")
                    elif sql_owned and began and not committed:
                        cursor.execute("ROLLBACK")
                    elif conn_owned and not committed:
                        self.connection.rollback()
                except (_Psycopg2Error, OSError) as rb_exc:
                    log.warning("Failed to rollback PostGIS transaction: %s", rb_exc)
            raise SpatialQueryError(f"PostGIS query failed: {self._redact(e)}") from e
        finally:
            if cursor is not None:
                cursor.close()
    
    def _create_spatial_table(self, table_name: str, gdf: GeoDataFrame):
        """DEPRECATED. Kept only for backward compatibility with callers
        that referenced this private helper directly (pre-#516).

        The new upload_spatial_data uses gdf.to_postgis which creates the
        table with the full column set automatically. This helper, if
        called directly, still creates only (id, geom) -- which is the
        same broken behavior #516 fixed. Do not call this directly; use
        upload_spatial_data.

        Will be removed in a future major version.
        """
        from siege_utilities.core.sql_safety import validate_sql_identifier
        validate_sql_identifier(table_name, "table_name")

        cursor = self.connection.cursor()
        try:
            geom_types = gdf.geometry.geom_type.unique()
            if len(geom_types) == 1:
                pg_geom_type = geom_types[0].upper()
            else:
                pg_geom_type = "GEOMETRY"

            srid = None
            if gdf.crs is not None:
                try:
                    srid = gdf.crs.to_epsg()
                except (ValueError, TypeError, AttributeError, RuntimeError) as exc:
                    log.warning(
                        "Could not derive EPSG code from CRS %r, "
                        "falling back to STORAGE_CRS (%s): %s",
                        gdf.crs, settings.STORAGE_CRS, exc,
                    )
                    srid = None
            srid = srid or settings.STORAGE_CRS
            if not isinstance(srid, int):
                raise TypeError(f"SRID must be an integer, got {type(srid)}")

            create_sql = f"""
            CREATE TABLE IF NOT EXISTS {table_name} (
                id SERIAL PRIMARY KEY,
                geom GEOMETRY({pg_geom_type}, {srid})
            );
            """

            cursor.execute(create_sql)
            self.connection.commit()
        finally:
            cursor.close()


_DUCKDB_CRS_COMMENT = '\nsiege_utilities.crs.v1='


def _duckdb_table_metadata(connection, table_name):
    """Read table comments without using any caller column names."""
    # Uploads can be exercised with a supplied connection and no installed
    # optional driver. Identifier parsing must not use a module-global driver.
    parts = []
    for kind, value in _sql_tokens(table_name):
        if kind in {'identifier', 'word'}:
            parts.append(value[1:-1].replace('""', '"') if kind == 'identifier' else value)
        elif value != '.':
            break
    table = parts[-1]
    schema = parts[-2] if len(parts) > 1 else None
    database = parts[-3] if len(parts) > 2 else None
    # fetchall() fully drains the result on the shared connection; DuckDB 2.0
    # raises ResourceInUseException if a prior execute() result is left
    # unfinished when the connection next runs DDL/DML (#1862).
    rows = connection.execute(
        "SELECT comment FROM duckdb_tables() "
        "WHERE lower(table_name) = lower(?) "
        "AND lower(schema_name) = lower(coalesce(?, current_schema())) "
        "AND (lower(database_name) = lower(coalesce(?, current_database())) "
        "OR (? IS NULL AND temporary)) ORDER BY temporary DESC LIMIT 1",
        [table, schema, database, database],
    ).fetchall()
    comment = rows[0][0] if rows else None
    if comment and _DUCKDB_CRS_COMMENT in comment:
        return comment, json.loads(comment.rsplit(_DUCKDB_CRS_COMMENT, 1)[1])
    return comment, None


def _duckdb_object_exists(connection, table_name):
    """Whether ``table_name`` names an existing DuckDB base table or view."""
    parts = []
    for kind, value in _sql_tokens(table_name):
        if kind in {'identifier', 'word'}:
            parts.append(value[1:-1].replace('""', '"') if kind == 'identifier' else value)
        elif value != '.':
            break
    if not parts:
        return False
    name = parts[-1]
    rows = connection.execute(
        "SELECT 1 FROM duckdb_tables() WHERE lower(table_name) = lower(?) "
        "UNION ALL "
        "SELECT 1 FROM duckdb_views() WHERE lower(view_name) = lower(?) LIMIT 1",
        [name, name],
    ).fetchall()
    return bool(rows)


def _resolve_named_table_crs(connection, table_name):
    """Resolve a named table's single stored CRS for the query CRS hint (#1851).

    Returns the stored CRS string (its original spelling). Raises ``ValueError``
    on a missing table, a table carrying no siege CRS metadata, or metadata
    recording more than one distinct CRS (compared semantically through pyproj,
    not by raw string), so each failure is actionable rather than silently
    producing an unknown or arbitrary CRS.
    """
    from pyproj import CRS

    _comment, stored = _duckdb_table_metadata(connection, table_name)
    if not stored:
        if not _duckdb_object_exists(connection, table_name):
            raise ValueError(f"table {table_name!r} not found")
        raise ValueError(
            f"table {table_name!r} has no stored CRS metadata to attach; write it "
            f"through the spatial writer, or pass source_crs=/crs= explicitly"
        )
    known = []
    for value in stored:
        if value is not None and not any(CRS.from_user_input(value) == seen for seen in known):
            known.append(CRS.from_user_input(value))
    if not known:
        raise ValueError(f"table {table_name!r} records only an unknown stored CRS")
    if len(known) > 1:
        raise ValueError(f"table {table_name!r} records conflicting stored CRSs")
    for value in stored:
        if value is not None and CRS.from_user_input(value) == known[0]:
            return value
    return None  # unreachable: known is non-empty


def _resolve_postgis_table_crs(connection, table_name, geom_col):
    """Resolve a named PostGIS table's declared CRS for the query CRS hint (#1851).

    Reads the table's ``geometry_columns`` SRID and maps it through
    ``spatial_ref_sys`` to an ``auth_name:auth_srid`` label (matching
    ``read_postgis``'s fallback). ``table_name`` is resolved as a ``regclass``
    so schema qualification, quoting and ``search_path`` behave exactly as in
    SQL. Raises ``ValueError`` on a missing table, a table with no geometry
    metadata, ambiguous multi-geometry metadata, or a declared SRID of 0.
    """
    import psycopg2

    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT gc.f_geometry_column, gc.srid "
                "FROM geometry_columns gc "
                "JOIN pg_class c ON c.relname = gc.f_table_name "
                "JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = gc.f_table_schema "
                "WHERE c.oid = %s::regclass",
                (table_name,),
            )
            rows = cursor.fetchall()
    except psycopg2.Error as exc:
        # undefined_table (and friends) poison the transaction; surface a clear
        # missing-table error and let the caller's handler roll back. The raw
        # driver error is chained (``from exc``) but not interpolated into the
        # message, so no connection/query detail leaks through it.
        raise ValueError(f"table {table_name!r} not found") from exc
    if not rows:
        raise ValueError(
            f"table {table_name!r} has no geometry_columns metadata to attach "
            "(not a registered spatial table)"
        )
    matching = [r for r in rows if r[0] == geom_col] or rows
    srids = {int(r[1]) for r in matching}
    if len(srids) > 1:
        raise ValueError(
            f"table {table_name!r} registers geometry columns with differing SRIDs "
            f"{sorted(srids)}; pass geom_col= to select one"
        )
    srid = next(iter(srids))
    if srid == 0:
        raise ValueError(
            f"table {table_name!r} declares SRID 0 (unknown CRS); nothing to attach"
        )
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT auth_name, auth_srid FROM spatial_ref_sys WHERE srid = %s", (srid,)
        )
        authority = cursor.fetchone()
    return f"{authority[0]}:{authority[1]}" if authority else f"EPSG:{srid}"


def _merged_duckdb_crs_metadata(stored, gdf_crs, incoming_crs_wkt):
    """Merge an incoming CRS into a table's stored CRS metadata list.

    Keeps one spelling per distinct CRS: when a stored value already equals the
    incoming CRS (even with different WKT text) it is retained rather than
    adding a second entry; ``None`` records an unknown-CRS write. Shared by the
    DuckDB upload and convert paths so both record CRS identically (#2036).
    """
    from pyproj import CRS

    metadata = list(dict.fromkeys(stored or []))
    if gdf_crs is None:
        already_recorded = None in metadata
    else:
        already_recorded = any(
            value is not None and CRS.from_user_input(value) == gdf_crs
            for value in metadata
        )
    if not already_recorded:
        metadata.append(incoming_crs_wkt)
    return metadata


def _is_duckdb_checkpoint(statement) -> bool:
    """True for a DuckDB ``CHECKPOINT`` / ``FORCE CHECKPOINT`` maintenance call.

    ``CHECKPOINT`` is a ``StatementType.CALL`` that DuckDB classifies as
    row-returning (``QUERY_RESULT``) yet yields zero rows, so the generic result
    path returns an empty frame. It is a non-row maintenance command like the
    other control statements, so the connector reports an affected-row count of
    ``-1`` for it instead (#2036). Other ``CALL`` statements (e.g.
    ``pragma_version()``) do return rows and are left alone: the leading
    keyword, after any comment, must be ``CHECKPOINT`` (optionally preceded by
    ``FORCE``).
    """
    import duckdb

    if statement.type != duckdb.StatementType.CALL:
        return False
    query = statement.query
    comment_kind = getattr(duckdb.token_type, "comment", None)
    for position, kind in duckdb.tokenize(query):
        if kind == duckdb.token_type.keyword:
            word = query[position:].split(None, 1)[0].upper()
            if word == "CHECKPOINT":
                return True
            if word != "FORCE":
                return False
        elif kind == comment_kind:
            continue
        else:
            return False
    return False


def _duckdb_result_frame(df, *, source_crs=None, crs=None, stored_crs=()):
    """Decode stored WKT and table CRS without consuming caller attributes."""
    from pyproj import CRS

    if 'geometry_wkt' not in df.columns and 'geometry' not in df.columns:
        return gpd.GeoDataFrame(df)
    source = CRS.from_user_input(source_crs) if source_crs is not None else None
    # Deduplicate by CRS equality, not by hash: pyproj hashes the canonical WKT,
    # so equal CRSs that differ only in names or metadata hash differently.
    known = []
    for value in stored_crs:
        if value is not None:
            parsed = CRS.from_user_input(value)
            if not any(parsed == seen for seen in known):
                known.append(parsed)
    if len(known) > 1 or (source is not None and any(value != source for value in known)):
        raise ValueError("Result contains conflicting source CRSs")
    if source is None and known:
        if None in stored_crs:
            raise ValueError("Result mixes known and unknown CRSs; provide source_crs")
        source = next(iter(known))
    if 'geometry_wkt' in df.columns:
        df['geometry'] = gpd.GeoSeries.from_wkt(df.pop('geometry_wkt'), index=df.index)
    gdf = gpd.GeoDataFrame(df, geometry='geometry', crs=source)
    if crs is not None:
        if source is None:
            raise ValueError("Source CRS is unknown; provide source_crs before reprojecting")
        return gdf.to_crs(crs)
    return gdf


def _duckdb_query_frame(df, crs=None):
    """Decode arbitrary SQL results using the WKT CRS assumed in 6.0.0."""
    from siege_utilities.geo.crs import reproject_if_needed

    if 'geometry_wkt' not in df.columns and 'geometry' not in df.columns:
        return gpd.GeoDataFrame(df)
    if 'geometry_wkt' in df.columns:
        df['geometry'] = gpd.GeoSeries.from_wkt(df.pop('geometry_wkt'), index=df.index)
    gdf = gpd.GeoDataFrame(df, geometry='geometry', crs="EPSG:4326")
    if crs is None:
        log.warning(
            "DuckDB WKT geometries lack SRID metadata; assuming EPSG:4326. "
            "Pass crs= to reproject to a target CRS."
        )
    return reproject_if_needed(gdf, crs)


class DuckDBConnector(_RedactionFunnel):
    """Handles DuckDB database connections and operations (optional)."""

    # ``db_path`` is usually a local file path, but a DuckDB attach string can
    # carry a token (e.g. a MotherDuck ``md:...?motherduck_token=`` URL), so it
    # is treated as a credential: the redaction funnel value-redacts it, and
    # key-based redaction strips any ``token=``/``password=`` the driver echoes
    # into an exception routed through ``self._redact`` (#2296).
    _SECRET_ATTRS = ("db_path",)

    def __init__(self, db_path: Optional[str] = None):
        """
        Initialize DuckDB connector.
        
        Args:
            db_path: Path to DuckDB database file (optional, uses user config if not provided)
        """
        if not DUCKDB_AVAILABLE:
            raise ImportError("DuckDB not available. Install with: pip install duckdb")
        
        self.user_config = get_user_config()

        if db_path is None and self.user_config is not None:
            try:
                db_path = self.user_config.get_database_connection('duckdb')
            except (AttributeError, ValueError, KeyError, TypeError) as e:
                log.warning(f"user_config.get_database_connection('duckdb') failed: {e}")
                db_path = None
        self.db_path = db_path or ':memory:'
        self.connection = None
    
    def connect(self) -> None:
        """Establish database connection.

        Raises:
            RuntimeError: If connection fails
        """
        try:
            self.connection = duckdb.connect(self.db_path)
            log.info("Successfully connected to DuckDB")
        except Exception as e:
            # Any failure opening the connection is a connection failure; wrap
            # it (preserving the cause) so callers see one typed error.
            raise RuntimeError(f"Failed to connect to DuckDB: {self._redact(e)}") from e

    def close(self):
        """Close the database connection.

        .. note:: **Caller-owned uncommitted work is discarded on close
           (#1853 / #1818).** Same contract as
           :meth:`PostGISConnector.close`: ``close()`` delegates to the driver
           ``connection.close()`` without committing or rolling back. The
           connector's own execute/upload paths resolve their transactions, so
           an explicit transaction still open at close time is caller work
           that will be discarded — its lifecycle belongs to the caller.
           Commit or roll back before closing (or before the context manager
           exits). When an open transaction is detected here the discard is
           logged at WARNING so it is never silent.
        """
        if self.connection is not None:
            self._warn_if_open_transaction()
            try:
                self.connection.close()
            except Exception as exc:
                log.warning("Failed to close DuckDB connection: %s", exc)
            self.connection = None

    def _warn_if_open_transaction(self):
        """Log a WARNING when closing a connection with an open transaction.

        Reuses :meth:`_caller_owns_transaction` to detect an explicit
        transaction (two reads of ``current_transaction_id()`` return the same
        id only inside one). Such a transaction at close time is caller-owned
        work that ``close()`` is about to discard — make it observable
        (#1853). Probing must never mask the close, so a failed/aborted
        connection that raises a driver error (``duckdb.Error`` /
        ``RuntimeError``) while being probed is treated as "nothing to warn
        about".
        """
        try:
            open_transaction = self._caller_owns_transaction()
        except (_DuckDBError, RuntimeError):
            return
        if open_transaction:
            log.warning(
                "DuckDBConnector.close(): connection has an open transaction; "
                "uncommitted caller work will be discarded. Commit or roll "
                "back before closing (#1853)."
            )

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()

    def _caller_owns_transaction(self) -> bool:
        """True when the DuckDB connection is already in a caller transaction.

        Two reads of ``current_transaction_id()`` return the same id inside an
        explicit transaction and distinct ids under autocommit (each read is its
        own implicit transaction). When the caller owns the transaction the
        connector issues no BEGIN/COMMIT/ROLLBACK and its writes join the
        caller's transaction (R3). Shared by ``execute_spatial_query`` and
        ``upload_spatial_data`` so both decide ownership identically.
        """
        first = self.connection.execute("SELECT current_transaction_id()").fetchone()[0]
        second = self.connection.execute("SELECT current_transaction_id()").fetchone()[0]
        return first == second

    def upload_spatial_data(self, gdf: GeoDataFrame, table_name: str, **kwargs) -> None:
        """
        Upload spatial data to DuckDB in one transaction.

        Args:
            gdf: GeoDataFrame to upload. Geometry is stored as geometry_wkt
                with full CRS WKT in the table comment, including for empty tables.
            table_name: Target table name
            **kwargs: if_exists is 'fail' (default), 'replace', or 'append'.
                Append matches columns by name and rejects conflicting CRSs.
                Legacy rows retain unknown CRS when metadata is first added.

        Raises:
            RuntimeError: If connection or upload fails
        """
        if not self.connection:
            self.connect()

        from siege_utilities.core.sql_safety import validate_sql_identifier
        validate_sql_identifier(table_name, "table name")

        try:
            if_exists = kwargs.get('if_exists', 'fail')
            if if_exists not in {'fail', 'replace', 'append'}:
                raise ValueError("if_exists must be 'fail', 'replace', or 'append'")
            if 'geometry_wkt' in gdf.columns:
                raise ValueError("geometry_wkt is a reserved storage column")
            if gdf.geometry.name != 'geometry' and 'geometry' in gdf.columns:
                raise ValueError(
                    "a non-geometry column named 'geometry' cannot be stored; rename it"
                )
            df = gdf.to_wkt(rounding_precision=-1).rename(columns={gdf.geometry.name: 'geometry_wkt'})
            df['geometry_wkt'] = df['geometry_wkt'].astype('string')
            incoming_crs = gdf.crs.to_wkt() if gdf.crs is not None else None
            self.connection.register("siege_upload_df", df)
            try:
                # R3: join a caller transaction. Only an autocommit connection
                # gets a connector-owned BEGIN/COMMIT; in a caller transaction the
                # upload issues no BEGIN/COMMIT/ROLLBACK and its writes join the
                # caller's transaction. Same shared detection as the query path.
                caller_owned = self._caller_owns_transaction()
                transaction_started = False
                try:
                    if not caller_owned:
                        self.connection.execute("BEGIN TRANSACTION")
                        transaction_started = True
                    if if_exists == 'replace':
                        self.connection.execute(f"DROP TABLE IF EXISTS {table_name}")
                    comment, stored = _duckdb_table_metadata(self.connection, table_name)
                    metadata = [incoming_crs]
                    if if_exists == 'append':
                        self.connection.execute(
                            f"CREATE TABLE IF NOT EXISTS {table_name} AS "
                            "SELECT * FROM siege_upload_df WHERE FALSE"
                        )
                        if stored is None:
                            # fetchall() drains the result so the INSERT below
                            # does not hit DuckDB 2.0's ResourceInUseException
                            # (#1862).
                            has_rows = self.connection.execute(
                                f"SELECT EXISTS (SELECT 1 FROM {table_name})"
                            ).fetchall()[0][0]
                            stored = [None] if has_rows else []
                        from pyproj import CRS

                        if any(value is not None and CRS.from_user_input(value) != gdf.crs
                               for value in (stored or [])):
                            raise ValueError("Cannot append data with a different source CRS")
                        # Keep one spelling per CRS (shared with the convert
                        # path): a stored value equal to the incoming CRS is
                        # retained rather than adding a second spelling.
                        metadata = _merged_duckdb_crs_metadata(stored, gdf.crs, incoming_crs)
                        self.connection.execute(
                            f"INSERT INTO {table_name} BY NAME SELECT * FROM siege_upload_df"
                        )
                    else:
                        self.connection.execute(
                            f"CREATE TABLE {table_name} AS SELECT * FROM siege_upload_df"
                        )
                    from siege_utilities.core.sql_safety import escape_sql_string_literal

                    prior_comment = (comment or '').split(_DUCKDB_CRS_COMMENT, 1)[0]
                    comment = prior_comment + _DUCKDB_CRS_COMMENT + json.dumps(metadata)
                    literal = escape_sql_string_literal(comment)
                    self.connection.execute(f"COMMENT ON TABLE {table_name} IS '{literal}'")
                    if transaction_started:
                        self.connection.execute("COMMIT")
                        transaction_started = False
                except Exception:
                    # R3: undo only a connector-owned transaction. In caller mode
                    # the writes join the caller's transaction and the caller
                    # decides rollback -- the connector issues no BEGIN/COMMIT/
                    # ROLLBACK. A rollback failure retains the upload failure as
                    # its exception context.
                    if transaction_started:
                        self.connection.execute("ROLLBACK")
                    raise
            finally:
                try:
                    self.connection.unregister("siege_upload_df")
                except (_DuckDBError, RuntimeError) as cleanup_exc:
                    log.warning("Failed to unregister siege_upload_df: %s", cleanup_exc)

            log.info(f"Successfully uploaded to DuckDB: {table_name}")

        except (_DuckDBError, _CRSError, OSError, ValueError, TypeError, AttributeError) as e:
            raise RuntimeError(f"Failed to upload to DuckDB: {self._redact(e)}") from e

    def download_spatial_data(self, table_name: str, *, crs: str | None = None, **kwargs) -> GeoDataFrame:
        """
        Download spatial data from DuckDB.

        Args:
            table_name: Source table name
            crs: Optional output CRS. Omit to preserve the source CRS.
            **kwargs: Additional parameters. Reads accept source_crs for
                legacy tables without source table metadata.

        Returns:
            GeoDataFrame retaining the stored source CRS. Legacy WKT tables
            without table metadata have unknown CRS unless
            source_crs is supplied. Empty tables retain their CRS. Pass crs to
            reproject from the known source to a different target.

        Raises:
            SpatialQueryError: If the connection is unavailable or the
                query fails.
        """
        if not self.connection:
            self.connect()

        from siege_utilities.core.sql_safety import (
            validate_sql_identifier,
            validate_sql_fragment,
        )
        validate_sql_identifier(table_name, "table name")

        try:
            query = f"SELECT * FROM {table_name}"
            where_clause = kwargs.get('where_clause')
            if where_clause:
                validate_sql_fragment(where_clause, "where_clause")
                query += f" WHERE {where_clause}"

            # Execute query
            df = self.connection.execute(query).df()

            _, stored = _duckdb_table_metadata(self.connection, table_name)
            gdf = _duckdb_result_frame(
                df, source_crs=kwargs.get('source_crs'), crs=crs, stored_crs=stored or [],
            )
            log.info(f"Successfully downloaded from DuckDB: {table_name}")
            return gdf

        except (_DuckDBError, _ShapelyError, _CRSError, OSError, ValueError, TypeError, AttributeError, ImportError) as e:
            raise SpatialQueryError(f"DuckDB download failed for {table_name}: {self._redact(e)}") from e
    
    def execute_spatial_query(self, query: str, *, crs: str | None = None, **kwargs) -> Union[GeoDataFrame, int]:
        """
        Execute a spatial SQL query.

        Row-returning statements, including CTEs and DML with RETURNING,
        produce a GeoDataFrame (without active geometry for tabular results).
        Other statements return an affected-row count, or -1 if unavailable;
        ``CHECKPOINT`` is a non-row maintenance call and returns -1 too (#2036).
        On an autocommit connection, a mutating call runs in a connector-owned
        transaction that commits after the result is decoded and rolls back on
        any error, so a failed multi-statement write leaves nothing behind.
        When the caller has an active transaction, mutating calls join it: the
        connector issues no BEGIN, COMMIT or ROLLBACK, and the caller decides
        whether to commit. SELECT calls do not finalize transactions, and a
        standalone transaction-control statement runs as written. A batch that
        mixes a transaction-control statement with other statements is
        rejected before anything runs.
        WKT results assume EPSG:4326, as in 6.0.0. Pass crs to reproject.
        Use download_spatial_data to attach a named table's stored CRS, or pass
        the ``table=`` hint here to attach it to an arbitrary query's result
        (#1851): ``table`` names an existing table whose stored CRS is applied
        to the result geometry instead of the EPSG:4326 assumption, without
        parsing the SQL or inferring source tables, so views, joins and aliases
        are all covered. The caller is responsible for the hint matching the
        result geometry. It raises if the table is missing, carries no stored
        CRS, or records conflicting CRSs, or if the query returns no geometry
        column or no rows. ``crs=`` still reprojects (from the attached stored
        CRS). Omitting ``table`` is byte-identical to before.

        Args:
            query: SQL query string
            crs: Output CRS. WKT results start with an EPSG:4326 label, or the
                stored CRS of ``table`` when that hint is given.
            **kwargs: Additional parameters. ``table`` is the CRS hint above;
                ``source_crs`` declares the CRS of an unlabelled result.

        Returns:
            GeoDataFrame for row-returning queries, int rowcount for others.

        Raises:
            SpatialQueryError: If the connection is unavailable or the
                query fails. The original exception is chained as
                ``__cause__``.
        """
        if not self.connection:
            self.connect()

        # R4(a): reject a bad output CRS before executing anything.
        _validate_output_crs(crs)

        # R6: reject a mixed batch that mingles a transaction-control statement
        # with other statements, before executing anything (zero side effects).
        # This also resolves the pre-existing embedded-COMMIT batch atomicity gap.
        statement_lists = _sql_statement_list(query)
        controls = [_transaction_control_kind(statement) for statement in statement_lists]
        if len(statement_lists) > 1 and any(controls):
            raise SpatialQueryError(
                "Refusing a multi-statement batch that mixes a transaction-control "
                "statement with other statements; run them separately."
            )
        standalone_control = len(statement_lists) == 1 and controls[0] is not None

        transaction_started = False
        try:
            import duckdb
            from siege_utilities.engines.dataframe_engine import DuckDBEngine

            # Result shape and transaction ownership are separate decisions.
            engine = DuckDBEngine()
            engine._conn = self.connection
            statements = self.connection.extract_statements(query)
            # R6 fail-closed cross-check: the guard lexer must agree with the
            # driver's own statement split. If they disagree -- a comment, quote
            # or newline the guard lexed differently from DuckDB -- reject before
            # executing anything, rather than let an unlexed control statement
            # commit durably ahead of a later error.
            if len(statements) != len(statement_lists):
                raise SpatialQueryError(
                    "Refusing a query whose statement count disagrees with the "
                    "database parser; the guard and the driver must agree before "
                    "anything runs."
                )
            has_non_select = any(
                statement.type != duckdb.StatementType.SELECT for statement in statements
            )
            # R3: in a caller-owned transaction the connector issues no BEGIN,
            # COMMIT or ROLLBACK -- its writes join the caller's transaction. Only
            # an autocommit connection (two reads get distinct transaction ids)
            # gets a connector-owned BEGIN/COMMIT. A standalone transaction-control
            # statement (R6) runs directly without any wrapping.
            if has_non_select and not standalone_control:
                if not self._caller_owns_transaction():
                    self.connection.execute("BEGIN TRANSACTION")
                    transaction_started = True
            for statement in statements[:-1]:
                self.connection.execute(statement)
            statement = statements[-1] if statements else None
            returns_rows = statement is not None and engine._statement_returns_rows(statement)
            # CHECKPOINT is a non-row maintenance call that DuckDB marks
            # row-returning but yields an empty frame; report it as an
            # affected-row count of -1 like the other non-row statements (#2036).
            if returns_rows and _is_duckdb_checkpoint(statement):
                returns_rows = False
            crs_hint_table = kwargs.get('table')
            if crs_hint_table is not None and not returns_rows:
                raise ValueError(
                    f"table={crs_hint_table!r} CRS hint requires a row-returning query; "
                    "this statement reports only an affected-row count"
                )
            result = self.connection.execute(statement if statement is not None else query)
            if returns_rows:
                frame = result.df()
                if crs_hint_table is None:
                    # Arbitrary SQL with no hint keeps the 6.0.0 WKT=EPSG:4326 assumption.
                    result = _duckdb_query_frame(frame, crs=crs)
                else:
                    # CRS hint: attach the named table's stored CRS to the result
                    # geometry instead of assuming EPSG:4326, without parsing the
                    # SQL. Resolution validates missing/absent/conflicting metadata
                    # (#1851).
                    if 'geometry' not in frame.columns and 'geometry_wkt' not in frame.columns:
                        raise ValueError(
                            f"table={crs_hint_table!r} CRS hint requires the query to return a "
                            "geometry column (aliased 'geometry' or 'geometry_wkt'); found none"
                        )
                    source_crs = _resolve_named_table_crs(self.connection, crs_hint_table)
                    result = _duckdb_result_frame(
                        frame, source_crs=source_crs, crs=crs, stored_crs=(),
                    )
            else:
                try:
                    row = result.fetchone()
                    result = row[0] if row is not None else -1
                except (_DuckDBError, TypeError):
                    result = -1
            if transaction_started:
                self.connection.execute("COMMIT")
                transaction_started = False
            log.info("Successfully executed DuckDB query")
            return result

        except Exception as e:
            # Every failure before commit must undo owned writes, including
            # errors raised by result conversion or metadata validation.
            if transaction_started:
                try:
                    self.connection.execute("ROLLBACK")
                except _DuckDBError as rollback_error:
                    e.add_note(f"DuckDB rollback also failed: {rollback_error}")
            log.error(f"Failed to execute DuckDB query: {e}")
            raise SpatialQueryError(f"DuckDB query failed: {self._redact(e)}") from e


def _postgis_sql_type(dtype) -> str:
    """Map a pandas dtype to a PostGIS/PostgreSQL column type for the
    generated ``CREATE TABLE`` (#1586). Unknown dtypes fall back to TEXT."""
    import pandas as pd
    if pd.api.types.is_bool_dtype(dtype):
        return "BOOLEAN"
    if pd.api.types.is_integer_dtype(dtype):
        return "BIGINT"
    if pd.api.types.is_float_dtype(dtype):
        return "DOUBLE PRECISION"
    return "TEXT"


def _postgis_sql_value(value) -> str:
    """Render a scalar as a SQL literal for an INSERT VALUES list (#1586).

    NULL / NaN -> ``NULL``; bool -> ``TRUE``/``FALSE``; numbers verbatim;
    everything else as a single-quoted, escaped string literal. Missing
    values are detected by identity / ``math.isnan`` (no ``pd.isna`` on
    arbitrary objects, which would raise on array-likes).
    """
    import math
    import numpy as np
    import pandas as pd
    from siege_utilities.core.sql_safety import escape_sql_string_literal
    if value is None or value is pd.NA or value is pd.NaT:
        return "NULL"
    if isinstance(value, (bool, np.bool_)):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, np.integer)):
        return repr(int(value))
    if isinstance(value, (float, np.floating)):
        return "NULL" if math.isnan(float(value)) else repr(float(value))
    return "'" + escape_sql_string_literal(str(value)) + "'"


def read_wkb_geoparquet(path) -> "GeoDataFrame":
    """Read a GeoParquet file written by ``convert_spatial_format(..., 'wkb')``.

    Returns a GeoDataFrame with geometry decoded from WKB and the CRS
    restored from the file's ``geo`` metadata. This is a safe reader — no
    pickle, unlike the pre-8.1 ``*.wkb`` output (#1586 / #1590).
    """
    import geopandas as _gpd
    return _gpd.read_parquet(str(path))


# Convenience functions
def convert_spatial_format(gdf: GeoDataFrame, output_format: str, **kwargs) -> None:
    """Convert spatial data to different format.

    Args:
        gdf: Input GeoDataFrame.
        output_format: Target format (``'shp'``, ``'geojson'``, ``'gpkg'``,
            ``'kml'``, ``'gml'``, ``'wkt'``, ``'wkb'``, ``'postgis'``,
            ``'duckdb'``). ``'wkb'`` writes **GeoParquet** (OGC WKB geometry,
            CRS preserved); read it back with :func:`read_wkb_geoparquet`.
        **kwargs: Format-specific parameters:
            output_path (str): Output file path (default varies by format;
                ``'wkb'`` defaults to ``output.parquet``). ``'wkt'`` also
                writes a ``<output_path>.crs`` sidecar.
            table_name (str): Table name for ``'postgis'`` (default
                ``'spatial_table'``) and ``'duckdb'`` (default
                ``'spatial_data'``); identifier-validated.
            db_path (str): DuckDB database path (``'duckdb'`` only).
            if_exists (str): ``'fail'`` (default), ``'replace'`` or
                ``'append'`` when the DuckDB table already exists
                (``'duckdb'`` only). ``'fail'`` raises instead of silently
                no-op'ing.

    Raises:
        ValueError: If *output_format* is unsupported, an identifier is
            invalid, or a DuckDB table exists under ``if_exists='fail'``.
        ImportError: If a required dependency is not available.

    .. versionchanged:: 8.1.0
        BREAKING: ``'wkb'`` now writes GeoParquet instead of a pandas
        pickle; ``'postgis'`` carries all columns + SRID + a ``table_name``;
        ``'duckdb'`` honours ``if_exists`` and no longer silently no-ops.
    """
    transformer = SpatialDataTransformer()
    transformer.convert_format(gdf, output_format, **kwargs)


def upload_to_postgis(gdf: GeoDataFrame, table_name: str, connection_string: Optional[str] = None, **kwargs) -> None:
    """Upload spatial data to PostGIS.

    Args:
        gdf: GeoDataFrame to upload.
        table_name: Target table name.
        connection_string: PostgreSQL connection string (uses user config
            when omitted).
        **kwargs: Forwarded to
            :meth:`PostGISConnector.upload_spatial_data`. Accepts
            ``if_exists`` (``'fail'``, ``'replace'``, ``'append'``;
            default ``'fail'``) and ``schema`` (default ``'public'``).

    Raises:
        RuntimeError: If no connection string is configured.
        ImportError: If geoalchemy2 is not available.
        SpatialQueryError: If the upload fails.
    """
    with PostGISConnector(connection_string) as connector:
        connector.upload_spatial_data(gdf, table_name, **kwargs)


def download_from_postgis(table_name: str, connection_string: Optional[str] = None, **kwargs) -> GeoDataFrame:
    """Download spatial data from PostGIS.

    Args:
        table_name: Source table name (may be schema-qualified, e.g.
            ``'public.my_table'``).
        connection_string: PostgreSQL connection string (uses user config
            when omitted).
        **kwargs: Forwarded to
            :meth:`PostGISConnector.download_spatial_data`. Accepts
            ``geom_col`` (default ``'geom'``) and ``crs`` (output CRS).

    Returns:
        GeoDataFrame with spatial data.

    Raises:
        SpatialQueryError: If the connection is unavailable or the
            query fails.
    """
    with PostGISConnector(connection_string) as connector:
        return connector.download_spatial_data(table_name, **kwargs)


def execute_postgis_query(query: str, connection_string: Optional[str] = None, **kwargs) -> Union[GeoDataFrame, int]:
    """Execute a spatial SQL query on PostGIS.

    Args:
        query: SQL query string.
        connection_string: PostgreSQL connection string (uses user config
            when omitted).
        **kwargs: Forwarded to
            :meth:`PostGISConnector.execute_spatial_query`. Accepts
            ``geom_col`` (default ``'geometry'``) and ``crs`` (output CRS,
            applies to row-returning queries).

    Returns:
        GeoDataFrame for row-returning queries, int rowcount for others.

    Raises:
        SpatialQueryError: If the connection is unavailable or the
            query fails.
    """
    with PostGISConnector(connection_string) as connector:
        return connector.execute_spatial_query(query, **kwargs)


def upload_to_duckdb(gdf: GeoDataFrame, table_name: str, db_path: Optional[str] = None, **kwargs) -> None:
    """Upload spatial data to DuckDB (optional).

    Args:
        gdf: GeoDataFrame to upload.
        table_name: Target table name.
        db_path: Path to DuckDB database file (uses user config or
            in-memory when omitted).
        **kwargs: Forwarded to
            :meth:`DuckDBConnector.upload_spatial_data`. Accepts
            ``if_exists`` (``'fail'`` by default; ``'replace'`` or ``'append'``).

    Raises:
        ImportError: If DuckDB is not installed.
        RuntimeError: If upload fails.
    """
    if not DUCKDB_AVAILABLE:
        raise ImportError("DuckDB not available. Install with: pip install duckdb")

    with DuckDBConnector(db_path) as connector:
        connector.upload_spatial_data(gdf, table_name, **kwargs)


def download_from_duckdb(table_name: str, db_path: Optional[str] = None, **kwargs) -> GeoDataFrame:
    """Download spatial data from DuckDB (optional).

    Args:
        table_name: Source table name.
        db_path: Path to DuckDB database file (uses user config or
            in-memory when omitted).
        **kwargs: Forwarded to
            :meth:`DuckDBConnector.download_spatial_data`. Accepts
            ``where_clause`` (optional SQL WHERE fragment) and ``crs``
            (output CRS). ``source_crs`` supplies missing source metadata
            for legacy tables or empty results. Without ``crs``, the
            source CRS is preserved.

    Returns:
        GeoDataFrame with spatial data.

    Raises:
        SpatialQueryError: If the connection is unavailable or the
            query fails.
        ImportError: If DuckDB is not installed.
    """
    if not DUCKDB_AVAILABLE:
        raise ImportError("DuckDB not available. Install with: pip install duckdb")

    with DuckDBConnector(db_path) as connector:
        return connector.download_spatial_data(table_name, **kwargs)


def execute_duckdb_query(query: str, db_path: Optional[str] = None, **kwargs) -> Union[GeoDataFrame, int]:
    """Execute a spatial SQL query on DuckDB (optional).

    Args:
        query: SQL query string.
        db_path: Path to DuckDB database file (uses user config or
            in-memory when omitted).
        **kwargs: Forwarded to
            :meth:`DuckDBConnector.execute_spatial_query`. Accepts
            ``crs`` (output CRS, applies to row-returning queries). WKT
            results assume EPSG:4326. Use download_from_duckdb for stored
            table CRS metadata.

    Returns:
        GeoDataFrame for row-returning queries, int rowcount for others.

    Raises:
        SpatialQueryError: If the connection is unavailable or the
            query fails.
        ImportError: If DuckDB is not installed.
    """
    if not DUCKDB_AVAILABLE:
        raise ImportError("DuckDB not available. Install with: pip install duckdb")

    with DuckDBConnector(db_path) as connector:
        return connector.execute_spatial_query(query, **kwargs)


__all__ = [
    'DUCKDB_AVAILABLE',
    'DuckDBConnector',
    'PostGISConnector',
    'SpatialDataTransformer',
    'SpatialQueryError',
    'convert_spatial_format',
    'download_from_duckdb',
    'download_from_postgis',
    'execute_duckdb_query',
    'execute_postgis_query',
    'read_wkb_geoparquet',
    'upload_to_duckdb',
    'upload_to_postgis'
]
