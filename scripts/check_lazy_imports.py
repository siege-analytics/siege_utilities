#!/usr/bin/env python3
"""Fail CI if any name in a package's lazy registry can't be imported.

The siege_utilities package uses PEP 562 ``__getattr__`` to lazy-load
submodules. Each ``__init__.py`` declares a ``_LAZY_IMPORTS`` dict
mapping public name → relative module path. Drift is easy:

* A function gets renamed but the registry entry isn't updated.
* A name lands in ``__all__`` but never in ``_LAZY_IMPORTS``.
* ``_LAZY_IMPORTS`` references a module that doesn't exist.

This script imports every name in every ``_LAZY_IMPORTS`` registry
under the package and reports failures. It also flags names that
appear in ``__all__`` without a corresponding ``_LAZY_IMPORTS`` entry.

Usage::

    python scripts/check_lazy_imports.py [--quiet]

Exits 0 on clean tree, 1 on any unresolvable name.
"""

from __future__ import annotations

import argparse
import ast
import importlib
import importlib.util
import sys
from pathlib import Path


class SourceInspectionError(RuntimeError):
    """A required source file could not be inspected; never treat it as a skip."""


def _module_source(resolved_modpath: str) -> Path | None:
    """Return the source file of a module under an importable top package.

    The module itself may not be importable (an optional dependency is
    missing), but its top-level package is, so its file can be located
    without importing it.
    """
    parts = resolved_modpath.split(".")
    top = sys.modules.get(parts[0])
    top_file = getattr(top, "__file__", None)
    if not top_file:
        return None
    base = Path(top_file).parent.joinpath(*parts[1:])
    # Match Python's import precedence when both child.py and child/ exist.
    for candidate in (base / "__init__.py", base.with_suffix(".py")):
        if candidate.is_file():
            return candidate
    return None


def _known_condition(test: ast.expr) -> bool | None:
    """Resolve a small set of conditions without executing package source."""
    if isinstance(test, ast.Constant) and isinstance(test.value, bool):
        return test.value
    if isinstance(test, ast.Name) and test.id == "TYPE_CHECKING":
        return False
    if isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING":
        return False
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        value = _known_condition(test.operand)
        return None if value is None else not value
    return None


def _top_level_statements(body: list[ast.stmt], certain: bool = True):
    """Yield (statement, certainty) for top-level and conditionally nested code.

    Only unconditional definitions, plus statically known branches, may prove
    a runtime binding. Loops and unresolved branches remain conservative.
    """
    for node in body:
        yield node, certain
        if isinstance(node, ast.If):
            condition = _known_condition(node.test)
            if condition is True:
                yield from _top_level_statements(node.body, certain)
            elif condition is False:
                yield from _top_level_statements(node.orelse, certain)
            else:
                yield from _top_level_statements(node.body, False)
                yield from _top_level_statements(node.orelse, False)
        elif isinstance(node, ast.Try):
            for block in (node.body, node.orelse, node.finalbody,
                          *(handler.body for handler in node.handlers)):
                yield from _top_level_statements(block, False)
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            yield from _top_level_statements(node.body, False)
        elif isinstance(node, (ast.For, ast.AsyncFor, ast.While)):
            yield from _top_level_statements(node.body, False)
            yield from _top_level_statements(node.orelse, False)


def _target_names(target: ast.expr):
    if isinstance(target, ast.Name):
        yield target.id
    elif isinstance(target, (ast.Tuple, ast.List)):
        for element in target.elts:
            yield from _target_names(element)


def _string_list(node: ast.expr) -> list[str]:
    if isinstance(node, (ast.List, ast.Tuple)):
        return [e.value for e in node.elts
                if isinstance(e, ast.Constant) and isinstance(e.value, str)]
    return []


def _string_list_complete(node: ast.expr) -> tuple[list[str], bool]:
    """Return known strings and whether the entire sequence is literal."""
    if not isinstance(node, (ast.List, ast.Tuple)):
        return [], False
    values = [e.value for e in node.elts
              if isinstance(e, ast.Constant) and isinstance(e.value, str)]
    return values, len(values) == len(node.elts)


