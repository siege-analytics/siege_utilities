"""#2597 — boundary providers raise a uniform, catchable input-error type.

Before this change, GADMProvider / RDHProvider signalled bad input with a bare
``ValueError`` while CensusTIGERProvider raised ``BoundaryFetchError`` — so a
caller could not catch provider input failures uniformly, and ``except
SiegeGeoError`` (the 9.0 catch-all, #2594) missed them entirely.

This change raises ``BoundaryInputError`` for GADM/RDH input validation.
``BoundaryInputError`` is ``BoundaryRetrievalError`` (``SiegeGeoError`` family)
AND ``ValueError``, so the normalization is additive/non-breaking: existing
``except ValueError`` still works, and ``except SiegeGeoError`` now does too.

Scope note: this PR normalizes the raised TYPES only (not return shape, #2596).
The missing-geopandas ``ImportError`` is intentionally left as ``ImportError`` —
it is the library-wide optional-dependency signal, not an input error.
"""
from __future__ import annotations

import pytest

from siege_utilities.exceptions import SiegeError, SiegeGeoError
from siege_utilities.geo.boundary_result import BoundaryInputError
from siege_utilities.geo.providers.boundary_providers import (
    GADMProvider,
    RDHProvider,
)


def test_boundary_input_error_is_siege_and_value_error():
    assert issubclass(BoundaryInputError, SiegeGeoError)
    assert issubclass(BoundaryInputError, SiegeError)
    assert issubclass(BoundaryInputError, ValueError)  # non-breaking reparent


# Each case raises at input validation, before any network / geopandas import.
_CASES = [
    pytest.param(lambda: GADMProvider().get_boundary("admin1"),
                 id="gadm-missing-country"),
    pytest.param(lambda: GADMProvider().get_boundary("bogus_level", "USA"),
                 id="gadm-unknown-level"),
    pytest.param(lambda: RDHProvider().get_boundary("bogus_level"),
                 id="rdh-unknown-level"),
    pytest.param(lambda: RDHProvider().get_boundary("precinct"),
                 id="rdh-missing-state"),
]


@pytest.mark.parametrize("call", _CASES)
def test_bad_input_raises_boundary_input_error(call):
    with pytest.raises(BoundaryInputError) as excinfo:
        call()
    exc = excinfo.value
    # Uniform + catchable as the 9.0 family (the point of #2597) ...
    assert isinstance(exc, SiegeGeoError)
    assert isinstance(exc, SiegeError)
    # ... and still catchable as ValueError (additive, non-breaking).
    assert isinstance(exc, ValueError)
    assert exc.stage == "input_validation"


@pytest.mark.parametrize("call", _CASES)
def test_catchable_via_except_siege_geo_error(call):
    # Demonstrate the uniform catch a downstream caller would now write.
    with pytest.raises(SiegeGeoError):
        call()
