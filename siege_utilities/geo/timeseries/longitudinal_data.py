"""
Longitudinal data fetching for Census time-series analysis.

This module provides functions to fetch Census data across multiple years
and normalize them to a consistent boundary vintage for time-series analysis.

It integrates with:
- CensusAPIClient for fetching demographic data
- Crosswalk module for boundary normalization

Example usage:
    from siege_utilities.geo.timeseries import get_longitudinal_data

    # Fetch median income for California tracts 2010-2020
    df = get_longitudinal_data(
        variables='B19013_001E',
        years=[2010, 2015, 2020],
        geography='tract',
        state='California',
        target_year=2020,
        intensive_columns=['B19013_001E'],
    )

    # Result has columns: GEOID, B19013_001E_2010, B19013_001E_2015, B19013_001E_2020

    # Multi-decade alignment with inflation adjustment
    from siege_utilities.geo.timeseries.longitudinal_data import LongitudinalAligner

    aligner = LongitudinalAligner(target_vintage=2020)
    aligned = aligner.align(df_2010, source_vintage=2010, geography='tract')
    adjusted = aligner.adjust_inflation(aligned, dollar_columns=['B19013_001E'],
                                         from_year=2010, to_year=2020)
"""

import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Union, TYPE_CHECKING

import pandas as pd

from ..crosswalk.relationship_types import SUPPORTED_CROSSWALK_YEARS as _SUPPORTED_CROSSWALK_YEARS
from ..place_history import _raise_for_ct_2022_crossing

if TYPE_CHECKING:
    import geopandas as gpd

log = logging.getLogger(__name__)

__all__ = [
    "AlignmentResult",
    "LongitudinalAligner",
    "get_available_years",
    "get_longitudinal_data",
    "inflation_factor",
    "validate_longitudinal_years",
]


# =============================================================================
# CONFIGURATION (canonical source: siege_utilities.config.census_constants)
# =============================================================================

from siege_utilities.config.census_constants import (
    ACS5_AVAILABLE_YEARS,
    DECENNIAL_YEARS,
)


# =============================================================================
# LONGITUDINAL DATA FUNCTIONS
# =============================================================================

def get_longitudinal_data(
    variables: Union[str, List[str]],
    years: List[int],
    geography: str = 'tract',
    state: Optional[str] = None,
    county_fips: Optional[str] = None,
    target_year: int = 2020,
    normalize_boundaries: bool = True,
    include_moe: bool = False,
    include_geometry: bool = False,
    dataset: str = 'acs5',
    strict_years: bool = True,
    intensive_columns: Optional[List[str]] = None,
) -> pd.DataFrame:
    """
    Fetch Census data for multiple years and return in wide format.

    This function:
    1. Fetches data for each requested year
    2. Optionally normalizes all data to a consistent boundary year
    3. Merges into a wide-format DataFrame with year-suffixed columns

    Args:
        variables: Census variable code(s) or predefined group name
            (e.g., 'B19013_001E', ['B19013_001E', 'B01001_001E'], or 'income')
        years: List of years to fetch data for
        geography: Geographic level ('state', 'county', 'tract', 'block_group')
        state: State identifier (name, abbreviation, or FIPS code)
        county_fips: County FIPS code (3 digits) for filtering
        target_year: Year to normalize boundaries to (default: 2020)
        normalize_boundaries: If True, apply crosswalks to normalize all years
            to target_year boundaries. Required for accurate comparisons.
        include_moe: Include margin of error columns. With
            normalize_boundaries=True, each ACS MOE is combined by
            root-sum-of-squares of ``w * MOE`` over the source pieces of a
            target, sqrt(sum((w * MOE)**2)) (Census ACS handbook, 2020,
            chapter 8), assuming independent estimates and fixed allocation
            shares. The MOE of an estimate listed in intensive_columns is
            excluded with a warning (#1477; see CrosswalkProcessor.transform).
        include_geometry: If True, include geometry from target year
        dataset: Census dataset ('acs5', 'acs1')
        strict_years: If True (default), raise ValueError when any requested year
            is unavailable or fails to fetch. If False, log warnings and continue
            with available years.
        intensive_columns: Variable names for rates, ratios, medians, and
            densities to area-weight average during boundary normalization.
            Other numeric columns are allocated and summed as extensive values.
            None logs a warning when transforming numeric columns; pass [] for
            data containing only extensive values.

    Returns:
        Wide-format DataFrame with columns:
        - GEOID: Geography identifier (in target_year vintage if normalized)
        - NAME: Geography name (from most recent year)
        - {variable}_{year}: Variable value for each year

    Example:
        # Get income data for LA County tracts 2015-2020
        df = get_longitudinal_data(
            variables='B19013_001E',
            years=[2015, 2017, 2020],
            geography='tract',
            state='CA',
            county_fips='037',
            intensive_columns=['B19013_001E'],
        )

        # Columns: GEOID, NAME, B19013_001E_2015, B19013_001E_2017, B19013_001E_2020
    """
    # Import here to avoid circular imports
    from ..census_api_client import CensusAPIClient, VARIABLE_GROUPS
    from ...config import normalize_state_identifier

    # Validate inputs
    if not years:
        raise ValueError("Must provide at least one year")

    # Validate requested years against dataset availability
    valid_years = validate_longitudinal_years(years, dataset)
    unavailable_years = set(years) - set(valid_years)
    if unavailable_years and strict_years:
        raise ValueError(
            f"Years {sorted(unavailable_years)} are not available for dataset '{dataset}'. "
            f"Available: {sorted(get_available_years(dataset))}. "
            f"Pass strict_years=False to skip unavailable years."
        )

    years = sorted(valid_years)

    # Resolve variables
    if isinstance(variables, str):
        if variables in VARIABLE_GROUPS:
            var_list = VARIABLE_GROUPS[variables].copy()
        else:
            var_list = [variables]
    else:
        var_list = list(variables)

    # Normalize state
    state_fips = None
    if state:
        state_fips = normalize_state_identifier(state)

    log.info(
        f"Fetching longitudinal data: {len(var_list)} variables, "
        f"{len(years)} years ({min(years)}-{max(years)}), {geography} level"
    )

    # Fetch data for each year
    client = CensusAPIClient()
    yearly_data = {}

    for year in years:
        log.info(f"Fetching data for {year}...")
        try:
            df = client.fetch_data(
                variables=var_list,
                year=year,
                dataset=dataset,
                geography=geography,
                state_fips=state_fips,
                county_fips=county_fips,
                include_moe=include_moe
            )

            if not df.empty:
                yearly_data[year] = df
                log.info(f"  Retrieved {len(df)} rows for {year}")
            else:
                log.warning(f"  No data returned for {year}")

        except Exception as e:
            # Any per-year fetch failure is surfaced: strict_years re-raises it
            # as ValueError (documented), otherwise it is logged and skipped.
            if strict_years:
                raise ValueError(
                    f"Failed to fetch data for year {year}: {e}. "
                    f"Pass strict_years=False to skip failed years."
                ) from e
            log.warning(f"  Failed to fetch data for {year}: {e}")
            continue

    if not yearly_data:
        raise ValueError("No data could be fetched for any year")

    # Normalize boundaries if requested
    if normalize_boundaries:
        yearly_data = _normalize_boundaries_multi_year(
            yearly_data=yearly_data,
            target_year=target_year,
            geography_level=geography,
            state_fips=state_fips,
            intensive_columns=intensive_columns,
        )

    # Merge into wide format
    result = _merge_to_wide_format(
        yearly_data=yearly_data,
        var_list=var_list,
        include_moe=include_moe
    )

    # Add geometry if requested
    if include_geometry:
        result = _add_geometry(
            df=result,
            geography=geography,
            state_fips=state_fips,
            year=target_year,
            county_fips=county_fips,
        )

    log.info(f"Longitudinal data complete: {len(result)} rows, {len(result.columns)} columns")
    return result


