"""
NCES (National Center for Education Statistics) constants for siege_utilities.
Centralized configuration for NCES data sources and urbanicity calculations.

This module supports the planned NCES urbanicity integration described in IMPROVEMENTS.md.
"""

from typing import Dict, Any, Optional

__all__ = [
    'AVAILABLE_NCES_YEARS',
    'CENSUS_NCES_JOIN_FIELDS',
    'DEFAULT_NCES_YEAR',
    'DISTANCE_THRESHOLDS',
    'LOCALE_CATEGORIES',
    'LOCALE_CODE_TO_NUMERIC',
    'LOCALE_NUMERIC_CODES',
    'LOCALE_SUBCATEGORIES',
    'NCES_BASE_URL',
    'NCES_DOWNLOAD_ENDPOINTS',
    'NCES_FILE_PATTERNS',
    'NCES_GEOGRAPHIC_URL',
    'NCES_LOCALE_BOUNDARIES_URL',
    'NCES_SUPPORTED_FORMATS',
    'POPULATION_THRESHOLDS',
    'RURAL_UC_DISTANCE_THRESHOLDS',
    'TOWN_DISTANCE_THRESHOLDS',
    'URBANICITY_SETTINGS',
    'classify_urbanicity',
    'get_locale_category',
    'get_locale_subcategory',
    'get_nces_download_url',
    'get_urbanicity_info',
    'validate_locale_code',
]

# =============================================================================
# NCES DATA SOURCES
# =============================================================================

# Primary NCES URLs
NCES_BASE_URL = "https://nces.ed.gov/programs/edge/data"
NCES_GEOGRAPHIC_URL = "https://nces.ed.gov/programs/edge/Geographic"
NCES_LOCALE_BOUNDARIES_URL = "https://nces.ed.gov/programs/edge/Geographic/LocaleBoundaries"

# NCES data download endpoints
NCES_DOWNLOAD_ENDPOINTS = {
    "locale_boundaries": f"{NCES_BASE_URL}/EDGE_LOCALE_BOUNDARIES",
    "school_locations": f"{NCES_BASE_URL}/EDGE_GEOCODE_PUBLICSCH",
    "district_boundaries": f"{NCES_BASE_URL}/EDGE_ADMINDATA_PUBLICSCH"
}

# =============================================================================
# NCES LOCALE CLASSIFICATION SYSTEM
# =============================================================================

# NCES Locale Types (4-category system)
LOCALE_CATEGORIES = {
    "CITY": "city",
    "SUBURBAN": "suburban", 
    "TOWN": "town",
    "RURAL": "rural"
}

# NCES Locale Subcategories (12-category system)
LOCALE_SUBCATEGORIES = {
    # City subcategories
    "CITY_LARGE": "city_large",      # Large City
    "CITY_MIDSIZE": "city_midsize",  # Midsize City  
    "CITY_SMALL": "city_small",      # Small City
    
    # Suburban subcategories
    "SUBURB_LARGE": "suburb_large",   # Large Suburb
    "SUBURB_MIDSIZE": "suburb_midsize", # Midsize Suburb
    "SUBURB_SMALL": "suburb_small",   # Small Suburb
    
    # Town subcategories  
    "TOWN_FRINGE": "town_fringe",     # Town: Fringe
    "TOWN_DISTANT": "town_distant",   # Town: Distant
    "TOWN_REMOTE": "town_remote",     # Town: Remote
    
    # Rural subcategories
    "RURAL_FRINGE": "rural_fringe",   # Rural: Fringe
    "RURAL_DISTANT": "rural_distant", # Rural: Distant
    "RURAL_REMOTE": "rural_remote"    # Rural: Remote
}

# Numeric codes used by NCES
LOCALE_NUMERIC_CODES = {
    11: "city_large",
    12: "city_midsize", 
    13: "city_small",
    21: "suburb_large",
    22: "suburb_midsize",
    23: "suburb_small",
    31: "town_fringe",
    32: "town_distant",
    33: "town_remote",
    41: "rural_fringe",
    42: "rural_distant",
    43: "rural_remote"
}

# Reverse mapping
LOCALE_CODE_TO_NUMERIC = {v: k for k, v in LOCALE_NUMERIC_CODES.items()}

