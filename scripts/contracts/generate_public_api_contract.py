#!/usr/bin/env python3
"""
Generate a deterministic public API contract manifest for a Python package.

Every public top-level name is recorded with its runtime kind and signature.
Names that the package exports lazily (its ``_LAZY_IMPORTS`` registry) also
get a ``static_signature`` read from the source with ``ast``. The runtime
object of a lazy name can be the package's optional-dependency wrapper, whose
signature is always ``(*args, **kwargs)`` when an extra is not installed; the
static signature does not depend on which extras are installed, so the
comparison can still see a changed parameter or default (#2087).

The manifest also records the environment it was generated in: the Python
version and platform, which extras of the distribution are installed, and
how many names resolved only to an optional-dependency wrapper.
"""

from __future__ import annotations

import argparse
import ast
import inspect
import json
import platform
import re
import sys
from datetime import datetime, timezone
from importlib import import_module
from importlib import metadata as importlib_metadata
from pathlib import Path
from typing import Any, Dict, List, Optional

# Public subpackages that re-export names through their own lazy registry and
# whose public surface is tracked alongside the top-level package (#2072).
# Their symbols are merged into the contract under ``<subpackage>:<name>`` keys
# (e.g. ``geo:CrosswalkUnavailable``) so the existing comparator, allow-list and
# release-impact machinery apply to them unchanged. This is a module constant,
# not a CLI flag, so the baseline and candidate contracts always track the same
# set. A subpackage that cannot be imported in one environment (for example a
# brand-new subpackage absent from the published baseline) is skipped there,
# which correctly surfaces its whole surface as additions on the other side.
_TRACKED_SUBPACKAGES = ("geo",)

# Separator between a tracked subpackage's short name and a symbol name in the
# merged contract keys. Chosen so it cannot occur in a Python identifier.
_SUBPACKAGE_SEP = ":"

# Bound the re-export chain followed when resolving a lazy name statically.
_MAX_STATIC_DEPTH = 8
_REQUIREMENT_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")
_EXTRA_MARKER = re.compile(r"""extra\s*==\s*["']([^"']+)["']""")


def _safe_signature(obj: Any) -> str | None:
    """Return a stable string signature when available."""
    try:
        return str(inspect.signature(obj))
    except (TypeError, ValueError):
        return None


def _symbol_kind(obj: Any) -> str:
    if inspect.isclass(obj):
        return "class"
    if inspect.isfunction(obj):
        return "function"
    if inspect.ismethod(obj):
        return "method"
    if inspect.isbuiltin(obj):
        return "builtin"
    if callable(obj):
        return "callable"
    return type(obj).__name__


def _is_dependency_wrapper(obj: Any) -> bool:
    """True for the package's optional-dependency stand-in, not the real object."""
    return bool(getattr(obj, "__siege_optional_dependency_wrapper__", False))


# --- static (source) signatures ----------------------------------------------


def _render_function(node: ast.AST, drop_first: bool = False) -> str:
    args = node.args
    if drop_first:
        args = ast.arguments(
            posonlyargs=list(args.posonlyargs),
            args=list(args.args),
            vararg=args.vararg,
            kwonlyargs=list(args.kwonlyargs),
            kw_defaults=list(args.kw_defaults),
            kwarg=args.kwarg,
            defaults=list(args.defaults),
        )
        if args.posonlyargs:
            args.posonlyargs.pop(0)
        elif args.args:
            args.args.pop(0)
    rendered = f"({ast.unparse(args)})"
    if node.returns is not None:
        rendered += f" -> {ast.unparse(node.returns)}"
    return rendered


def _render_class(node: ast.ClassDef) -> str:
    for item in node.body:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == "__init__":
            return "class" + _render_function(item, drop_first=True)
    # No explicit __init__: record the class fields and bases, which is what
    # a dataclass, pydantic model or exception subclass is built from.
    fields = [ast.unparse(item) for item in node.body if isinstance(item, ast.AnnAssign)]
    bases = [ast.unparse(base) for base in node.bases] + [ast.unparse(k) for k in node.keywords]
    return f"class[{', '.join(bases)}]{{{'; '.join(fields)}}}"


def _top_level_statements(body: List[ast.stmt]):
    """Yield module-level statements, including those inside if/try/with blocks."""
    for statement in body:
        yield statement
        if isinstance(statement, ast.If):
            yield from _top_level_statements(statement.body)
            yield from _top_level_statements(statement.orelse)
        elif isinstance(statement, ast.Try):
            yield from _top_level_statements(statement.body)
            for handler in statement.handlers:
                yield from _top_level_statements(handler.body)
            yield from _top_level_statements(statement.orelse)
            yield from _top_level_statements(statement.finalbody)
        elif isinstance(statement, ast.With):
            yield from _top_level_statements(statement.body)


