"""Mutation-kill coverage for the geo.boundary_providers deprecation shim (#2731).

``siege_utilities/geo/boundary_providers.py`` is a back-compat shim (ELE-2438):
importing it must (1) emit a ``DeprecationWarning`` that names both the old and
new import paths and the removal version, and (2) re-export the provider API as
the *same objects* as ``geo.providers.boundary_providers``. No prior test
imported the shim, so every mutation to its warning text, warning category, or
``__all__`` survived. These tests pin that behaviour.
"""
from __future__ import annotations

import importlib
import sys
import warnings

import pytest

from siege_utilities.geo.providers import boundary_providers as _canonical

_SHIM = "siege_utilities.geo.boundary_providers"

_EXPORTS = (
    "BoundaryFetchError",
    "BoundaryProvider",
    "CensusTIGERProvider",
    "GADMProvider",
    "RDHProvider",
    "resolve_boundary_provider",
)


def _fresh_import():
    """Import the shim fresh so its module-level warning fires again."""
    sys.modules.pop(_SHIM, None)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        module = importlib.import_module(_SHIM)
    return module, caught


def test_import_emits_deprecation_warning_naming_both_paths() -> None:
    module, caught = _fresh_import()
    assert module is not None
    deprecations = [w for w in caught if issubclass(w.category, DeprecationWarning)]
    assert len(deprecations) == 1, (
        f"expected exactly one DeprecationWarning, got {[str(w.message) for w in caught]}"
    )
    msg = str(deprecations[0].message)
    # Names the OLD path, the NEW path, and the removal version.
    assert "siege_utilities.geo.boundary_providers" in msg
    assert "siege_utilities.geo.providers.boundary_providers" in msg
    assert "v10.0.0" in msg
    assert "moved" in msg


def test_warning_points_outside_the_shim_module() -> None:
    # stacklevel>=2 is the whole point of a module-level deprecation: the warning
    # must be attributed to the importer, NOT to the shim's own warnings.warn
    # line. A stacklevel mutated down to 1 would attribute it to
    # boundary_providers.py itself. Kill that.
    _module, caught = _fresh_import()
    deprecations = [w for w in caught if issubclass(w.category, DeprecationWarning)]
    assert deprecations, "no DeprecationWarning emitted"
    for w in deprecations:
        assert not w.filename.replace("\\", "/").endswith(
            "siege_utilities/geo/boundary_providers.py"
        ), (
            "deprecation warning is attributed to the shim's own line "
            f"({w.filename}:{w.lineno}); stacklevel must point at the importer"
        )


def test_warning_is_deprecationwarning_not_plain_warning() -> None:
    _module, caught = _fresh_import()
    categories = {w.category for w in caught}
    assert DeprecationWarning in categories
    # Not silently widened to a base Warning that tooling would not flag.
    assert all(issubclass(w.category, Warning) for w in caught)


@pytest.mark.parametrize("name", _EXPORTS)
def test_reexport_is_same_object_as_canonical(name: str) -> None:
    module, _caught = _fresh_import()
    assert hasattr(module, name), f"shim dropped re-export {name!r}"
    assert getattr(module, name) is getattr(_canonical, name), (
        f"{name} is not the canonical providers.boundary_providers object"
    )


def test_all_lists_exactly_the_public_exports() -> None:
    module, _caught = _fresh_import()
    assert sorted(module.__all__) == sorted(_EXPORTS)
