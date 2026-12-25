"""
GEOID utilities for Census data processing.

This module provides functions for constructing, normalizing, and validating
Census GEOIDs (Geographic Identifiers). GEOIDs are hierarchical codes that
uniquely identify geographic areas.

GEOID Structure:
- State: 2 digits (e.g., "06" for California)
- County: 5 digits (state + county, e.g., "06037" for LA County)
- Tract: 11 digits (state + county + tract, e.g., "06037101100")
- Block Group: 12 digits (state + county + tract + block group)
- Block: 15 digits (state + county + tract + block)

Example usage:
    from siege_utilities.geo import normalize_geoid, construct_geoid, validate_geoid, can_normalize_geoid

    # Normalize a GEOID to proper length
    geoid = normalize_geoid("6037", "county")  # Returns "06037"

    # Construct GEOID from components
    geoid = construct_geoid(state="06", county="037", geography="county")

    # Validate GEOID format (strict by default — requires leading zeros)
    is_valid = validate_geoid("06037", "county")  # Returns True
    is_valid = validate_geoid("6037", "county")   # Returns False (missing leading zero)

    # Check if a value can be normalized to a valid GEOID
    can_fix = can_normalize_geoid("6037", "county")  # Returns True
"""

import logging
import math
import re
from numbers import Integral, Real
from typing import Dict, Optional, Union

import pandas as pd

from siege_utilities.config.census_constants import (
    CANONICAL_GEOGRAPHIC_LEVELS,
    FIPS_TO_STATE,
    resolve_geographic_level,
)

log = logging.getLogger(__name__)

# FIPS STATEFP+COUNTYFP prefix is ASCII-only. Python's ``\d`` matches Unicode
# decimal digits (e.g. Arabic-Indic U+0660), which this validator would accept
# but a PostgreSQL CHECK (whose ``\d`` is ASCII) rejects, so an app-accepted VTD
# GEOID could then fail to persist. Use ``[0-9]`` to match the database. (#1656)
_VTD_GEOID_RE = re.compile(r"^[0-9]{5}[0-9A-Za-z./-]{6}$")


# =============================================================================
# GEOID LENGTH CONSTANTS (derived from canonical geographic levels)
# =============================================================================

GEOID_LENGTHS = {
    name: info['geoid_length']
    for name, info in CANONICAL_GEOGRAPHIC_LEVELS.items()
    if info.get('geoid_length') is not None
}

# SLD district codes may contain a hyphen (2024 Vermont SLDL codes such as
# 50F-3); congressional district codes are letters and digits only.
_DISTRICT_TAIL_CLASSES = {"sldu": "0-9A-Z-", "sldl": "0-9A-Z-", "cd": "0-9A-Z"}

_DISTRICT_GEOID_PATTERNS = {
    level: re.compile(
        rf"[0-9]{{2}}[{tail_class}]{{{GEOID_LENGTHS[level] - 2}}}"
    )
    for level, tail_class in _DISTRICT_TAIL_CLASSES.items()
}

_STATE_PREFIXED_LEVELS = frozenset({
    "state", "county", "cousub", "place", "cd", "sldu", "sldl",
    "tract", "block_group", "block", "tabblock20", "tabblock10", "puma",
})


def _has_valid_geoid_characters(geoid: str, geography_level: str) -> bool:
    """Check the numeric alphabet or a district's numeric state and ASCII tail."""
    if geography_level == "vtd20":
        return geoid.isdigit()
    pattern = _DISTRICT_GEOID_PATTERNS.get(geography_level)
    if pattern is not None:
        return pattern.fullmatch(geoid) is not None
    return geoid.isascii() and geoid.isdigit()