# =============================================================================
# URBANICITY DEFINITIONS AND THRESHOLDS
# =============================================================================

# Population thresholds for City/Suburb size subtypes (NCES EDGE locale
# framework). City size is set by the principal-city population; Suburb size by
# the Urbanized Area population. NCES defines only two cut points:
#   - Large  (11/21): population >= 250,000
#   - Midsize (12/22): population >= 100,000
#   - Small  (13/23): population  < 100,000  (no lower bound)
# There is no 25,000 "small city" cut and no 2,500 "town" population cut in
# NCES: Town vs Rural is decided by Urban Cluster membership, not population.
POPULATION_THRESHOLDS = {
    "large_city": 250000,        # Large City/Suburb threshold (11/21)
    "midsize_city": 100000,      # Midsize City/Suburb threshold (12/22)
}

# RURAL subtype bands (miles), measured as distance to the nearest Urbanized
# Area (UA). These are RURAL-only bands; Town uses TOWN_DISTANCE_THRESHOLDS and
# the rural-by-Urban-Cluster rule uses RURAL_UC_DISTANCE_THRESHOLDS.
#   Rural-Fringe (41): <= 5 mi to a UA   Rural-Distant (42): 5-25 mi
#   Rural-Remote (43): > 25 mi
DISTANCE_THRESHOLDS = {
    "fringe_max": 5,      # Rural-Fringe: within 5 miles of a UA
    "distant_max": 25,    # Rural-Distant: 5-25 miles from a UA
    "remote_min": 25      # Rural-Remote: more than 25 miles from a UA
}

# TOWN subtype bands (miles), measured as distance to the nearest Urbanized
# Area. NCES town bands are WIDER than the rural bands above.
#   Town-Fringe (31): <= 10 mi to a UA   Town-Distant (32): 10-35 mi
#   Town-Remote (33): > 35 mi
TOWN_DISTANCE_THRESHOLDS = {
    "fringe_max": 10,     # Town-Fringe: within 10 miles of a UA
    "distant_max": 35,    # Town-Distant: 10-35 miles from a UA
}

# RURAL subtype bands (miles) measured as distance to the nearest Urban
# Cluster (UC). A rural block also qualifies for the closer subtype when it is
# near a UC: Rural-Fringe if <= 2.5 mi to a UC, Rural-Distant if <= 10 mi.
RURAL_UC_DISTANCE_THRESHOLDS = {
    "fringe_max": 2.5,    # Rural-Fringe: within 2.5 miles of a UC
    "distant_max": 10,    # Rural-Distant: within 10 miles of a UC
}

# =============================================================================
# NCES FILE FORMATS AND PATTERNS
# =============================================================================

# Expected file naming patterns for NCES downloads
NCES_FILE_PATTERNS = {
    "locale_boundaries": "EDGE_LOCALE_BOUNDARIES_{year}.zip",
    "school_locations": "EDGE_GEOCODE_PUBLICSCH_{year}.zip", 
    "district_boundaries": "EDGE_ADMINDATA_PUBLICSCH_{year}.zip"
}

# File formats supported by NCES
NCES_SUPPORTED_FORMATS = ["shp", "csv", "xlsx", "txt"]

# =============================================================================
# NCES DATA YEARS AND AVAILABILITY  
# =============================================================================

# Available NCES data years (updated annually)
AVAILABLE_NCES_YEARS = [2018, 2019, 2020, 2021, 2022, 2023]
DEFAULT_NCES_YEAR = 2023

# =============================================================================
# URBANICITY CALCULATION SETTINGS
# =============================================================================

# Default settings for urbanicity calculations
URBANICITY_SETTINGS = {
    "buffer_distance": 1000,      # meters for geographic buffering
    "population_weight": 0.6,     # weight for population density
    "distance_weight": 0.4,       # weight for distance to urban areas
    "min_sample_size": 100        # minimum sample size for calculations
}

# =============================================================================
# INTEGRATION WITH CENSUS DATA
# =============================================================================

# Fields for joining NCES data with Census data
CENSUS_NCES_JOIN_FIELDS = {
    "state_fips": "STATE",
    "county_fips": "COUNTY", 
    "tract_fips": "TRACT",
    "block_group_fips": "BLKGRP"
}

# =============================================================================
# HELPER FUNCTIONS
# =============================================================================

