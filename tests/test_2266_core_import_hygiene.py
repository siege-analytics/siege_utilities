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


# The full set of optional-extra import names, blocked inside the probe so a
# public exception/contract type must resolve to its real class with EVERY
# optional extra unavailable (not just pandas/numpy/geopandas). Only the core
# runtime deps and the stdlib stay importable — exactly a minimal install.
_BLOCK_ALL = tuple(sorted(OPTIONAL_DEP_IMPORT_NAMES))


def _probe_import(module_path: str, attr: str, *, require_exception: bool) -> subprocess.CompletedProcess:
    """Resolve ``module_path.attr`` in a fresh interpreter with all optional extras blocked.

    ``getattr`` is used (not just ``fromlist``) so the probe exercises a
    package's lazy ``__getattr__`` — the real caller path. ``isinstance(obj,
    type)`` rejects an optional-dependency wrapper (a stub *function* handed
    back when a heavy dep is missing), which is the exact regression #2295
    guards: a public type must come back as the real class, never a stub.
    """
    exc_clause = "assert issubclass(obj, Exception), obj\n        " if require_exception else ""
    return _run(
        f"""
        import builtins, sys
        _real = builtins.__import__
        _blocked = {_BLOCK_ALL!r}
        def _guard(name, *a, **k):
            top = name.split(".", 1)[0]
            if top in _blocked:
                raise ImportError("blocked optional dep: " + name)
            return _real(name, *a, **k)
        builtins.__import__ = _guard
        mod = __import__({module_path!r}, fromlist=[{attr!r}])
        obj = getattr(mod, {attr!r})
        assert isinstance(obj, type), ("not a type (optional-dep stub?): " + repr(obj))
        {exc_clause}print("OK")
        """
    )


# (public export path, attribute) pairs for exception types a caller is
# expected to ``except``. Each must import with every optional extra blocked.
# Keep in step with the import-hygiene sweep (#2295): when a public exception
# moves to a dependency-free leaf, add both its leaf path and its public
# package/top-level path here.
PUBLIC_EXCEPTION_IMPORTS = [
    ("siege_utilities.geo.crosswalk", "CrosswalkUnavailable"),  # #2074
    ("siege_utilities.geo", "CrosswalkUnavailable"),
    ("siege_utilities.exceptions", "SiegeError"),
    ("siege_utilities.exceptions", "SiegeDataError"),
    ("siege_utilities.exceptions", "SiegeGeoError"),
    # connectors error hierarchy — dep-free leaf core._redaction (#2295/#2296)
    ("siege_utilities.connectors", "ConnectorError"),
    ("siege_utilities.connectors", "ConnectorAuthError"),
    ("siege_utilities.connectors", "ConnectorRateLimitError"),
    ("siege_utilities.connectors", "ConnectorNotFoundError"),
    ("siege_utilities", "ConnectorError"),
    # geo Census API exception hierarchy — dep-free leaf _census_api_errors (#2295)
    ("siege_utilities.geo._census_api_errors", "CensusAPIError"),
    ("siege_utilities.geo._census_api_errors", "CensusServerError"),
    ("siege_utilities.geo._census_api_errors", "CensusAPIKeyError"),
    ("siege_utilities.geo._census_api_errors", "CensusRateLimitError"),
    ("siege_utilities.geo._census_api_errors", "CensusVariableError"),
    ("siege_utilities.geo._census_api_errors", "CensusGeographyError"),
    ("siege_utilities.geo", "CensusAPIError"),
    ("siege_utilities.geo", "CensusServerError"),
    ("siege_utilities.geo", "CensusGeographyError"),
    # geo spatial-data exception — dep-free leaf spatial_data_errors (#2295)
    ("siege_utilities.geo.spatial_data_errors", "SpatialDataError"),
    # survey exceptions — dep-free leaf survey._errors (#2295); registry is
    # unblocked transitively (it only imports from survey.models).
    ("siege_utilities.survey._errors", "SignificanceError"),
    ("siege_utilities.survey._errors", "WavesError"),
    ("siege_utilities.survey._errors", "WeightingConvergenceError"),
    ("siege_utilities.survey._errors", "CrosstabInputError"),
    ("siege_utilities.survey", "WavesError"),
    ("siege_utilities.survey", "WeightingConvergenceError"),
    ("siege_utilities.survey.registry", "ClientSurveyError"),
    ("siege_utilities.survey", "ClientSurveyError"),
    ("siege_utilities.survey.render", "RenderError"),
    # reporting exceptions — dep-free leaves split out of heavy report modules (#2295)
    ("siege_utilities.reporting.report_errors", "TableRowTooTallError"),
    ("siege_utilities.reporting.analytics.polling_errors", "PollingAnalysisError"),
    # analytics social-media errors — annotation-only pandas now TYPE_CHECKING-guarded (#2295)
    ("siege_utilities.analytics._social_protocol", "SocialMediaError"),
    ("siege_utilities.analytics._social_protocol", "SocialMediaAuthError"),
    ("siege_utilities.analytics._social_protocol", "SocialMediaRateLimitError"),
    ("siege_utilities.analytics", "SocialMediaError"),
    ("siege_utilities.analytics", "SocialMediaAuthError"),
    ("siege_utilities.analytics", "SocialMediaRateLimitError"),
]

