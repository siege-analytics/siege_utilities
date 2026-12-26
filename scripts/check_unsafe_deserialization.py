#!/usr/bin/env python3
"""Reject unsafe deserialization / code-execution sinks in the library (#1590).

A conservative AST guard over ``siege_utilities/`` that fails on any use of a
deserializer that executes arbitrary code from its input, or of ``eval``/
``exec`` on data:

* ``pickle`` / ``cPickle`` / ``_pickle`` / ``cloudpickle`` ``.load`` / ``.loads``
* ``joblib.load``
* ``dill.load`` / ``dill.loads``
* ``marshal.load`` / ``marshal.loads``
* ``shelve.open``
* ``pandas`` / ``DataFrame`` ``.read_pickle`` and ``.to_pickle``
  (``to_pickle`` writes a file whose only reader is the unsafe ``read_pickle``,
  so it is the producer side of the same hazard — #1586 / #1590)
* ``yaml.load`` (without an explicit safe Loader is unsafe; ``safe_load`` is
  fine), ``yaml.unsafe_load``, ``yaml.full_load``
* bare ``eval(...)`` / ``exec(...)`` (``ast.literal_eval`` and ``obj.eval`` are
  not flagged)
* ``xml.etree`` parse entry points (``fromstring`` / ``parse`` / ``iterparse`` /
  ``XML`` / ``fromstringlist``) — they expand internal entities (billion-laughs /
  quadratic-blowup DoS on remote XML, #2600). Route XML parsing through
  ``siege_utilities.core._xml_safety.parse_xml_no_dtd`` (forbids the DOCTYPE), the
  one allow-listed sink. ``ET.tostring`` (serialization) and ``ET.ParseError``
  (attribute access) are not flagged.

Module aliases (``import pickle as pk``) and ``from yaml import load`` style
imports are resolved within each file. ``yaml.safe_load`` and ``json`` are never
flagged.

Reviewed exceptions go in ``ALLOWLIST`` keyed by
``(package-relative path, qualified function, canonical expression)`` with a
justification — mirroring ``check_credential_urls.py`` / the exception-contract
guard. There are none today: the library has no unsafe loads (the pre-8.1
``convert_spatial_format('wkb')`` pandas pickle was removed in #1586).

Run: ``python scripts/check_unsafe_deserialization.py [package-directory] [--list]``
"""

from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

# Modules whose load/loads (or shelve.open) execute arbitrary code.
_PICKLE_MODULES = frozenset({"pickle", "cPickle", "_pickle", "cloudpickle"})
_MODULE_SINKS = {
    "pickle": {"load", "loads"},
    "cPickle": {"load", "loads"},
    "_pickle": {"load", "loads"},
    "cloudpickle": {"load", "loads"},
    "joblib": {"load"},
    "dill": {"load", "loads"},
    "marshal": {"load", "loads"},
    "shelve": {"open"},
    "yaml": {"load", "unsafe_load", "full_load"},
}
_ALL_SINK_MODULES = frozenset(_MODULE_SINKS)

# Method names dangerous regardless of receiver (pandas pickle I/O).
_DISTINCTIVE_METHODS = frozenset({"read_pickle", "to_pickle"})

# Bare-name callables that are dangerous when imported directly
# (``from pickle import loads`` / ``from yaml import load``).
_DANGEROUS_IMPORTED_NAMES = {
    ("pickle", "load"), ("pickle", "loads"),
    ("cPickle", "load"), ("cPickle", "loads"),
    ("_pickle", "load"), ("_pickle", "loads"),
    ("cloudpickle", "load"), ("cloudpickle", "loads"),
    ("joblib", "load"),
    ("dill", "load"), ("dill", "loads"),
    ("marshal", "load"), ("marshal", "loads"),
    ("shelve", "open"),
    ("yaml", "load"), ("yaml", "unsafe_load"), ("yaml", "full_load"),
    ("pandas", "read_pickle"),
}

