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

# Eager imports are restricted to dependency-free leaf modules so that
# importing this package (or catching CrosswalkUnavailable) does not pull
# pandas/numpy. relationship_types is stdlib-only (dataclasses/enum/typing) and
# _exceptions is stdlib-only. The heavy client/processor modules (which import
# pandas, numpy) load lazily on first attribute access via PEP 562 __getattr__.
# See #2074 / #2266 (core-vs-extras import hygiene).
import importlib
import sys

from .relationship_types import (
    # Enums
    RelationshipType,
    WeightMethod,
    # Data classes
    CrosswalkRelationship,
    CrosswalkMetadata,
    GeographyChange,
    # Constants
    SUPPORTED_CROSSWALK_YEARS,
    CROSSWALK_BASE_URL,
    CROSSWALK_FILE_PATTERNS,
)

from ._exceptions import CrosswalkUnavailable

# name -> submodule providing it, resolved lazily (these modules import pandas).
_LAZY_IMPORTS = {
    # crosswalk_client
    'CrosswalkClient': '.crosswalk_client',
    'get_crosswalk': '.crosswalk_client',
    'get_crosswalk_client': '.crosswalk_client',
    'get_crosswalk_metadata': '.crosswalk_client',
    'list_available_crosswalks': '.crosswalk_client',
    'CROSSWALK_CACHE_TIMEOUT_DAYS': '.crosswalk_client',
    # crosswalk_processor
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
    mod = importlib.import_module(module_path, __package__)
    val = getattr(mod, name)
    setattr(sys.modules[__name__], name, val)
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
