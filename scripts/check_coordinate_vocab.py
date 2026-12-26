#!/usr/bin/env python3
"""Fail CI if any emitter ships a non-canonical coordinate column name (#2596).

Coordinate columns are **``lat`` / ``lon``** library-wide (matches
``geocoding.get_coordinates`` → ``(lat, lon)``, ``GeocodingResult`` fields, and
``BatchGeocodingResult.to_dataframe``). Divergent synonyms (``latitude`` /
``longitude`` / ``lng`` / ``long`` / ``x_coord`` / ``y_coord`` / the
``nominatim_*`` forms) drift back in one serializer at a time; this guard is the
durable "no stragglers" backstop (same discipline as the exception-contract
and SQL-f-string gates).

It AST-scans ``siege_utilities/`` for a banned coordinate name used in an
**emitter context** — a context that names an *output* column:

* a key in a dict literal (``{"latitude": ...}``),
* a value in a dict literal (a rename map target, ``{"LAT": "latitude"}``),
* the constant subscript of an assignment target (``df["latitude"] = ...``),
* a string element of a ``*COLUMNS``/``*COLS`` list, or a ``columns=[...]`` arg.

Role-label strings (``_check_coordinate(x, 90, "latitude", ...)``), reader
parameter *keywords* (``latitude_column=...``), and prose/docstrings are NOT
emitter contexts and are not flagged.

Reviewed exceptions (external-API payloads whose keys we do not own, and the
separately-scoped legacy outputs #2619) go in ``ALLOWLIST`` keyed by
``(package-relative path, qualified function, banned name)`` — qualname-keyed,
not line-pinned, so it is robust to edits above a site.

Pure-AST, stdlib only — no pandas / tool-version coupling.

Run: ``python scripts/check_coordinate_vocab.py [package-directory] [--list]``
"""
from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

# Non-canonical coordinate column names. Canonical is lat / lon.
BANNED = frozenset({
    "latitude", "longitude", "lng", "long",
    "x_coord", "y_coord", "nominatim_lat", "nominatim_lng",
})

# (package-relative path, qualified function, banned name): justification.
# Qualname-keyed (not line-pinned) so edits above a site don't invalidate it.
ALLOWLIST: dict[tuple[str, str, str], str] = {
    # #2619 (separately scoped): the SpatiaLiteCache row dicts and the legacy
    # use_nominatim_geocoder JSON keep latitude/longitude + nominatim_* until the
    # legacy functional-layer output unification is done.
    ("geo/geocoding.py", "SpatiaLiteCache.get_geocode", "latitude"): "#2619 legacy SpatiaLiteCache row dict; out of #2596 scope.",
    ("geo/geocoding.py", "SpatiaLiteCache.get_geocode", "longitude"): "#2619 legacy SpatiaLiteCache row dict; out of #2596 scope.",
    ("geo/geocoding.py", "SpatiaLiteCache.get_geocodes_in_bbox", "latitude"): "#2619 legacy SpatiaLiteCache row dict; out of #2596 scope.",
    ("geo/geocoding.py", "SpatiaLiteCache.get_geocodes_in_bbox", "longitude"): "#2619 legacy SpatiaLiteCache row dict; out of #2596 scope.",
    ("geo/geocoding.py", "use_nominatim_geocoder", "nominatim_lat"): "#2619 legacy use_nominatim_geocoder JSON keys; out of #2596 scope.",
    ("geo/geocoding.py", "use_nominatim_geocoder", "nominatim_lng"): "#2619 legacy use_nominatim_geocoder JSON keys; out of #2596 scope.",
}


class _Finding:
    __slots__ = ("path", "lineno", "qualname", "name")

    def __init__(self, path, lineno, qualname, name):
        self.path = path
        self.lineno = lineno
        self.qualname = qualname
        self.name = name

    def key(self):
        return (self.path, self.qualname, self.name)


class _Visitor(ast.NodeVisitor):
    def __init__(self, relpath: str):
        self.relpath = relpath
        self.findings: list[_Finding] = []
        self._scope: list[str] = []

    def _enter(self, node):
        self._scope.append(node.name)
        self.generic_visit(node)
        self._scope.pop()

    visit_FunctionDef = _enter
    visit_AsyncFunctionDef = _enter
    visit_ClassDef = _enter

    def _qualname(self) -> str:
        return ".".join(self._scope) if self._scope else "<module>"

    @staticmethod
    def _banned_str(node) -> str | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                and node.value in BANNED:
            return node.value
        return None

    def _record(self, node, name: str):
        self.findings.append(_Finding(self.relpath, node.lineno, self._qualname(), name))

    def visit_Dict(self, node: ast.Dict):
        for k in node.keys:
            name = self._banned_str(k)
            if name:
                self._record(k, name)
        for v in node.values:
            name = self._banned_str(v)
            if name:
                self._record(v, name)
        self.generic_visit(node)

    def _flag_list_elts(self, value):
        if isinstance(value, (ast.List, ast.Tuple)):
            for elt in value.elts:
                name = self._banned_str(elt)
                if name:
                    self._record(elt, name)

    def visit_Assign(self, node: ast.Assign):
        for tgt in node.targets:
            # df["latitude"] = ...  (subscript-assign emits a column)
            if isinstance(tgt, ast.Subscript):
                name = self._banned_str(tgt.slice)
                if name:
                    self._record(tgt, name)
            # _COLUMNS = [...]  (a column-name list)
            if isinstance(tgt, ast.Name) and (
                "COLUMN" in tgt.id.upper() or "COLS" in tgt.id.upper()
            ):
                self._flag_list_elts(node.value)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call):
        # pd.DataFrame(..., columns=[...]) / rename-style columns= argument
        for kw in node.keywords:
            if kw.arg == "columns":
                self._flag_list_elts(kw.value)
        self.generic_visit(node)


def _scan(path: Path, root: Path) -> list[_Finding]:
    rel = str(path.relative_to(root))
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (SyntaxError, UnicodeDecodeError) as exc:  # pragma: no cover
        print(f"ERROR: could not parse {rel}: {exc}", file=sys.stderr)
        return [_Finding(rel, 0, "<parse-error>", str(exc))]
    v = _Visitor(rel)
    v.visit(tree)
    return v.findings


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", nargs="?", default="siege_utilities")
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args(argv)

    root = Path(args.package)
    if not root.exists():
        print(f"ERROR: package directory not found: {root}", file=sys.stderr)
        return 2

    findings: list[_Finding] = []
    for py in sorted(root.rglob("*.py")):
        findings.extend(_scan(py, root))

    unlisted = [f for f in findings if f.key() not in ALLOWLIST]

    if args.list:
        for f in findings:
            tag = "ALLOWLISTED" if f.key() in ALLOWLIST else "UNLISTED"
            print(f"  [{tag}] {f.path}:{f.lineno} {f.qualname} -- coordinate column {f.name!r}")
        print(f"coordinate-column emitters: {len(findings)}; unlisted: {len(unlisted)}; "
              f"allow-listed: {len(findings) - len(unlisted)}")

    if unlisted:
        print(
            f"\nCoordinate-vocab guard FAILED: {len(unlisted)} emitter(s) ship a "
            f"non-canonical coordinate column name (#2596). Use canonical lat/lon, "
            f"or add a justified ALLOWLIST entry in scripts/check_coordinate_vocab.py.",
            file=sys.stderr,
        )
        for f in unlisted:
            print(f"  {f.path}:{f.lineno} {f.qualname} -- {f.name!r}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