__all__ = [
    "GEOID_COMPONENT_LENGTHS",
    "GEOID_LENGTHS",
    "GEOIDValidator",
    "can_normalize_geoid",
    "construct_geoid",
    "construct_geoid_from_row",
    "extract_parent_geoid",
    "find_geoid_column",
    "geoid_to_slug",
    "normalize_geoid",
    "normalize_geoid_column",
    "parse_geoid",
    "prepare_geoid_for_join",
    "slug_to_geoid",
    "validate_geoid",
    "validate_geoid_column",
]

# Component lengths within GEOID
GEOID_COMPONENT_LENGTHS = {
    'state': 2,
    'county': 3,
    'tract': 6,
    'block_group': 1,
    'block': 4,
    'place': 5,
    'zcta': 5,
}


# =============================================================================
# GEOID VALIDATOR (for Django model field validation)
# =============================================================================

class GEOIDValidator:
    """
    Callable validator for GEOID fields.

    Validates the length and alphabet for the given geography level.
    VTD GEOIDs have a five-digit FIPS prefix and six VTDST characters:
    ASCII digits, letters, periods, slashes, or hyphens. SLD and CD GEOIDs
    have a two-digit state prefix and a district code of uppercase ASCII
    letters and digits; SLD codes may also contain hyphens. Numeric levels
    require ASCII digits; VTD20 retains its existing digits-only validation.

    Usage in Django models:
        geoid = CharField(validators=[GEOIDValidator('tract')])
    """

    def __init__(self, geography_level: str):
        self.geography_level = geography_level
        self.expected_length = GEOID_LENGTHS.get(geography_level)

    def __call__(self, value: str):
        from django.core.exceptions import ValidationError

        if not value or not isinstance(value, str):
            raise ValidationError(
                f"GEOID must be a non-empty string, got {type(value).__name__}"
            )
        if self.geography_level == "vtd":
            if not _VTD_GEOID_RE.fullmatch(value):
                raise ValidationError(
                    "VTD GEOID must contain 5 digits followed by 6 ASCII "
                    f"letters, digits, periods, slashes, or hyphens, got '{value}'"
                )
        elif not _has_valid_geoid_characters(value, self.geography_level):
            if self.geography_level in _DISTRICT_GEOID_PATTERNS:
                allowed = (
                    "letters or digits"
                    if self.geography_level == "cd"
                    else "letters, digits, or hyphens"
                )
                raise ValidationError(
                    f"GEOID for {self.geography_level} must contain 2 state digits "
                    f"followed by {self.expected_length - 2} uppercase ASCII "
                    f"{allowed}, got '{value}'"
                )
            raise ValidationError(
                f"GEOID must contain only digits, got '{value}'"
            )
        if self.expected_length and len(value) != self.expected_length:
            raise ValidationError(
                f"GEOID for {self.geography_level} must be {self.expected_length} "
                f"digits, got {len(value)}"
            )

    def __eq__(self, other):
        return (
            isinstance(other, GEOIDValidator)
            and self.geography_level == other.geography_level
        )

    def __hash__(self):
        return hash(self.geography_level)

    def __repr__(self):
        return f"GEOIDValidator('{self.geography_level}')"

    def deconstruct(self):
        return (
            f"{self.__class__.__module__}.{self.__class__.__qualname__}",
            (self.geography_level,),
            {},
        )


# =============================================================================
# GEOID NORMALIZATION
# =============================================================================