# (public export path, attribute) pairs for lightweight CONTRACT objects —
# result dataclasses, enums, runtime-checkable Protocols — that callers name
# without catching. A Protocol/dataclass/enum is not an Exception subclass, so
# these are checked for ``isinstance(obj, type)`` only (#2295).
PUBLIC_CONTRACT_IMPORTS = [
    # connectors protocol + bulk-upsert result types — dep-free leaf _contracts
    ("siege_utilities.connectors._contracts", "ConnectorProtocol"),
    ("siege_utilities.connectors._contracts", "UpsertResult"),
    ("siege_utilities.connectors._contracts", "UpsertError"),
    ("siege_utilities.connectors", "ConnectorProtocol"),
    ("siege_utilities.connectors", "UpsertResult"),
    ("siege_utilities.connectors", "UpsertError"),
    ("siege_utilities", "ConnectorProtocol"),
    ("siege_utilities", "UpsertResult"),
    ("siege_utilities", "UpsertError"),
    # geo timeseries contract types — dep-free leaves (_trend_types,
    # _crosswalk_metrics), reachable via the lazy geo/timeseries/__init__ (#2295).
    ("siege_utilities.geo.timeseries._trend_types", "TrendCategory"),
    ("siege_utilities.geo.timeseries._trend_types", "TrendThresholds"),
    ("siege_utilities.geo.timeseries._crosswalk_metrics", "BoundaryStabilityMetrics"),
    ("siege_utilities.geo.timeseries._crosswalk_metrics", "AllocationEfficiencyMetrics"),
    ("siege_utilities.geo.timeseries._crosswalk_metrics", "ChainLink"),
    ("siege_utilities.geo.timeseries._crosswalk_metrics", "ReallocationChain"),
    ("siege_utilities.geo.timeseries", "TrendCategory"),
    ("siege_utilities.geo.timeseries", "TrendThresholds"),
    ("siege_utilities.geo.timeseries", "BoundaryStabilityMetrics"),
    ("siege_utilities.geo.timeseries", "AllocationEfficiencyMetrics"),
    ("siege_utilities.geo.timeseries", "ChainLink"),
    ("siege_utilities.geo.timeseries", "ReallocationChain"),
    # geo Census catalog metadata types — pure-Python, unblocked by the lazy
    # geo/census/__init__ (PEP 562) conversion (#2295).
    ("siege_utilities.geo.census.catalog", "CensusCatalogDataset"),
    ("siege_utilities.geo.census.catalog", "CensusFamily"),
    ("siege_utilities.geo.census.catalog", "CensusSubject"),
    ("siege_utilities.geo.census.catalog", "CensusTable"),
    ("siege_utilities.geo.census.catalog", "CensusVariable"),
    ("siege_utilities.geo.census.catalog", "CensusCatalog"),
    ("siege_utilities.geo.census.catalog", "FamilyType"),
    ("siege_utilities.geo.census.catalog", "SearchLevel"),
    ("siege_utilities.geo.census.catalog", "SearchResult"),
    ("siege_utilities.geo.census", "CensusCatalogDataset"),
    ("siege_utilities.geo.census", "FamilyType"),
    ("siege_utilities.geo.census", "SearchLevel"),
    ("siege_utilities.geo.census", "SearchResult"),
    # survey model/registry/render contract types — models' pandas is
    # TYPE_CHECKING-guarded + locally imported; render's is annotation-only (#2295).
    ("siege_utilities.survey.models", "Chain"),
    ("siege_utilities.survey.models", "Cluster"),
    ("siege_utilities.survey.models", "Stack"),
    ("siege_utilities.survey.models", "View"),
    ("siege_utilities.survey.models", "Wave"),
    ("siege_utilities.survey.models", "WaveSet"),
    ("siege_utilities.survey.models", "WeightScheme"),
    ("siege_utilities.survey", "Chain"),
    ("siege_utilities.survey", "WaveSet"),
    ("siege_utilities.survey", "WeightScheme"),
    ("siege_utilities.survey.registry", "ClientSurveyRegistry"),
    ("siege_utilities.survey", "ClientSurveyRegistry"),
    ("siege_utilities.survey.render", "ArgumentCluster"),
    # data.statistics cross-tab result/spec types — dep-free leaf _crosstab_types (#2295)
    ("siege_utilities.data.statistics._crosstab_types", "ChiSquareResult"),
    ("siege_utilities.data.statistics._crosstab_types", "CrossTabSpec"),
    ("siege_utilities.data.statistics", "ChiSquareResult"),
    ("siege_utilities.data.statistics", "CrossTabSpec"),
    # analytics social contract types — annotation-only pandas TYPE_CHECKING-guarded (#2295)
    ("siege_utilities.analytics._social_protocol", "SocialMediaProtocol"),
    ("siege_utilities.analytics._social_protocol", "SocialPost"),
    ("siege_utilities.analytics._social_protocol", "SocialMetric"),
    ("siege_utilities.analytics", "SocialMediaProtocol"),
    ("siege_utilities.analytics", "SocialPost"),
    ("siege_utilities.analytics", "SocialMetric"),
    # analytics pricing result types — dep-free leaf _pricing_types (#2295)
    ("siege_utilities.analytics._pricing_types", "PricePoint"),
    ("siege_utilities.analytics._pricing_types", "PricingCorridor"),
    ("siege_utilities.analytics", "PricePoint"),
    ("siege_utilities.analytics", "PricingCorridor"),
    # geo dual-source Census contract types — dep-free leaf _dual_source_types,
    # reachable now that geo/census/__init__ is lazy (#2295).
    ("siege_utilities.geo.census._dual_source_types", "Provenance"),
    ("siege_utilities.geo.census._dual_source_types", "CensusDataSource"),
    ("siege_utilities.geo.census._dual_source_types", "AlternationPolicy"),
]


@pytest.mark.parametrize("module_path,attr", PUBLIC_EXCEPTION_IMPORTS)
def test_public_exceptions_import_without_heavy_extras(module_path, attr):
    """Public exception types import with every optional extra blocked."""
    proc = _probe_import(module_path, attr, require_exception=True)
    assert proc.returncode == 0 and "OK" in proc.stdout, (
        f"{module_path}.{attr} is not importable without the heavy extras "
        f"(a public exception must be catchable on a minimal install):\n"
        f"{proc.stderr}"
    )


@pytest.mark.parametrize("module_path,attr", PUBLIC_CONTRACT_IMPORTS)
def test_public_contract_types_import_without_heavy_extras(module_path, attr):
    """Public contract types (dataclass/enum/Protocol) import with extras blocked."""
    proc = _probe_import(module_path, attr, require_exception=False)
    assert proc.returncode == 0 and "OK" in proc.stdout, (
        f"{module_path}.{attr} is not importable without the heavy extras "
        f"(a public contract type must resolve to the real class on a minimal "
        f"install, never an optional-dependency stub):\n"
        f"{proc.stderr}"
    )
