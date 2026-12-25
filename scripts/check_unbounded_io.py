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
  - psycopg2.connect (param is 'connect_timeout', not 'timeout')
  - gpd/pandas read_file/read_csv/... whose first arg is an http literal or
    http-named variable (no overall timeout via GDAL /vsicurl; download first)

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
import io
import re
import sys
import tokenize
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
# DB connects whose bounding kwarg is not literally ``timeout``. libpq's
# psycopg2.connect uses ``connect_timeout`` (seconds); without it a stalled
# server waits on the OS TCP timeout (#1572).
CONNECT_TARGETS = {"psycopg2.connect": "connect_timeout"}
# DataFrame / geospatial readers that must not read a remote URL directly:
# GDAL's /vsicurl and these readers have no overall timeout, so a stalled
# server hangs the caller. Flagged only when the first argument is an http
# string literal or an http-named variable; download with a bounded timeout
# to a local file first, then read that (#1572).
READ_FUNCS = {
    "read_file", "read_csv", "read_json", "read_parquet", "read_table",
    "read_excel", "read_feather", "read_html", "read_xml", "read_orc",
    "read_stata", "read_sas", "read_spss",
}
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


SCOPE_NODES = (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)


def _parents(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    return {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}


def _nearest_scope(node: ast.AST, parents: dict[ast.AST, ast.AST], *, skip_classes: bool = False) -> ast.AST | None:
    parent = parents.get(node)
    while parent is not None:
        if isinstance(parent, SCOPE_NODES) and not (skip_classes and isinstance(parent, ast.ClassDef)):
            return parent
        parent = parents.get(parent)
    return None


def _scope_imports(scope: ast.AST, parents: dict[ast.AST, ast.AST]) -> tuple[dict[str, str], set[str]]:
    """Return imports and locally bound names, excluding nested scopes."""
    aliases: dict[str, str] = {}
    bound: set[str] = set()
    for node in ast.walk(scope):
        if node is scope or _nearest_scope(node, parents) is not scope:
            continue
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    aliases[alias.asname] = alias.name
                    bound.add(alias.asname)
                else:
                    top = alias.name.split(".")[0]
                    aliases[top] = top
                    bound.add(top)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                if alias.name != "*":
                    name = alias.asname or alias.name
                    aliases[name] = f"{node.module}.{alias.name}"
                    bound.add(name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            bound.add(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(node.name)
        elif isinstance(node, ast.arg):
            bound.add(node.arg)
    return aliases, bound


def _scope_aliases(scope: ast.AST, parents: dict[ast.AST, ast.AST], memo: dict[ast.AST, dict[str, str]]) -> dict[str, str]:
    if scope in memo:
        return memo[scope]
    parent_scope = _nearest_scope(scope, parents, skip_classes=True)
    inherited = _scope_aliases(parent_scope, parents, memo).copy() if parent_scope is not None else {}
    imports, bound = _scope_imports(scope, parents)
    # A parameter, assignment or local import shadows an enclosing import for
    # the whole lexical scope. Only an import in this scope has a known origin.
    for name in bound:
        inherited.pop(name, None)
    inherited.update(imports)
    memo[scope] = inherited
    return inherited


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
    if positional_slot is None:
        return False
    known = 0
    for arg in call.args:
        if isinstance(arg, ast.Starred):
            # An expansion may contribute zero or several arguments; it cannot
            # prove a particular timeout slot unless that slot was already
            # reached by explicit positional arguments.
            return known >= positional_slot
        known += 1
        if known >= positional_slot:
            return True
    return False


def _assigned_names(target: ast.AST) -> set[str]:
    chain = _attr_chain(target)
    if chain:
        return {chain}
    return {node.id for node in ast.walk(target) if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del))}


class _ScopeScanner(ast.NodeVisitor):
    """Scan one lexical scope with path-local Popen receiver bindings."""

    def __init__(self, aliases: dict[str, str], parent_map: dict[ast.AST, ast.AST], scope: ast.AST):
        self.aliases = aliases
        self.parent_map = parent_map
        self.scope = scope
        self.receivers: set[str] = set()
        self.hits: list[tuple[int, str]] = []

    def _is_popen(self, value: ast.AST | None) -> bool:
        return isinstance(value, ast.Call) and _canonical(value.func, self.aliases) == POPEN

    def _bind(self, target: ast.AST | None, popen: bool) -> None:
        if target is None:
            return
        names = _assigned_names(target)
        self.receivers.difference_update(names)
        if popen:
            chain = _attr_chain(target)
            if chain:
                self.receivers.add(chain)

    def visit_Call(self, node: ast.Call) -> None:
        label = _check_call(node, self.aliases, self.receivers)
        if label is not None and not (
            label.startswith("Popen.") and self._in_timeout_except(node)
        ):
            self.hits.append((node.lineno, label))
        self.generic_visit(node)

    def _in_timeout_except(self, node: ast.AST) -> bool:
        """A Popen.communicate()/wait() inside an ``except (...)TimeoutExpired:``
        handler is the correct no-timeout drain after the process was killed
        (#2417); a timeout there would re-raise the very TimeoutExpired being
        handled. Do not flag it."""
        current = self.parent_map.get(node)
        while current is not None:
            if isinstance(current, ast.ExceptHandler) and _handler_catches_timeout_expired(current):
                return True
            current = self.parent_map.get(current)
        return False

    def visit_Assign(self, node: ast.Assign) -> None:
        self.visit(node.value)
        popen = self._is_popen(node.value)
        for target in node.targets:
            self._bind(target, popen)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if node.value is not None:
            self.visit(node.value)
        self._bind(node.target, self._is_popen(node.value))
        self.visit(node.annotation)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        self.visit(node.value)
        self._bind(node.target, False)

    def visit_NamedExpr(self, node: ast.NamedExpr) -> None:
        self.visit(node.value)
        self._bind(node.target, self._is_popen(node.value))

    def visit_Delete(self, node: ast.Delete) -> None:
        for target in node.targets:
            self._bind(target, False)

    def visit_With(self, node: ast.With) -> None:
        for item in node.items:
            self.visit(item.context_expr)
            self._bind(item.optional_vars, self._is_popen(item.context_expr))
        for statement in node.body:
            self.visit(statement)

    visit_AsyncWith = visit_With

    def visit_For(self, node: ast.For) -> None:
        self.visit(node.iter)
        self._bind(node.target, False)
        for statement in node.body:
            self.visit(statement)
        for statement in node.orelse:
            self.visit(statement)

    visit_AsyncFor = visit_For

    def visit_If(self, node: ast.If) -> None:
        self.visit(node.test)
        before = self.receivers.copy()
        body_scanner = self._branch(before)
        for statement in node.body:
            body_scanner.visit(statement)
        else_scanner = self._branch(before)
        for statement in node.orelse:
            else_scanner.visit(statement)
        self.hits.extend(body_scanner.hits)
        self.hits.extend(else_scanner.hits)
        self.receivers = body_scanner.receivers & else_scanner.receivers if node.orelse else before

    def _branch(self, receivers: set[str]) -> _ScopeScanner:
        branch = _ScopeScanner(self.aliases, self.parent_map, self.scope)
        branch.receivers = receivers.copy()
        return branch

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._bind(ast.Name(id=node.name, ctx=ast.Store()), False)
        for expression in [*node.decorator_list, *node.args.defaults, *[d for d in node.args.kw_defaults if d]]:
            self.visit(expression)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._bind(ast.Name(id=node.name, ctx=ast.Store()), False)
        for expression in [*node.decorator_list, *node.bases, *node.keywords]:
            self.visit(expression)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        # Its body is analyzed in its own lexical scope by scan_file.
        for expression in [*node.args.defaults, *[d for d in node.args.kw_defaults if d]]:
            self.visit(expression)


def _first_arg_remote(call: ast.Call) -> bool:
    """True if the call's first positional arg is an http literal or http-named."""
    if not call.args:
        return False
    first = call.args[0]
    if isinstance(first, ast.Constant) and isinstance(first.value, str):
        return "http" in first.value.lower()
    chain = _attr_chain(first)
    return bool(chain) and "http" in chain.lower()


def _handler_catches_timeout_expired(handler: ast.ExceptHandler) -> bool:
    """True if an ``except`` handler catches (subprocess.)TimeoutExpired."""
    caught = handler.type
    candidates = caught.elts if isinstance(caught, ast.Tuple) else ([caught] if caught else [])
    for node in candidates:
        chain = _attr_chain(node)
        if chain and chain.split(".")[-1] == "TimeoutExpired":
            return True
    return False


def _check_call(call: ast.Call, aliases: dict[str, str] | None = None,
                popen_receivers: set[str] | None = None) -> str | None:
    """Return the rule violation label, or None if call is fine."""
    aliases = aliases or {}
    func = call.func
    canonical = _canonical(func, aliases)
    if canonical in TARGETS:
        return None if _has_timeout(call) else canonical

    if canonical in CONNECT_TARGETS:
        kwarg = CONNECT_TARGETS[canonical]
        if any(kw.arg == kwarg for kw in call.keywords):
            return None
        return f"{canonical} (needs {kwarg})"

    if isinstance(func, ast.Attribute) and func.attr in READ_FUNCS and _first_arg_remote(call):
        return f"{func.attr} of a remote URL (download with a timeout first)"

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
    source = path.read_text()
    tree = ast.parse(source, filename=str(path))
    parents = _parents(tree)
    aliases_memo: dict[ast.AST, dict[str, str]] = {}
    comment_lines = {
        token.start[0]
        for token in tokenize.generate_tokens(io.StringIO(source).readline)
        if token.type == tokenize.COMMENT and WAIVER.search(token.string)
    }
    scopes = [node for node in ast.walk(tree) if isinstance(node, SCOPE_NODES)]
    for scope in scopes:
        aliases = _scope_aliases(scope, parents, aliases_memo)
        scanner = _ScopeScanner(aliases, parents, scope)
        body = scope.body if not isinstance(scope, ast.Lambda) else [scope.body]
        for statement in body:
            scanner.visit(statement)
        for lineno, label in scanner.hits:
            if lineno not in comment_lines:
                yield lineno, label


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
