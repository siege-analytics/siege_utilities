"""
Census boundary crosswalk support for tracking geographic changes over time.

This module provides tools for working with Census boundary crosswalks,
which describe how geographic units (tracts, block groups, etc.) changed
between decennial census years (e.g., 2010 to 2020).

Key features:
- Download and cache crosswalk files from Census Bureau
- Apply crosswalks to transform data between boundary vintages
- Identify which geographies were split, merged, or unchanged

Example usage:
    from siege_utilities.geo.crosswalk import (
        get_crosswalk,
        apply_crosswalk,
        identify_boundary_changes,
        WeightMethod
    )

    # Get the crosswalk for California tracts
    crosswalk = get_crosswalk(
        source_year=2010,
        target_year=2020,
        geography_level='tract',
        state_fips='06'
    )

    # Transform 2010 data to 2020 boundaries
    df_2020 = apply_crosswalk(
        df=df_2010,
        source_year=2010,
        target_year=2020,
        geography_level='tract',
        weight_method=WeightMethod.AREA
    )

    # See which tracts changed
    changes = identify_boundary_changes(
        source_year=2010,
        target_year=2020,
        geography_level='tract',
        state_fips='06'
    )
"""

import importlib

# Dependency-free names (enums, data classes, the CrosswalkUnavailable
# exception, constants) load eagerly: relationship_types imports only the
# stdlib, so catching CrosswalkUnavailable never requires pandas (#2074).
from .relationship_types import (
    # Enums
    RelationshipType,
    WeightMethod,
    # Data classes
    CrosswalkRelationship,
    CrosswalkMetadata,
    GeographyChange,
    # Exception (dependency-free so callers can catch it without pandas)
    CrosswalkUnavailable,
    # Constants
    SUPPORTED_CROSSWALK_YEARS,
    CROSSWALK_BASE_URL,
    CROSSWALK_FILE_PATTERNS,
)

# Pandas-dependent names load lazily (PEP 562 __getattr__). Importing this
# package must not pull in pandas just to make the exception importable; the
# client and processor still require pandas and fail loudly when it is missing
# (the ModuleNotFoundError propagates from importlib.import_module here).
_LAZY_IMPORTS = {
    'CrosswalkClient': '.crosswalk_client',
    'get_crosswalk': '.crosswalk_client',
    'get_crosswalk_client': '.crosswalk_client',
    'get_crosswalk_metadata': '.crosswalk_client',
    'list_available_crosswalks': '.crosswalk_client',
    'CROSSWALK_CACHE_TIMEOUT_DAYS': '.crosswalk_client',
    'CrosswalkProcessor': '.crosswalk_processor',
    'apply_crosswalk': '.crosswalk_processor',
    'apply_crosswalk_chain': '.crosswalk_processor',
    'normalize_to_year': '.crosswalk_processor',
    'identify_boundary_changes': '.crosswalk_processor',
    'get_split_tracts': '.crosswalk_processor',
    'get_merged_tracts': '.crosswalk_processor',
}


def __getattr__(name):
    module_path = _LAZY_IMPORTS.get(name)
    if module_path is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod = importlib.import_module(module_path, __name__)
    val = getattr(mod, name)
    globals()[name] = val
    return val


def __dir__():
    return sorted(set(list(globals().keys()) + list(_LAZY_IMPORTS.keys())))


__all__ = [
    # Enums
    'RelationshipType',
    'WeightMethod',
    # Data classes
    'CrosswalkRelationship',
    'CrosswalkMetadata',
    'GeographyChange',
    # Client
    'CrosswalkClient',
    'CrosswalkUnavailable',
    'get_crosswalk',
    'get_crosswalk_client',
    'get_crosswalk_metadata',
    'list_available_crosswalks',
    # Processor
    'CrosswalkProcessor',
    'apply_crosswalk',
    'apply_crosswalk_chain',
    'normalize_to_year',
    # Analysis
    'identify_boundary_changes',
    'get_split_tracts',
    'get_merged_tracts',
    # Constants
    'SUPPORTED_CROSSWALK_YEARS',
    'CROSSWALK_BASE_URL',
    'CROSSWALK_FILE_PATTERNS',
    'CROSSWALK_CACHE_TIMEOUT_DAYS',
]