def normalize_geoid(
    geoid: Union[str, int, float],
    geography_level: str
) -> str:
    """
    Normalize a GEOID to the standard format with proper zero-padding.

    Integral floats are converted to integers before padding. State-prefixed
    GEOIDs must yield a recognized state FIPS code, so at most one missing
    leading zero can be restored. SLD/CD district codes allow ASCII letters
    and digits, and SLD codes also allow hyphens; lowercase ASCII letters are
    returned in canonical uppercase. Numeric levels allow ASCII digits only.
    VTD levels retain their existing string conversion and padding behavior.

    Args:
        geoid: GEOID value (string, integer, or integral float)
        geography_level: Geographic level ('state', 'county', 'tract', etc.)

    Returns:
        Normalized GEOID string with proper zero-padding

    Raises:
        ValueError: If geography level is unknown or GEOID is invalid

    Example:
        >>> normalize_geoid("6037", "county")
        '06037'
        >>> normalize_geoid(6, "state")
        '06'
        >>> normalize_geoid("6037101100", "tract")
        '06037101100'
    """
    # Resolve to canonical name and get expected length
    geography_lower = resolve_geographic_level(geography_level)
    expected_length = GEOID_LENGTHS.get(geography_lower)

    if expected_length is None:
        raise ValueError(
            f"Unknown geography level: '{geography_level}'. "
            f"Valid levels: {list(GEOID_LENGTHS.keys())}"
        )

    # VTD normalization is outside #1486; preserve its existing conversion.
    is_vtd = geography_lower in {"vtd", "vtd20"}
    if not is_vtd and isinstance(geoid, Real) and not isinstance(geoid, Integral):
        if not math.isfinite(geoid) or geoid != int(geoid):
            raise ValueError(f"GEOID '{geoid}' must be a finite integral number")
        geoid = int(geoid)
    geoid_str = str(geoid).strip()
    if geography_lower in _DISTRICT_GEOID_PATTERNS and geoid_str.isascii():
        # District letters are canonical uppercase; ASCII-only so that case
        # mapping cannot change the length or admit non-ASCII letters.
        geoid_str = geoid_str.upper()

    # Zero-pad to expected length
    normalized = geoid_str.zfill(expected_length)

    if len(normalized) != expected_length:
        raise ValueError(
            f"GEOID '{geoid}' is longer than expected for {geography_level} "
            f"(expected {expected_length} digits, got {len(geoid_str)}). "
            f"Check that the geography_level is correct."
        )

    if is_vtd:
        return normalized

    if not geoid_str or not _has_valid_geoid_characters(normalized, geography_lower):
        raise ValueError(
            f"GEOID '{geoid}' has invalid characters for {geography_level}"
        )

    if geography_lower in _STATE_PREFIXED_LEVELS and normalized[:2] not in FIPS_TO_STATE:
        raise ValueError(
            f"GEOID '{geoid}' has invalid state FIPS '{normalized[:2]}'; "
            "a state-prefixed GEOID can lose at most one leading zero. "
            "Check that the geography_level is correct."
        )

    return normalized


def normalize_geoid_column(
    df: pd.DataFrame,
    geoid_column: str,
    geography_level: str,
    inplace: bool = False
) -> pd.DataFrame:
    """
    Normalize a GEOID column in a DataFrame.

    Integral floats are supported for non-VTD levels, and missing values
    remain missing. Invalid non-missing values raise ValueError.

    Args:
        df: DataFrame containing GEOID column
        geoid_column: Name of the GEOID column
        geography_level: Geographic level for normalization
        inplace: If True, modify DataFrame in place

    Returns:
        DataFrame with normalized GEOID column
    """
    if not inplace:
        df = df.copy()

    df[geoid_column] = df[geoid_column].apply(
        lambda x: normalize_geoid(x, geography_level) if pd.notna(x) else x
    )

    return df


# =============================================================================
# GEOID CONSTRUCTION
# =============================================================================

