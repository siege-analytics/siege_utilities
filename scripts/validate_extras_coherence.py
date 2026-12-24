#!/usr/bin/env python3
"""Validate that pyproject.toml extras are internally coherent.

Coherence checks:
  1. Every package of every non-exempt extra has at least one consumer
     inside siege_utilities/*.py: an `import` or `from ... import` of it,
     found by parsing every module (deferred imports inside functions and
     try blocks count). Meta-extras (`all`, `dev`), infra extras
     (`notebooks`) and native-binding extras (`gdal`) are exempt.
     Packages with no direct import that are still needed (runtime
     engines, version pins, and known findings tracked in an issue) are
     listed in UNCONSUMED_ALLOWED with a reason.

  2. Cross-extra version consistency: when the same package appears in
     multiple extras, all specs must be identical (avoids one extra
     pulling pandas>=1.0 while another pulls pandas>=2.0).

  3. Undeclared imports: every third-party top-level module the library
     imports belongs to a package declared in `[project.dependencies]` or
     an extra. Modules provided by a declared package under another name,
     and known findings, are listed in UNDECLARED_ALLOWED with a reason.

An allow-list entry that no longer matches a finding is itself a
violation, so the lists cannot go stale.

Exit code:
  0  All checks pass.
  1  Coherence violations found; details printed to stdout.

CI usage: run as a required check on every PR. The check only parses
pyproject.toml and the library's Python files (standard library only).
"""
from __future__ import annotations

import ast
import sys
import tomllib
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Set


# Extras that are meta / infra / native-binding — no runtime library
# consumer expected.
EXEMPT_EXTRAS: Set[str] = {
    "all",         # meta
    "dev",         # infra (pytest, flake8, etc.)
    "notebooks",   # infra (papermill, nbformat)
    "gdal",        # native system binding, no direct SU code
    # `credentials` pulls `keyring` as a Python-side backend the
    # credential_manager can lean on. Current implementation shells out
    # to `op` / macOS Keychain CLI, so keyring is technically installed
    # without an immediate import site. Kept as exempt while a follow-up
    # ticket decides whether to (a) add a keyring-backed backend, or
    # (b) drop keyring from the extra.
    "credentials",
}

# Packages in non-exempt extras that the library does not import directly,
# with the reason each is still declared. Keep each reason specific.
UNCONSUMED_ALLOWED: Dict[str, str] = {
    "fiona": "I/O engine geopandas uses for shapefiles and GeoPackages",
    "rtree": "spatial index engine geopandas uses for sjoin and sindex",
    "branca": "folium's rendering dependency, declared for its version floor",
    "lxml": "parser engine for beautifulsoup4 and pandas.read_html",
    "soupsieve": "security floor for beautifulsoup4's CSS selector engine (#1895)",
    "google-auth-httplib2": "auth transport googleapiclient uses with google-auth credentials",
    "numba": "version floor forced by pysal's transitive chain (#1618)",
    "pysal": "no direct import, but transitively provisions matplotlib into the [geo] "
             "test env where reporting tests are collected; removing it needs a CI-env "
             "decoupling (deferred follow-up to #1618)",
    "osmnx": "no direct import, but transitively provisions matplotlib into the [geo] "
             "test env where reporting tests are collected; removing it needs a CI-env "
             "decoupling (deferred follow-up to #1618)",
    "pypdf": "test-only (reporting PDF-readback tests); kept in "
              "[reporting] alongside reportlab so those tests skip together where the "
              "reporting extra is absent (deferred follow-up to #1618)",
    "google-analytics-admin": "no consumer; to be removed or used (follow-up to #1612)",
}

# Top-level modules the library imports that no declared package provides
# under that name, with the reason each is allowed.
UNDECLARED_ALLOWED: Dict[str, str] = {
    "py4j": "provided by pyspark ([distributed])",
    "botocore": "provided by boto3 ([s3])",
    "certifi": "provided by requests (core)",
    "urllib3": "provided by requests (core)",
    "typing_extensions": "provided by the core dependencies (pydantic)",
    "mpl_toolkits": "part of matplotlib ([reporting])",
    "fastparquet": "optional ALTERNATIVE parquet engine probed by siege_utilities.geo._parquet_engine (#2006); pyarrow (core dep) is the shipped engine, fastparquet is recognised only if a user already has it installed and is never required or declared",
    "IPython": "notebook/Databricks runtime only; every import is guarded",
    "tabulate": "undeclared optional import; declare or remove (follow-up to #1612)",
    "langchain": "undeclared optional import; declare or remove (follow-up to #1612)",
    "geodatasets": "undeclared optional import in an example; declare or remove (follow-up to #1612)",
    "cairosvg": "undeclared optional import in an example; declare or remove (follow-up to #1612)",
    "simpleidml": "undeclared optional import; declare or remove (follow-up to #1612)",
}

