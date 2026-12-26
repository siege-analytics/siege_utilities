"""
Client for downloading and caching Census boundary crosswalk files.

This module provides functions to download crosswalk files from the Census Bureau
and cache them locally for efficient repeated access.

Census crosswalk files describe how geographic boundaries changed between
decennial census years. They are essential for:
- Comparing data across different Census years
- Tracking demographic changes in consistent geographies
- Normalizing historical data to current boundaries

Example usage:
    from siege_utilities.geo.crosswalk import get_crosswalk

    # Get 2010-2020 tract crosswalk for California
    crosswalk_df = get_crosswalk(
        source_year=2010,
        target_year=2020,
        geography_level='tract',
        state_fips='06'
    )

    # View relationships
    print(crosswalk_df.head())
"""

import hashlib
import logging
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Union
from io import StringIO

import pandas as pd
import requests

from .relationship_types import (
    CrosswalkMetadata,
    CROSSWALK_BASE_URL,
    CROSSWALK_FILE_PATTERNS,
    SUPPORTED_CROSSWALK_YEARS,
    MATERIAL_WEIGHT_THRESHOLD,
)
# CrosswalkUnavailable lives in a dependency-free leaf module so callers can
# catch it without pandas/geopandas (#2074/#2266). Re-exported here for the
# existing ``from .crosswalk_client import CrosswalkUnavailable`` import path.
from ._exceptions import CrosswalkUnavailable

from siege_utilities.config._home import _ensure_cache_directory, _home_directory
from siege_utilities.files.operations import atomic_write_path

__all__ = [
    'BLOCK_GROUP_COLUMNS_2010_2020',
    'COLUMN_MAPPINGS',
    'COUNTY_COLUMNS_2010_2020',
    'CROSSWALK_CACHE_TIMEOUT',
    'CROSSWALK_CACHE_TIMEOUT_DAYS',
    'CROSSWALK_REQUEST_TIMEOUT',
    'DEFAULT_CACHE_DIR',
    'TRACT_COLUMNS_2010_2020',
    'CrosswalkClient',
    'CrosswalkUnavailable',
    'get_crosswalk',
    'get_crosswalk_client',
    'get_crosswalk_metadata',
    'list_available_crosswalks',
]

log = logging.getLogger(__name__)


def _cache_read_errors() -> tuple:
    """Errors that make a cached crosswalk unreadable rather than wrong.

    pyarrow is optional, so it is not imported here. pyarrow raises its base
    ``ArrowException`` (neither ``OSError`` nor ``ValueError``) for some
    corrupt files, for example invalid UTF-8 in a string column; when it has
    raised anything, ``pyarrow.lib`` is already imported, so its class is
    taken from ``sys.modules``.
    """
    errors: tuple = (ImportError, OSError, ValueError)
    arrow_exception = getattr(sys.modules.get("pyarrow.lib"), "ArrowException", None)
    if arrow_exception is not None:
        errors += (arrow_exception,)
    return errors


def _cache_checksum_path(cache_file: Path) -> Path:
    """Path of the integrity sidecar written next to a cache file (#2021)."""
    return cache_file.with_name(cache_file.name + ".sha256")


def _file_sha256(path: Path) -> str:
    """Return the hex SHA-256 of a file's bytes, read in chunks."""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


# =============================================================================
# CONFIGURATION
# =============================================================================

# Cache timeout (7 days - crosswalks rarely change)
CROSSWALK_CACHE_TIMEOUT_DAYS = 7
CROSSWALK_CACHE_TIMEOUT = timedelta(days=CROSSWALK_CACHE_TIMEOUT_DAYS)

# Request timeout
CROSSWALK_REQUEST_TIMEOUT = 120  # seconds - files can be large

# Default cache directory
# DEFAULT_CACHE_DIR is resolved lazily so importing this module never requires a
# home directory (#2022); it falls back to the no-home temp root when
# Path.home() is unavailable, and memoizes on first access.
DEFAULT_CACHE_DIR: Path
globals().pop('DEFAULT_CACHE_DIR', None)