def construct_geoid(
    geography: str,
    state: Optional[str] = None,
    county: Optional[str] = None,
    tract: Optional[str] = None,
    block_group: Optional[str] = None,
    block: Optional[str] = None,
    place: Optional[str] = None
) -> str:
    """
    Construct a GEOID from component parts.

    Args:
        geography: Target geography level
        state: State FIPS code (2 digits)
        county: County FIPS code (3 digits)
        tract: Census tract code (6 digits)
        block_group: Block group code (1 digit)
        block: Block code (4 digits)
        place: Place code (5 digits)

    Returns:
        Constructed GEOID string

    Raises:
        ValueError: If required components are missing

    Example:
        >>> construct_geoid("county", state="06", county="037")
        '06037'
        >>> construct_geoid("tract", state="06", county="037", tract="101100")
        '06037101100'
    """
    geography_lower = resolve_geographic_level(geography)

    # Normalize components
    def pad(value: Optional[str], length: int) -> str:
        if value is None:
            raise ValueError("Missing required component")
        return str(value).zfill(length)

    if geography_lower == 'state':
        return pad(state, 2)

    elif geography_lower == 'county':
        return pad(state, 2) + pad(county, 3)

    elif geography_lower == 'tract':
        return pad(state, 2) + pad(county, 3) + pad(tract, 6)

    elif geography_lower == 'block_group':
        return pad(state, 2) + pad(county, 3) + pad(tract, 6) + pad(block_group, 1)

    elif geography_lower == 'block':
        return pad(state, 2) + pad(county, 3) + pad(tract, 6) + pad(block, 4)

    elif geography_lower == 'place':
        return pad(state, 2) + pad(place, 5)

    else:
        raise ValueError(f"Unsupported geography for GEOID construction: {geography}")


def construct_geoid_from_row(
    row: pd.Series,
    geography_level: str
) -> str:
    """
    Construct a GEOID from a DataFrame row containing Census API response columns.

    This function handles the column names returned by the Census API.

    Args:
        row: DataFrame row with Census columns (state, county, tract, etc.)
        geography_level: Target geography level

    Returns:
        Constructed GEOID string

    Example:
        # For a row from Census API response:
        # {'state': '06', 'county': '037', 'tract': '101100', ...}
        geoid = construct_geoid_from_row(row, 'tract')
        # Returns: '06037101100'
    """
    def get_value(col_name: str) -> Optional[str]:
        """Get value from row, handling different column name formats."""
        # Try exact match first
        if col_name in row.index:
            return str(row[col_name])
        # Try lowercase
        if col_name.lower() in row.index:
            return str(row[col_name.lower()])
        # Try with spaces replaced
        col_with_space = col_name.replace('_', ' ')
        if col_with_space in row.index:
            return str(row[col_with_space])
        return None

    state = get_value('state')
    county = get_value('county')
    tract = get_value('tract')
    block_group = get_value('block_group') or get_value('block group')
    block = get_value('block')
    place = get_value('place')

    return construct_geoid(
        geography=geography_level,
        state=state,
        county=county,
        tract=tract,
        block_group=block_group,
        block=block,
        place=place
    )


# =============================================================================
# GEOID PARSING
# =============================================================================

def parse_geoid(
    geoid: str,
    geography_level: str
) -> Dict[str, str]:
    """
    Parse a GEOID into its component parts.

    Args:
        geoid: GEOID string
        geography_level: Geography level of the GEOID

    Returns:
        Dictionary with component parts (state, county, tract, etc.)

    Example:
        >>> parse_geoid("06037101100", "tract")
        {'state': '06', 'county': '037', 'tract': '101100'}
    """
    geography_lower = resolve_geographic_level(geography_level)

    # Normalize first
    geoid = normalize_geoid(geoid, geography_level)

    result = {}

    if geography_lower == 'state':
        result['state'] = geoid[:2]

    elif geography_lower == 'county':
        result['state'] = geoid[:2]
        result['county'] = geoid[2:5]

    elif geography_lower == 'tract':
        result['state'] = geoid[:2]
        result['county'] = geoid[2:5]
        result['tract'] = geoid[5:11]

    elif geography_lower == 'block_group':
        result['state'] = geoid[:2]
        result['county'] = geoid[2:5]
        result['tract'] = geoid[5:11]
        result['block_group'] = geoid[11:12]

    elif geography_lower == 'block':
        result['state'] = geoid[:2]
        result['county'] = geoid[2:5]
        result['tract'] = geoid[5:11]
        result['block'] = geoid[11:15]

    elif geography_lower == 'place':
        result['state'] = geoid[:2]
        result['place'] = geoid[2:7]

    else:
        raise ValueError(f"Unsupported geography for GEOID parsing: {geography_level}")

    return result