def _parse_source(source: Path) -> ast.Module:
    try:
        text = source.read_text(encoding="utf-8")
        tree = ast.parse(text, filename=str(source))
        # ast.parse accepts constructs such as module-level return that Python
        # rejects during import. Compilation does not execute the source.
        compile(tree, str(source), "exec")
        return tree
    except (OSError, SyntaxError, UnicodeDecodeError) as exc:
        raise SourceInspectionError(f"cannot inspect {source}: {exc}") from exc


def _static_defines(source: Path, attr_name: str) -> bool | None:
    """Return whether *source* binds *attr_name* at module level.

    True: defined, assigned or imported at module level, or registered in
    the module's own lazy registry (a ``_LAZY_IMPORTS`` literal or a
    ``_register([...])`` / ``_register_lazy([...])`` call). False: none of
    these. None: undecidable, because the module star-imports or answers
    names dynamically through ``__getattr__`` without a static registry
    entry for the name.
    """
    star_import = False
    dynamic_getattr = False
    uncertain_binding = False
    tree = _parse_source(source)
    for node, certain in _top_level_statements(tree.body):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.name == attr_name:
                if certain:
                    return True
                uncertain_binding = True
            if node.name == "__getattr__":
                dynamic_getattr = True
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if attr_name in _target_names(target):
                    if certain:
                        return True
                    uncertain_binding = True
                if (isinstance(target, ast.Name) and target.id == "_LAZY_IMPORTS"
                        and isinstance(node.value, ast.Dict)
                        and any(isinstance(k, ast.Constant) and k.value == attr_name
                                for k in node.value.keys)):
                    if certain:
                        return True
                    uncertain_binding = True
        elif isinstance(node, ast.AnnAssign):
            if attr_name in _target_names(node.target):
                if node.value is not None and certain:
                    return True
                if node.value is not None:
                    uncertain_binding = True
            if (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
                    and node.target.id == "_LAZY_IMPORTS" and isinstance(node.value, ast.Dict)
                    and any(isinstance(k, ast.Constant) and k.value == attr_name
                            for k in node.value.keys)):
                if certain:
                    return True
                uncertain_binding = True
        elif isinstance(node, ast.AugAssign):
            if attr_name in _target_names(node.target):
                if certain:
                    return True
                uncertain_binding = True
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                if alias.name == "*":
                    star_import = True
                    continue
                bound = alias.asname or alias.name.split(".")[0]
                if bound == attr_name:
                    if certain:
                        return True
                    uncertain_binding = True
        elif (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
              and isinstance(node.value.func, ast.Name)
              and node.value.func.id in {"_register", "_register_lazy"}):
            names, complete = (_string_list_complete(node.value.args[0])
                               if node.value.args else ([], False))
            if attr_name in names:
                if certain:
                    return True
                uncertain_binding = True
            elif not complete:
                uncertain_binding = True
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            if attr_name in _target_names(node.target):
                uncertain_binding = True
    if star_import or dynamic_getattr or uncertain_binding:
        return None
    return False


def _check_statically(pkg_name: str, name: str, modpath: str, resolved_modpath: str,
                      attr_name: str, reason: str,
                      failures: list[str], optional_skips: list[str],
                      static_checks: list[str]) -> None:
    """Check a registry entry whose module cannot be imported here.

    The module needs an optional dependency, so its attribute is checked
    from its source instead of being skipped: a name the source does not
    define is registry drift whatever is installed.
    """
    source = _module_source(resolved_modpath)
    try:
        verdict = _static_defines(source, attr_name) if source is not None else None
    except SourceInspectionError as exc:
        failures.append(f"{pkg_name}: {name!r} source check failed: {exc}")
        return
    if verdict is True:
        static_checks.append(f"{pkg_name}: {name!r} verified from source ({reason})")
    elif verdict is False:
        failures.append(
            f"{pkg_name}: registry maps {name!r} -> {modpath!r}, but "
            f"{source} defines no {attr_name!r} (checked from source; "
            f"importing it needs an optional dependency: {reason})"
        )
    else:
        optional_skips.append(
            f"{pkg_name}: {name!r} skipped; {reason}; not decidable from source"
        )


