"""
Time-series analysis for Census longitudinal data.

This module provides tools for analyzing Census data across multiple years,
including change metrics, trend classification, and multi-year data fetching.

Submodules load on first attribute access via PEP 562 ``__getattr__`` (#2295).
The eager imports this previously used pulled pandas/numpy (via
``longitudinal_data`` / ``change_metrics`` / ``trend_classifier`` /
``crosswalk_analytics``) just to reach the pure-Python contract types
(``TrendCategory``, ``TrendThresholds``, the crosswalk metric dataclasses), so
those could not be imported on a minimal install. Lazy loading keeps every
public name resolvable (``from siege_utilities.geo.timeseries import X`` still
works) while deferring the heavy modules until a name that needs them is used.

Example usage:
    from siege_utilities.geo.timeseries import (
        get_longitudinal_data,
        calculate_change_metrics,
        classify_trends,
    )
"""

import importlib
import sys

# name -> (module path, source attribute). The dependency-free contract types
# resolve from leaf modules (``_trend_types`` / ``_crosswalk_metrics``); the
# heavy functions/constants resolve from their original modules on first access.
_LAZY_IMPORTS = {
    # longitudinal_data (heavy)
    "get_longitudinal_data": (".longitudinal_data", "get_longitudinal_data"),
    "get_available_years": (".longitudinal_data", "get_available_years"),
    "get_available_survey_years": (".longitudinal_data", "get_available_years"),
    "validate_longitudinal_years": (".longitudinal_data", "validate_longitudinal_years"),
    "ACS5_AVAILABLE_YEARS": (".longitudinal_data", "ACS5_AVAILABLE_YEARS"),
    "DECENNIAL_YEARS": (".longitudinal_data", "DECENNIAL_YEARS"),
    # config constant (dependency-free)
    "BOUNDARY_CHANGE_YEARS": ("siege_utilities.config.census_constants", "BOUNDARY_CHANGE_YEARS"),
    # change_metrics (heavy)
    "calculate_change_metrics": (".change_metrics", "calculate_change_metrics"),
    "calculate_multi_period_changes": (".change_metrics", "calculate_multi_period_changes"),
    "calculate_index": (".change_metrics", "calculate_index"),
    "get_change_summary": (".change_metrics", "get_change_summary"),
    # trend classification — contract types from the dep-free leaf
    "TrendCategory": ("._trend_types", "TrendCategory"),
    "TrendThresholds": ("._trend_types", "TrendThresholds"),
    # trend classification — heavy functions/constants
    "classify_trends": (".trend_classifier", "classify_trends"),
    "classify_by_zscore": (".trend_classifier", "classify_by_zscore"),
    "classify_by_quantiles": (".trend_classifier", "classify_by_quantiles"),
    "get_trend_summary": (".trend_classifier", "get_trend_summary"),
    "identify_outliers": (".trend_classifier", "identify_outliers"),
    "compare_trends": (".trend_classifier", "compare_trends"),
    "THRESHOLD_PRESETS": (".trend_classifier", "THRESHOLD_PRESETS"),
    "DEFAULT_THRESHOLDS": (".trend_classifier", "DEFAULT_THRESHOLDS"),
    # crosswalk analytics — result types from the dep-free leaf
    "BoundaryStabilityMetrics": ("._crosswalk_metrics", "BoundaryStabilityMetrics"),
    "AllocationEfficiencyMetrics": ("._crosswalk_metrics", "AllocationEfficiencyMetrics"),
    "ChainLink": ("._crosswalk_metrics", "ChainLink"),
    "ReallocationChain": ("._crosswalk_metrics", "ReallocationChain"),
    # crosswalk analytics — heavy functions
    "compute_boundary_stability": (".crosswalk_analytics", "compute_boundary_stability"),
    "compute_allocation_efficiency": (".crosswalk_analytics", "compute_allocation_efficiency"),
    "build_reallocation_chain": (".crosswalk_analytics", "build_reallocation_chain"),
    "compare_vintage_stability": (".crosswalk_analytics", "compare_vintage_stability"),
    "identify_volatile_boundaries": (".crosswalk_analytics", "identify_volatile_boundaries"),
}

__all__ = list(_LAZY_IMPORTS.keys())


def __getattr__(name):
    entry = _LAZY_IMPORTS.get(name)
    if entry is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_path, source_name = entry
    package = None if module_path.startswith("siege_utilities.") else __name__
    mod = importlib.import_module(module_path, package)
    value = getattr(mod, source_name)
    setattr(sys.modules[__name__], name, value)
    return value


def __dir__():
    return sorted(set(list(globals().keys()) + list(_LAZY_IMPORTS.keys())))