def extract_parent_geoid(
    geoid: str,
    child_geography: str,
    parent_geography: str
) -> str:
    """
    Extract a parent GEOID from a child GEOID.

    Supports extracting state, county, or tract as the parent level, and
    block group as the parent of a block (the first 12 digits of the
    15-digit block GEOID). Other parent levels raise ValueError.

    Args:
        geoid: Child GEOID
        child_geography: Geography level of the input GEOID
        parent_geography: Target parent level (``"state"``, ``"county"``,
            ``"tract"``, or ``"block_group"`` from a block)

    Returns:
        Parent GEOID

    Raises:
        ValueError: If *parent_geography* is not one of the supported
            parent levels (state, county, tract), or is block group for a
            child that is not a block.

    Example:
        >>> extract_parent_geoid("06037101100", "tract", "county")
        '06037'
        >>> extract_parent_geoid("060371011001", "block_group", "state")
        '06'
        >>> extract_parent_geoid("010030108001011", "block", "block_group")
        '010030108001'
    """
    components = parse_geoid(geoid, child_geography)

    parent_lower = resolve_geographic_level(parent_geography)

    if parent_lower == 'state':
        return components['state']
    elif parent_lower == 'county':
        return components['state'] + components['county']
    elif parent_lower == 'tract':
        return components['state'] + components['county'] + components['tract']
    elif parent_lower == 'block_group' and 'block' in components:
        # The first digit of a block's 4-digit number is its block group.
        return (components['state'] + components['county'] + components['tract']
                + components['block'][0])
    else:
        raise ValueError(f"Cannot extract {parent_geography} from {child_geography}")


# =============================================================================
# GEOID VALIDATION
# =============================================================================

def validate_geoid(
    geoid: str,
    geography_level: str,
    strict: bool = True
) -> bool:
    """
    Validate a GEOID format.

    Census GEOIDs are always fixed-width, zero-padded strings. A value missing
    leading zeros (e.g., '6037' instead of '06037') is NOT a valid GEOID — it
    may be normalizable via normalize_geoid(), but it would fail joins against
    Census shapefiles.

    VTD GEOIDs allow ASCII digits, letters, periods, slashes, and hyphens
    in the six-character VTDST tail after the five-digit FIPS prefix.
    SLD/CD GEOIDs allow uppercase ASCII letters and digits in the district
    part after a two-digit state prefix, and SLD codes also allow hyphens.
    Strict validation requires the canonical uppercase form; with
    ``strict=False`` a value is valid when normalize_geoid() accepts it,
    including lowercase district letters. Numeric levels require ASCII
    digits; VTD20 retains its existing digits-only validation.

    Args:
        geoid: GEOID string to validate
        geography_level: Expected geography level
        strict: If True (default), require exact length match.
                If False, allow shorter values that could be zero-padded.

    Returns:
        True if GEOID is valid, False otherwise

    Example:
        >>> validate_geoid("06037", "county")
        True
        >>> validate_geoid("6037", "county")  # Missing leading zero
        False
        >>> validate_geoid("6037", "county", strict=False)
        True
    """
    if not geoid or not isinstance(geoid, str):
        return False

    # Remove whitespace
    geoid = geoid.strip()

    if not geoid:
        return False

    # Resolve to canonical name and get expected length
    try:
        geography_lower = resolve_geographic_level(geography_level)
    except ValueError:
        return False
    expected_length = GEOID_LENGTHS.get(geography_lower)

    if expected_length is None:
        return False

    if geography_lower == "vtd":
        candidate = geoid if strict else geoid.zfill(expected_length)
        return _VTD_GEOID_RE.fullmatch(candidate) is not None

    if geography_lower == "vtd20":
        valid_length = len(geoid) == expected_length if strict else len(geoid) <= expected_length
        return geoid.isdigit() and valid_length

    if strict:
        return len(geoid) == expected_length and _has_valid_geoid_characters(geoid, geography_lower)
    return can_normalize_geoid(geoid, geography_lower)