def _static_registry(source: Path) -> tuple[list[str], list[tuple[str, str, str]], list[str]]:
    """Return a package ``__init__``'s ``__all__`` and lazy registry, read from source.

    The registry is returned as ``(name, module, attribute)`` triples, from a
    ``_LAZY_IMPORTS`` literal (``name: module`` or ``name: (module, attr, ...)``)
    and from ``_register([...], module)`` / ``_register_lazy([...], module)``
    calls.
    """
    tree = _parse_source(source)
    public_all: list[str] = []
    registry: list[tuple[str, str, str]] = []
    uncertain: list[str] = []
    for node, certain in _top_level_statements(tree.body):
        value = getattr(node, "value", None)
        targets = (node.targets if isinstance(node, ast.Assign)
                   else [node.target] if isinstance(node, (ast.AnnAssign, ast.AugAssign)) else [])
        names = {t.id for t in targets if isinstance(t, ast.Name)}
        if not certain and ({"__all__", "_LAZY_IMPORTS"} & names):
            uncertain.append(f"{source}: conditional public/lazy declaration is not proven to run")
            continue
        if "__all__" in names:
            entries, complete = _string_list_complete(value)
            public_all.extend(entries)
            if not complete:
                uncertain.append(f"{source}: __all__ declaration is not fully statically enumerable")
            if isinstance(node, ast.AugAssign):
                uncertain.append(f"{source}: __all__ is modified dynamically with +=")
        if "_LAZY_IMPORTS" in names and isinstance(node, (ast.Assign, ast.AnnAssign)):
            if isinstance(value, ast.Dict):
                for key, item in zip(value.keys, value.values):
                    if not (isinstance(key, ast.Constant) and isinstance(key.value, str)):
                        uncertain.append(f"{source}: _LAZY_IMPORTS has a nonliteral key")
                        continue
                    if isinstance(item, ast.Constant) and isinstance(item.value, str):
                        registry.append((key.value, item.value, key.value))
                    elif isinstance(item, ast.Tuple) and item.elts:
                        # Preserve positions. Filtering out a nonliteral module
                        # shifted the attribute into the module slot.
                        first = item.elts[0]
                        second = item.elts[1] if len(item.elts) > 1 else None
                        if not (isinstance(first, ast.Constant) and isinstance(first.value, str)):
                            uncertain.append(f"{source}: _LAZY_IMPORTS[{key.value!r}] module is nonliteral")
                            continue
                        attr = key.value
                        if second is not None:
                            if not (isinstance(second, ast.Constant) and isinstance(second.value, str)):
                                uncertain.append(f"{source}: _LAZY_IMPORTS[{key.value!r}] attribute is nonliteral")
                                continue
                            attr = second.value
                        registry.append((key.value, first.value, attr))
                    else:
                        uncertain.append(f"{source}: _LAZY_IMPORTS[{key.value!r}] value is not statically understood")
            else:
                uncertain.append(f"{source}: _LAZY_IMPORTS declaration is not a literal mapping")
        if "_LAZY_IMPORTS" in names and isinstance(node, ast.AugAssign):
            entries, complete = _dict_registry_entries(value, source, uncertain)
            registry.extend(entries)
            uncertain.append(f"{source}: _LAZY_IMPORTS is modified dynamically with +=")
            if not complete:
                uncertain.append(f"{source}: _LAZY_IMPORTS += operand is not fully statically enumerable")
        if (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Name)
                and node.value.func.id in {"_register", "_register_lazy"}
                ):
            if not certain:
                uncertain.append(f"{source}: conditional lazy registration is not proven to run")
                continue
            args = node.value.args
            module_node = args[1] if len(args) >= 2 else None
            if not (isinstance(module_node, ast.Constant) and isinstance(module_node.value, str)):
                uncertain.append(f"{source}: lazy registration module is not literal")
                continue
            names_list, complete = _string_list_complete(args[0]) if args else ([], False)
            renames: dict[str, str] = {}
            for kw in node.value.keywords:
                if kw.arg == "renames":
                    if isinstance(kw.value, ast.Dict):
                        for key, val in zip(kw.value.keys, kw.value.values):
                            if (isinstance(key, ast.Constant) and isinstance(key.value, str)
                                    and isinstance(val, ast.Constant) and isinstance(val.value, str)):
                                renames[key.value] = val.value
                            else:
                                uncertain.append(f"{source}: lazy registration has a nonliteral rename")
                    else:
                        uncertain.append(f"{source}: lazy registration renames are not literal")
            if not complete:
                uncertain.append(f"{source}: lazy registration names are not fully literal")
            registry.extend((name, module_node.value, renames.get(name, name)) for name in names_list)
        if (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Attribute)
                and isinstance(node.value.func.value, ast.Name)
                and node.value.func.value.id == "__all__"):
            method = node.value.func.attr
            args = node.value.args
            if not certain:
                uncertain.append(f"{source}: conditional __all__ mutation is not proven to run")
            elif method == "append" and args:
                value = args[0]
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    public_all.append(value.value)
                else:
                    uncertain.append(f"{source}: __all__.append value is not a literal string")
            elif method == "extend" and args:
                entries, complete = _string_list_complete(args[0])
                public_all.extend(entries)
                if not complete:
                    uncertain.append(f"{source}: __all__.extend operand is not fully statically enumerable")
            else:
                uncertain.append(f"{source}: __all__ is modified by unsupported {method}()")
            uncertain.append(f"{source}: __all__ is modified by {method}()")
        if (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Attribute)
                and isinstance(node.value.func.value, ast.Name)
                and node.value.func.value.id == "_LAZY_IMPORTS"
                and node.value.func.attr == "update"):
            args = node.value.args
            if args:
                entries, complete = _dict_registry_entries(args[0], source, uncertain)
                registry.extend(entries)
                if not complete:
                    uncertain.append(f"{source}: _LAZY_IMPORTS.update operand is not fully statically enumerable")
            else:
                uncertain.append(f"{source}: _LAZY_IMPORTS.update has no literal mapping")
            uncertain.append(f"{source}: _LAZY_IMPORTS is modified by update()")
        if isinstance(node, (ast.For, ast.AsyncFor)) and (
            {"__all__", "_LAZY_IMPORTS"} & set(_target_names(node.target))
        ):
            uncertain.append(f"{source}: loop may modify public/lazy declarations")
        if not certain and isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            if "__all__" in names or "_LAZY_IMPORTS" in names:
                uncertain.append(f"{source}: conditional public/lazy declaration is not proven to run")
    return public_all, registry, uncertain