def get_locale_category(locale_code: int) -> str:
    """
    Get the 4-category locale type from numeric code.
    
    Args:
        locale_code: NCES numeric locale code (11-43)
        
    Returns:
        Locale category (city, suburban, town, rural)
        
    Raises:
        ValueError: If locale code is not recognized
    """
    if locale_code not in LOCALE_NUMERIC_CODES:
        raise ValueError(f"Unrecognized NCES locale code: {locale_code}")
    
    subcategory = LOCALE_NUMERIC_CODES[locale_code]
    
    # Map subcategory to main category
    if subcategory.startswith('city'):
        return 'city'
    elif subcategory.startswith('suburb'):
        return 'suburban'
    elif subcategory.startswith('town'):
        return 'town'
    elif subcategory.startswith('rural'):
        return 'rural'
    else:
        raise ValueError(f"Cannot determine category for subcategory: {subcategory}")

def get_locale_subcategory(locale_code: int) -> str:
    """
    Get the 12-category locale subcategory from numeric code.
    
    Args:
        locale_code: NCES numeric locale code (11-43)
        
    Returns:
        Locale subcategory (e.g., 'city_large', 'rural_remote')
    """
    if locale_code not in LOCALE_NUMERIC_CODES:
        raise ValueError(f"Unrecognized NCES locale code: {locale_code}")
    
    return LOCALE_NUMERIC_CODES[locale_code]

def classify_urbanicity(
    *,
    in_urbanized_area: bool,
    in_principal_city: bool = False,
    in_urban_cluster: bool = False,
    principal_city_population: Optional[int] = None,
    urbanized_area_population: Optional[int] = None,
    distance_to_ua_miles: Optional[float] = None,
    distance_to_uc_miles: Optional[float] = None,
) -> str:
    """Classify a location into an NCES EDGE locale subcategory.

    Implements the NCES urban-centric locale decision tree (2006 framework,
    the current one). This is the pure-Python mirror of the spatial classifier
    in ``siege_utilities.geo.locale.NCESLocaleClassifier`` (``classify_point``
    and its ``_classify_ua_point`` / ``_classify_town`` / ``_classify_rural``
    helpers); the two produce the same subcategory for the same inputs.

    The classification is driven by *membership* (principal city / Urbanized
    Area / Urban Cluster), not by distance alone, and City/Suburb size is set
    by the *principal-city* or *Urbanized-Area* population — NOT by the
    population of the local area (e.g. a tract) being classified:

    - In an Urbanized Area (UA):
        - Inside a principal city  -> City, sized by ``principal_city_population``
          (``city_large`` >= 250k, ``city_midsize`` >= 100k, else ``city_small``).
        - Otherwise                -> Suburb, sized by ``urbanized_area_population``
          (``suburb_large`` >= 250k, ``suburb_midsize`` >= 100k, else ``suburb_small``).
    - Not in a UA but in an Urban Cluster (UC) -> Town, by distance to the
      nearest UA (``town_fringe`` <= 10 mi, ``town_distant`` <= 35 mi, else
      ``town_remote``).
    - Neither -> Rural, by distance to the nearest UA and UC
      (``rural_fringe`` if <= 5 mi to a UA or <= 2.5 mi to a UC;
      ``rural_distant`` if <= 25 mi to a UA or <= 10 mi to a UC;
      else ``rural_remote``).

    Args:
        in_urbanized_area: True if the location lies within a Census
            Urbanized Area (UA) polygon.
        in_principal_city: True if the location lies within a principal city
            of a CBSA. Only consulted when ``in_urbanized_area`` is True.
        in_urban_cluster: True if the location lies within a Census Urban
            Cluster (UC) polygon. Only consulted when not in a UA.
        principal_city_population: Population of the containing principal city.
            Required (not None) when ``in_urbanized_area`` and
            ``in_principal_city``.
        urbanized_area_population: Population of the containing Urbanized Area.
            Required (not None) when ``in_urbanized_area`` and not in a
            principal city.
        distance_to_ua_miles: Distance in miles to the nearest Urbanized Area.
            Required for Town classification; used for Rural. ``None`` is
            treated as "no UA within range" (infinite) for the Rural branch.
        distance_to_uc_miles: Distance in miles to the nearest Urban Cluster.
            Used for the Rural branch; ``None`` is treated as infinite.

    Returns:
        An NCES locale subcategory string (e.g. ``"city_large"``,
        ``"town_fringe"``, ``"rural_remote"``). Map it to the numeric code
        with ``LOCALE_CODE_TO_NUMERIC``.

    Raises:
        ValueError: If a population required for the resolved City/Suburb
            size, or the UA distance required for a Town, is ``None``.
    """
    if in_urbanized_area:
        if in_principal_city:
            if principal_city_population is None:
                raise ValueError(
                    "principal_city_population is required to size a City "
                    "(locale codes 11-13); principal-city membership alone "
                    "does not determine the subtype"
                )
            if principal_city_population >= POPULATION_THRESHOLDS["large_city"]:
                return "city_large"
            if principal_city_population >= POPULATION_THRESHOLDS["midsize_city"]:
                return "city_midsize"
            return "city_small"

        if urbanized_area_population is None:
            raise ValueError(
                "urbanized_area_population is required to size a Suburb "
                "(locale codes 21-23)"
            )
        if urbanized_area_population >= POPULATION_THRESHOLDS["large_city"]:
            return "suburb_large"
        if urbanized_area_population >= POPULATION_THRESHOLDS["midsize_city"]:
            return "suburb_midsize"
        return "suburb_small"

    if in_urban_cluster:
        if distance_to_ua_miles is None:
            raise ValueError(
                "distance_to_ua_miles is required to classify a Town "
                "(locale codes 31-33) by distance to the nearest Urbanized Area"
            )
        if distance_to_ua_miles <= TOWN_DISTANCE_THRESHOLDS["fringe_max"]:
            return "town_fringe"
        if distance_to_ua_miles <= TOWN_DISTANCE_THRESHOLDS["distant_max"]:
            return "town_distant"
        return "town_remote"

    # Rural: neither in a UA nor a UC. Classify by distance to the nearest UA
    # and UC; a missing distance means "none within range" (infinite).
    d_ua = float("inf") if distance_to_ua_miles is None else distance_to_ua_miles
    d_uc = float("inf") if distance_to_uc_miles is None else distance_to_uc_miles

    if (
        d_ua <= DISTANCE_THRESHOLDS["fringe_max"]
        or d_uc <= RURAL_UC_DISTANCE_THRESHOLDS["fringe_max"]
    ):
        return "rural_fringe"
    if (
        d_ua <= DISTANCE_THRESHOLDS["distant_max"]
        or d_uc <= RURAL_UC_DISTANCE_THRESHOLDS["distant_max"]
    ):
        return "rural_distant"
    return "rural_remote"

