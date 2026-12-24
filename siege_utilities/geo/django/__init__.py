"""
GeoDjango integration for temporal geographic feature data.

This module provides Django models for storing and querying geographic
boundaries with full GeoDjango spatial support and temporal validity tracking.

Requirements:
    - Django >= 4.2
    - djangorestframework-gis >= 1.0
    - PostGIS database

Usage:
    Add 'siege_utilities.geo.django' to INSTALLED_APPS.

Example:
    >>> from siege_utilities.geo.django.models import State, County, Tract  # doctest: +SKIP
    >>> from siege_utilities.geo.django.services import BoundaryPopulationService  # doctest: +SKIP

    # Fetch boundaries containing a point
    >>> from django.contrib.gis.geos import Point  # doctest: +SKIP
    >>> point = Point(-122.4194, 37.7749, srid=4326)  # doctest: +SKIP
    >>> tract = Tract.objects.filter(geometry__contains=point).first()  # doctest: +SKIP

    # Populate boundaries from TIGER/Line
    >>> service = BoundaryPopulationService()  # doctest: +SKIP
    >>> service.populate_counties(year=2020, state_fips='06')  # doctest: +SKIP
"""

from __future__ import annotations

import importlib
import importlib.util
import logging
import os
import platform
from pathlib import Path
from typing import Optional

log = logging.getLogger(__name__)

# Check for Django availability
_django_available = importlib.util.find_spec("django") is not None
_gis_available = False
# The exception (if any) that made GeoDjango unavailable, kept so
# _check_dependencies can name the real cause -- a missing GDAL C library
# (ImproperlyConfigured) otherwise surfaces as a misleading "configure a
# spatial database" message (#1905).
_gis_unavailable_reason: Optional[BaseException] = None

# Auto-detect GDAL library on macOS if not already set.
# Django's libgdal.py / libgeos.py read the library path ONLY from Django
# settings (GDAL_LIBRARY_PATH / GEOS_LIBRARY_PATH); neither loader reads the
# process environment. Setting the env var here therefore helps only when a
# settings module copies it into Django settings -- as this repo's test
# project does (tests/django_project/settings.py). Without that, Django falls
# back to ctypes.util.find_library, which may not find a Homebrew library.
# (#1901)
if "GDAL_LIBRARY_PATH" not in os.environ and platform.system() == "Darwin":
    for _candidate in (
        "/opt/homebrew/lib/libgdal.dylib",   # Apple Silicon Homebrew
        "/usr/local/lib/libgdal.dylib",       # Intel Homebrew
    ):
        if Path(_candidate).exists():
            os.environ["GDAL_LIBRARY_PATH"] = _candidate
            break

if "GEOS_LIBRARY_PATH" not in os.environ and platform.system() == "Darwin":
    for _candidate in (
        "/opt/homebrew/lib/libgeos_c.dylib",
        "/usr/local/lib/libgeos_c.dylib",
    ):
        if Path(_candidate).exists():
            os.environ["GEOS_LIBRARY_PATH"] = _candidate
            break


def _probe_gis_available() -> tuple[bool, Optional[BaseException]]:
    """Probe whether GeoDjango can be imported.

    Returns ``(available, reason)``: ``reason`` is the caught exception when
    GeoDjango is unavailable (``None`` on success or when Django is absent).
    The cause is logged at WARNING so a missing GDAL library is observable,
    without raising -- Django and GeoDjango stay optional (#1905).
    """
    if not _django_available:
        return False, None
    # Imported here so that Django stays an optional dependency.
    from django.core.exceptions import ImproperlyConfigured

    try:
        # importlib.import_module (not a bare import) so the probe is
        # patchable in tests without a real broken GDAL install.
        importlib.import_module("django.contrib.gis.db.models")
        return True, None
    except (ImportError, RuntimeError, ImproperlyConfigured) as exc:
        # ImportError: django.contrib.gis cannot be imported.
        # RuntimeError: kept from the earlier handler.
        # ImproperlyConfigured: Django could not load the GDAL C library
        # (for example, GDAL is not installed on the system).
        log.warning("GeoDjango unavailable: %s: %s", type(exc).__name__, exc)
        return False, exc


_gis_available, _gis_unavailable_reason = _probe_gis_available()


def _check_dependencies():
    """Check that Django and GeoDjango are available."""
    if not _django_available:
        raise ImportError(
            "Django is not installed. Install it with: pip install django>=4.2"
        )
    if not _gis_available:
        message = (
            "GeoDjango is not available. Ensure you have a spatial database "
            "(PostGIS, SpatiaLite) configured and django.contrib.gis installed."
        )
        if _gis_unavailable_reason is not None:
            # Name the real cause (e.g. a missing GDAL C library) and chain it,
            # instead of pointing every failure at the database (#1905).
            raise ImportError(
                f"{message} Original cause: "
                f"{type(_gis_unavailable_reason).__name__}: {_gis_unavailable_reason}"
            ) from _gis_unavailable_reason
        raise ImportError(message)


def get_model(model_name: str):
    """
    Lazily import a model by name.

    Args:
        model_name: Name of the model (e.g., 'State', 'County', 'Tract')

    Returns:
        The Django model class

    Raises:
        ImportError: If Django/GeoDjango is not available
        ValueError: If the model name is not recognized
    """
    _check_dependencies()
    from . import models as model_module

    if not hasattr(model_module, model_name):
        raise ValueError(f"Unknown model: {model_name}")
    return getattr(model_module, model_name)


def get_service(service_name: str):
    """
    Lazily import a service by name.

    Args:
        service_name: Name of the service (e.g., 'BoundaryPopulationService')

    Returns:
        The service class

    Raises:
        ImportError: If Django/GeoDjango is not available
    """
    _check_dependencies()
    from . import services as services_module

    if not hasattr(services_module, service_name):
        raise ValueError(f"Unknown service: {service_name}")
    return getattr(services_module, service_name)


# Version info — derived from package metadata so it never drifts from the
# real package version (was hard-coded "3.0.0" while the package was at 9.x;
# #2312 residual nit). Mirrors the resolution in the top-level
# siege_utilities.__init__.
try:
    from importlib.metadata import version as _meta_version
    __version__ = _meta_version("siege-utilities")
except (ImportError, ValueError, ModuleNotFoundError):
    __version__ = "9.0.0"  # fallback for editable installs without metadata

__all__ = [
    # Models (lazy)
    "get_model",
    "get_service",
    # Version
    "__version__",
    # Availability checks
    "_django_available",
    "_gis_available",
]
