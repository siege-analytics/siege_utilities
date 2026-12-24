"""
SQL identifier validation + literal escaping for Hive/Spark/PostGIS/DuckDB/Snowflake.

Prevents SQL injection where identifiers (database/table/column names)
must be interpolated into SQL strings -- most dialects don't permit
parameter-bound identifiers, so we validate against a strict allow-list
instead. For value escaping, prefer parameter binding; this module's
:func:`escape_sql_string_literal` is the fallback for cases where the
underlying API genuinely cannot bind (Sedona spatial UDFs, hand-written
SQL files for re-import, etc.).

Originally developed for pure-translation (electinfo/enterprise).
Moved to siege_utilities as shared security-critical infrastructure.
"""

from __future__ import annotations

import re
from typing import Optional, Sequence

__all__ = [
    "escape_sql_string_literal",
    "validate_sql_fragment",
    "validate_sql_identifier",
    "validate_sql_identifier_in",
]


# fullmatch (not ``^...$``): ``$`` matches before a trailing newline, so
# ``"users\n"`` wrongly passed and then named a different object (#1557).
_IDENTIFIER_RE = re.compile(r"[a-zA-Z_][a-zA-Z0-9_]*")

# PostgreSQL silently truncates identifiers to NAMEDATALEN-1 = 63 bytes, so two
# validated names sharing a 63-char prefix collide. This validator is shared
# across dialects with different limits (Spark/Hive/Snowflake allow longer), so
# the cap is OPT-IN per #1557: PostgreSQL callers pass ``max_length=63``.
POSTGRES_IDENTIFIER_LIMIT = 63


def validate_sql_identifier(
    name: str,
    label: str = "identifier",
    *,
    allow_dotted: bool = False,
    max_length: Optional[int] = None,
) -> str:
    """Validate that *name* is a safe SQL identifier.

    Checks that the identifier contains only alphanumeric characters and
    underscores, starts with a letter or underscore, and is non-empty.
    This prevents SQL injection when identifiers must be interpolated
    into SQL strings (e.g., ``CREATE DATABASE {name}``).

    Args:
        name: The identifier to validate (database name, table name, etc.).
        label: Human-readable label for error messages (e.g., "database", "table").
        allow_dotted: If True, accept ``schema.table`` or
            ``catalog.schema.table`` -- every dot-separated component must
            itself be a safe identifier. Defaults to False to preserve
            backwards-compatible single-component behaviour.
        max_length: Optional per-component length cap. ``None`` (default)
            applies no limit, since this validator is shared across dialects
            with different limits. ⚠️ PostgreSQL silently truncates identifiers
            to 63 bytes (``POSTGRES_IDENTIFIER_LIMIT``), so two names sharing a
            63-char prefix collide; PostgreSQL callers should pass
            ``max_length=63`` to reject such names up front.

    Returns:
        The validated identifier (unchanged).

    Raises:
        ValueError: If *name* is empty, structurally invalid, or
            (when ``allow_dotted=False``) contains a dot.

    Examples:
        >>> validate_sql_identifier("electronic_silver", "database")
        'electronic_silver'
        >>> validate_sql_identifier("silver; DROP TABLE --", "database")  # doctest: +ELLIPSIS
        Traceback (most recent call last):
            ...
        ValueError: Invalid SQL database: ...
        >>> validate_sql_identifier("public.users", "table", allow_dotted=True)
        'public.users'
    """
    if not name:
        raise ValueError(f"SQL {label} must not be empty")
    if not isinstance(name, str):
        raise ValueError(f"SQL {label} must be a string, got {type(name).__name__}")
    parts = name.split(".") if allow_dotted else [name]
    for part in parts:
        if not _IDENTIFIER_RE.fullmatch(part):
            raise ValueError(
                f"Invalid SQL {label}: {name!r} -- "
                f"must match [a-zA-Z_][a-zA-Z0-9_]* "
                f"(no spaces, dashes, quotes, newlines, or special characters)"
            )
        if max_length is not None and len(part) > max_length:
            raise ValueError(
                f"SQL {label} {name!r} exceeds the {max_length}-character limit "
                f"(component {part!r} is {len(part)}); on PostgreSQL "
                f"(POSTGRES_IDENTIFIER_LIMIT=63) longer names silently truncate "
                f"and collide."
            )
    return name