# Package name → import name mapping (for cases where they differ)
IMPORT_NAME: Dict[str, str] = {
    "beautifulsoup4": "bs4",
    "pillow": "PIL",
    "pyyaml": "yaml",
    "google-auth": "google.auth",
    "google-api-core": "google.api_core",
    "google-cloud-storage": "google.cloud.storage",
    "google-analytics-data": "google.analytics.data_v1beta",
    "google-analytics-admin": "google.analytics.admin_v1alpha",
    "databricks-sdk": "databricks.sdk",
    "hydra-core": "hydra",
    "memory-profiler": "memory_profiler",
    "python-pptx": "pptx",
    "s2sphere": "s2sphere",
    "psycopg2-binary": "psycopg2",
    "psycopg": "psycopg",
    "apache-sedona": "sedona",
    "google-api-python-client": "googleapiclient",
    "google-auth-httplib2": "google_auth_httplib2",
    "google-auth-oauthlib": "google_auth_oauthlib",
    "djangorestframework": "rest_framework",
    "djangorestframework-gis": "rest_framework_gis",
    "facebook-business": "facebook_business",
    "snowflake-connector-python": "snowflake",
    "hydra-zen": "hydra_zen",
    "pytest-cov": "pytest_cov",
    "pytest-mock": "pytest_mock",
    "pytest-django": "pytest_django",
}

# A distribution can provide several import roots. Keep namespace-package
# providers explicit so one ``google.*`` distribution cannot mask unrelated
# imports under the shared ``google`` namespace.
ADDITIONAL_IMPORTS: Dict[str, tuple[str, ...]] = {
    "google-auth": ("google.oauth2",),
    "google-api-core": ("google.api_core",),
    "google-cloud-storage": ("google.cloud.storage",),
}


def canonical_import(pkg: str) -> str:
    """Return the Python import name for a PyPI package."""
    return IMPORT_NAME.get(pkg, pkg.replace("-", "_"))