def _dict_registry_entries(value: ast.expr, source: Path,
                           uncertain: list[str]) -> tuple[list[tuple[str, str, str]], bool]:
    if not isinstance(value, ast.Dict):
        return [], False
    entries: list[tuple[str, str, str]] = []
    complete = True
    for key, item in zip(value.keys, value.values):
        if not (isinstance(key, ast.Constant) and isinstance(key.value, str)):
            complete = False
            uncertain.append(f"{source}: registry has a nonliteral key")
            continue
        if isinstance(item, ast.Constant) and isinstance(item.value, str):
            entries.append((key.value, item.value, key.value))
        elif isinstance(item, ast.Tuple) and item.elts:
            first = item.elts[0]
            second = item.elts[1] if len(item.elts) > 1 else None
            if not (isinstance(first, ast.Constant) and isinstance(first.value, str)):
                complete = False
                continue
            attr = key.value
            if second is not None:
                if not (isinstance(second, ast.Constant) and isinstance(second.value, str)):
                    complete = False
                    continue
                attr = second.value
            entries.append((key.value, first.value, attr))
        else:
            complete = False
    return entries, complete


def _is_local_import_error(exc: ImportError, pkg_name: str) -> bool:
    """Identify import failures naming this package or one of its children."""
    missing = getattr(exc, "name", None)
    if isinstance(missing, str) and (missing == pkg_name or missing.startswith(pkg_name + ".")):
        return True
    message = str(exc)
    return (f"from '{pkg_name}" in message or f'from "{pkg_name}' in message
            or f"No module named '{pkg_name}" in message
            or f'No module named "{pkg_name}' in message)