def validate_sql_identifier_in(
    name: str,
    allowed: Sequence[str],
    label: str = "identifier",
) -> str:
    """Validate that *name* is both structurally safe AND in *allowed*.

    Use this when the caller has a known set of legal values -- the
    typical case is a column name that must exist on a DataFrame::

        validate_sql_identifier_in(geometry_col, df.columns, "column")

    Raises:
        ValueError: *name* is structurally unsafe OR not in *allowed*.
    """
    validate_sql_identifier(name, label, allow_dotted=False)
    if name not in allowed:
        # Build the sample without sorting raw objects -- a pandas Index
        # with mixed int+str columns is non-comparable and would raise
        # TypeError instead of the documented ValueError.
        sample = sorted(str(a) for a in allowed)[:10]
        more = "..." if len(allowed) > 10 else ""
        raise ValueError(
            f"SQL {label} {name!r} not in allowed set ({sample}{more})"
        )
    return name


_DANGEROUS_SQL_RE = re.compile(
    r"""
    ;                          # statement separator
    | --                       # line comment
    | /\*                      # block comment open
    | \bUNION\b                # UNION injection
    | \bDROP\b                 # DDL
    | \bDELETE\b               # DML mutation
    | \bINSERT\b               # DML mutation
    | \bUPDATE\b               # DML mutation
    | \bALTER\b                # DDL
    | \bCREATE\b               # DDL
    | \bTRUNCATE\b             # DDL
    | \bEXEC\b                 # stored procedure execution
    | \bSELECT\b               # subquery (exfiltration, e.g. IN (SELECT ...))
    | \bINTO\s+OUTFILE\b       # file exfiltration (MySQL)
    | \bINTO\s+DUMPFILE\b      # file exfiltration (MySQL)
    | \bCOPY\b                 # file exfiltration (Postgres/DuckDB)
    | \#                       # MySQL line comment
    """,
    re.IGNORECASE | re.VERBOSE,
)

# Standard SQL single-quoted string literal, with the doubled-quote escape
# (``'o''brien'``). Its CONTENTS are data, not SQL, so the dangerous-keyword
# scan must ignore them — otherwise a legitimate value like ``'Drop Box Inc'``
# or ``'Suite 1; Floor 2'`` is wrongly rejected (#1557). Replacing each literal
# with an empty ``''`` keeps the surrounding structure (and any real ``;``/
# keyword that breaks OUT of a literal) intact for scanning.
_SQL_STRING_LITERAL_RE = re.compile(r"'(?:[^']|'')*'")