def can_normalize_geoid(
    geoid: Union[str, int, float],
    geography_level: str
) -> bool:
    """
    Check whether normalize_geoid() succeeds for a value.

    Unlike validate_geoid(), this accepts values that are shorter than the
    expected length (e.g., '6037' for county) because they can be zero-padded
    via normalize_geoid(). This shares its alphabet, float, and state-prefix
    checks, including the legacy padding behavior for VTD levels.

    Args:
        geoid: Value to check (string, integer, or integral float)
        geography_level: Expected geography level

    Returns:
        True if normalize_geoid() accepts the value

    Example:
        >>> can_normalize_geoid("6037", "county")
        True
        >>> can_normalize_geoid("06037", "county")
        True
        >>> can_normalize_geoid("CA037", "county")
        False
        >>> can_normalize_geoid("123456", "county")
        False
    """
    try:
        normalize_geoid(geoid, geography_level)
    except (ValueError, TypeError):
        return False
    return True


def validate_geoid_column(
    df: pd.DataFrame,
    geoid_column: str,
    geography_level: str,
    strict: bool = True
) -> pd.Series:
    """
    Validate a GEOID column in a DataFrame.

    Args:
        df: DataFrame containing GEOID column
        geoid_column: Name of the GEOID column
        geography_level: Expected geography level
        strict: If True (default), require exact length match

    Returns:
        Boolean Series indicating validity of each GEOID
    """
    return df[geoid_column].apply(
        lambda x: validate_geoid(str(x), geography_level, strict) if pd.notna(x) else False
    )


# =============================================================================
# GEOID MATCHING FOR JOINS
# =============================================================================

def prepare_geoid_for_join(
    df: pd.DataFrame,
    geoid_column: str,
    geography_level: str,
    output_column: Optional[str] = None
) -> pd.DataFrame:
    """
    Prepare a GEOID column for joining with another dataset.

    This function:
    1. Normalizes GEOIDs to standard format
    2. Validates GEOIDs
    3. Optionally creates a new column for the normalized GEOID

    Integral floats are supported for non-VTD levels, and missing values
    remain missing. Invalid non-missing values raise ValueError.

    Args:
        df: DataFrame with GEOID column
        geoid_column: Name of the GEOID column
        geography_level: Geography level
        output_column: Name for normalized column (defaults to geoid_column)

    Returns:
        DataFrame with normalized GEOID column
    """
    df = df.copy()
    output_col = output_column or geoid_column

    # Normalize
    df[output_col] = df[geoid_column].apply(
        lambda x: normalize_geoid(x, geography_level) if pd.notna(x) else None
    )

    # Log any invalid GEOIDs
    valid_mask = validate_geoid_column(df, output_col, geography_level, strict=True)
    invalid_count = (~valid_mask).sum()
    if invalid_count > 0:
        log.warning(f"Found {invalid_count} invalid GEOIDs in column '{geoid_column}'")

    return df


# =============================================================================
# GEOID ↔ SLUG CONVERSION
# =============================================================================

# Slug-friendly geography labels
_SLUG_LEVEL_LABELS = {
    'state': 'state',
    'county': 'county',
    'tract': 'tract',
    'block_group': 'bg',
    'block': 'block',
    'place': 'place',
    'zcta': 'zcta',
    'cd': 'cd',
    'sldu': 'sldu',
    'sldl': 'sldl',
    'vtd': 'vtd',
    'vtd20': 'vtd20',
    'cousub': 'cousub',
    'puma': 'puma',
    'cbsa': 'cbsa',
    'region': 'region',
    'division': 'division',
    'nation': 'nation',
    'tabblock10': 'tabblock10',
    'tabblock20': 'tabblock20',
}