def _module_file(package_dir: Path, module: str) -> Optional[Path]:
    parts = [part for part in module.split(".") if part]
    if not parts:
        candidate = package_dir / "__init__.py"
        return candidate if candidate.is_file() else None
    as_module = package_dir.joinpath(*parts).with_suffix(".py")
    if as_module.is_file():
        return as_module
    as_package = package_dir.joinpath(*parts, "__init__.py")
    return as_package if as_package.is_file() else None


def _resolve_import(current: str, level: int, target: Optional[str], package_name: str) -> Optional[str]:
    """Return a module path relative to the package root, or None if outside it."""
    if level == 0:
        if target is None:
            return None
        if target == package_name:
            return ""
        prefix = package_name + "."
        return target[len(prefix):] if target.startswith(prefix) else None
    # ``current`` names a module, with a package's __init__ spelled
    # ``<package>.__init__``; level 1 is the module's own package.
    current_parts = [part for part in current.split(".") if part]
    if level > len(current_parts):
        return None
    base = current_parts[: len(current_parts) - level]
    if target:
        base = base + target.split(".")
    return ".".join(base)


def static_signature(package_dir: Path, package_name: str, module: str, attr: str,
                     depth: int = 0) -> Optional[str]:
    """Return the source signature of ``module.attr``, following re-exports."""
    if depth > _MAX_STATIC_DEPTH:
        return None
    path = _module_file(package_dir, module)
    if path is None:
        return None
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, SyntaxError, UnicodeDecodeError, ValueError):
        return None
    # For a package __init__, relative imports resolve against the package itself.
    if path.name == "__init__.py":
        current = f"{module}.__init__" if module else "__init__"
    else:
        current = module

    found: List[str] = []
    for statement in _top_level_statements(tree.body):
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)) and statement.name == attr:
            found.append(_render_function(statement))
        elif isinstance(statement, ast.ClassDef) and statement.name == attr:
            found.append(_render_class(statement))
        elif isinstance(statement, ast.ImportFrom):
            for alias in statement.names:
                if (alias.asname or alias.name) != attr:
                    continue
                source = _resolve_import(current, statement.level, statement.module, package_name)
                if source is None:
                    continue
                resolved = static_signature(package_dir, package_name, source, alias.name, depth + 1)
                if resolved is not None:
                    found.append(resolved)
        elif isinstance(statement, ast.Assign) and isinstance(statement.value, ast.Dict):
            # If this dict IS the attribute (e.g. ``SAMPLE_DATASETS = {...}``),
            # it is a module-level constant, not a lazy registry; record its
            # kind like any other constant and do not scan its keys (#2072 —
            # without this, a dict constant whose name matches `attr` lost its
            # ``constant[Dict]`` static signature and read as unverified).
            if any(isinstance(t, ast.Name) and t.id == attr for t in statement.targets):
                found.append(f"constant[{type(statement.value).__name__}]")
                continue
            # Otherwise it is a subpackage's dict-literal lazy registry, e.g.
            #   _LAZY_IMPORTS = {'apply_crosswalk': '.crosswalk_processor', ...}
            # mapping a name to a module-path string (attr == the key) or to a
            # (module, attr, ...) tuple. Follow the entry whose key is `attr`
            # so re-exports through a nested lazy registry still resolve (#2072).
            for key, val in zip(statement.value.keys, statement.value.values):
                if not (isinstance(key, ast.Constant) and key.value == attr):
                    continue
                if isinstance(val, ast.Constant) and isinstance(val.value, str):
                    mod_str, target_attr = val.value, attr
                elif (isinstance(val, (ast.Tuple, ast.List)) and val.elts
                      and isinstance(val.elts[0], ast.Constant)
                      and isinstance(val.elts[0].value, str)):
                    mod_str = val.elts[0].value
                    target_attr = (
                        val.elts[1].value
                        if len(val.elts) > 1 and isinstance(val.elts[1], ast.Constant)
                        and isinstance(val.elts[1].value, str)
                        else attr
                    )
                else:
                    continue
                level = len(mod_str) - len(mod_str.lstrip("."))
                source = _resolve_import(current, level, mod_str.lstrip(".") or None, package_name)
                if source is None:
                    continue
                resolved = static_signature(package_dir, package_name, source, target_attr, depth + 1)
                if resolved is not None:
                    found.append(resolved)
        elif isinstance(statement, (ast.Assign, ast.AnnAssign)):
            targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
            if not any(isinstance(t, ast.Name) and t.id == attr for t in targets) or statement.value is None:
                continue
            if isinstance(statement.value, ast.Name):
                resolved = static_signature(package_dir, package_name, module, statement.value.id, depth + 1)
                if resolved is not None:
                    found.append(resolved)
            else:
                # A module-level constant: record its kind, not its value,
                # which the runtime contract never compared either.
                found.append(f"constant[{type(statement.value).__name__}]")
        elif isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call):
            # A subpackage's own lazy registry, e.g. ``_register(['Name'], '.module')``.
            call = statement.value
            if len(call.args) < 2:
                continue
            names, target = call.args[0], call.args[1]
            if not (isinstance(names, (ast.List, ast.Tuple)) and isinstance(target, ast.Constant)
                    and isinstance(target.value, str)):
                continue
            if not any(isinstance(e, ast.Constant) and e.value == attr for e in names.elts):
                continue
            level = len(target.value) - len(target.value.lstrip("."))
            source = _resolve_import(current, level, target.value.lstrip(".") or None, package_name)
            if source is None:
                continue
            resolved = static_signature(package_dir, package_name, source, attr, depth + 1)
            if resolved is not None:
                found.append(resolved)
    if not found:
        return None
    # Conditional definitions (try/except fallbacks) are all recorded, in
    # source order, so a change to any of them is visible.
    unique: List[str] = []
    for signature in found:
        if signature not in unique:
            unique.append(signature)
    return " | ".join(unique)