# A function call is an identifier immediately followed by ``(``. The
# dangerous-keyword denylist above cannot anticipate every file/environment
# reader a backend exposes: on DuckDB a WHERE fragment can call scalar/table
# functions that read local files and the environment -- ``read_text``,
# ``read_csv``, ``read_parquet``, ``glob``, ``getenv`` -- and on PostgreSQL
# ``pg_read_file``/``lo_import``. Even when the fragment cannot return the data
# directly it acts as a boolean oracle (row returned or not), allowing blind
# exfiltration of any file or environment variable the process can read
# (#1563). Rather than chase a denylist of reader names, take an allowlist
# posture: a free-form fragment is a boolean predicate over columns, literals
# and operators, so NO function call is permitted. The only identifiers
# legitimately followed by ``(`` here are SQL keyword operators that introduce
# a parenthesised group or list; any subquery they would introduce is already
# rejected by the ``SELECT``/``UNION`` keywords in the denylist above.
_FUNCTION_CALL_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(")
_SQL_CALL_KEYWORD_ALLOW = frozenset(
    {
        "in",
        "not",
        "and",
        "or",
        "exists",
        "like",
        "ilike",
        "all",
        "any",
        "some",
        "between",
        "is",
    }
)


def validate_sql_fragment(fragment: str, label: str = "SQL fragment") -> str:
    """Reject SQL fragments containing dangerous structural keywords.

    This is defense-in-depth for cases where a free-form SQL expression
    (e.g. a WHERE clause) must be interpolated into a query string.
    Parameter binding is always preferred; use this only when binding
    is not possible.

    The blocklist catches statement-level injection (semicolons, DDL/DML
    keywords, comments) and, taking an allowlist posture, rejects **any**
    function call -- a free-form predicate needs only columns, literals and
    operators, whereas backend functions such as DuckDB ``read_text``/
    ``getenv``/``glob`` or PostgreSQL ``pg_read_file`` can read local files and
    the environment and turn a WHERE fragment into a blind-exfiltration oracle
    (#1563). It does NOT make arbitrary input safe — callers should still
    prefer parameter-bound structured filters over free-form fragments.

    Args:
        fragment: The SQL fragment to validate.
        label: Human-readable label for error messages.

    Returns:
        The validated fragment (unchanged).

    Raises:
        TypeError: *fragment* is not a string.
        ValueError: *fragment* contains a blocked pattern.

    Examples:
        >>> validate_sql_fragment("state_fips = '06'")
        "state_fips = '06'"
        >>> validate_sql_fragment("1=1; DROP TABLE users--")  # doctest: +ELLIPSIS
        Traceback (most recent call last):
            ...
        ValueError: Dangerous pattern in SQL fragment: ...
    """
    if not isinstance(fragment, str):
        raise TypeError(
            f"validate_sql_fragment: expected str, got {type(fragment).__name__}"
        )
    # Scan with string-literal CONTENTS removed so a keyword or ';' that is
    # merely data inside a quoted value does not trigger a false rejection,
    # while anything that breaks out of a literal is still scanned (#1557).
    scanned = _SQL_STRING_LITERAL_RE.sub("''", fragment)
    match = _DANGEROUS_SQL_RE.search(scanned)
    if match:
        raise ValueError(
            f"Dangerous pattern in {label}: {match.group()!r} — "
            f"raw SQL fragments must not contain DDL/DML keywords, "
            f"semicolons, or comments"
        )
    # Allowlist posture: reject any function call that is not a SQL keyword
    # operator. This blocks file/environment readers (read_text, getenv, glob,
    # read_csv, read_parquet, pg_read_file, lo_import, ...) and any future
    # reader a denylist would miss (#1563).
    for call in _FUNCTION_CALL_RE.finditer(scanned):
        name = call.group(1)
        if name.lower() not in _SQL_CALL_KEYWORD_ALLOW:
            raise ValueError(
                f"Disallowed function call in {label}: {name!r} — raw SQL "
                f"fragments must be a predicate over columns, literals and "
                f"operators only; function calls (including file/environment "
                f"readers such as read_text/getenv/glob) are not permitted. "
                f"Use parameter-bound structured filters instead."
            )
    return fragment


def escape_sql_string_literal(value: str, *, dialect: str = "standard") -> str:
    """SQL-escape a string for use inside single-quoted SQL literals.

    Use sparingly -- parameter binding is always preferred. The cases
    that legitimately need this are:

    * Sedona / Spark-SQL spatial UDFs (``ST_GeomFromText``) where Spark
      parameter substitution doesn't apply uniformly across versions.
    * Hand-written SQL files generated for human inspection / batch
      re-import -- defensive escaping in case the row data is later
      hand-edited.

    The ``standard`` dialect replaces ``'`` with ``''`` and leaves
    backslashes unchanged, as required by PostgreSQL with
    ``standard_conforming_strings=on``. Do not use it for Spark SQL.
    The ``spark``, ``hive``, ``databricks``, ``snowflake`` and ``mysql``
    dialects double backslashes, then backslash-escape single quotes.
    These require backslash escapes to be enabled (Spark's default
    ``spark.sql.parser.escapedStringLiterals=false``; MySQL's
    ``NO_BACKSLASH_ESCAPES`` off).

    NUL bytes are rejected -- most drivers refuse to send them anyway
    and they can split a query in C-string-aware backends.

    Parameters
    ----------
    value : str
        The string to escape.
    dialect : str, optional
        ``"standard"`` (default), ``"spark"``, ``"hive"``,
        ``"databricks"``, ``"snowflake"`` or ``"mysql"`` (case-insensitive).

    Returns
    -------
    str
        Escaped content, without surrounding single quotes.

    Raises
    ------
    TypeError
        *value* is not a string.
    ValueError
        *value* contains a NUL byte or *dialect* is unknown.
    """
    if not isinstance(value, str):
        raise TypeError(
            f"escape_sql_string_literal: expected str, got {type(value).__name__}"
        )
    if "\x00" in value:
        raise ValueError("escape_sql_string_literal: NUL byte in string literal")

    dialect_lower = dialect.lower()
    if dialect_lower in {"spark", "hive", "databricks", "snowflake", "mysql"}:
        value = value.replace("\\", "\\\\")
        return value.replace("'", "\\'")
    if dialect_lower == "standard":
        return value.replace("'", "''")
    raise ValueError(f"escape_sql_string_literal: unknown dialect {dialect!r}")
