"""Deprecation shim — re-exports from :mod:`siege_utilities.geo.providers.redistricting_data_hub`.

RDH is an external spatial data source; moved to ``geo/providers/`` under
ELE-2438 (D3) so all spatial sources live in one place. Will be removed
in v10.0.0.
"""
import warnings as _warnings

_warnings.warn(
    "siege_utilities.data.redistricting_data_hub has moved to "
    "siege_utilities.geo.providers.redistricting_data_hub. Update your imports; "
    "this shim will be removed in v10.0.0.",
    DeprecationWarning,
    stacklevel=2,
)

from ..geo.providers.redistricting_data_hub import *  # noqa: F401, F403, E402

# Re-export everything from the canonical module location
from ..geo.providers.redistricting_data_hub import __all__ as _upstream_all  # noqa: F401, E402
__all__ = _upstream_all if _upstream_all else []  # noqa: E402