def _is_django_configuration_error(exc: Exception) -> bool:
    """Recognize Django's unconfigured-app error without requiring Django."""
    return (type(exc).__name__ == "ImproperlyConfigured"
            and type(exc).__module__ == "django.core.exceptions")


def _check_package_statically(pkg_name: str, reason: str, failures: list[str],
                              optional_skips: list[str], static_checks: list[str]) -> None:
    """Check a package whose ``__init__`` cannot be imported here, from source."""
    source = _module_source(pkg_name)
    if source is None:
        optional_skips.append(f"{pkg_name}: package import skipped; {reason}; source not found")
        return
    try:
        public_all, registry, uncertain = _static_registry(source)
    except SourceInspectionError as exc:
        failures.append(f"{pkg_name}: package source check failed; {reason}; {exc}")
        return
    registered = set()
    optional_skips.extend(f"{pkg_name}: {item}; static proof incomplete" for item in uncertain)
    for name, modpath, attr_name in registry:
        registered.add(name)
        try:
            resolved = importlib.util.resolve_name(modpath, pkg_name)
        except (ImportError, ValueError) as exc:
            failures.append(f"{pkg_name}: registry maps {name!r} to invalid relative module {modpath!r}: {exc}")
            continue
        if _module_source(resolved) is None:
            failures.append(
                f"{pkg_name}: registry maps {name!r} -> {modpath!r}, but no source "
                f"exists for {resolved} (checked from source; {reason})"
            )
            continue
        _check_statically(pkg_name, name, modpath, resolved, attr_name, reason,
                          failures, optional_skips, static_checks)
    for name in public_all:
        if name in registered:
            continue
        try:
            verdict = _static_defines(source, name)
        except SourceInspectionError as exc:
            failures.append(f"{pkg_name}: __all__ {name!r} source check failed: {exc}")
            continue
        if verdict is True:
            static_checks.append(f"{pkg_name}: __all__ {name!r} verified from source ({reason})")
        elif verdict is False:
            failures.append(
                f"{pkg_name}: __all__ contains {name!r} but {source} neither defines "
                f"nor registers it (checked from source; {reason})"
            )
        else:
            optional_skips.append(
                f"{pkg_name}: __all__ {name!r} skipped; {reason}; not decidable from source"
            )


