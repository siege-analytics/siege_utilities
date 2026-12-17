"""Regression tests for #1618.

1. The never-imported, un-entangled heavy packages fonttools and hydra-zen must
   not be declared in any extra.
2. Importing ``siege_utilities.examples.enhanced_features_demo`` must not
   reconfigure the host application's root logger (its ``basicConfig`` call
   moved under ``if __name__ == "__main__"``).

Scope note (#1618): pypdf2, osmnx and pysal are intentionally retained even
though no module under ``siege_utilities/`` imports them. Each is load-bearing
for the TEST matrix, not the library:
  - pypdf2 is used by reporting tests (PDF readback) and is kept in [reporting]
    alongside reportlab so those tests skip together where reporting is absent;
  - osmnx and pysal each transitively provision matplotlib into the [geo] test
    environment where reporting tests are collected.
Removing them is a separate CI-environment-decoupling follow-up.
"""

import logging
import tomllib
from pathlib import Path

import pytest

_PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"

# Removed entirely: never imported anywhere, no transitive or test role.
_FULLY_REMOVED = ("fonttools", "hydra-zen")


def _all_declared_packages() -> set[str]:
    data = tomllib.loads(_PYPROJECT.read_text(encoding="utf-8"))
    extras = data["project"].get("optional-dependencies", {})
    names = set()
    for specs in extras.values():
        for spec in specs:
            name = spec.split(";")[0].strip()
            for sep in ("==", ">=", "<=", "~=", "!=", ">", "<", "["):
                name = name.split(sep)[0]
            names.add(name.strip().lower())
    return names


@pytest.mark.parametrize("pkg", _FULLY_REMOVED)
def test_unentangled_unused_package_is_not_declared(pkg):
    assert pkg.lower() not in _all_declared_packages(), (
        f"{pkg} has no import site and no transitive/test role; it must not be "
        f"declared in any extra (#1618)"
    )


def test_importing_examples_demo_does_not_touch_root_logger():
    pytest.importorskip("geopandas")  # the demo imports geopandas at module load
    import sys
    mod = "siege_utilities.examples.enhanced_features_demo"
    sys.modules.pop(mod, None)

    root = logging.getLogger()
    saved_handlers = root.handlers[:]
    saved_level = root.level
    try:
        # Simulate a host that has not configured logging yet; logging.basicConfig
        # is a no-op once the root has handlers, so the import-time harm (and any
        # tamper restoring the module-level call) is only observable against a
        # pristine root: a stray basicConfig would add a handler and set the level.
        root.handlers = []
        root.setLevel(logging.WARNING)

        __import__(mod)

        assert root.handlers == [], (
            "importing the examples demo added a root logging handler "
            "(basicConfig must stay under __main__, #1618)"
        )
        assert root.level == logging.WARNING, (
            "importing the examples demo changed the root logger level (#1618)"
        )
    finally:
        root.handlers = saved_handlers
        root.setLevel(saved_level)