def _normalize_boundaries_multi_year(
    yearly_data: Dict[int, pd.DataFrame],
    target_year: int,
    geography_level: str,
    state_fips: Optional[str],
    intensive_columns: Optional[List[str]] = None,
) -> Dict[int, pd.DataFrame]:
    """
    Normalize all years' data to target year boundaries.

    Args:
        yearly_data: Dictionary mapping year to DataFrame
        target_year: Year to normalize to
        geography_level: Geographic level
        state_fips: State FIPS code
        intensive_columns: Columns to area-weight average instead of summing.

    Returns:
        Dictionary with normalized DataFrames

    Raises:
        ValueError: CT county-equivalent or descendant data (county
            subdivision, tract, block group, block) would cross the
            unsupported 2022 planning-region recode to reach target_year.
            Recognized levels outside that recode, such as SLDU/SLDL, are
            not checked. Integer GEOIDs are zero-padded to the level's GEOID
            length before the check; with an absent or unrecognized
            geography_level they cannot be padded and raise when the data
            crosses 2022.
    """
    # Lightweight pre-check: reject an integer GEOID crossing 2022 without a
    # known level up front (its lost leading zero cannot be restored). Per-GEOID
    # CT coverage is resolved by the recode step below. Runs before
    # decennial-vintage equality can bypass normalization.
    for year, df in yearly_data.items():
        _raise_for_ct_2022_crossing(
            df.get('GEOID', ()), year, target_year, geography_level,
        )

    from ..crosswalk.crosswalk_processor import _acs_moe_columns, apply_crosswalk

    normalized = {}

    for year, df in yearly_data.items():
        if year == target_year:
            # No transformation needed
            normalized[year] = df
            continue

        # Connecticut's 2020->2022 planning-region recode composes with the
        # decennial transition. Forward (year < target), the decennial step
        # runs first (onto 2020 vintage) and the CT recode after (2020->2022+);
        # reverse (year > target), the CT recode runs first (2022+ ->2020) and
        # the decennial step after. Land levels (cousub/tract/block group/
        # block) recode as a 1:1 GEOID relabel; the many-to-many county level
        # and unsupported units raise (preserving the #1437/#1795 guard).
        if year < target_year:
            frame = _decennial_normalize(
                df, year, target_year, geography_level, state_fips,
                intensive_columns, _acs_moe_columns, apply_crosswalk,
            )
            frame = _recode_ct_frame(frame, year, target_year, geography_level)
        else:
            frame = _recode_ct_frame(df, year, target_year, geography_level)
            frame = _decennial_normalize(
                frame, year, target_year, geography_level, state_fips,
                intensive_columns, _acs_moe_columns, apply_crosswalk,
            )

        normalized[year] = frame

    return normalized


def _recode_ct_frame(
    df: pd.DataFrame,
    year: int,
    target_year: int,
    geography_level: str,
    geoid_column: str = 'GEOID',
) -> pd.DataFrame:
    """Relabel a frame's GEOID column across Connecticut's 2020<->2022 recode.

    Returns the frame unchanged when the year span does not cross 2022, the
    column is absent, the level is a recognized non-recoded level, or no CT
    GEOID is present (preserving the original column dtype). Otherwise returns a
    copy with CT GEOIDs relabeled onto the other vintage. Raises ``ValueError``
    (``CTCrosswalkUnavailable``) for uncovered, water, or many-to-many county
    GEOIDs, and fail-closed for an unknown level with CT-shaped GEOIDs.
    """
    if geoid_column not in df.columns:
        return df
    if not (min(year, target_year) < 2022 <= max(year, target_year)):
        return df

    from ..crosswalk.ct_planning_region import recode_geoid_values

    direction = 'forward' if year < target_year else 'reverse'
    new_values = recode_geoid_values(df[geoid_column], geography_level, direction)
    if new_values is None:
        return df

    out = df.copy()
    out[geoid_column] = new_values
    # Prevent separate old/new rows for the same mapped identifier: a 1:1 recode
    # of unique GEOIDs stays unique, so collisions mean a mapping defect.
    if out[geoid_column].duplicated().any() and not df[geoid_column].duplicated().any():
        raise ValueError(
            f"Connecticut 2020->2022 recode produced duplicate {geoid_column} "
            f"values from a frame with unique identifiers ({year}->{target_year}, "
            f"{geography_level}); the CT crosswalk mapping is inconsistent."
        )
    return out