# xml.etree parse entry points expand internal entities (billion-laughs /
# quadratic-blowup DoS on remote or caller-influenced XML — #2600). The stdlib
# does NOT resolve external entities, so this is a resource-exhaustion DoS, not
# XXE. Every such site must route through siege_utilities.core._xml_safety
# (parse_xml_no_dtd), which forbids the DOCTYPE and so cannot expand entities.
_ETREE_MODULES = frozenset({
    "xml.etree.ElementTree", "xml.etree.cElementTree",
})
_ETREE_SINKS = frozenset({
    "fromstring", "fromstringlist", "parse", "iterparse", "XML",
    "XMLPullParser",
})

# (package-relative path, qualified function, canonical expression): reason.
ALLOWLIST: dict[tuple[str, str, str], str] = {
    (
        "core/_xml_safety.py",
        "parse_xml_no_dtd",
        "xml.etree.ElementTree.fromstring()",
    ): (
        "The single hardened XML entry point (#2600): parse_xml_no_dtd runs a "
        "standalone expat guard that raises at the DOCTYPE declaration start "
        "(before any entity is defined or expanded) and only then calls "
        "ElementTree.fromstring on a document proven to have no DTD. This is the "
        "sanctioned sink every other XML boundary must route through."
    ),
}


class _Finding:
    __slots__ = ("path", "lineno", "qualname", "expr")

    def __init__(self, path: str, lineno: int, qualname: str, expr: str):
        self.path = path
        self.lineno = lineno
        self.qualname = qualname
        self.expr = expr

    def key(self) -> tuple[str, str, str]:
        return (self.path, self.qualname, self.expr)


class _Visitor(ast.NodeVisitor):
    def __init__(self, relpath: str):
        self.relpath = relpath
        self.findings: list[_Finding] = []
        self._scope: list[str] = []
        # alias -> canonical module name (e.g. {"pk": "pickle", "yaml": "yaml"})
        self._module_alias: dict[str, str] = {}
        # bare name -> (module, func) for `from mod import func [as name]`
        self._imported_name: dict[str, tuple[str, str]] = {}
        # dotted names / aliases that refer to an xml.etree module
        # (e.g. {"ET", "xml.etree.ElementTree"})
        self._etree_names: set[str] = set()
        # bare names imported from an etree module that are themselves sinks
        # (e.g. `from xml.etree.ElementTree import fromstring`)
        self._etree_imported_sink: dict[str, str] = {}

    # --- scope tracking (for qualname) ---
    def _enter(self, node):
        self._scope.append(node.name)
        self.generic_visit(node)
        self._scope.pop()

    visit_FunctionDef = _enter
    visit_AsyncFunctionDef = _enter
    visit_ClassDef = _enter

    def _qualname(self) -> str:
        return ".".join(self._scope) if self._scope else "<module>"

    # --- import resolution ---
    def visit_Import(self, node: ast.Import):
        for alias in node.names:
            top = alias.name.split(".")[0]
            if top in _ALL_SINK_MODULES or top == "pandas":
                self._module_alias[alias.asname or alias.name] = top
            if alias.name in _ETREE_MODULES:
                # `import xml.etree.ElementTree [as ET]`
                self._etree_names.add(alias.asname or alias.name)
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom):
        mod = (node.module or "").split(".")[0]
        if mod in _ALL_SINK_MODULES or mod == "pandas":
            for alias in node.names:
                self._imported_name[alias.asname or alias.name] = (mod, alias.name)
        full = node.module or ""
        if full in _ETREE_MODULES:
            # `from xml.etree.ElementTree import fromstring / ElementTree`
            for alias in node.names:
                if alias.name in _ETREE_SINKS:
                    self._etree_imported_sink[alias.asname or alias.name] = alias.name
        elif full == "xml.etree":
            # `from xml.etree import ElementTree [as ET]`
            for alias in node.names:
                if alias.name in ("ElementTree", "cElementTree"):
                    self._etree_names.add(alias.asname or alias.name)
        self.generic_visit(node)

    # --- call detection ---
    def visit_Call(self, node: ast.Call):
        self._check_call(node)
        self.generic_visit(node)

    def _record(self, node, expr: str):
        self.findings.append(
            _Finding(self.relpath, node.lineno, self._qualname(), expr)
        )

    def _check_call(self, node: ast.Call):
        func = node.func
        if isinstance(func, ast.Attribute):
            method = func.attr
            # distinctive methods (pandas pickle I/O) — flag on any receiver
            if method in _DISTINCTIVE_METHODS:
                self._record(node, f"{_recv(func.value)}.{method}()")
                return
            # module.sink() where module is a tracked alias of a sink module
            recv = func.value
            if isinstance(recv, ast.Name):
                canonical = self._module_alias.get(recv.id, recv.id)
                sinks = _MODULE_SINKS.get(canonical)
                if sinks and method in sinks:
                    self._record(node, f"{canonical}.{method}()")
                    return
            # xml.etree parse sink via a tracked module alias or dotted path
            # (#2600): e.g. ``ET.fromstring(...)`` / ``xml.etree.ElementTree.parse(...)``
            if method in _ETREE_SINKS and _recv(recv) in self._etree_names:
                self._record(node, f"xml.etree.ElementTree.{method}()")
                return
        elif isinstance(func, ast.Name):
            name = func.id
            # bare eval()/exec() on data
            if name in ("eval", "exec"):
                self._record(node, f"{name}()")
                return
            # `from pickle import loads` etc., used as a bare call
            origin = self._imported_name.get(name)
            if origin and origin in _DANGEROUS_IMPORTED_NAMES:
                self._record(node, f"{origin[0]}.{origin[1]}() (imported as {name})")
                return
            # `from xml.etree.ElementTree import fromstring` used bare (#2600)
            etree_sink = self._etree_imported_sink.get(name)
            if etree_sink:
                self._record(node, f"xml.etree.ElementTree.{etree_sink}()")
                return