def library_imports(package_dir: Path) -> Set[str]:
    """Return every absolute module name imported anywhere under *package_dir*.

    Parses each file, so imports inside functions, try blocks and
    conditionals are included. ``from a.b import c`` records ``a.b`` and
    ``a.b.c``.
    """
    imported: Set[str] = set()
    for path in sorted(package_dir.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                imported.add(node.module)
                imported.update(f"{node.module}.{alias.name}" for alias in node.names)
    return imported


def is_consumed(import_name: str, imported: Set[str]) -> bool:
    """True when *import_name* or a submodule of it is imported."""
    return any(name == import_name or name.startswith(import_name + ".")
               for name in imported)


def parse_extras(pyproject_path: Path) -> Dict[str, List[str]]:
    """Return {extra_name: [dep_spec, ...]} from pyproject.toml."""
    data = tomllib.loads(pyproject_path.read_bytes().decode())
    return data.get("project", {}).get("optional-dependencies", {})


def pkg_name(spec: str) -> str:
    """Extract the package name from a dep spec like 'pandas>=2.0.0'."""
    import re
    m = re.match(r"^([a-zA-Z0-9_.\-]+)", spec)
    return m.group(1).lower() if m else spec.lower()


def check_consumer_present(extras: Dict[str, List[str]], imported: Set[str],
                           allowed: Dict[str, str] = UNCONSUMED_ALLOWED) -> List[str]:
    """Check 1: every package of every non-exempt extra has a library consumer."""
    violations = []
    unconsumed: Set[str] = set()
    for extra, deps in extras.items():
        if extra in EXEMPT_EXTRAS:
            continue
        for spec in deps:
            name = pkg_name(spec)
            import_names = (canonical_import(name), *ADDITIONAL_IMPORTS.get(name, ()))
            if any(is_consumed(import_name, imported) for import_name in import_names):
                continue
            import_name = canonical_import(name)
            unconsumed.add(name)
            if name not in allowed:
                violations.append(
                    f"  [{extra}]: package '{name}' (import '{import_name}') has 0 "
                    f"consumers in siege_utilities/. The extra promises capability "
                    f"the library does not deliver.")
    for name in sorted(set(allowed) - unconsumed):
        violations.append(
            f"  UNCONSUMED_ALLOWED['{name}'] is stale: the package is now imported "
            f"or no longer declared in a checked extra; remove the entry.")
    return violations


def check_undeclared_imports(core: List[str], extras: Dict[str, List[str]],
                             imported: Set[str],
                             allowed: Dict[str, str] = UNDECLARED_ALLOWED) -> List[str]:
    """Check 3: every third-party module imported is provided by a declared package."""
    declared = {pkg_name(spec) for spec in core}
    declared.update(pkg_name(spec) for deps in extras.values() for spec in deps)
    # Compare full import roots, not only top-level names. Several unrelated
    # distributions share namespace packages (notably ``google``); declaring
    # google-analytics-data must not make an undeclared google.cloud import
    # appear to have a provider. Parent namespace imports (``google`` and
    # ``google.analytics``) are covered when they are ancestors of a declared
    # provider, and imports beneath that provider are covered as descendants.
    provided = {
        import_root
        for name in declared
        for import_root in (canonical_import(name), *ADDITIONAL_IMPORTS.get(name, ()))
    }

    def has_provider(module: str) -> bool:
        return any(
            module == root or module.startswith(root + ".") or root.startswith(module + ".")
            for root in provided
        )

    undeclared = set()
    for module in imported:
        top = module.split(".", 1)[0]
        if (top not in sys.stdlib_module_names
                and top != "siege_utilities"
                and not top.startswith("_")
                and not has_provider(module)):
            undeclared.add(top)
    violations = [
        f"  import '{top}' is not provided by any package in [project.dependencies] "
        f"or an extra. Declare it, or add it to UNDECLARED_ALLOWED with a reason."
        for top in sorted(undeclared - set(allowed))
    ]
    violations.extend(
        f"  UNDECLARED_ALLOWED['{top}'] is stale: the module is no longer imported "
        f"or is now declared; remove the entry."
        for top in sorted(set(allowed) - undeclared)
    )
    return violations


def _version_constraint(spec: str) -> str:
    """Return a dep spec with its optional-extra bracket removed.

    ``parsons[ngpvan,pandas]>=6.1.0,<7.0`` -> ``parsons>=6.1.0,<7.0``.

    The version-consistency gate exists to catch VERSION drift — one extra
    pinning ``X<2`` while another needs ``X>=2``. It must NOT forbid a
    package from exposing different optional sub-extras per consuming extra:
    e.g. ``parsons-van`` pulls ``parsons[ngpvan,pandas]`` while
    ``parsons-redshift`` pulls ``parsons[redshift,pandas]`` — same version
    floor/ceiling, different optional chains on purpose (a VAN install must
    not be forced to also drag in the redshift/boto3 chain to satisfy a
    string-equality gate). Comparing on the version constraint alone keeps
    the drift protection while allowing legitimate per-extra sub-extras.
    """
    import re
    return re.sub(r"\[[^\]]*\]", "", spec)


def check_version_consistency(extras: Dict[str, List[str]]) -> List[str]:
    """Check 2: when a package appears in multiple extras, every occurrence
    must agree on the VERSION constraint (optional-extra brackets may differ).
    """
    violations = []
    pkg_specs: Dict[str, Dict[str, str]] = defaultdict(dict)
    for extra, deps in extras.items():
        for spec in deps:
            name = pkg_name(spec)
            pkg_specs[name][extra] = spec
    for pkg, extras_specs in pkg_specs.items():
        constraints = {_version_constraint(s) for s in extras_specs.values()}
        if len(constraints) > 1:
            violations.append(
                f"  {pkg}: appears in {list(extras_specs.keys())} with "
                f"conflicting version specs: {sorted(set(extras_specs.values()))}")
    return violations


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    pyproject = root / "pyproject.toml"
    if not pyproject.exists():
        print(f"ERROR: {pyproject} not found", file=sys.stderr)
        return 1

    extras = parse_extras(pyproject)
    core = tomllib.loads(pyproject.read_bytes().decode()).get("project", {}).get("dependencies", [])
    imported = library_imports(root / "siege_utilities")
    print(f"validate_extras_coherence: scanning {len(extras)} extras, "
          f"{len(imported)} imported module names")

    consumer_violations = check_consumer_present(extras, imported)
    version_violations = check_version_consistency(extras)
    undeclared_violations = check_undeclared_imports(core, extras, imported)

    if consumer_violations:
        print(f"\nUnconsumed extra packages ({len(consumer_violations)}):")
        for v in consumer_violations:
            print(v)

    if version_violations:
        print(f"\nCross-extra version conflicts ({len(version_violations)}):")
        for v in version_violations:
            print(v)

    if undeclared_violations:
        print(f"\nUndeclared imports ({len(undeclared_violations)}):")
        for v in undeclared_violations:
            print(v)

    total = len(consumer_violations) + len(version_violations) + len(undeclared_violations)
    if total > 0:
        print(f"\nFAIL: {total} coherence violation(s). Fix them, or add the "
              f"package to UNCONSUMED_ALLOWED / UNDECLARED_ALLOWED with a reason.")
        return 1

    print(f"\nOK: all {len(extras)} extras coherent - every package of each "
          f"non-exempt extra has a library consumer or a listed reason; no "
          f"version conflicts; every third-party import is declared or listed "
          f"({len(UNCONSUMED_ALLOWED)} unconsumed and {len(UNDECLARED_ALLOWED)} "
          f"undeclared entries allowed).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