def _decennial_normalize(
    df: pd.DataFrame,
    year: int,
    target_year: int,
    geography_level: str,
    state_fips: Optional[str],
    intensive_columns: Optional[List[str]],
    _acs_moe_columns,
    apply_crosswalk,
    geoid_column: str = 'GEOID',
) -> pd.DataFrame:
    """Apply the decennial-vintage crosswalk, or return the frame unchanged.

    Returns ``df`` unchanged when the source and target decennial boundary
    vintages match (the CT mid-decade recode is handled separately by
    :func:`_recode_ct_frame`). Fails loudly rather than falling back to the
    source-vintage frame (SU-1).
    """
    source_boundary_year = _get_boundary_year(year)
    target_boundary_year = _get_boundary_year(target_year)
    if source_boundary_year == target_boundary_year:
        return df

    log.info(
        f"  Normalizing {year} data from {source_boundary_year} to "
        f"{target_boundary_year} boundaries"
    )

    if intensive_columns is None:
        # ACS margins of error are combined by root-sum-of-squares, not
        # summed (#1477), so they are not listed as extensive.
        moe_columns = set(_acs_moe_columns(df.columns))
        numeric = [
            c for c in df.select_dtypes(include='number').columns
            if c != geoid_column and c not in moe_columns
        ]
        if numeric:
            log.warning(
                "Normalizing without intensive_columns: all numeric columns "
                "(%s) are treated as EXTENSIVE and allocated and summed. "
                "Pass intensive_columns=[...] to area-weight average "
                "rates/ratios/medians/densities.",
                numeric,
            )

    try:
        return apply_crosswalk(
            df=df,
            source_year=source_boundary_year,
            target_year=target_boundary_year,
            geography_level=geography_level,
            state_fips=state_fips,
            geoid_column=geoid_column,
            intensive_variables=intensive_columns,
        )
    except (ValueError, TypeError, KeyError, AttributeError, OSError) as e:
        # SU-1: do not fall back to the original-vintage frame. The caller
        # merges these years to wide format and attaches target-year
        # geometry, so a silent fallback would place source-vintage values
        # on target-vintage boundaries with no failure signal. Fail loudly.
        raise ValueError(
            f"Failed to normalize {year} data from {source_boundary_year} "
            f"to {target_boundary_year} boundaries: {e}. Returning the "
            f"original frame would mix {source_boundary_year}-vintage values "
            f"onto {target_boundary_year} geometry. Pass "
            f"normalize_boundaries=False to keep each year on its own "
            f"boundaries (note: with include_geometry=True the geometry is "
            f"still attached from target_year), or resolve the crosswalk "
            f"failure."
        ) from e


def _get_boundary_year(data_year: int) -> int:
    """
    Determine which Census boundary vintage a data year uses.

    ACS and other surveys use the boundaries from the most recent decennial:
    - 2010-2019 data uses 2010 boundaries
    - 2020+ data uses 2020 boundaries

    The CT 2022 recode is guarded separately by _normalize_boundaries_multi_year.

    Args:
        data_year: Year of the data

    Returns:
        Boundary vintage year (2010 or 2020)
    """
    if data_year >= 2020:
        return 2020
    elif data_year >= 2010:
        return 2010
    else:
        return 2000


def _merge_to_wide_format(
    yearly_data: Dict[int, pd.DataFrame],
    var_list: List[str],
    include_moe: bool
) -> pd.DataFrame:
    """
    Merge yearly DataFrames into wide format.

    Args:
        yearly_data: Dictionary mapping year to DataFrame
        var_list: List of variable codes
        include_moe: Whether MOE columns are included

    Returns:
        Wide-format DataFrame
    """
    if not yearly_data:
        raise ValueError(
            "No yearly data to merge: yearly_data is empty. "
            "Check that the Census API returned data for the requested years."
        )

    # Start with the most recent year for base info
    years = sorted(yearly_data.keys())
    base_year = years[-1]
    result = yearly_data[base_year][['GEOID', 'NAME']].copy()

    # Add year-suffixed columns for each variable
    for year in years:
        df = yearly_data[year]

        for var in var_list:
            if var in df.columns:
                col_name = f"{var}_{year}"
                # Merge on GEOID
                result = result.merge(
                    df[['GEOID', var]].rename(columns={var: col_name}),
                    on='GEOID',
                    how='outer'
                )

            # Include MOE if present
            if include_moe:
                moe_var = var[:-1] + 'M' if var.endswith('E') else None
                if moe_var and moe_var in df.columns:
                    moe_col_name = f"{moe_var}_{year}"
                    result = result.merge(
                        df[['GEOID', moe_var]].rename(columns={moe_var: moe_col_name}),
                        on='GEOID',
                        how='outer'
                    )

    return result