def _default_cache_dir() -> Path:
    if 'DEFAULT_CACHE_DIR' not in globals():
        globals()['DEFAULT_CACHE_DIR'] = _home_directory() / '.siege_utilities' / 'cache' / 'crosswalk'
    return globals()['DEFAULT_CACHE_DIR']


def __getattr__(name: str) -> Path:
    if name == 'DEFAULT_CACHE_DIR':
        return _default_cache_dir()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# =============================================================================
# COLUMN MAPPINGS
# =============================================================================

# Census crosswalk file column mappings (pipe-delimited)
# These vary by geography level but follow general patterns

TRACT_COLUMNS_2010_2020 = {
    'GEOID_TRACT_20': 'target_geoid',
    'GEOID_TRACT_10': 'source_geoid',
    'NAMELSAD_TRACT_20': 'target_name',
    'NAMELSAD_TRACT_10': 'source_name',
    'AREALAND_TRACT_20': 'target_area',
    'AREALAND_TRACT_10': 'source_area',
    'AREALAND_PART': 'overlap_area',
    'AREAWATER_PART': 'overlap_water',
    'OID_TRACT_20': 'target_oid',
    'OID_TRACT_10': 'source_oid',
}

BLOCK_GROUP_COLUMNS_2010_2020 = {
    'GEOID_BLKGRP_20': 'target_geoid',
    'GEOID_BLKGRP_10': 'source_geoid',
    'AREALAND_BLKGRP_20': 'target_area',
    'AREALAND_BLKGRP_10': 'source_area',
    'AREALAND_PART': 'overlap_area',
}

COUNTY_COLUMNS_2010_2020 = {
    'GEOID_COUNTY_20': 'target_geoid',
    'GEOID_COUNTY_10': 'source_geoid',
    'NAMELSAD_COUNTY_20': 'target_name',
    'NAMELSAD_COUNTY_10': 'source_name',
    'AREALAND_COUNTY_20': 'target_area',
    'AREALAND_COUNTY_10': 'source_area',
    'AREALAND_PART': 'overlap_area',
}

COLUMN_MAPPINGS = {
    ('tract', 2010, 2020): TRACT_COLUMNS_2010_2020,
    ('block_group', 2010, 2020): BLOCK_GROUP_COLUMNS_2010_2020,
    ('county', 2010, 2020): COUNTY_COLUMNS_2010_2020,
}


# =============================================================================
# CROSSWALK CLIENT
# =============================================================================

