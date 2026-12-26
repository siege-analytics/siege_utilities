"""Dependency-free spatial-data exception (#2295).

``SpatialDataError`` is a plain ``RuntimeError`` subclass a caller catches
around non-boundary spatial-data fetches. It lived in ``spatial_data``, which
imports geopandas and bs4 at module top, so it could not be named on a minimal
install. Defined here (stdlib-only) and re-exported from ``spatial_data``
unchanged. See the ``geo.geocoding_errors`` precedent.
"""

from __future__ import annotations

__all__ = ["SpatialDataError"]


# 9.0 (#2594): join the SiegeError hierarchy so `except SiegeError` catches geo failures.
from siege_utilities.exceptions import SiegeSpatialError  # noqa: E402


class SpatialDataError(SiegeSpatialError, RuntimeError):
    """Raised when a non-boundary spatial data fetch fails unexpectedly.

    Used by GovernmentDataSource and OpenStreetMapDataSource, which load
    generic portal datasets and OSM Overpass results respectively. Boundary
    retrieval has its own exception hierarchy in boundary_result.py.

    Use the ``__cause__`` attribute (set via ``raise ... from e``) to inspect
    the underlying exception (HTTPError, JSONDecodeError, etc.).
    """