def _check_package(pkg_name: str, quiet: bool,
                   static_checks: list[str] | None = None) -> tuple[list[str], list[str]]:
    """Return (failures, optional-skip messages) for *pkg_name*.

    Entries whose module cannot be imported because an optional
    dependency is missing are checked from source; their messages are
    appended to *static_checks* when given.
    """
    failures: list[str] = []
    optional_skips: list[str] = []
    if static_checks is None:
        static_checks = []
    try:
        pkg = importlib.import_module(pkg_name)
    except ModuleNotFoundError as exc:
        # Subpackage requires an optional dep to import its __init__.
        # Not a structural drift problem — report the skip explicitly
        # so this report-only gate does not overclaim full resolution.
        # Missing local modules are structural package failures, not optional
        # external dependency skips.
        if _is_local_import_error(exc, pkg_name):
            failures.append(f"{pkg_name}: package import failed; missing local module: {exc.name}")
        else:
            _check_package_statically(pkg_name, f"optional dependency missing: {exc.name}",
                                      failures, optional_skips, static_checks)
        return failures, optional_skips
    except (ImportError, AttributeError, RuntimeError, OSError) as exc:
        failures.append(f"{pkg_name}: package import failed: {exc!r}")
        return failures, optional_skips
    except Exception as exc:
        if ".django" in pkg_name and _is_django_configuration_error(exc):
            optional_skips.append(f"{pkg_name}: package import skipped; optional GIS/Django dependency failed: {exc!r}")
            return failures, optional_skips
        raise

    lazy = getattr(pkg, "_LAZY_IMPORTS", None)
    public_all = getattr(pkg, "__all__", None)

    # Check 1: every name in _LAZY_IMPORTS resolves.
    # ModuleNotFoundError is OK — the lazy-import system is *designed*
    # for optional deps (geopandas, pyspark, etc.) to fail at access
    # time. We only fail on structural problems: the registry maps to
    # a module that exists but doesn't export the named symbol.
    #
    # Two registry schemas exist in this codebase:
    #   - top-level siege_utilities/__init__.py: name -> (modpath, attr, deps)
    #   - subpackages: name -> modpath (str)
    # Normalize on (modpath, attr_name) where attr_name defaults to
    # the registry key.
    if lazy:
        for name, value in lazy.items():
            if isinstance(value, tuple):
                modpath = value[0]
                attr_name = value[1] if len(value) > 1 else name
            else:
                modpath = value
                attr_name = name
            # Resolve modpath so we can tell "registry points at a
            # missing module" (drift) from "an optional transitive dep
            # is missing" (environment).
            try:
                resolved_modpath = importlib.util.resolve_name(modpath, pkg_name)
            except (ImportError, ValueError):
                resolved_modpath = modpath  # best effort
            try:
                mod = importlib.import_module(modpath, package=pkg_name)
            except ModuleNotFoundError as exc:
                if exc.name == resolved_modpath or _is_local_import_error(exc, pkg_name):
                    # Target itself is missing — registry drift, not env.
                    detail = (f"target module is missing: {exc.name}"
                              if exc.name == resolved_modpath
                              else f"local import dependency is missing: {exc.name}")
                    failures.append(
                        f"{pkg_name}: registry maps {name!r} -> {modpath!r}, "
                        f"but module {modpath} cannot be imported ({detail})"
                    )
                    continue
                _check_statically(pkg_name, name, modpath, resolved_modpath, attr_name,
                                  f"optional dependency missing: {exc.name}",
                                  failures, optional_skips, static_checks)
                continue
            except ImportError as exc:
                # Partial-module ImportError ("cannot import name X from
                # optdep") is environment state only when it names an
                # external optional dependency. Local failures are structural.
                if _is_local_import_error(exc, pkg_name):
                    failures.append(
                        f"{pkg_name}: local import failed while loading {modpath} for {name!r}: {exc!r}"
                    )
                    continue
                _check_statically(pkg_name, name, modpath, resolved_modpath, attr_name,
                                  f"optional import failed: {exc}",
                                  failures, optional_skips, static_checks)
                continue
            except AttributeError as exc:
                # `gpd = None; GeoDataFrame = gpd.GeoDataFrame` at module
                # load raises AttributeError when the optional dep is
                # missing. Env, not drift.
                _check_statically(pkg_name, name, modpath, resolved_modpath, attr_name,
                                  f"optional attribute unavailable: {exc}",
                                  failures, optional_skips, static_checks)
                continue
            except (ImportError, AttributeError, RuntimeError, OSError, TypeError) as exc:
                failures.append(
                    f"{pkg_name}: failed to import {modpath} for {name!r}: {exc!r}"
                )
                continue
            # hasattr() on a lazy package triggers its __getattr__,
            # which can chain into another optional-dep ModuleNotFoundError.
            try:
                resolved = hasattr(mod, attr_name)
            except ModuleNotFoundError as exc:
                _check_statically(pkg_name, name, modpath, resolved_modpath, attr_name,
                                  f"attribute lookup needs optional dependency: {exc.name}",
                                  failures, optional_skips, static_checks)
                continue
            except ImportError as exc:
                _check_statically(pkg_name, name, modpath, resolved_modpath, attr_name,
                                  f"attribute lookup failed on an optional import: {exc}",
                                  failures, optional_skips, static_checks)
                continue
            except Exception as exc:
                if ".django" in pkg_name and _is_django_configuration_error(exc):
                    optional_skips.append(
                        f"{pkg_name}: {name!r} skipped; Django settings are not configured"
                    )
                    continue
                failures.append(
                    f"{pkg_name}: attribute lookup failed for {name!r}: {exc!r}"
                )
                continue
            if not resolved:
                failures.append(
                    f"{pkg_name}: registry maps {name!r} -> {modpath!r}, "
                    f"but {modpath} has no attribute {attr_name!r}"
                )

    # Check 2: every name in __all__ is either resolvable directly OR
    # appears in _LAZY_IMPORTS. Names that resolve via direct import in
    # the package's __init__.py are also OK (e.g., classes defined in
    # the file itself). Skip names whose lazy access raises
    # ModuleNotFoundError — same reasoning as Check 1.
    if public_all is not None:
        for name in public_all:
            # Lazy names are already checked, statically if need be, by
            # Check 1, so they are not looked up again here.
            if lazy and name in lazy:
                continue
            try:
                if hasattr(pkg, name):
                    continue
            except ModuleNotFoundError as exc:
                reason = f"optional dependency missing: {exc.name}"
                # Packages that keep their lazy map in ``_LAZY`` (name ->
                # relative module) are checked against the target's source.
                lazy_map = getattr(pkg, "_LAZY", None)
                if isinstance(lazy_map, dict) and isinstance(lazy_map.get(name), str):
                    target = lazy_map[name]
                    _check_statically(pkg_name, name, target,
                                      importlib.util.resolve_name(target, pkg_name), name,
                                      reason, failures, optional_skips, static_checks)
                    continue
                source = _module_source(pkg_name)
                try:
                    verdict = _static_defines(source, name) if source is not None else None
                except SourceInspectionError as exc:
                    failures.append(f"{pkg_name}: __all__ {name!r} source check failed: {exc}")
                    continue
                if verdict is True:
                    static_checks.append(f"{pkg_name}: __all__ {name!r} verified from source ({reason})")
                elif verdict is False:
                    failures.append(
                        f"{pkg_name}: __all__ contains {name!r} but {source} neither "
                        f"defines nor registers it (checked from source; {reason})"
                    )
                else:
                    optional_skips.append(
                        f"{pkg_name}: __all__ {name!r} skipped; {reason}; not decidable from source"
                    )
                continue
            except Exception as exc:
                if ".django" in pkg_name and _is_django_configuration_error(exc):
                    optional_skips.append(
                        f"{pkg_name}: {name!r} skipped; Django settings are not configured"
                    )
                    continue
                failures.append(
                    f"{pkg_name}: public attribute lookup failed for {name!r}: {exc!r}"
                )
                continue
            failures.append(
                f"{pkg_name}: __all__ contains {name!r} but it's neither "
                f"directly defined nor in _LAZY_IMPORTS"
            )

    if not quiet and not failures:
        n_lazy = len(lazy) if lazy else 0
        n_all = len(public_all) if public_all else 0
        print(f"  {pkg_name}: lazy={n_lazy} __all__={n_all} OK")
    return failures, optional_skips


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    # Make the repo's package importable when run from the repo root.
    repo = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(repo))

    if not args.quiet:
        print("checking lazy-import registries...")

    all_failures: list[str] = []
    all_optional_skips: list[str] = []
    # Top-level package + every subpackage that has an __init__.py
    # declaring _LAZY_IMPORTS.
    packages = ["siege_utilities"]
    try:
        importlib.import_module("siege_utilities")
    except (ImportError, AttributeError, RuntimeError, OSError) as exc:
        print(f"FAIL: cannot import siege_utilities: {exc!r}")
        return 1

    package_root = repo / "siege_utilities"
    for init_file in package_root.rglob("__init__.py"):
        if init_file == package_root / "__init__.py":
            continue
        rel = init_file.parent.relative_to(repo)
        if "__pycache__" in rel.parts:
            continue
        packages.append(".".join(rel.parts))

    all_static_checks: list[str] = []
    for name in sorted(packages):
        failures, optional_skips = _check_package(
            name, quiet=args.quiet, static_checks=all_static_checks,
        )
        all_failures.extend(failures)
        all_optional_skips.extend(optional_skips)

    if all_failures:
        print(f"\nFAIL: {len(all_failures)} lazy-import problem(s):\n")
        for f in all_failures:
            print("  " + f)
        return 1

    if not args.quiet:
        print(
            f"OK — checked {len(packages)} package(s), structural lazy registries resolve; "
            f"verified from source (optional dependency missing)={len(all_static_checks)}; "
            f"optional dependency skips={len(all_optional_skips)}"
        )
        for skip in all_optional_skips[:20]:
            print("  SKIP: " + skip)
        if len(all_optional_skips) > 20:
            print(f"  ... {len(all_optional_skips) - 20} additional optional skip(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
