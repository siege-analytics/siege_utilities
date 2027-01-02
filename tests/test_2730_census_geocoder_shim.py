"""#2730 — mutation-kill coverage for the ``geo/census_geocoder`` deprecation shim.

The module is a thin re-export shim (the implementation moved to
``siege_utilities.geo.providers.census_geocoder`` during ELE-2438); it had ZERO
test coverage before this file. These tests pin the shim's observable contract
so cosmic-ray mutants of the ``warnings.warn`` call, the warning category/message
and the re-export surface are killed rather than surviving silently.
"""

from __future__ import annotations

import importlib
import sys

import pytest

import siege_utilities.geo.providers.census_geocoder as _impl

SHIM = "siege_utilities.geo.census_geocoder"

PUBLIC = [
    "CensusGeocodeError",
    "CensusGeocodeResult",
    "CensusVintage",
    "geocode_batch",
    "geocode_batch_chunked",
    "geocode_results_to_dataframe",
    "geocode_single",
    "select_vintage_for_cycle",
]
PRIVATE = ["_get_geocoder", "_parse_single_result", "_safe_float"]


def _fresh_import():
    """Reload the shim so the module-level ``warnings.warn`` fires again."""
    sys.modules.pop(SHIM, None)
    return importlib.import_module(SHIM)


def test_import_emits_deprecation_warning_with_move_message():
    with pytest.warns(DeprecationWarning, match=r"census_geocoder has moved"):
        _fresh_import()


def test_deprecation_message_names_new_location_and_removal_version():
    with pytest.warns(DeprecationWarning) as record:
        _fresh_import()
    msgs = [str(w.message) for w in record if issubclass(w.category, DeprecationWarning)]
    assert any("providers.census_geocoder" in m for m in msgs), msgs
    assert any("v10.0.0" in m for m in msgs), msgs


def test_warning_is_not_a_plain_user_warning():
    # Category mutated away from DeprecationWarning must fail: filter to only
    # DeprecationWarning records and require at least one.
    with pytest.warns(DeprecationWarning) as record:
        _fresh_import()
    deprecations = [w for w in record if issubclass(w.category, DeprecationWarning)]
    assert deprecations, "shim import must raise a DeprecationWarning"


def test_public_reexports_are_the_implementation_objects():
    shim = _fresh_import()
    for name in PUBLIC:
        assert getattr(shim, name) is getattr(_impl, name), name


def test_private_reexports_present_and_identical():
    # These are absent from the impl __all__, so they arrive ONLY via the shim's
    # explicit import list; dropping any explicit import would break this.
    shim = _fresh_import()
    for name in PRIVATE:
        assert getattr(shim, name) is getattr(_impl, name), name


def test_shim_all_is_the_public_surface():
    shim = _fresh_import()
    assert sorted(shim.__all__) == sorted(PUBLIC)


def test_reexported_select_vintage_for_cycle_is_wired():
    # Guards that the callable re-export actually resolves to working logic
    # (implementation is tested in the providers suite; this pins the wiring).
    shim = _fresh_import()
    assert shim.select_vintage_for_cycle(2024) is _impl.CensusVintage.CURRENT
    assert shim.select_vintage_for_cycle(2016) is _impl.CensusVintage.CENSUS_2010
