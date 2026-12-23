"""Deprecation shim — re-exports from :mod:`siege_utilities.geo.providers.boundary_providers`.

Moved during ELE-2438 (spatial providers consolidated under
``geo/providers/``). Will be removed in v10.0.0.
"""

import warnings as _warnings

_warnings.warn(
    "siege_utilities.geo.boundary_providers has moved to "
    "siege_utilities.geo.providers.boundary_providers. Update your imports; "
    "this shim will be removed in v10.0.0.",
    DeprecationWarning,
    stacklevel=2,
)

from .providers.boundary_providers import (  # noqa: E402
    BoundaryFetchError,
    BoundaryProvider,
    CensusTIGERProvider,
    GADMProvider,
    RDHProvider,
    resolve_boundary_provider,
)

__all__ = [
    "BoundaryFetchError",
    "BoundaryProvider",
    "CensusTIGERProvider",
    "GADMProvider",
    "RDHProvider",
    "resolve_boundary_provider",
]
