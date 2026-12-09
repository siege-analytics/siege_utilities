#!/usr/bin/env python3
"""Scan a Python tree for blocking I/O calls that lack a timeout kwarg.

Evidence-gathering tool for the v2.6.0 writing-code:15 rule. Run against
any Python repo:

    python3 scan_unbounded_io.py <path> [--exclude-tests]

Reports each violation as ``<path>:<line>: <call> -- missing timeout``
and exits 1 if any violations are found, 0 otherwise.

The scanner is conservative: it flags only the well-known surfaces
listed below where 'timeout' is the canonical kwarg name. False
positives are preferred to false negatives -- a reviewer can dismiss a
false positive with a one-line comment; a false negative ships a bug.

Targeted surfaces:
  - subprocess.{run,call,check_call,check_output}
  - Popen.communicate / Popen.wait, on objects bound from subprocess.Popen(...)
    (by assignment, ``with ... as``, or called directly on the Popen call)
  - requests.{get,post,put,delete,head,patch,request}
  - httpx.{get,post,...}
  - urllib.request.urlopen
  - socket.create_connection
  - sqlite3.connect (param is also 'timeout')

Import aliases are resolved per file: ``import subprocess as sp``,
``from subprocess import run, Popen``, ``from urllib.request import
urlopen`` and similar forms are matched like the dotted names above.
A name that no import in the file binds is taken literally, as before.

A timeout passed positionally counts (``p.wait(5)``, ``p.communicate(data,
10)``). A reviewed exception is waived with a comment on the call's line:
``# unbounded-io: ok -- <reason>``; the reason must not be empty.
"""
from __future__ import annotations

import argparse
import ast
import re
import sys
from pathlib import Path
from typing import Iterator


SUBPROCESS_FUNCS = {"run", "call", "check_call", "check_output"}
REQUESTS_FUNCS = {"get", "post", "put", "delete", "head", "patch", "request"}
HTTPX_FUNCS = REQUESTS_FUNCS

# Canonical dotted call targets that must carry a timeout.
TARGETS = (
    {f"subprocess.{f}" for f in SUBPROCESS_FUNCS}
    | {f"requests.{f}" for f in REQUESTS_FUNCS}
    | {f"httpx.{f}" for f in HTTPX_FUNCS}
    | {"urllib.request.urlopen", "socket.create_connection", "sqlite3.connect"}
)
POPEN = "subprocess.Popen"
# Popen method -> number of positional arguments that reach ``timeout``.
POPEN_METHODS = {"communicate": 2, "wait": 1}

WAIVER = re.compile(r"#\s*unbounded-io:\s*ok\s*--\s*\S")


def _attr_chain(node: ast.AST) -> str | None:
    """Return a dotted chain for Name/Attribute nodes, or None."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return None


def _import_aliases(tree: ast.AST) -> dict[str, str]:
    """Map each name bound by an import in *tree* to its dotted origin."""
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    aliases[alias.asname] = alias.name
                else:
                    top = alias.name.split(".")[0]
                    aliases[top] = top
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                if alias.name != "*":
                    aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return aliases


def _canonical(func: ast.AST, aliases: dict[str, str]) -> str | None:
    """Resolve a call's function to its dotted origin through import aliases."""
    chain = _attr_chain(func)
    if chain is None:
        return None
    head, _, rest = chain.partition(".")
    origin = aliases.get(head, head)
    return f"{origin}.{rest}" if rest else origin


def _has_timeout(call: ast.Call, positional_slot: int | None = None) -> bool:
    if any(kw.arg == "timeout" for kw in call.keywords):
        return True  # explicit timeout present (incl. timeout=None)
    return positional_slot is not None and len(call.args) >= positional_slot


def _popen_receivers(tree: ast.AST, aliases: dict[str, str]) -> set[str]:
    """Return the dotted names bound to a ``subprocess.Popen(...)`` call."""
    receivers: set[str] = set()

    def is_popen(value: ast.AST | None) -> bool:
        return isinstance(value, ast.Call) and _canonical(value.func, aliases) == POPEN

    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and is_popen(node.value):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            receivers.update(c for c in map(_attr_chain, targets) if c)
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                if is_popen(item.context_expr) and item.optional_vars is not None:
                    chain = _attr_chain(item.optional_vars)
                    if chain:
                        receivers.add(chain)
    return receivers


def _check_call(call: ast.Call, aliases: dict[str, str] | None = None,
                popen_receivers: set[str] | None = None) -> str | None:
    """Return the rule violation label, or None if call is fine."""
    aliases = aliases or {}
    func = call.func
    canonical = _canonical(func, aliases)
    if canonical in TARGETS:
        return None if _has_timeout(call) else canonical

    if isinstance(func, ast.Attribute) and func.attr in POPEN_METHODS:
        receiver = func.value
        on_popen = (
            (isinstance(receiver, ast.Call) and _canonical(receiver.func, aliases) == POPEN)
            or _attr_chain(receiver) in (popen_receivers or set())
        )
        if on_popen and not _has_timeout(call, POPEN_METHODS[func.attr]):
            return f"Popen.{func.attr}"
    return None


def scan_file(path: Path) -> Iterator[tuple[int, str]]:
    try:
        source = path.read_text()
        tree = ast.parse(source, filename=str(path))
    except (SyntaxError, UnicodeDecodeError):
        return
    lines = source.splitlines()
    aliases = _import_aliases(tree)
    receivers = _popen_receivers(tree, aliases)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            label = _check_call(node, aliases, receivers)
            if label is None:
                continue
            line = lines[node.lineno - 1] if node.lineno <= len(lines) else ""
            if WAIVER.search(line):
                continue
            yield node.lineno, label


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    p.add_argument("--exclude-tests", action="store_true",
                   help="Skip tests/, test_*.py, *_test.py")
    p.add_argument("--exclude", action="append", default=[],
                   help="Glob to exclude (repeatable)")
    args = p.parse_args(argv)

    total = 0
    files_with_violations = 0
    for py in sorted(args.root.rglob("*.py")):
        rel = py.relative_to(args.root)
        if any(rel.match(g) for g in args.exclude):
            continue
        if args.exclude_tests and (
            rel.parts and rel.parts[0] == "tests"
            or py.name.startswith("test_")
            or py.name.endswith("_test.py")
        ):
            continue
        hits = list(scan_file(py))
        if hits:
            files_with_violations += 1
            for line, label in hits:
                print(f"{rel}:{line}: {label} -- missing timeout=")
                total += 1
    print(f"\n--- summary: {total} violation(s) across {files_with_violations} file(s) ---",
          file=sys.stderr)
    return 1 if total else 0


if __name__ == "__main__":
    raise SystemExit(main())