def _recv(node) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_recv(node.value)}.{node.attr}"
    return "<expr>"


def _scan_file(path: Path, root: Path) -> list[_Finding]:
    rel = str(path.relative_to(root))
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (SyntaxError, UnicodeDecodeError) as exc:  # pragma: no cover
        print(f"ERROR: could not parse {rel}: {exc}", file=sys.stderr)
        return [_Finding(rel, 0, "<parse-error>", str(exc))]
    v = _Visitor(rel)
    v.visit(tree)
    return v.findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "package", nargs="?", default="siege_utilities",
        help="package directory to scan (default: siege_utilities)",
    )
    parser.add_argument(
        "--list", action="store_true",
        help="list every detected sink (listed and unlisted)",
    )
    args = parser.parse_args(argv)

    root = Path(args.package)
    if not root.exists():
        print(f"ERROR: package directory not found: {root}", file=sys.stderr)
        return 2
    # Resolve relative paths against the package's parent so ALLOWLIST keys are
    # stable package-relative paths regardless of the cwd.
    base = root if root.is_dir() else root.parent

    findings: list[_Finding] = []
    for py in sorted(base.rglob("*.py")):
        findings.extend(_scan_file(py, base))

    unlisted = [f for f in findings if f.key() not in ALLOWLIST]

    if args.list:
        for f in findings:
            tag = "ALLOWLISTED" if f.key() in ALLOWLIST else "UNLISTED"
            print(f"  [{tag}] {f.path}:{f.lineno} {f.qualname} -- {f.expr}")
        print(
            f"sinks found: {len(findings)}; unlisted: {len(unlisted)}; "
            f"allow-listed: {len(findings) - len(unlisted)}"
        )

    if unlisted:
        print(
            f"\nUnsafe-deserialization guard FAILED: {len(unlisted)} unlisted "
            f"sink(s). Remove them, use a safe loader (yaml.safe_load, "
            f"GeoParquet/JSON, ast.literal_eval), or add a justified ALLOWLIST "
            f"entry in scripts/check_unsafe_deserialization.py.",
            file=sys.stderr,
        )
        for f in unlisted:
            print(f"  {f.path}:{f.lineno} {f.qualname} -- {f.expr}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
