"""Error-path coverage (SU-4b) for geo.django.services.population_service."""
import pytest

# GeoDjango management commands/services imported below require libgdal at
# import time. Skip the whole module when GDAL is unavailable (the no-GDAL CI
# job, Databricks, Lambda) so collection does not hard-fail; these tests still
# run and count for SU-4b wherever GDAL is present.
try:
    from django.core.exceptions import ImproperlyConfigured
except ImportError:  # Django itself absent
    ImproperlyConfigured = ImportError
try:
    from django.contrib.gis.db import models as _gis_models  # noqa: F401
except (ImportError, RuntimeError, ImproperlyConfigured, OSError):
    pytest.skip("GeoDjango/GDAL not available", allow_module_level=True)
from unittest.mock import MagicMock, patch

from siege_utilities.geo.django.services.population_service import (
    BoundaryPopulationService,
)


def test_download_boundaries_raises_on_unknown_geography_type():
    with pytest.raises(ValueError) as exc_info:
        BoundaryPopulationService()._download_boundaries("not_a_geography", 2020)
    assert "Unknown geography type" in str(exc_info.value)


def test_download_boundaries_fetches_and_returns_the_geodataframe():
    """#1620: the real download path is wired to fetch_geographic_boundaries and
    returns its GeoDataFrame. Before the fix it raised TypeError on every call,
    so the happy path had no test. Mock the fetch and assert the result is
    unwrapped and returned (no TypeError)."""
    import geopandas as gpd
    from shapely.geometry import box

    gdf = gpd.GeoDataFrame(
        {"GEOID": ["06"]}, geometry=[box(-120, 34, -119, 35)], crs=4326,
    )
    result = MagicMock(success=True, geodataframe=gdf)
    # fetch_geographic_boundaries is imported inside the method from
    # siege_utilities.geo, so patch it at that source.
    with patch("siege_utilities.geo.fetch_geographic_boundaries", return_value=result) as fetch:
        out = BoundaryPopulationService()._download_boundaries("state", 2020)

    fetch.assert_called_once()
    assert out is gdf
