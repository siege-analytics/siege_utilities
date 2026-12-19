"""Core-vs-extras import-hygiene guards (#2266 / #2074).

Two invariants protect the library's lazy-loading promise (CLAUDE.md
architectural decision #6) for minimal-install consumers (Lambda, notebooks,
edge):

1. ``import siege_utilities`` (the bare top-level import) must not pull ANY
   optional-extra dependency. Only the declared core runtime deps
   (pyyaml, requests, httpx, tqdm, pydantic) and the standard library may be
   imported eagerly.
2. Public exception types that callers are expected to ``except`` must be
   importable without the heavy extras — a caller must be able to name the
   exception it catches without installing pandas/geopandas.

Both are measured in a FRESH interpreter (subprocess), because the pytest
process has already imported heavy modules for other tests; only a clean
interpreter reflects what a real minimal-install consumer loads.

Tamper test (must go RED): add ``import pandas`` to
``siege_utilities/__init__.py`` and ``test_core_import_pulls_no_optional_dep``
fails; make ``CrosswalkUnavailable`` import pandas again (revert #2074) and
``test_public_exceptions_import_without_heavy_extras`` fails.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap

import pytest

pytestmark = [pytest.mark.core, pytest.mark.smoke]

# Import-module names of every optional extra in pyproject.toml. None of these
# is a core runtime dependency, so none may be imported by a bare
# ``import siege_utilities``. Keep in step with pyproject [project.optional-
# dependencies]; a new extra's import name should be added here.
OPTIONAL_DEP_IMPORT_NAMES = frozenset({
    # data
    "pandas", "numpy", "openpyxl", "pyarrow", "faker", "scipy",
    # geo
    "geopandas", "shapely", "pyproj", "fiona", "geopy", "rtree",
    "mapclassify", "tobler", "osmnx", "pysal", "numba", "censusgeocode",
    "topojson", "geoalchemy2", "bs4", "soupsieve",
    # gdal / h3 / s2 / wkls / etter
    "osgeo", "h3", "s2sphere", "wkls", "etter",
    # reporting
    "matplotlib", "seaborn", "folium", "branca", "plotly", "reportlab",
    "PyPDF2", "PIL", "fonttools", "pptx", "google",
    # analytics
    "google_auth_oauthlib", "googleapiclient", "facebook_business", "snowflake",
    # crm
    "msal",
    # distributed / databricks
    "pyspark", "sedona", "databricks",
    # geodjango
    "django", "rest_framework", "rest_framework_gis", "psycopg2",
    # config-extras
    "hydra", "hydra_zen", "omegaconf",
    # web
    "lxml",
    # performance / database / schema
    "duckdb", "sqlalchemy", "psycopg",
    # 3d / s3 / credentials / notebooks
    "pydeck", "boto3", "keyring", "papermill", "nbclient", "nbformat",
    "ipykernel",
    # survey
    "weightipy",
})


def _run(code: str) -> subprocess.CompletedProcess:
    """Execute ``code`` in a fresh interpreter that can import siege_utilities.

    The child is a clean interpreter (its sys.modules is empty), but it must be
    able to find the package. Propagate the parent's import path via PYTHONPATH
    so this works whether siege_utilities is installed (CI) or only on the path
    via pytest's ``pythonpath=.`` (local worktree).
    """
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    paths = [p for p in sys.path if p]
    if existing:
        paths.append(existing)
    env["PYTHONPATH"] = os.pathsep.join(paths)
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code)],
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
    )


def test_core_import_pulls_no_optional_dep():
    """A bare ``import siege_utilities`` loads no optional-extra dependency."""
    deny = ",".join(sorted(OPTIONAL_DEP_IMPORT_NAMES))
    proc = _run(
        f"""
        import sys
        import siege_utilities  # noqa: F401
        deny = set({deny!r}.split(","))
        leaked = sorted(m for m in sys.modules
                        if m.split(".", 1)[0] in deny)
        print("LEAKED:" + ",".join(leaked))
        """
    )
    assert proc.returncode == 0, (
        f"`import siege_utilities` failed in a clean interpreter:\n{proc.stderr}"
    )
    line = next((ln for ln in proc.stdout.splitlines()
                 if ln.startswith("LEAKED:")), None)
    assert line is not None, f"guard produced no verdict:\n{proc.stdout}\n{proc.stderr}"
    leaked = [m for m in line[len("LEAKED:"):].split(",") if m]
    assert not leaked, (
        "import siege_utilities eagerly pulled optional-extra dependencies "
        f"(must stay lazy): {leaked}"
    )


# (public export path, attribute) pairs for exception types a caller is
# expected to catch. Each must import with the heavy extras unavailable.
PUBLIC_EXCEPTION_IMPORTS = [
    ("siege_utilities.geo.crosswalk", "CrosswalkUnavailable"),  # #2074
    ("siege_utilities.geo", "CrosswalkUnavailable"),
    ("siege_utilities.exceptions", "SiegeError"),
    ("siege_utilities.exceptions", "SiegeDataError"),
    ("siege_utilities.exceptions", "SiegeGeoError"),
]


@pytest.mark.parametrize("module_path,attr", PUBLIC_EXCEPTION_IMPORTS)
def test_public_exceptions_import_without_heavy_extras(module_path, attr):
    """Public exception types import with pandas/numpy/geopandas blocked."""
    proc = _run(
        f"""
        import builtins, sys
        _real = builtins.__import__
        _blocked = ("pandas", "numpy", "geopandas", "shapely", "pyproj", "fiona")
        def _guard(name, *a, **k):
            top = name.split(".", 1)[0]
            if top in _blocked:
                raise ImportError("blocked optional dep: " + name)
            return _real(name, *a, **k)
        builtins.__import__ = _guard
        mod = __import__({module_path!r}, fromlist=[{attr!r}])
        obj = getattr(mod, {attr!r})
        assert isinstance(obj, type) and issubclass(obj, Exception), obj
        print("OK")
        """
    )
    assert proc.returncode == 0 and "OK" in proc.stdout, (
        f"{module_path}.{attr} is not importable without the heavy extras "
        f"(a public exception must be catchable on a minimal install):\n"
        f"{proc.stderr}"
    )