def _lazy_registry(pkg: Any) -> Dict[str, tuple]:
    registry = getattr(pkg, "_LAZY_IMPORTS", None)
    return dict(registry) if isinstance(registry, dict) else {}


def _relative_module(module_path: str, package_name: str) -> Optional[str]:
    if module_path.startswith("."):
        return module_path.lstrip(".")
    if module_path == package_name:
        return ""
    prefix = package_name + "."
    return module_path[len(prefix):] if module_path.startswith(prefix) else None


# --- environment --------------------------------------------------------------


def _requirement_installed(requirement: str) -> bool:
    match = _REQUIREMENT_NAME.match(requirement)
    if not match:
        return False
    try:
        importlib_metadata.distribution(match.group(1))
        return True
    except importlib_metadata.PackageNotFoundError:
        return False


def _extras_status(distribution: str) -> Dict[str, Any]:
    """Which declared extras have every requirement installed."""
    try:
        dist = importlib_metadata.distribution(distribution)
    except importlib_metadata.PackageNotFoundError:
        return {"distribution": None, "installed": [], "missing": []}
    by_extra: Dict[str, List[str]] = {}
    for requirement in dist.requires or []:
        marker = _EXTRA_MARKER.search(requirement)
        if marker:
            by_extra.setdefault(marker.group(1), []).append(requirement.split(";", 1)[0].strip())
    installed = sorted(e for e, reqs in by_extra.items() if all(_requirement_installed(r) for r in reqs))
    missing = sorted(e for e in by_extra if e not in installed)
    return {"distribution": f"{dist.metadata['Name']}=={dist.version}",
            "installed": installed, "missing": missing}


def _environment(symbols: Dict[str, Dict[str, Any]], distribution: str) -> Dict[str, Any]:
    missing = sorted({dep for entry in symbols.values() for dep in entry.get("missing_dependencies", [])})
    lazy = [entry for entry in symbols.values() if entry.get("lazy")]
    return {
        "python": platform.python_version(),
        "implementation": platform.python_implementation(),
        "platform": sys.platform,
        "extras": _extras_status(distribution),
        "lazy_symbols": len(lazy),
        "lazy_with_static_signature": sum(1 for e in lazy if e.get("static_signature") is not None),
        "optional_dependency_wrappers": sum(1 for e in symbols.values() if e.get("optional_dependency_wrapper")),
        "missing_optional_dependencies": missing,
    }


# --- contract -----------------------------------------------------------------