# Reverse: slug label → canonical level
_SLUG_LABEL_TO_LEVEL = {v: k for k, v in _SLUG_LEVEL_LABELS.items()}

# Levels whose GEOID does not begin with a state FIPS, so their slug carries no
# state abbreviation (e.g. CBSA 35620 is nationwide, not "nm-..."). They encode
# as "<label>-<geoid>", like ZCTA (#1489). Urban Areas (UACE, 5 digits) cross
# state lines and are nationwide too, so they belong here with CBSA (#2186).
_NON_STATE_SLUG_LEVELS = frozenset({'cbsa', 'urban_area', 'region', 'division', 'nation'})


def geoid_to_slug(geoid: str, geography_level: str) -> str:
    """
    Convert a GEOID to a URL-friendly slug.

    Encodes the state FIPS as a lowercase abbreviation and appends
    the remaining GEOID components separated by hyphens.

    Args:
        geoid: Full GEOID string
        geography_level: Geography level of the GEOID

    Returns:
        URL-friendly slug string

    Example:
        >>> geoid_to_slug("06037101100", "tract")
        'ca-037-tract-101100'
        >>> geoid_to_slug("06", "state")
        'ca'
        >>> geoid_to_slug("0614", "cd")
        'ca-cd-14'
    """
    from siege_utilities.config.census_constants import FIPS_TO_STATE

    geography_lower = resolve_geographic_level(geography_level)
    geoid = normalize_geoid(geoid, geography_level)
    level_label = _SLUG_LEVEL_LABELS.get(geography_lower, geography_lower)

    if geography_lower == 'zcta':
        return f"zcta-{geoid}"

    # Levels with no state prefix must not borrow geoid[:2] as a state FIPS.
    if geography_lower in _NON_STATE_SLUG_LEVELS:
        return f"{level_label}-{geoid}"

    state_fips = geoid[:2]
    state_abbr = FIPS_TO_STATE.get(state_fips, state_fips).lower()

    if geography_lower == 'state':
        return state_abbr

    # Parse the remaining components after state
    remainder = geoid[2:]

    if geography_lower == 'county':
        return f"{state_abbr}-{level_label}-{remainder}"
    elif geography_lower == 'tract':
        county = remainder[:3]
        tract = remainder[3:]
        return f"{state_abbr}-{county}-{level_label}-{tract}"
    elif geography_lower == 'block_group':
        county = remainder[:3]
        tract = remainder[3:9]
        bg = remainder[9:]
        return f"{state_abbr}-{county}-{tract}-{level_label}-{bg}"
    elif geography_lower == 'block':
        county = remainder[:3]
        tract = remainder[3:9]
        block = remainder[9:]
        return f"{state_abbr}-{county}-{tract}-{level_label}-{block}"
    elif geography_lower == 'place':
        return f"{state_abbr}-{level_label}-{remainder}"
    elif geography_lower in ('cd', 'sldu', 'sldl'):
        return f"{state_abbr}-{level_label}-{remainder}"
    elif geography_lower == 'vtd':
        county = remainder[:3]
        vtd = remainder[3:]
        return f"{state_abbr}-{county}-{level_label}-{vtd}"
    else:
        return f"{state_abbr}-{level_label}-{remainder}"


