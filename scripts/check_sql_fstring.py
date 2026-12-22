#!/usr/bin/env python3
"""Class guard for unvetted SQL built by string interpolation (#1563).

Most SQL dialects cannot bind *identifiers* (table/column names), so the
library interpolates them into query strings. That is only safe when the
interpolated value is produced by one of the vetted helpers
(``validate_sql_identifier[_in]``, ``_quote_ident``/``quote_ident``), is an
``int()``/``float()`` cast, or is a module-level constant. A free-form f-string,
``%``-format or ``+``-concatenation whose interpolated expression is none of
those is a potential injection site.

This AST check scans ``siege_utilities/`` for calls to SQL-executing methods
(``.execute``/``.executemany``/``.sql``/``.query``/``.read_sql*``) whose first
positional argument is such a dynamic string, and fails on any instance that is
not in the reviewed allow-list ``scripts/sql_fstring_allowlist.json``. The
allow-list is exact: an unlisted violation fails the check, and a stale
allow-list entry (no longer a violation) also fails, so the list cannot rot.

Usage::

    python3 scripts/check_sql_fstring.py [--root siege_utilities] [--list]

``--list`` prints every flagged instance (listed or not) and exits 0, to help
build or audit the allow-list.

Exit status: 0 when the flagged set equals the allow-list, 1 otherwise.
"""
from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path
from typing import Iterator, Optional

# Methods whose first positional argument is a SQL string.
_SQL_METHODS = frozenset(
    {
        "execute",
        "executemany",
        "sql",
        "query",
        "read_sql",
        "read_sql_query",
        "read_sql_table",
    }
)

# Callables whose return value is a vetted SQL fragment/identifier.
_VETTED_CALLS = frozenset(
    {
        "validate_sql_identifier",
        "validate_sql_identifier_in",
        "_quote_ident",
        "quote_ident",
        "_quote_object_name",
        "int",
        "float",
    }
)

_DEFAULT_ROOT = "siege_utilities"
_ALLOWLIST = Path(__file__).resolve().parent / "sql_fstring_allowlist.json"


def _call_name(node: ast.AST) -> Optional[str]:
    """Return the trailing name of a Call target (``a.b.c`` -> ``c``)."""
    if isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Name):
            return func.id
        if isinstance(func, ast.Attribute):
            return func.attr
    return None


def _is_constant_name(node: ast.AST) -> bool:
    """A Name/Attribute referring to an ALL_CAPS module/class constant."""
    if isinstance(node, ast.Name):
        return node.id.isupper()
    if isinstance(node, ast.Attribute):
        return node.attr.isupper()
    return False


def _is_vetted_value(node: ast.AST) -> bool:
    """Is an interpolated expression a safe source of SQL text?"""
    if isinstance(node, ast.Constant):
        return True
    if _is_constant_name(node):
        return True
    name = _call_name(node)
    if name is not None and name in _VETTED_CALLS:
        return True
    return False


def _dynamic_sql_violation(arg: ast.AST) -> bool:
    """True if *arg* is a dynamic SQL string with an unvetted interpolation."""
    # f-string: flag if ANY formatted value is unvetted.
    if isinstance(arg, ast.JoinedStr):
        for value in arg.values:
            if isinstance(value, ast.FormattedValue) and not _is_vetted_value(value.value):
                return True
        return False
    # ``"... %s ..." % (x, ...)``: flag unless every substituted expr is vetted.
    if isinstance(arg, ast.BinOp) and isinstance(arg.op, ast.Mod):
        if isinstance(arg.left, (ast.Constant, ast.JoinedStr)):
            right = arg.right
            operands = list(right.elts) if isinstance(right, ast.Tuple) else [right]
            return any(not _is_vetted_value(op) for op in operands)
        return False
    # ``base + x + ...``: flag if any added operand is an unvetted non-constant.
    if isinstance(arg, ast.BinOp) and isinstance(arg.op, ast.Add):
        for side in (arg.left, arg.right):
            if isinstance(side, ast.BinOp):
                if _dynamic_sql_violation(side):
                    return True
            elif not _is_vetted_value(side):
                return True
        return False
    return False


def _iter_py_files(root: Path) -> Iterator[Path]:
    for path in sorted(root.rglob("*.py")):
        # Skip vendored/compiled dirs.
        if "__pycache__" in path.parts:
            continue
        yield path


def scan(root: Path) -> list[dict]:
    """Return a list of violation records {file, line, symbol}."""
    violations: list[dict] = []
    repo_root = root.parent
    for path in _iter_py_files(root):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            method = _call_name(node)
            if method not in _SQL_METHODS:
                continue
            if not node.args:
                continue
            if _dynamic_sql_violation(node.args[0]):
                rel = path.relative_to(repo_root).as_posix()
                violations.append(
                    {"file": rel, "line": node.lineno, "method": method}
                )
    return violations


def _key(record: dict) -> str:
    return f"{record['file']}:{record['line']}:{record['method']}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=_DEFAULT_ROOT)
    parser.add_argument(
        "--list", action="store_true", help="print all flagged instances, exit 0"
    )
    args = parser.parse_args()

    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"check_sql_fstring: root not found: {root}", file=sys.stderr)
        return 2

    violations = scan(root)
    flagged = {_key(v): v for v in violations}

    if args.list:
        for key in sorted(flagged):
            print(key)
        print(f"{len(flagged)} flagged interpolation(s)")
        return 0

    allow = {}
    if _ALLOWLIST.exists():
        allow = json.loads(_ALLOWLIST.read_text(encoding="utf-8")).get("allow", {})

    unlisted = sorted(k for k in flagged if k not in allow)
    stale = sorted(k for k in allow if k not in flagged)

    for key in unlisted:
        print(f"UNVETTED SQL interpolation: {key}")
    for key in stale:
        print(f"STALE allow-list entry (no longer a violation): {key}")

    if unlisted or stale:
        print(
            f"FAIL: {len(unlisted)} unlisted SQL interpolation(s); "
            f"{len(stale)} stale allow-list entr(y/ies); "
            f"{len(flagged)} flagged; {len(allow)} allow-listed"
        )
        return 1

    print(
        f"PASS: 0 unlisted SQL interpolations; {len(flagged)} flagged, "
        f"all reviewed in {_ALLOWLIST.name}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
