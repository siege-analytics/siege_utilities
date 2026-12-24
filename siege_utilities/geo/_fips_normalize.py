"""Dependency-free state/FIPS input normalizers (#1616).

These are pure string helpers — no pandas/geopandas/census source. They lived
in ``geo/spatial_data.py``, whose module top does ``import geopandas``, so on a
core install the lazy loader returned a dependency stub and callers could not
normalize a FIPS code without installing ``[geo]``. Defined here (stdlib only)
and re-exported from ``spatial_data`` unchanged.

Note: the state *lookup* functions in ``spatial_data`` (``validate_state_fips``,
``get_state_abbreviation``, ``get_available_state_fips`` …) genuinely delegate
to the Census source (``_get_census_source()``) and stay gated behind ``[geo]``
— they are not pure and are intentionally left there.
"""

from __future__ import annotations

from typing import Union

__all__ = [
    "normalize_fips_code",
    "normalize_state_abbreviation",
    "normalize_state_input",
    "normalize_state_name",
]


def normalize_state_input(raw_input: str) -> str:
    """
    Normalize state input to handle formatting and trivial errors.

    Args:
        raw_input: Raw state input (name, abbreviation, or FIPS)

    Returns:
        Normalized input (uppercase, trimmed, FIPS padded)

    Examples:
        normalize_state_input("  ca  ") -> "CA"
        normalize_state_input("CAlifornia") -> "CALIFORNIA"
        normalize_state_input("6") -> "06"
    """
    if not raw_input:
        return raw_input

    # Trim whitespace and convert to uppercase
    normalized = raw_input.strip().upper()

    # Handle numeric FIPS codes (6 -> 06)
    if normalized.isdigit():
        return normalized.zfill(2)

    return normalized


def normalize_state_name(name: str) -> str:
    """
    Normalize state name input (e.g., "CAlifornia" -> "CALIFORNIA").

    Args:
        name: State name input

    Returns:
        Normalized state name in uppercase
    """
    return normalize_state_input(name)


def normalize_state_abbreviation(abbrev: str) -> str:
    """
    Normalize state abbreviation input (e.g., " ca " -> "CA").

    Args:
        abbrev: State abbreviation input

    Returns:
        Normalized state abbreviation in uppercase
    """
    return normalize_state_input(abbrev)


def normalize_fips_code(fips: Union[str, int]) -> str:
    """
    Normalize FIPS code input (e.g., 6 -> "06", "6" -> "06").

    Args:
        fips: FIPS code as string or integer

    Returns:
        Normalized FIPS code as 2-digit string
    """
    if isinstance(fips, int):
        fips = str(fips)

    normalized = str(fips).strip()
    if normalized.isdigit():
        return normalized.zfill(2)

    return normalized.upper()
