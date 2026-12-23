"""Deprecation shim — re-exports from :mod:`siege_utilities.data.statistics.moe_propagation`.

Moved during ELE-2437. Will be removed in v10.0.0.
"""
import warnings as _warnings

_warnings.warn(
    "siege_utilities.data.moe_propagation has moved to "
    "siege_utilities.data.statistics.moe_propagation. Update your imports; "
    "this shim will be removed in v10.0.0.",
    DeprecationWarning,
    stacklevel=2,
)

from .statistics.moe_propagation import *  # noqa: F401, F403, E402
from .statistics.moe_propagation import __all__  # noqa: F401, E402
