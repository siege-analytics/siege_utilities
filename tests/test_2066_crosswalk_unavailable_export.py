"""CrosswalkUnavailable is exported wherever the crosswalk functions are (#2066, #1408).

Callers following the #1408 migration note import get_crosswalk and
apply_crosswalk from siege_utilities.geo, so the exception must be importable
from there too, as the same class the client raises. Each export entry is
pinned separately so removing any one of them fails a test.
"""
import importlib


def test_crosswalk_package_all_lists_crosswalk_unavailable():
    crosswalk_pkg = importlib.import_module("siege_utilities.geo.crosswalk")
    assert "CrosswalkUnavailable" in crosswalk_pkg.__all__


def test_geo_all_lists_crosswalk_unavailable_with_its_siblings():
    geo = importlib.import_module("siege_utilities.geo")
    for name in ("CrosswalkUnavailable", "get_crosswalk", "apply_crosswalk"):
        assert name in geo.__all__, name


def test_geo_export_is_the_class_the_client_raises():
    from siege_utilities.geo import CrosswalkUnavailable as from_geo
    from siege_utilities.geo.crosswalk import CrosswalkUnavailable as from_package
    from siege_utilities.geo.crosswalk.crosswalk_client import (
        CrosswalkUnavailable as from_client,
    )

    assert from_geo is from_package is from_client
    assert issubclass(from_geo, ValueError)