def build_contract(package_name: str, distribution: Optional[str] = None) -> Dict[str, Any]:
    """Build an in-memory contract from the package's public symbols."""
    pkg = import_module(package_name)
    package_version = getattr(pkg, "__version__", "unknown")
    package_dir = Path(pkg.__file__).resolve().parent
    registry = _lazy_registry(pkg)

    symbols: Dict[str, Dict[str, Any]] = {}
    for name in sorted(n for n in dir(pkg) if not n.startswith("_")):
        try:
            obj = getattr(pkg, name)
        except (ImportError, AttributeError, RuntimeError, OSError, TypeError, ValueError) as exc:  # pragma: no cover - defensive
            entry: Dict[str, Any] = {
                "kind": "unresolved",
                "signature": None,
                "module": None,
                "qualname": None,
                "error": f"{type(exc).__name__}: {exc}",
            }
        else:
            entry = {
                "kind": _symbol_kind(obj),
                "signature": _safe_signature(obj) if callable(obj) else None,
                "module": getattr(obj, "__module__", None),
                "qualname": getattr(obj, "__qualname__", None),
            }
            if _is_dependency_wrapper(obj):
                entry["optional_dependency_wrapper"] = True
                entry["missing_dependencies"] = sorted(getattr(obj, "__siege_missing_dependencies__", ()) or ())

        if name in registry:
            # Two lazy-registry schemas are in use: the top-level package maps a
            # name to a ``(module_path, attr, ...)`` tuple, while subpackages
            # such as ``siege_utilities.geo`` map a name straight to a module
            # path string (the attribute is the name itself). Handle both so a
            # subpackage's lazy names still get a static signature instead of
            # falling through as unverified (#2072).
            spec = registry[name]
            if isinstance(spec, str):
                module_path, attr_name = spec, name
            else:
                module_path, attr_name = spec[0], spec[1]
            relative = _relative_module(module_path, package_name)
            entry["lazy"] = True
            entry["static_source"] = f"{module_path}:{attr_name}"
            entry["static_signature"] = (
                static_signature(package_dir, package_name, relative, attr_name)
                if relative is not None else None
            )
        symbols[name] = entry

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "package": package_name,
        "package_version": package_version,
        "symbol_count": len(symbols),
        "callable_count": sum(1 for v in symbols.values() if v.get("signature") is not None),
        "environment": _environment(symbols, distribution or package_name.replace("_", "-")),
        "symbols": symbols,
    }


def build_combined_contract(package_name: str, distribution: Optional[str] = None,
                            subpackages: tuple = _TRACKED_SUBPACKAGES) -> Dict[str, Any]:
    """Top-level contract plus the tracked subpackages' public surfaces.

    Each tracked subpackage's symbols are merged in under
    ``<subpackage>:<name>`` keys (#2072). The symbol/callable counts and the
    ``generated_at`` timestamp are recomputed over the merged set, and the
    tracked subpackages (with whether each was importable here) are recorded.
    """
    contract = build_contract(package_name, distribution)
    symbols = contract["symbols"]
    tracked: Dict[str, bool] = {}
    for sub in subpackages:
        full = f"{package_name}.{sub}"
        try:
            sub_contract = build_contract(full, distribution)
        except Exception as exc:  # pragma: no cover - defensive (missing subpackage)
            # Absent/unimportable in this environment: track it as not resolved.
            # Its symbols simply do not appear here, so the other side surfaces
            # them as additions, gated by release impact like any other add.
            tracked[sub] = False
            print(f"WARNING: tracked subpackage {full!r} not importable here: "
                  f"{type(exc).__name__}: {exc}", file=sys.stderr)
            continue
        for name, entry in sub_contract["symbols"].items():
            symbols[f"{sub}{_SUBPACKAGE_SEP}{name}"] = entry
        tracked[sub] = True

    contract["symbol_count"] = len(symbols)
    contract["callable_count"] = sum(
        1 for v in symbols.values() if v.get("signature") is not None
    )
    contract["environment"] = _environment(symbols, distribution or package_name.replace("_", "-"))
    contract["tracked_subpackages"] = tracked
    return contract


def describe_environment(contract: Dict[str, Any]) -> str:
    """One line naming the environment and extras a contract was generated in."""
    env = contract.get("environment")
    if not env:
        return "environment: not recorded"
    extras = env.get("extras", {})
    return (
        f"Python {env.get('python')} ({env.get('implementation')}, {env.get('platform')}); "
        f"{extras.get('distribution')}; extras installed: {extras.get('installed') or 'none'}; "
        f"extras missing: {extras.get('missing') or 'none'}; "
        f"optional-dependency wrappers: {env.get('optional_dependency_wrappers')}; "
        f"lazy names with a static signature: {env.get('lazy_with_static_signature')}/{env.get('lazy_symbols')}"
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate public API contract manifest.")
    parser.add_argument("--package", default="siege_utilities", help="Package import name.")
    parser.add_argument("--distribution", default=None,
                        help="Distribution name for the extras report (default: package name with '-').")
    parser.add_argument("--output", required=True, help="Output JSON file path.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    contract = build_combined_contract(args.package, args.distribution)
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(contract, f, indent=2, sort_keys=True)
    tracked = contract.get("tracked_subpackages", {})
    print(
        f"Wrote contract for {contract['package']}@{contract['package_version']} "
        f"with {contract['symbol_count']} symbols "
        f"(subpackages: {', '.join(k for k, ok in tracked.items() if ok) or 'none'}) "
        f"-> {args.output}"
    )
    print(f"Contract environment: {describe_environment(contract)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
