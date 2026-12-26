"""#2594 — every geo exception family is in the SiegeError hierarchy.

9.0 documents a base exception hierarchy whose headline contract is that a
single ``except SiegeError`` catches the whole family. Before this change only
``BoundaryRetrievalError`` honored it in geo; the other family roots subclassed
stdlib types directly and escaped ``except SiegeError`` (the keystone finding of
the fresh architecture review, #2363/#2385).

The fix is ADDITIVE: each root now lists ``SiegeGeoError`` (or
``SiegeSpatialError`` for spatial) as an *additional* first base while keeping
its original stdlib base, so ``except SiegeError`` now works AND
``except ValueError`` / ``except LookupError`` / ``except RuntimeError`` still do.

This suite is the calibration proof: it FAILS on pre-fix code (the roots escape
SiegeError) and passes after.
"""
from __future__ import annotations

import importlib

import pytest

from siege_utilities.exceptions import SiegeError, SiegeGeoError, SiegeSpatialError

# (module, class, stdlib base that MUST remain catchable or None)
GEO_EXCEPTION_ROOTS = [
    ("siege_utilities.geo.boundary_result", "BoundaryRetrievalError", None),
    ("siege_utilities.geo.providers.boundary_providers", "BoundaryFetchError", RuntimeError),
    ("siege_utilities.geo._census_api_errors", "CensusAPIError", None),
    ("siege_utilities.geo.providers.census_geocoder", "CensusGeocodeError", RuntimeError),
    ("siege_utilities.geo.crosswalk._exceptions", "CrosswalkUnavailable", ValueError),
    ("siege_utilities.geo.providers.etter_filter", "EtterError", RuntimeError),
    ("siege_utilities.geo.providers.etter_to_geometry", "EtterToGeometryError", RuntimeError),
    ("siege_utilities.geo.gazetteers.base", "GazetteerError", RuntimeError),
    ("siege_utilities.geo.geocoding_core", "GeocodingError", RuntimeError),
    ("siege_utilities.geo.isochrones", "IsochroneError", None),
    ("siege_utilities.geo.providers.nces_download", "NCESDownloadError", None),
    ("siege_utilities.geo.providers.omb_delineation", "OMBDelineationError", None),
    ("siege_utilities.geo.place_history", "PlaceHistoryError", RuntimeError),
    ("siege_utilities.geo.precinct_vtd", "ReconciliationError", RuntimeError),
    ("siege_utilities.geo.spatial_data_errors", "SpatialDataError", RuntimeError),
    ("siege_utilities.geo.spatial_transformations", "SpatialQueryError", RuntimeError),
    ("siege_utilities.geo.plans.registry", "PlanResolutionError", LookupError),
    ("siege_utilities.geo.plans.registry", "PlanOverlapError", ValueError),
]

# Representative subclasses — they must inherit SiegeError transitively.
GEO_EXCEPTION_SUBCLASSES = [
    ("siege_utilities.geo._census_api_errors", "CensusRateLimitError"),
    ("siege_utilities.geo.boundary_result", "BoundaryInputError"),
    ("siege_utilities.geo.gazetteers.base", "GazetteerNotFoundError"),
    ("siege_utilities.geo.isochrones", "IsochroneNetworkError"),
    ("siege_utilities.geo.crosswalk.ct_planning_region", "CTCrosswalkUnavailable"),
]


def _load(mod, name):
    return getattr(importlib.import_module(mod), name)


@pytest.mark.parametrize("mod,name,_old", GEO_EXCEPTION_ROOTS)
def test_geo_exception_root_is_siege_error(mod, name, _old):
    cls = _load(mod, name)
    assert issubclass(cls, SiegeError), (
        f"{name} escapes `except SiegeError` — the 9.0 catch-all contract is false for it"
    )


@pytest.mark.parametrize("mod,name,_old", GEO_EXCEPTION_ROOTS)
def test_except_siegeerror_actually_catches(mod, name, _old):
    cls = _load(mod, name)
    # Build without running __init__: some roots (e.g. BoundaryRetrievalError)
    # require extra constructor args. `except SiegeError` keys on the class, not
    # instance state, so a bare instance is the faithful probe.
    try:
        raise cls.__new__(cls)
    except SiegeError as caught:
        assert isinstance(caught, cls)
    else:  # pragma: no cover - only reached if the raise is not caught
        pytest.fail(f"`except SiegeError` did not catch {name}")


@pytest.mark.parametrize("mod,name,old", [t for t in GEO_EXCEPTION_ROOTS if t[2] is not None])
def test_original_stdlib_base_still_catches(mod, name, old):
    # Backward-compat: the additive reparent must NOT drop the original base,
    # so existing `except ValueError/LookupError/RuntimeError` keeps working.
    cls = _load(mod, name)
    assert issubclass(cls, old), f"{name} lost its {old.__name__} base (breaking change)"
    with pytest.raises(old):
        raise cls.__new__(cls)


@pytest.mark.parametrize("mod,name", GEO_EXCEPTION_SUBCLASSES)
def test_geo_exception_subclass_inherits_siege_error(mod, name):
    cls = _load(mod, name)
    assert issubclass(cls, SiegeError)


def test_spatial_errors_are_siege_spatial_error():
    for mod, name in (
        ("siege_utilities.geo.spatial_data_errors", "SpatialDataError"),
        ("siege_utilities.geo.spatial_transformations", "SpatialQueryError"),
    ):
        cls = _load(mod, name)
        assert issubclass(cls, SiegeSpatialError)
        assert issubclass(cls, SiegeGeoError)  # SiegeSpatialError <: SiegeGeoError