def _add_geometry(
    df: pd.DataFrame,
    geography: str,
    state_fips: Optional[str],
    year: int,
    county_fips: Optional[str] = None,
) -> "Union['gpd.GeoDataFrame', pd.DataFrame]":
    """
    Add geometry to the DataFrame.

    Args:
        df: DataFrame with GEOID column
        geography: Geographic level
        state_fips: State FIPS code
        year: Year for geometry
        county_fips: Optional county FIPS code to scope geometry to match
            demographics scope (prevents state-wide geometry with county-filtered data)

    Returns:
        GeoDataFrame with geometry if boundaries are available, otherwise the
        original DataFrame unchanged.
    """
    import geopandas as gpd
    from ..spatial_data import get_census_boundaries
    from ..geoid_utils import find_geoid_column

    log.info(f"Adding {year} geometry...")

    # Get boundaries
    boundaries = get_census_boundaries(
        year=year,
        geographic_level=geography,
        state_fips=state_fips
    )

    if boundaries is None or boundaries.empty:
        log.warning("Could not fetch geometry, returning DataFrame without geometry")
        return df

    # Filter boundaries by county if provided (TIGER files are per-state)
    if county_fips and geography in ['tract', 'block_group']:
        pre_filter_count = len(boundaries)
        county_col = None
        for col in ['COUNTYFP', 'COUNTYFP20', 'COUNTYFP10', 'countyfp']:
            if col in boundaries.columns:
                county_col = col
                break

        if county_col:
            boundaries = boundaries[boundaries[county_col] == county_fips].copy()
        else:
            geoid_col_temp = find_geoid_column(boundaries) or 'GEOID'
            if geoid_col_temp in boundaries.columns:
                prefix = state_fips + county_fips
                boundaries = boundaries[
                    boundaries[geoid_col_temp].astype(str).str.startswith(prefix)
                ].copy()

        log.info(
            f"Filtered geometry by county {county_fips}: "
            f"{pre_filter_count} → {len(boundaries)} features"
        )

    # Find GEOID column in boundaries
    boundary_geoid_col = find_geoid_column(boundaries)
    if boundary_geoid_col is None:
        for col in ['GEOID', 'GEOID20', 'GEOID10']:
            if col in boundaries.columns:
                boundary_geoid_col = col
                break

    if boundary_geoid_col is None:
        log.warning("Cannot find GEOID in boundaries, returning DataFrame without geometry")
        return df

    # Extract numeric GEOID if needed (TIGER format may include prefix)
    def extract_numeric_geoid(val):
        if pd.isna(val):
            return None
        s = str(val)
        if 'US' in s:
            return s.split('US')[-1]
        return s

    boundaries = boundaries.copy()
    boundaries['_join_geoid'] = boundaries[boundary_geoid_col].apply(extract_numeric_geoid)

    df = df.copy()
    df['_join_geoid'] = df['GEOID'].astype(str)

    # Merge — preserve canonical GEOID from demographics side by renaming
    # boundary GEOID to avoid collision, rather than dropping demographics GEOID
    if boundary_geoid_col == 'GEOID':
        boundaries = boundaries.rename(columns={'GEOID': 'GEOID_boundary'})

    merged = boundaries.merge(
        df,
        on='_join_geoid',
        how='right'
    )

    # Clean up join key and redundant boundary GEOID
    cols_to_drop = ['_join_geoid']
    if 'GEOID_boundary' in merged.columns:
        cols_to_drop.append('GEOID_boundary')
    merged = merged.drop(columns=cols_to_drop)

    if not isinstance(merged, gpd.GeoDataFrame):
        merged = gpd.GeoDataFrame(merged, geometry='geometry')

    return merged


def get_available_years(
    dataset: str = 'acs5',
    variable: Optional[str] = None
) -> List[int]:
    """
    Get list of available years for a Census dataset.

    Args:
        dataset: Census dataset ('acs5', 'acs1', 'dec')
        variable: Optional variable to check availability for

    Returns:
        List of available years
    """
    if dataset == 'acs5':
        return ACS5_AVAILABLE_YEARS.copy()
    elif dataset == 'acs1':
        return list(range(2005, 2024))  # ACS 1-year starts in 2005
    elif dataset == 'dec':
        return DECENNIAL_YEARS.copy()
    else:
        raise ValueError(
            f"Unknown dataset {dataset!r}. "
            f"Supported: 'acs5', 'acs1', 'dec'"
        )


def validate_longitudinal_years(
    years: List[int],
    dataset: str = 'acs5'
) -> List[int]:
    """
    Validate and filter years for longitudinal analysis.

    Args:
        years: Requested years
        dataset: Census dataset

    Returns:
        List of valid years

    Raises:
        ValueError: If no valid years
    """
    available = set(get_available_years(dataset))
    valid = [y for y in years if y in available]

    if not valid:
        raise ValueError(
            f"No valid years in {years}. "
            f"Available years for {dataset}: {sorted(available)}"
        )

    invalid = set(years) - set(valid)
    if invalid:
        log.warning(f"Skipping unavailable years: {sorted(invalid)}")

    return sorted(valid)


# =============================================================================
# CPI-U ANNUAL AVERAGES (Bureau of Labor Statistics, All Urban Consumers)
# Base period: 1982-84 = 100.  Used for inflation adjustment.
#
# Source: BLS series CUUR0000SA0 (CPI-U, U.S. city average, all items), annual
# average (period M13), retrieved 2026-12-18 from the BLS public API
# (https://api.bls.gov/publicAPI/v2/timeseries/data/CUUR0000SA0?annualaverage=true).
# Unlike a dated historical-CPI-U PDF, the series always contains the latest
# published year. Recent years (2024-2025) carry the BLS published precision;
# earlier years retain their historical 1-decimal values.
# =============================================================================