def get_nces_download_url(data_type: str, year: int) -> str:
    """
    Generate NCES download URL.
    
    Args:
        data_type: Type of NCES data (locale_boundaries, school_locations, etc.)
        year: Data year
        
    Returns:
        Complete URL for NCES data download
        
    Raises:
        ValueError: If parameters are invalid
    """
    if data_type not in NCES_FILE_PATTERNS:
        raise ValueError(f"Unsupported NCES data type: {data_type}")
    
    if year not in AVAILABLE_NCES_YEARS:
        raise ValueError(f"NCES year {year} not available")
    
    base_endpoint = NCES_DOWNLOAD_ENDPOINTS[data_type]
    filename = NCES_FILE_PATTERNS[data_type].format(year=year)
    
    return f"{base_endpoint}/{filename}"

def validate_locale_code(code: int) -> bool:
    """Validate if NCES locale code is recognized."""
    return code in LOCALE_NUMERIC_CODES

def get_urbanicity_info(locale_code: int) -> Dict[str, Any]:
    """
    Get comprehensive urbanicity information for a locale code.
    
    Args:
        locale_code: NCES numeric locale code
        
    Returns:
        Dictionary with category, subcategory, and classification info
    """
    if not validate_locale_code(locale_code):
        raise ValueError(f"Invalid NCES locale code: {locale_code}")
    
    subcategory = get_locale_subcategory(locale_code)
    category = get_locale_category(locale_code)
    
    return {
        'numeric_code': locale_code,
        'category': category,
        'subcategory': subcategory,
        'description': subcategory.replace('_', ' ').title()
    }