class CrosswalkClient:
    """
    Client for downloading and managing Census crosswalk files.

    This client handles:
    - Downloading crosswalk files from Census Bureau
    - Caching files locally as parquet for fast access
    - Parsing pipe-delimited Census files
    - Filtering by state if needed

    Attributes:
        cache_dir: Directory for cached crosswalk files
        timeout: Request timeout in seconds
    """

    def __init__(
        self,
        cache_dir: Optional[Union[str, Path]] = None,
        timeout: int = CROSSWALK_REQUEST_TIMEOUT
    ):
        """
        Initialize the crosswalk client.

        Args:
            cache_dir: Directory for caching files (defaults to ~/.siege_utilities/cache/crosswalk)
            timeout: Request timeout in seconds
        """
        self.cache_dir = Path(cache_dir) if cache_dir else _default_cache_dir()
        _ensure_cache_directory(self.cache_dir)
        self.timeout = timeout

        log.info(f"Initialized CrosswalkClient (cache: {self.cache_dir})")

    def get_crosswalk(
        self,
        source_year: int = 2010,
        target_year: int = 2020,
        geography_level: str = 'tract',
        state_fips: Optional[str] = None,
        force_refresh: bool = False
    ) -> pd.DataFrame:
        """
        Get a crosswalk DataFrame for the specified years and geography.

        Args:
            source_year: Source Census year (e.g., 2010)
            target_year: Target Census year (e.g., 2020)
            geography_level: Geographic level ('tract', 'block_group', 'county')
            state_fips: Optional state FIPS code to filter results
            force_refresh: If True, re-download even if cached

        Returns:
            DataFrame with crosswalk relationships including:
            - source_geoid: GEOID in source year
            - target_geoid: GEOID in target year
            - area_weight: Proportion based on land area overlap
            - Additional metadata columns

        Raises:
            CrosswalkUnavailable: If years or geography are unsupported, or no
                crosswalk file is configured
            requests.RequestException: If download fails
        """
        # Normalize geography level
        geo_level = geography_level.lower().replace(' ', '_').replace('-', '_')
        if geo_level == 'blockgroup':
            geo_level = 'block_group'

        # Validate year combination
        year_pair = (source_year, target_year)
        if year_pair not in SUPPORTED_CROSSWALK_YEARS:
            raise CrosswalkUnavailable(
                f"Crosswalk not supported for {source_year}->{target_year}. "
                f"Supported: {list(SUPPORTED_CROSSWALK_YEARS.keys())}"
            )

        # A geography may be listed with False (no published file), so test
        # the flag, not only membership.
        if not SUPPORTED_CROSSWALK_YEARS[year_pair].get(geo_level, False):
            raise CrosswalkUnavailable(
                f"Geography level '{geo_level}' not supported for {source_year}->{target_year}"
            )

        # Generate cache key
        cache_key = self._generate_cache_key(source_year, target_year, geo_level, state_fips)
        cache_file = self.cache_dir / f"{cache_key}.parquet"

        # Check cache
        if not force_refresh and self._is_cache_valid(cache_file):
            cached = self._load_from_cache(cache_file)
            if cached is not None:
                return cached

        # Download and process
        log.info(f"Downloading {geo_level} crosswalk for {source_year}->{target_year}")
        df = self._download_crosswalk(source_year, target_year, geo_level)

        # Filter by state if specified
        if state_fips:
            state_fips = str(state_fips).zfill(2)
            df = self._filter_by_state(df, state_fips)

        # Calculate area weights
        df = self._calculate_weights(df)

        # Save to cache
        self._save_to_cache(df, cache_file)

        return df

    def get_crosswalk_metadata(
        self,
        source_year: int = 2010,
        target_year: int = 2020,
        geography_level: str = 'tract',
        state_fips: Optional[str] = None
    ) -> CrosswalkMetadata:
        """
        Get metadata about a crosswalk.

        Args:
            source_year: Source Census year
            target_year: Target Census year
            geography_level: Geographic level
            state_fips: Optional state FIPS filter

        Returns:
            CrosswalkMetadata with statistics about the crosswalk
        """
        df = self.get_crosswalk(source_year, target_year, geography_level, state_fips)

        # Classify every SOURCE unit using only material relationships. Census
        # relationship files carry a row for every touching pair, including
        # zero-area (water/sliver) overlaps; counting those would report a tract
        # that merely borders water as a split or a merge, and would count a
        # source that merged into a larger target as "unchanged" because it has
        # exactly one target row. Drop non-material rows first.
        if 'area_weight' in df.columns:
            weight = pd.to_numeric(df['area_weight'], errors='coerce')
            material = df[weight > MATERIAL_WEIGHT_THRESHOLD]
        else:
            material = df

        # Distinct material targets per source and distinct material sources per
        # target.
        src_target_counts = material.groupby('source_geoid')['target_geoid'].nunique()
        tgt_source_counts = material.groupby('target_geoid')['source_geoid'].nunique()

        # For each source row, does its target draw area from more than one
        # source? ``.any()`` per source tells us whether the source participates
        # in a merge/partial overlap.
        shared_target = material['target_geoid'].map(tgt_source_counts) > 1
        source_shares_a_target = shared_target.groupby(material['source_geoid']).any()

        single_target = src_target_counts == 1
        multi_target = src_target_counts > 1

        # one-to-one: exactly one material target, and that target's only
        # material source is this unit.
        one_to_one = int((single_target & ~source_shares_a_target).sum())
        # merged: a single material target that is shared with other sources.
        merged = int((single_target & source_shares_a_target).sum())
        # partial overlap: several material targets, at least one shared.
        partial = int((multi_target & source_shares_a_target).sum())
        # split: several material targets, none shared.
        splits = int((multi_target & ~source_shares_a_target).sum())

        return CrosswalkMetadata(
            source_year=source_year,
            target_year=target_year,
            geography_level=geography_level,
            state_fips=state_fips,
            total_source_units=int(src_target_counts.shape[0]),
            total_target_units=int(tgt_source_counts.shape[0]),
            one_to_one_count=one_to_one,
            split_count=splits,
            merged_count=merged,
            partial_overlap_count=partial,
        )

    def list_available_crosswalks(self) -> List[Dict]:
        """
        List all available crosswalk combinations.

        Returns:
            List of dictionaries describing available crosswalks
        """
        available = []
        for (source_year, target_year), geographies in SUPPORTED_CROSSWALK_YEARS.items():
            for geo_level, is_available in geographies.items():
                if is_available:
                    available.append({
                        'source_year': source_year,
                        'target_year': target_year,
                        'geography_level': geo_level,
                    })
        return available

    def clear_cache(self, older_than_days: Optional[int] = None) -> int:
        """
        Clear cached crosswalk files.

        Args:
            older_than_days: Only clear files older than this many days.
                            If None, clear all files.

        Returns:
            Number of files deleted
        """
        deleted = 0
        cutoff = None
        if older_than_days is not None:
            cutoff = datetime.now() - timedelta(days=older_than_days)

        for cache_file in self.cache_dir.glob('*.parquet'):
            if cutoff is not None:
                file_mtime = datetime.fromtimestamp(cache_file.stat().st_mtime)
                if file_mtime > cutoff:
                    continue

            try:
                cache_file.unlink()
                deleted += 1
                # Remove the integrity sidecar (#2021) so it does not orphan.
                _cache_checksum_path(cache_file).unlink(missing_ok=True)
            except OSError as e:
                log.warning(f"Failed to delete {cache_file}: {e}")

        log.info(f"Cleared {deleted} cached crosswalk files")
        return deleted

    # -------------------------------------------------------------------------
    # Internal methods
    # -------------------------------------------------------------------------

    def _generate_cache_key(
        self,
        source_year: int,
        target_year: int,
        geography_level: str,
        state_fips: Optional[str]
    ) -> str:
        """Generate a cache key for the crosswalk."""
        parts = [str(source_year), str(target_year), geography_level]
        if state_fips:
            parts.append(state_fips)
        key_str = '_'.join(parts)
        return f"crosswalk_{key_str}"

    def _is_cache_valid(self, cache_file: Path) -> bool:
        """Check if cache file exists and is not expired."""
        if not cache_file.exists():
            return False

        file_mtime = datetime.fromtimestamp(cache_file.stat().st_mtime)
        age = datetime.now() - file_mtime

        if age > CROSSWALK_CACHE_TIMEOUT:
            log.debug(f"Cache expired: {cache_file.name} ({age.days} days old)")
            return False

        return True

    def _download_crosswalk(
        self,
        source_year: int,
        target_year: int,
        geography_level: str
    ) -> pd.DataFrame:
        """Download and parse a crosswalk file from Census Bureau."""
        # Get file pattern
        file_patterns = CROSSWALK_FILE_PATTERNS.get(geography_level, {})
        file_path = file_patterns.get((source_year, target_year))

        if file_path is None:
            raise CrosswalkUnavailable(
                f"No crosswalk file available for {geography_level} "
                f"{source_year}->{target_year}"
            )

        # Construct URL
        url = f"{CROSSWALK_BASE_URL}/{file_path}"
        log.debug(f"Downloading crosswalk from: {url}")

        # Download
        response = requests.get(url, timeout=self.timeout)
        response.raise_for_status()

        # Parse pipe-delimited file
        content = response.text

        # Read as DataFrame
        df = pd.read_csv(
            StringIO(content),
            sep='|',
            dtype=str,
            low_memory=False
        )

        # Rename columns to standard names
        column_mapping = COLUMN_MAPPINGS.get(
            (geography_level, source_year, target_year),
            {}
        )
        if column_mapping:
            # Only rename columns that exist
            rename_map = {k: v for k, v in column_mapping.items() if k in df.columns}
            df = df.rename(columns=rename_map)

        log.info(f"Downloaded crosswalk with {len(df)} relationships")
        return df

    def _filter_by_state(
        self,
        df: pd.DataFrame,
        state_fips: str
    ) -> pd.DataFrame:
        """Filter crosswalk to a specific state."""
        # GEOIDs start with state FIPS
        mask = (
            df['source_geoid'].str.startswith(state_fips) |
            df['target_geoid'].str.startswith(state_fips)
        )
        filtered = df[mask].copy()
        log.info(f"Filtered to state {state_fips}: {len(filtered)} relationships")
        return filtered

    def _calculate_weights(self, df: pd.DataFrame) -> pd.DataFrame:
        """Calculate area-based weights for crosswalk relationships."""
        df = df.copy()

        # Convert area columns to numeric
        area_cols = ['source_area', 'target_area', 'overlap_area']
        for col in area_cols:
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors='coerce')

        # Calculate area weight: overlap_area / source_area
        if 'overlap_area' in df.columns and 'source_area' in df.columns:
            df['area_weight'] = df['overlap_area'] / df['source_area'].replace(0, float('nan'))
            df['area_weight'] = df['area_weight'].fillna(0).clip(0, 1)
        else:
            # Default weight of 1.0 if areas not available
            df['area_weight'] = 1.0

        return df

    def _load_from_cache(self, cache_file: Path) -> Optional[pd.DataFrame]:
        """Read a cached crosswalk; return None (a cache miss) when it cannot be read.

        The cache is optional, derived data: the caller downloads the
        crosswalk instead. A read fails with ``ImportError`` when no parquet
        engine is installed (the ``[geo]`` extra does not install pyarrow or
        fastparquet), and with ``OSError``, ``ValueError`` (pyarrow's
        ``ArrowInvalid`` is a ``ValueError``) or pyarrow's base
        ``ArrowException`` when the file is unreadable or corrupt.

        The file's bytes are also verified against a SHA-256 sidecar written at
        cache time (#2021). A silently damaged parquet that still parses would
        otherwise be returned as valid data and corrupt every downstream
        reallocation. A checksum mismatch, or a cache file with no sidecar (a
        legacy entry written before this check), is treated as a miss: the
        caller re-downloads and the file is rewritten with a checksum.
        """
        log.info(f"Loading crosswalk from cache: {cache_file.name}")
        try:
            df = pd.read_parquet(cache_file)
            # Integrity check (#2021): a file that parses can still be silently
            # damaged, so verify its bytes against the SHA-256 sidecar written
            # at cache time. A mismatch, or a legacy file with no sidecar, is a
            # miss so the caller re-downloads and the file is rewritten with a
            # checksum. Reading first preserves the cache's read-error contract
            # (missing engine / corrupt file -> miss; other errors propagate).
            checksum_path = _cache_checksum_path(cache_file)
            if not checksum_path.exists():
                log.warning(
                    "Crosswalk cache %s has no integrity sidecar; treating as a "
                    "miss and re-downloading (it will be rewritten with one).",
                    cache_file.name,
                )
                return None
            if _file_sha256(cache_file) != checksum_path.read_text(encoding="utf-8").strip():
                log.warning(
                    "Crosswalk cache %s failed its integrity check (checksum "
                    "mismatch); treating as a miss and re-downloading.",
                    cache_file.name,
                )
                return None
            return df
        except _cache_read_errors() as e:
            log.warning(
                "Cannot read crosswalk cache %s (%s: %s); downloading instead. "
                "If no parquet engine is installed, install pyarrow to use the "
                "crosswalk cache.", cache_file.name, type(e).__name__, e,
            )
            return None

    def _save_to_cache(self, df: pd.DataFrame, cache_file: Path) -> None:
        """Save DataFrame to cache as parquet.

        A failed cache write is logged and skipped, so the computed crosswalk
        is still returned. That includes a missing parquet engine: the
        ``[geo]`` extra does not install pyarrow or fastparquet.

        A SHA-256 sidecar is written next to the file so a later silently
        damaged read is caught as a miss rather than returned as valid data
        (#2021). The sidecar is written after the parquet file is in place; if
        it cannot be written the parquet has no checksum and the next read
        treats it as a miss (re-download + rewrite), which is safe.
        """
        try:
            with atomic_write_path(cache_file) as tmp:
                df.to_parquet(tmp, index=False)
            with atomic_write_path(_cache_checksum_path(cache_file)) as ck_tmp:
                Path(ck_tmp).write_text(_file_sha256(cache_file), encoding="utf-8")
            log.debug(f"Cached crosswalk to: {cache_file}")
        except ImportError as e:
            log.warning(
                "Crosswalk not cached because no parquet engine is installed "
                "(%s). Install pyarrow to enable the crosswalk cache.", e,
            )
        except (OSError, ValueError, TypeError) as e:
            log.warning(f"Failed to cache crosswalk: {e}")