CPI_U_ANNUAL: Dict[int, float] = {
    2000: 172.2,
    2001: 177.1,
    2002: 179.9,
    2003: 184.0,
    2004: 188.9,
    2005: 195.3,
    2006: 201.6,
    2007: 207.3,
    2008: 215.3,
    2009: 214.5,
    2010: 218.1,
    2011: 224.9,
    2012: 229.6,
    2013: 233.0,
    2014: 236.7,
    2015: 237.0,
    2016: 240.0,
    2017: 245.1,
    2018: 251.1,
    2019: 255.7,
    2020: 258.8,
    2021: 271.0,
    2022: 292.7,
    2023: 304.7,
    2024: 313.689,
    2025: 321.943,
}


def inflation_factor(from_year: int, to_year: int) -> float:
    """Return the CPI-U multiplier to convert dollars from *from_year* to *to_year*.

    Raises ``KeyError`` if either year is not in the CPI-U table.
    """
    return CPI_U_ANNUAL[to_year] / CPI_U_ANNUAL[from_year]


# =============================================================================
# LONGITUDINAL ALIGNER
# =============================================================================

# Directed vintage transitions backed by the crosswalk client.
_SUPPORTED_TRANSITIONS = set(_SUPPORTED_CROSSWALK_YEARS)

# Decennial boundary vintages the aligner steps through, oldest first.
_DECENNIAL_VINTAGES = (2000, 2010, 2020)


def _normalize_geography_level(geography_level: str) -> str:
    """Map geography aliases ("Block Group", "block-group", ...) to registry keys."""
    geo = geography_level.lower().replace(" ", "_").replace("-", "_")
    return "block_group" if geo == "blockgroup" else geo


def _merge_data_onto_source_boundaries(source_boundaries, df, geoid_column):
    """Attach demographic ``df`` to ``source_boundaries`` for areal interpolation.

    A requested variable in ``df`` whose name also exists as a source-boundary
    attribute (TIGER ships ``NAME``, ``ALAND``, ``AWATER``, ``INTPTLAT`` ...)
    would otherwise be auto-suffixed by the join to ``<name>_x``/``<name>_y``,
    so the bare name disappears from the merged frame and
    :func:`interpolate_areal` raises ``Variables not found in source`` -- the
    requested variable is silently suffixed away. The ``df`` values are the
    authoritative data here, so the colliding boundary attributes are dropped
    before the join (never the join key or the geometry). Non-colliding
    boundary attributes are preserved. (#1373)

    Uses an inner join: ``df`` rows whose GEOID is absent from the boundaries
    are dropped; the caller logs that loss.
    """
    geom_name = source_boundaries.geometry.name
    df_columns = set(df.columns)
    collisions = [
        c for c in source_boundaries.columns
        if c in df_columns and c not in ("GEOID", geom_name) and c != geoid_column
    ]
    if collisions:
        log.debug(
            "Dropping source-boundary attribute(s) %s shadowed by requested "
            "variables before areal interpolation (#1373)",
            sorted(collisions),
        )
        source_boundaries = source_boundaries.drop(columns=collisions)
    return source_boundaries.merge(df, left_on="GEOID", right_on=geoid_column)


@dataclass
class AlignmentResult:
    """Result of a longitudinal alignment operation.

    Attributes:
        data: Aligned DataFrame with GEOIDs in the target vintage.
        source_vintage: Original boundary vintage year.
        target_vintage: Target boundary vintage year.
        method: Method used for alignment (``'identity'``, ``'crosswalk'``, or
            ``'areal'``).
        rows_before: Row count before alignment.
        rows_after: Row count after alignment.
        warnings: Any warnings generated during alignment.
    """

    data: pd.DataFrame
    source_vintage: int
    target_vintage: int
    method: str = "crosswalk"
    rows_before: int = 0
    rows_after: int = 0
    warnings: List[str] = field(default_factory=list)