def slug_to_geoid(slug: str) -> str:
    """
    Convert a slug back to a GEOID.

    Inverse of geoid_to_slug(). Parses the state abbreviation and
    component parts from the slug. Slugs are case-insensitive; CD and
    SLD district codes are returned in canonical uppercase.

    Args:
        slug: URL-friendly slug string

    Returns:
        Full GEOID string

    Raises:
        ValueError: If slug cannot be parsed

    Example:
        >>> slug_to_geoid("ca-037-tract-101100")
        '06037101100'
        >>> slug_to_geoid("ca")
        '06'
    """
    from siege_utilities.config.census_constants import STATE_FIPS_CODES

    # Do NOT lowercase the whole slug: alphanumeric VTD/SLD codes are
    # case-significant (``0100500008A``) and must survive the round trip
    # (#1489). The state abbreviation and level label are matched
    # case-insensitively below instead.
    parts = slug.split("-")

    if not parts:
        raise ValueError(f"Empty slug: '{slug}'")

    # ZCTA: "zcta-90210"
    if parts[0].lower() == "zcta":
        return "".join(parts[1:])

    # Non-state-prefixed levels encode as "<label>-<geoid>" (CBSA, region,
    # division, nation): no state abbreviation to resolve.
    if parts[0].lower() in _NON_STATE_SLUG_LEVELS:
        return "".join(parts[1:]).upper()

    # State abbreviation is always first
    state_abbr = parts[0].upper()
    state_fips = STATE_FIPS_CODES.get(state_abbr)
    if state_fips is None:
        raise ValueError(f"Unknown state abbreviation in slug: '{parts[0]}'")

    # Just state: "ca"
    if len(parts) == 1:
        return state_fips

    # Find the level label in the parts (case-insensitive)
    level_label = None
    level_idx = None
    for i, part in enumerate(parts[1:], 1):
        if part.lower() in _SLUG_LABEL_TO_LEVEL:
            level_label = part.lower()
            level_idx = i
            break

    if level_label is None:
        raise ValueError(f"No geography level found in slug: '{slug}'")

    geography_lower = _SLUG_LABEL_TO_LEVEL[level_label]

    try:
        if geography_lower == 'county':
            county = parts[level_idx + 1]
            return state_fips + county
        elif geography_lower == 'tract':
            county = parts[level_idx - 1]
            tract = parts[level_idx + 1]
            return state_fips + county + tract
        elif geography_lower == 'block_group':
            county = parts[1]
            tract = parts[2]
            bg = parts[level_idx + 1]
            return state_fips + county + tract + bg
        elif geography_lower == 'block':
            county = parts[1]
            tract = parts[2]
            block = parts[level_idx + 1]
            return state_fips + county + tract + block
        elif geography_lower == 'place':
            place = parts[level_idx + 1]
            return state_fips + place
        elif geography_lower in ('cd', 'sldu', 'sldl'):
            # The slug was lowercased above; district codes are canonical
            # uppercase, so alphanumeric districts such as 06ZZZ round trip.
            # SLD codes may contain the slug separator (Vermont 50F-3 becomes
            # vt-sldl-F-3), so the district is every part after the label.
            if level_idx + 1 >= len(parts):
                raise IndexError
            district = "-".join(parts[level_idx + 1:]).upper()
            return state_fips + district
        elif geography_lower == 'vtd':
            county = parts[level_idx - 1]
            # VTD codes may be alphanumeric (e.g. "00008A"); restore case.
            vtd = parts[level_idx + 1].upper()
            return state_fips + county + vtd
        else:
            remainder = "".join(parts[level_idx + 1:]).upper()
            return state_fips + remainder
    except IndexError:
        raise ValueError(
            f"Malformed slug '{slug}': not enough components for "
            f"{geography_lower}-level GEOID"
        ) from None


def find_geoid_column(df: pd.DataFrame) -> Optional[str]:
    """
    Find the GEOID column in a DataFrame.

    Looks for common GEOID column names used in Census data.

    Args:
        df: DataFrame to search

    Returns:
        Name of GEOID column if found, None otherwise
    """
    common_names = [
        'GEOID', 'geoid', 'GEOID20', 'GEOID10', 'GEOID00',
        'geoid20', 'geoid10', 'geoid00',
        'GEO_ID', 'geo_id', 'GEOCODE', 'geocode',
        'FIPS', 'fips', 'FIPSCODE', 'fipscode'
    ]

    for name in common_names:
        if name in df.columns:
            return name

    # Try case-insensitive search
    for col in df.columns:
        if col.lower() in [n.lower() for n in common_names]:
            return col

    return None
