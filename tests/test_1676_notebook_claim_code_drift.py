"""Mechanical notebook claim/code-drift gate (#1676).

29/29 notebook execution tests and the hygiene suite can all pass while a
notebook still *advertises* code that no longer exists — a `from
siege_utilities... import X` whose X was renamed/removed is only caught if that
exact notebook executes in a lane whose dependencies are installed. #1661–#1675
found 15 such honesty defects behind green execution.

This is the drift GATE (hard-failing, not a can't-fail advisory — see the
#1986/#2114 report-only contract). It complements execution-success checks:

1. CLAIM/CODE IMPORT-DRIFT (the headline). Every ``from siege_utilities...
   import NAME`` / ``import siege_utilities...`` in a governed notebook must
   resolve against the library. Resolution is **static** (ast over the target
   module's source file) and **stdlib-only** — it never imports the module, so
   a missing optional C-dependency (GDAL, Spark) can never produce a false
   failure, and there is no tool-version coupling. A drifted symbol (renamed /
   removed, with no lazy ``__getattr__`` or star-re-export escape hatch) fails.
2. SCHEMATIC-VS-EXECUTED split: a markdown-only / cluster-required schematic
   notebook must not also sit in an execution lane (else it is miscounted as
   real E2E proof).
3. NO-VACUOUS-EXECUTION: every execution-lane notebook must carry at least one
   non-empty executable code cell.

Deliberately NOT here (dispositioned to the per-notebook #2539/#2567 truth-guard
pass, which is the honest home for semantic claims — a universal mechanical form
would be vacuous or fragile): "a live-data claim has a tested real-call/offline
branch" and "numeric narratives match computed fixtures". Those are per-notebook
judgments, carried incrementally by truth-guard tests, not by this gate.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

import siege_utilities
from tests.test_notebook_hygiene import RE_WRITTEN
from tests.test_notebooks import NOTEBOOK_GROUPS, SCHEMATIC_MARKDOWN_ONLY

REPO_ROOT = Path(__file__).resolve().parents[1]
NOTEBOOKS = REPO_ROOT / "notebooks"
PKG_ROOT = Path(siege_utilities.__file__).resolve().parent

EXECUTION_NOTEBOOKS = sorted({rel for rels in NOTEBOOK_GROUPS.values() for rel in rels})
GOVERNED_NOTEBOOKS = sorted(set(RE_WRITTEN) | set(EXECUTION_NOTEBOOKS))


# --------------------------------------------------------------------------- #
# Static resolution helpers (no imports — ast only)
# --------------------------------------------------------------------------- #
def _module_file(dotted: str) -> Path | None:
    """Map a ``siege_utilities[.a.b]`` dotted path to its source file, or None."""
    parts = dotted.split(".")
    assert parts[0] == "siege_utilities", dotted
    base = PKG_ROOT.joinpath(*parts[1:])
    if base.with_suffix(".py").is_file():
        return base.with_suffix(".py")
    if (base / "__init__.py").is_file():
        return base / "__init__.py"
    return None


def _exported(pyfile: Path) -> tuple[set[str], bool]:
    """Names a module file exports, plus whether it has a lazy/star escape hatch.

    Escape hatch = a module-level ``__getattr__`` (PEP 562 lazy loading) or a
    ``from x import *`` star re-export; either means a name can be provided
    without a static definition, so an unresolved name must not be failed.
    """
    tree = ast.parse(pyfile.read_text(encoding="utf-8"))
    names: set[str] = set()
    escape = False
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    names.add(t.id)
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name):
                names.add(node.target.id)
        elif isinstance(node, ast.ImportFrom):
            if any(a.name == "*" for a in node.names):
                escape = True
            else:
                for a in node.names:
                    names.add(a.asname or a.name)
        elif isinstance(node, ast.Import):
            for a in node.names:
                names.add((a.asname or a.name).split(".")[0])
    # A module-level __getattr__ (PEP 562 lazy loading) can serve any name, so
    # an unresolved name must not be failed. __all__ is deliberately NOT treated
    # as proof of existence: a name listed there but neither defined nor
    # re-imported would itself fail at `from mod import name` — that is exactly
    # the drift this gate must catch, not excuse.
    if "__getattr__" in names:
        escape = True
    return names, escape


def _code_cells(rel: str) -> list[str]:
    path = NOTEBOOKS / rel
    if not path.exists():
        pytest.skip(f"{rel} not present")
    nb = json.loads(path.read_text(encoding="utf-8"))
    return ["".join(c.get("source", [])) for c in nb["cells"] if c.get("cell_type") == "code"]


def _strip_magics(src: str) -> str:
    # Drop Jupyter line magics / shell escapes so the cell parses as Python.
    return "\n".join(
        "" if ln.lstrip().startswith(("%", "!")) else ln
        for ln in src.splitlines()
    )


def _siege_import_claims(rel: str) -> list[tuple[str, tuple[str, ...]]]:
    """(module, (names...)) for every siege_utilities import in the notebook.

    A bare ``import siege_utilities.a.b`` yields (module, ()) — module-existence
    only. ``from siege_utilities.a import x, y`` yields (module, ("x", "y")).
    """
    claims: list[tuple[str, tuple[str, ...]]] = []
    for src in _code_cells(rel):
        try:
            tree = ast.parse(_strip_magics(src))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if mod == "siege_utilities" or mod.startswith("siege_utilities."):
                    if not any(a.name == "*" for a in node.names):
                        claims.append((mod, tuple(a.name for a in node.names)))
            elif isinstance(node, ast.Import):
                for a in node.names:
                    if a.name == "siege_utilities" or a.name.startswith("siege_utilities."):
                        claims.append((a.name, ()))
    return claims


# --------------------------------------------------------------------------- #
# 1. Claim/code import-drift gate
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("rel", GOVERNED_NOTEBOOKS)
def test_notebook_siege_imports_resolve(rel: str) -> None:
    claims = _siege_import_claims(rel)
    drift: list[str] = []
    for module, names in claims:
        pyfile = _module_file(module)
        if pyfile is None:
            drift.append(f"module {module!r} has no source file (import would fail)")
            continue
        if not names:
            continue  # bare `import siege_utilities.x` — module exists, done.
        exported, escape = _exported(pyfile)
        if escape:
            continue  # lazy __getattr__ / star re-export: cannot disprove, don't fail.
        for name in names:
            if name not in exported and _module_file(f"{module}.{name}") is None:
                drift.append(f"{module}.{name} not defined (claimed by `from {module} import {name}`)")
    assert not drift, f"{rel}: notebook advertises drifted siege_utilities code:\n  " + "\n  ".join(drift)


def test_gate_actually_inspects_notebooks() -> None:
    # Guard the guard: if discovery silently found nothing, the parametrized
    # test above would vacuously pass. Pin that we really scan governed
    # notebooks and that at least one carries resolvable siege imports.
    assert len(GOVERNED_NOTEBOOKS) >= 20, GOVERNED_NOTEBOOKS
    total_claims = sum(len(_siege_import_claims(rel)) for rel in GOVERNED_NOTEBOOKS)
    assert total_claims >= 30, total_claims


# --------------------------------------------------------------------------- #
# 2. Schematic-vs-executed split
# --------------------------------------------------------------------------- #
def test_schematic_notebooks_are_not_in_an_execution_lane() -> None:
    overlap = sorted(set(SCHEMATIC_MARKDOWN_ONLY) & set(EXECUTION_NOTEBOOKS))
    assert not overlap, (
        "markdown-only/cluster schematics must not be counted as executed E2E "
        f"proof, but these are in an execution lane: {overlap}"
    )


# --------------------------------------------------------------------------- #
# 3. No-vacuous-execution
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("rel", EXECUTION_NOTEBOOKS)
def test_execution_lane_notebook_has_a_real_code_cell(rel: str) -> None:
    cells = _code_cells(rel)
    assert any(c.strip() for c in cells), (
        f"{rel}: in an execution lane but has no non-empty code cell — it would "
        "'execute' nothing (vacuous success)."
    )