class LongitudinalAligner:
    """Align Census data across vintage years with optional inflation adjustment.

    Aligns forward (older vintage to newer) one decade at a time, e.g.
    2000->2010->2020, or copies the data for equal vintages. Each step tries
    the Census crosswalk (published for 2010->2020 at tract, block_group, and
    county). When the crosswalk client raises ``CrosswalkUnavailable`` (no
    published crosswalk for the step, rejected before any cache access or
    download), the step falls back to areal interpolation, with
    ``method="areal"``, a result warning and a WARNING log. Every other
    crosswalk error propagates. Backward alignment (newer vintage to older)
    raises ValueError before any step.

    Parameters
    ----------
    target_vintage : int
        Target boundary vintage year (2000, 2010, or 2020).
    geography : str
        Geographic level (``'tract'``, ``'county'``, ``'block_group'``).
    state_fips : str, optional
        Two-digit state FIPS to limit crosswalk scope.

    Example
    -------
    ::

        aligner = LongitudinalAligner(target_vintage=2020)
        result = aligner.align(df_2010, source_vintage=2010, geography='tract')
        adjusted = aligner.adjust_inflation(
            result.data, dollar_columns=['B19013_001E'],
            from_year=2010, to_year=2020,
        )
    """

    def __init__(
        self,
        target_vintage: int = 2020,
        geography: str = "tract",
        state_fips: Optional[str] = None,
    ):
        if target_vintage not in (2000, 2010, 2020):
            raise ValueError(
                f"target_vintage must be 2000, 2010, or 2020, got {target_vintage}"
            )
        self.target_vintage = target_vintage
        self.geography = geography
        self.state_fips = state_fips

    # --------------------------------------------------------------------- #
    # Public API
    # --------------------------------------------------------------------- #

    def align(
        self,
        df: pd.DataFrame,
        source_vintage: int,
        geography: Optional[str] = None,
        state_fips: Optional[str] = None,
        geoid_column: str = "GEOID",
        intensive_columns: Optional[List[str]] = None,
    ) -> AlignmentResult:
        """Align *df* from *source_vintage* boundaries to :attr:`target_vintage`.

        Parameters
        ----------
        df : DataFrame
            Data with a GEOID column in *source_vintage* boundaries.
        source_vintage : int
            Boundary vintage of *df* (2000, 2010, or 2020).
        geography : str, optional
            Override instance geography.
        state_fips : str, optional
            Override instance state_fips.
        geoid_column : str
            Name of the GEOID column in *df*.

        Returns
        -------
        AlignmentResult
            Aligned data and provenance. Areal interpolation is used only when
            no crosswalk is published for a forward step (the crosswalk client
            raises ``CrosswalkUnavailable``), and is reported in ``method`` and
            ``warnings``.

        Raises
        ------
        ValueError
            If *source_vintage* is newer than the target vintage, or either is
            not a decennial vintage. These are rejected before crosswalk or
            areal interpolation. A forward step with no published crosswalk is
            not an error: it uses areal interpolation, as described above.
        RuntimeError
            If the crosswalk is unavailable and areal interpolation also fails.
            Includes the failing transition and both causes, chained from the
            areal error; no partial result is returned. A missing optional
            dependency (``ImportError``) from areal interpolation propagates
            unchanged, keeping its install hint. Every other crosswalk error,
            such as the refusal to area-weight intensive columns on a merge,
            propagates unchanged.
        """
        geo = geography or self.geography
        sfips = state_fips or self.state_fips
        rows_before = len(df)

        if source_vintage == self.target_vintage:
            return AlignmentResult(
                data=df.copy(),
                source_vintage=source_vintage,
                target_vintage=self.target_vintage,
                method="identity",
                rows_before=rows_before,
                rows_after=rows_before,
            )

        # Determine chain of transitions needed
        chain = self._transition_chain(source_vintage, self.target_vintage, geo)
        log.info(
            "Aligning %d rows from %d→%d via chain %s",
            rows_before, source_vintage, self.target_vintage, chain,
        )

        warnings: List[str] = []
        current_df = df.copy()
        method = "crosswalk"

        # Each crosswalk step adds <col>_coverage for every numeric value
        # column. A caller column of that name would be overwritten, so refuse
        # it here, before the per-step fallback can swallow the error.
        value_cols = [
            c for c in df.select_dtypes(include="number").columns
            if c != geoid_column
        ]
        clashes = sorted(
            str(c) for c in df.columns if c in {f"{v}_coverage" for v in value_cols}
        )
        if clashes:
            raise ValueError(
                f"Input columns {clashes} have the names of the <col>_coverage "
                f"columns that alignment adds; rename them before aligning."
            )
        # Coverage columns produced by an earlier crosswalk step. They are
        # carried into the next step as coverage, not transformed as counts.
        carried: List[str] = []

        if intensive_columns is None:
            # ACS margins of error are combined by root-sum-of-squares, not
            # disaggregated as counts (#1477), so they are not listed here.
            from ..crosswalk.crosswalk_processor import _acs_moe_columns

            moe_columns = set(_acs_moe_columns(df.columns))
            numeric = [
                c for c in df.columns
                if c != geoid_column and c not in moe_columns
                and df[c].dtype.kind in ("i", "f")
            ]
            if numeric:
                log.warning(
                    "Aligning without intensive_columns: all numeric columns "
                    "(%s) are treated as EXTENSIVE and disaggregated by weight. "
                    "Rates/ratios/medians/densities will be mis-scaled when a "
                    "boundary splits; pass intensive_columns=[...] to "
                    "area-weight them.",
                    numeric,
                )

        # Keep crosswalk dependencies lazy, as in _apply_crosswalk_step.
        from ..crosswalk.crosswalk_client import CrosswalkUnavailable

        for src, tgt in chain:
            # Only pass carried coverage when there is some, so step helpers
            # keep their earlier call shape on a first step.
            carry_kwargs = {"carried_coverage": carried} if carried else {}
            try:
                current_df = self._apply_crosswalk_step(
                    current_df, src, tgt, geo, sfips, geoid_column,
                    intensive_columns=intensive_columns,
                    **carry_kwargs,
                )
                carried = [
                    f"{c}_coverage" for c in value_cols
                    if f"{c}_coverage" in current_df.columns
                ]
            except CrosswalkUnavailable as exc:
                # The client signals missing coverage explicitly; processing,
                # validation, and download failures must propagate unchanged.
                log.warning(
                    "Crosswalk %d→%d unavailable (%s), trying areal interpolation",
                    src, tgt, exc,
                )
                try:
                    current_df = self._apply_areal_interpolation(
                        current_df, src, tgt, geo, sfips, geoid_column,
                        intensive_columns=intensive_columns,
                        **carry_kwargs,
                    )
                    method = "areal"
                    # Areal interpolation drops ACS MOE columns (#1477); carry
                    # only coverage that is still present into a later step.
                    carried = [c for c in carried if c in current_df.columns]
                    warnings.append(
                        f"Used areal interpolation for {src}→{tgt} (crosswalk unavailable)"
                    )
                except ImportError:
                    # A missing optional dependency is not an alignment
                    # failure; keep its install hint for the caller.
                    raise
                except Exception as areal_exc:
                    raise RuntimeError(
                        f"Both crosswalk and areal interpolation failed for "
                        f"{src}→{tgt}: crosswalk unavailable ({exc}); "
                        f"areal interpolation failed ({areal_exc})"
                    ) from areal_exc

        if method == "crosswalk" and len(chain) > 1:
            # Step by step, pieces of one source that meet again in a later
            # step look like distinct sources; recompute the MOEs over the
            # whole chain so they add linearly (#1477).
            current_df = self._recompute_chain_moes(
                df, current_df, chain, geo, sfips, geoid_column,
            )

        return AlignmentResult(
            data=current_df,
            source_vintage=source_vintage,
            target_vintage=self.target_vintage,
            method=method,
            rows_before=rows_before,
            rows_after=len(current_df),
            warnings=warnings,
        )

    @staticmethod
    def adjust_inflation(
        df: pd.DataFrame,
        dollar_columns: List[str],
        from_year: int,
        to_year: int,
    ) -> pd.DataFrame:
        """Adjust dollar-denominated columns for inflation using CPI-U.

        Parameters
        ----------
        df : DataFrame
            Data containing dollar-valued columns.
        dollar_columns : list of str
            Column names to adjust.
        from_year : int
            Base year of the dollar values.
        to_year : int
            Target year to express values in.

        Returns
        -------
        DataFrame with adjusted values (original columns overwritten).
        """
        factor = inflation_factor(from_year, to_year)
        result = df.copy()
        for col in dollar_columns:
            if col in result.columns:
                result[col] = result[col] * factor
        return result

    # --------------------------------------------------------------------- #
    # Internal helpers
    # --------------------------------------------------------------------- #

    @staticmethod
    def _recompute_chain_moes(
        source_df: pd.DataFrame,
        aligned_df: pd.DataFrame,
        chain: List[tuple],
        geography_level: str,
        state_fips: Optional[str],
        geoid_column: str,
    ) -> pd.DataFrame:
        """Recompute ACS MOE columns over a whole crosswalk chain (#1477).

        Each crosswalk step combines pieces of one source linearly and
        distinct sources by root-sum-of-squares, but across steps a split
        rejoined by a later step arrives as two sources, although both pieces
        come from one original estimate. This composes the chain's
        allocation weights into one coefficient per original row and final
        target (unmatched GEOIDs keep themselves with weight 1, as in
        ``CrosswalkProcessor.transform``), then applies the same rule once:
        per original row linear, across original rows root-sum-of-squares.
        A missing or unusable original MOE with a nonzero coefficient makes
        that target's MOE missing. Coverage columns are left as computed by
        the steps.
        """
        from ..crosswalk import crosswalk_processor as cp

        moe_cols = [
            c for c in cp._acs_moe_columns(source_df.columns)
            if c in aligned_df.columns
        ]
        if not moe_cols:
            return aligned_df

        # One lineage row per (original row, current GEOID), starting at itself.
        lineage = pd.DataFrame({
            "orig": range(len(source_df)),
            "geoid": source_df[geoid_column].to_numpy(),
            "coef": 1.0,
        })
        for src, tgt in chain:
            xwalk = cp.get_crosswalk(
                source_year=src, target_year=tgt,
                geography_level=geography_level, state_fips=state_fips,
            )[["source_geoid", "target_geoid", "area_weight"]]
            step = lineage.merge(xwalk, left_on="geoid", right_on="source_geoid", how="left")
            unmatched = step["target_geoid"].isna()
            step.loc[unmatched, "target_geoid"] = step.loc[unmatched, "geoid"]
            step.loc[unmatched, "area_weight"] = 1.0
            step["coef"] = step["coef"] * step["area_weight"].astype(float)
            lineage = (
                step.groupby(["orig", "target_geoid"], as_index=False, dropna=False)["coef"]
                .sum()
                .rename(columns={"target_geoid": "geoid"})
            )

        result = aligned_df.copy()
        for col in moe_cols:
            moe = cp._usable_moe(source_df[col]).to_numpy()
            frame = lineage.assign(moe=moe[lineage["orig"].to_numpy()])
            frame["contribution"] = frame["coef"] * frame["moe"]
            combined = cp._rss_over_sources(frame, "contribution", "geoid", "orig")
            missing_targets = frame.loc[
                frame["moe"].isna() & frame["coef"].ne(0), "geoid"
            ].unique()
            combined[combined.index.isin(missing_targets)] = float("nan")
            result[col] = result[geoid_column].map(combined)
        return result

    @staticmethod
    def _transition_chain(
        source: int, target: int, geography_level: str = "tract",
    ) -> List[tuple]:
        """Return the forward decade steps from *source* to *target*.

        Backward paths and non-decennial vintages are rejected. Whether each
        step has a published crosswalk is decided per step in :meth:`align`.
        """
        if source == target:
            return []

        geo = _normalize_geography_level(geography_level)
        supported = [
            pair for pair in sorted(_SUPPORTED_TRANSITIONS)
            if _SUPPORTED_CROSSWALK_YEARS[pair].get(geo, False)
        ]
        if source > target:
            raise ValueError(
                f"No supported crosswalk path from {source} to {target}: backward "
                f"alignment is not supported. Supported transitions for {geo}: "
                f"{supported}."
            )
        if source not in _DECENNIAL_VINTAGES or target not in _DECENNIAL_VINTAGES:
            raise ValueError(
                f"No supported crosswalk path from {source} to {target}. "
                f"Supported vintages: {', '.join(map(str, _DECENNIAL_VINTAGES))}."
            )

        vintages = [v for v in _DECENNIAL_VINTAGES if source <= v <= target]
        return list(zip(vintages, vintages[1:]))

    @staticmethod
    def _apply_crosswalk_step(
        df: pd.DataFrame,
        source_year: int,
        target_year: int,
        geography_level: str,
        state_fips: Optional[str],
        geoid_column: str,
        intensive_columns: Optional[List[str]] = None,
        carried_coverage: Optional[List[str]] = None,
    ) -> pd.DataFrame:
        """Apply a single crosswalk step using CrosswalkProcessor.

        Intensive columns (rates, ratios, medians, densities) are area-weighted
        averaged rather than disaggregated by weight; any numeric column not
        listed is treated as extensive. Without this, a crosswalk split halves
        a rate the same way the areal fallback did. *carried_coverage* names the
        <col>_coverage columns of an earlier step, which are folded into the
        new coverage instead of being transformed as counts.
        """
        from ..crosswalk.crosswalk_processor import apply_crosswalk

        return apply_crosswalk(
            df=df,
            source_year=source_year,
            target_year=target_year,
            geography_level=geography_level,
            state_fips=state_fips,
            geoid_column=geoid_column,
            intensive_variables=list(intensive_columns) if intensive_columns else None,
            carried_coverage=list(carried_coverage) if carried_coverage else None,
        )

    @staticmethod
    def _apply_areal_interpolation(
        df: pd.DataFrame,
        source_year: int,
        target_year: int,
        geography_level: str,
        state_fips: Optional[str],
        geoid_column: str,
        intensive_columns: Optional[List[str]] = None,
        carried_coverage: Optional[List[str]] = None,
    ) -> pd.DataFrame:
        """Fall back to areal interpolation when crosswalk is unavailable.

        Areal interpolation redistributes values by area of intersection.
        Extensive quantities (counts, totals, population, dollars) are split
        across target polygons; intensive quantities (rates, ratios, medians,
        densities, per-capita values) must NOT be split — they are area-weighted
        averaged. Pass the intensive column names in ``intensive_columns`` so
        they are routed correctly; any numeric column not listed is treated as
        extensive. When ``intensive_columns`` is None the method warns, because
        treating a rate as extensive halves it when a polygon splits.
        ``carried_coverage`` names <col>_coverage columns from an earlier
        crosswalk step; they are area-weighted averaged like intensive columns.
        An extensive target that overlaps a source with a missing value is
        NaN (see ``interpolate_areal``), as on the crosswalk path (#1945).
        ACS margin-of-error columns (``..._NNNM``) and coverage carried for
        them are excluded with a warning: the backend cannot propagate their
        uncertainty (#1477).
        """
        try:
            from ..interpolation.areal import interpolate_areal
            from ..spatial_data import get_census_boundaries
        except ImportError as exc:
            raise ImportError(
                "Areal interpolation requires geopandas and tobler. "
                "Install with: pip install 'siege-utilities[geo]'"
            ) from exc

        source_boundaries = get_census_boundaries(
            year=source_year,
            geographic_level=geography_level,
            state_fips=state_fips,
        )
        target_boundaries = get_census_boundaries(
            year=target_year,
            geographic_level=geography_level,
            state_fips=state_fips,
        )

        if source_boundaries is None or target_boundaries is None:
            raise RuntimeError(
                f"Cannot fetch boundaries for areal interpolation "
                f"({source_year}/{target_year} {geography_level})"
            )

        # Merge data onto source boundaries. Inner join drops df rows whose
        # GEOID is absent from the source boundaries; log the loss rather than
        # letting rows vanish silently (data-trust: log loss after every join).
        # The helper drops any boundary attribute whose name collides with a
        # requested variable, so the variable is not suffixed away (#1373).
        source_gdf = _merge_data_onto_source_boundaries(source_boundaries, df, geoid_column)
        dropped = len(df) - len(source_gdf)
        if dropped > 0:
            log.warning(
                "Areal interpolation dropped %d/%d rows whose %s had no match "
                "in %d source boundaries",
                dropped, len(df), geoid_column, source_year,
            )

        # The interpolation backend splits extensive columns like counts and has
        # no uncertainty propagation, so ACS margins of error (and coverage
        # carried for them) are excluded rather than split as counts (#1477).
        from ..crosswalk.crosswalk_processor import _acs_moe_columns

        moe_columns = set(_acs_moe_columns(df.columns))
        moe_columns |= {
            c for c in df.columns
            if isinstance(c, str) and c.endswith("_coverage")
            and c[: -len("_coverage")] in moe_columns
        }
        if moe_columns:
            log.warning(
                "Excluding ACS margin-of-error columns %s from areal "
                "interpolation: it cannot propagate their uncertainty and "
                "would split them as counts.",
                sorted(moe_columns),
            )
        numeric_cols = [
            c for c in df.columns
            if c != geoid_column and c not in moe_columns
            and df[c].dtype.kind in ("i", "f")
        ]
        intensive_set = set(intensive_columns or ())
        # Coverage carried from an earlier crosswalk step is a fraction, so it
        # is area-weighted averaged like a rate, never split like a count.
        carried_set = set(carried_coverage or ())
        extensive_vars = [
            c for c in numeric_cols if c not in intensive_set and c not in carried_set
        ]
        intensive_vars = [
            c for c in numeric_cols if c in intensive_set or c in carried_set
        ]
        if intensive_columns is None and numeric_cols:
            log.warning(
                "Areal interpolation is treating all numeric columns as "
                "EXTENSIVE (%s); rate/ratio/median/density columns will be "
                "mis-scaled when a polygon splits. Pass intensive_columns=[...] "
                "to area-weight them correctly.",
                numeric_cols,
            )

        result = interpolate_areal(
            source_gdf=source_gdf,
            target_gdf=target_boundaries,
            extensive_variables=extensive_vars or None,
            intensive_variables=intensive_vars or None,
        )

        # Carry only interpolated variables: target boundary metadata would
        # become input variables and collide with boundaries on the next step.
        out = result.data[extensive_vars + intensive_vars].copy()
        # Assign the caller's GEOID from target boundaries in target row order.
        # Guard the positional alignment first.
        if len(out) != len(target_boundaries):
            raise RuntimeError(
                f"Areal interpolation returned {len(out)} rows for "
                f"{len(target_boundaries)} target polygons; cannot re-key "
                f"{geoid_column}."
            )
        out[geoid_column] = target_boundaries["GEOID"].to_numpy()
        return pd.DataFrame(out)