# =============================================================================
# CONVENIENCE FUNCTIONS
# =============================================================================

# Module-level client instance
_default_client: Optional[CrosswalkClient] = None
_default_client_lock = threading.Lock()


def get_crosswalk_client() -> CrosswalkClient:
    """Get or create the default crosswalk client."""
    global _default_client
    if _default_client is None:
        with _default_client_lock:
            if _default_client is None:
                _default_client = CrosswalkClient()
    return _default_client


def get_crosswalk(
    source_year: int = 2010,
    target_year: int = 2020,
    geography_level: str = 'tract',
    state_fips: Optional[str] = None,
    force_refresh: bool = False
) -> pd.DataFrame:
    """
    Convenience function to get a crosswalk DataFrame.

    Args:
        source_year: Source Census year (e.g., 2010)
        target_year: Target Census year (e.g., 2020)
        geography_level: Geographic level ('tract', 'block_group', 'county')
        state_fips: Optional state FIPS code to filter results
        force_refresh: If True, re-download even if cached

    Returns:
        DataFrame with crosswalk relationships

    Example:
        # Get California tract crosswalk
        df = get_crosswalk(
            source_year=2010,
            target_year=2020,
            geography_level='tract',
            state_fips='06'
        )
    """
    client = get_crosswalk_client()
    return client.get_crosswalk(
        source_year=source_year,
        target_year=target_year,
        geography_level=geography_level,
        state_fips=state_fips,
        force_refresh=force_refresh
    )


def get_crosswalk_metadata(
    source_year: int = 2010,
    target_year: int = 2020,
    geography_level: str = 'tract',
    state_fips: Optional[str] = None
) -> CrosswalkMetadata:
    """
    Convenience function to get crosswalk metadata.

    Args:
        source_year: Source Census year
        target_year: Target Census year
        geography_level: Geographic level
        state_fips: Optional state FIPS filter

    Returns:
        CrosswalkMetadata with statistics
    """
    client = get_crosswalk_client()
    return client.get_crosswalk_metadata(
        source_year=source_year,
        target_year=target_year,
        geography_level=geography_level,
        state_fips=state_fips
    )


def list_available_crosswalks() -> List[Dict]:
    """
    List all available crosswalk combinations.

    Returns:
        List of dictionaries describing available crosswalks
    """
    client = get_crosswalk_client()
    return client.list_available_crosswalks()
