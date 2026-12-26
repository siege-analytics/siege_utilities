"""
PL 94-171 Redistricting Data File Downloader.

This module downloads and processes PL 94-171 redistricting data files
from the Census Bureau. Unlike the Census API, these files provide
block-level data essential for redistricting.

2020 PL 94-171 File Structure:
- Files are distributed as pipe-delimited text files
- Each state has separate files for geographic header and data segments
- Data is organized by summary level (state, county, tract, block group, block)

Parsing the 2010 fixed-width geographic headers and comma-delimited data
segments is not implemented; raw 2010 archive downloads remain available.

Example usage:
    from siege_utilities.geo.census_files import get_pl_data, get_pl_blocks

    # Get all PL data for California at tract level
    df = get_pl_data(state='CA', geography='tract', year=2020)

    # Get block-level data for LA County
    blocks = get_pl_blocks(state='CA', county='037', year=2020)
"""

import csv
import io
import logging
import os
import tempfile
import threading
import warnings
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Union

import pandas as pd

from .._parquet_engine import parquet_engine_available, read_cache_or_miss
import requests

from ...config._home import _ensure_cache_directory, _home_directory
from ...config import (
    STATE_FIPS_CODES,
    FIPS_TO_STATE,
    normalize_state_identifier,
)

from siege_utilities.files.operations import atomic_write_path

__all__ = [
    'DEFAULT_CACHE_DIR',
    'PL_2010_BASE_URL',
    'PL_2020_BASE_URL',
    'PL_CACHE_TIMEOUT_DAYS',
    'PL_FILE_TYPES',
    'PL_REQUEST_TIMEOUT',
    'PL_TABLES',
    'SUMMARY_LEVELS',
    'PLFileDownloader',
    'download_pl_file',
    'get_pl_blocks',
    'get_pl_data',
    'get_pl_tracts',
    'list_available_pl_files',
]

log = logging.getLogger(__name__)


# =============================================================================
# CONSTANTS
# =============================================================================

# PL 94-171 Base URLs
PL_2020_BASE_URL = "https://www2.census.gov/programs-surveys/decennial/2020/data/01-Redistricting_File--PL_94-171"
PL_2010_BASE_URL = "https://www2.census.gov/census_2010/01-Redistricting_File--PL_94-171"

# Cache settings
PL_CACHE_TIMEOUT_DAYS = 30
DEFAULT_CACHE_DIR: Path
globals().pop('DEFAULT_CACHE_DIR', None)


def _default_cache_dir() -> Path:
    if 'DEFAULT_CACHE_DIR' not in globals():
        globals()['DEFAULT_CACHE_DIR'] = _home_directory() / '.siege_utilities' / 'cache' / 'pl_files'
    return globals()['DEFAULT_CACHE_DIR']


def __getattr__(name: str) -> Path:
    if name == 'DEFAULT_CACHE_DIR':
        return _default_cache_dir()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))

# Parsed caches from earlier schemas contain incorrect STATE/table columns (v1),
# were decoded as Latin-1 and could hold NaN-padded short records (v2), or named
# geo-header fields with the misspellings CHAESSION/AIESSION/AESSION (v3, #1944).
_PL_CACHE_SCHEMA_VERSION = 4

# The Census 2020 PL 94-171 files are UTF-8 text (2020 PL readme, p. 2).
_PL_TEXT_ENCODING = 'utf-8'

# The five linking fields that open every data-segment record; the fields after
# them are table counts. Field names verified against the Census 2020 PL 94-171
# States Technical Documentation, Ch. 2 "Geographic Header Record, Figure 2-4"
# (#1944: CHARITER = characteristic iteration, 3 A/N).
_PL_LINKING_COLUMNS = ['FILEID', 'STUSAB', 'CHARITER', 'CIFSN', 'LOGRECNO']

# Request timeout
PL_REQUEST_TIMEOUT = 300  # 5 minutes - files can be large

# Maximum download size (1 GB) — protects against unbounded memory allocation
PL_MAX_DOWNLOAD_BYTES = 1024 * 1024 * 1024

_STREAM_CHUNK_SIZE = 64 * 1024  # 64 KB chunks


def _validate_parse_year(year: int) -> None:
    """Reject layouts that the 2020 parser cannot interpret."""
    # 2010 needs a separate fixed-width geo / CSV data parser. Reject it before
    # reading caches or downloading, rather than silently applying 2020 names.
    if year == 2010:
        raise ValueError(
            "2010 PL parsing is not implemented: geographic headers are fixed-width "
            "and data segments are comma-delimited; the 2020 parser is pipe-delimited."
        )
    if year != 2020:
        raise ValueError(f"PL data parsing is only available for 2020, not {year}")


class _ValidatedPipeText(io.TextIOBase):
    """Validated, read-only text view of one PL zip member, for pandas to parse.

    This stream is the single tokenizer for PL files, so the field counts it
    checks are exactly the fields pandas receives:

    - the member is decoded as strict UTF-8;
    - lines that are empty or whitespace-only are skipped, as pandas skipped
      them in v4.0.0; any other line, including a delimiter-only line, is a
      record;
    - each record is split on every ``|`` and must have the first record's
      field count;
    - in a data segment, every field after the linking fields is a count and
      must be empty or ASCII digits, so a malformed count cannot become a
      silent missing value downstream.

    pandas then reads only these validated records with quoting turned off,
    so it cannot merge, split or pad fields. The member is consumed in bounded
    chunks and never read whole. Errors are raised while pandas reads, which
    is before the affected file's parsed cache is written.

    Raises (while being read):
        ValueError: If the member is not valid UTF-8, a record's field count
            differs from the first record's, or a data-segment count field is
            neither empty nor digits.
    """

    def __init__(
        self,
        member,
        member_name: str,
        label: str,
        count_columns: Optional[List[str]] = None,
    ) -> None:
        super().__init__()
        self._records = self._validated_records(member, member_name, label, count_columns)
        self._buffer = ''

    def readable(self) -> bool:
        return True

    def read(self, size: Optional[int] = -1) -> str:
        if size is None or size < 0:
            data = self._buffer + ''.join(self._records)
            self._buffer = ''
            return data
        parts = [self._buffer]
        length = len(self._buffer)
        while length < size:
            record = next(self._records, None)
            if record is None:
                break
            parts.append(record)
            length += len(record)
        data = ''.join(parts)
        self._buffer = data[size:]
        return data[:size]

    @staticmethod
    def _validated_records(member, member_name, label, count_columns):
        text = io.TextIOWrapper(member, encoding=_PL_TEXT_ENCODING, errors='strict', newline='')
        expected = None
        record = 0
        try:
            for line_number, line in enumerate(text, start=1):
                if not line.strip():
                    continue
                content = line.rstrip('\r\n')
                fields = content.split('|')
                record += 1
                if expected is None:
                    expected = len(fields)
                elif len(fields) != expected:
                    raise ValueError(
                        f"{label} record {record} (line {line_number}) has {len(fields)} "
                        f"fields; the first record has {expected}"
                    )
                if count_columns is not None:
                    for index in range(len(_PL_LINKING_COLUMNS), len(fields)):
                        value = fields[index]
                        if value and not (value.isascii() and value.isdigit()):
                            column = (
                                count_columns[index] if index < len(count_columns)
                                else f"field {index + 1}"
                            )
                            raise ValueError(
                                f"{label} record {record} (line {line_number}) column "
                                f"{column} has a non-numeric count {value!r}"
                            )
                yield content + '\n'
        except UnicodeDecodeError as exc:
            raise ValueError(
                f"{label} in {member_name} is not valid UTF-8 ({exc.reason}); "
                "the Census 2020 PL files are UTF-8 text"
            ) from exc


def _segment_columns(file_type: str) -> Optional[List[str]]:
    """Return the 2020 column names of a data segment, or None for an unknown one."""
    # Column positions vary by file segment
    # File 1 (pl1): P1 (race) and P2 (Hispanic) tables
    # File 2 (pl2): P3 (race 18+), P4 (Hispanic 18+) and H1 (housing)
    # File 3 (pl3): P5 (group quarters)
    # Census 2020 PL Technical Documentation, pp. 2-4 and 6-38.
    if file_type == 'pl1':
        # P1 has 71 cells and P2 has 73 cells.
        p1_cols = [f'P1_{str(i).zfill(3)}N' for i in range(1, 72)]
        p2_cols = [f'P2_{str(i).zfill(3)}N' for i in range(1, 74)]
        return _PL_LINKING_COLUMNS + p1_cols + p2_cols
    if file_type == 'pl2':
        p3_cols = [f'P3_{str(i).zfill(3)}N' for i in range(1, 72)]
        p4_cols = [f'P4_{str(i).zfill(3)}N' for i in range(1, 74)]
        h1_cols = ['H1_001N', 'H1_002N', 'H1_003N']
        return _PL_LINKING_COLUMNS + p3_cols + p4_cols + h1_cols
    if file_type == 'pl3':
        p5_cols = [f'P5_{str(i).zfill(3)}N' for i in range(1, 11)]
        return _PL_LINKING_COLUMNS + p5_cols
    return None


def _read_pl_member(stream: _ValidatedPipeText) -> pd.DataFrame:
    """Parse validated PL records with pandas, without any CSV reinterpretation."""
    # Quoting is off so every '|' separates fields exactly as the stream counted
    # them, and only an empty field becomes missing (no "NA"/"NULL" guessing).
    return pd.read_csv(
        stream,
        sep='|',
        dtype=str,
        header=None,
        quoting=csv.QUOTE_NONE,
        keep_default_na=False,
        na_values=[''],
        low_memory=False,
    )


def _stream_download_to_file(
    url: str, dest: Path, timeout: int = PL_REQUEST_TIMEOUT,
    max_bytes: int = PL_MAX_DOWNLOAD_BYTES,
) -> None:
    """Stream an HTTP response directly to disk with a size cap."""
    with requests.get(url, stream=True, timeout=timeout) as resp:
        resp.raise_for_status()
        downloaded = 0
        with atomic_write_path(dest) as tmp:
            with open(tmp, 'wb') as f:
                for chunk in resp.iter_content(chunk_size=_STREAM_CHUNK_SIZE):
                    downloaded += len(chunk)
                    if downloaded > max_bytes:
                        raise ValueError(
                            f"Download from {url} exceeds {max_bytes / 1024 / 1024:.0f} MB limit"
                        )
                    f.write(chunk)


class _ArchiveOnce:
    """Download one PL state archive at most once, to a temporary file.

    The geographic header and every data segment live in the same state
    archive, so a ``get_data`` call shares one handle across them. The file is
    created in the downloader's cache directory and removed by ``cleanup``.
    """

    def __init__(self, downloader: "PLFileDownloader", url: str):
        self._downloader = downloader
        self.url = url
        self._path: Optional[Path] = None

    def path(self) -> Path:
        if self._path is None:
            fd, name = tempfile.mkstemp(
                dir=self._downloader.cache_dir, prefix='.pl-archive-', suffix='.zip'
            )
            os.close(fd)
            self._path = Path(name)
            log.info(f"Downloading PL archive: {self.url}")
            self._downloader._download_archive(self.url, self._path)
        return self._path

    def cleanup(self) -> None:
        if self._path is not None:
            self._path.unlink(missing_ok=True)
            self._path = None


# Summary Level Codes
SUMMARY_LEVELS = {
    'nation': '010',
    'state': '040',
    'county': '050',
    'county_subdivision': '060',
    'place': '160',
    'tract': '140',
    'block_group': '150',
    'block': '750',
}

# PL File Types
PL_FILE_TYPES = {
    'geo': 'Geographic Header File',
    'pl1': 'File 1 - Race / Hispanic',
    'pl2': 'File 2 - Race 18+ / Hispanic 18+ / Housing',
    'pl3': 'File 3 - Group Quarters',
    'pl4': 'File 4 - Hispanic 18+',
}

# PL Table Definitions
PL_TABLES = {
    'P1': {
        'name': 'Race',
        'file': 'pl1',
        'columns': {
            'P1_001N': 'Total',
            'P1_002N': 'One Race',
            'P1_003N': 'White alone',
            'P1_004N': 'Black or African American alone',
            'P1_005N': 'American Indian and Alaska Native alone',
            'P1_006N': 'Asian alone',
            'P1_007N': 'Native Hawaiian and Other Pacific Islander alone',
            'P1_008N': 'Some Other Race alone',
            'P1_009N': 'Population of two or more races',
            'P1_010N': 'Population of two races',
            'P1_011N': 'White; Black or African American',
        }
    },
    'P2': {
        'name': 'Hispanic or Latino, and Not Hispanic or Latino by Race',
        'file': 'pl1',
        'columns': {
            'P2_001N': 'Total',
            'P2_002N': 'Hispanic or Latino',
            'P2_003N': 'Not Hispanic or Latino',
            'P2_004N': 'Not Hispanic: One Race',
            'P2_005N': 'Not Hispanic: White alone',
            'P2_006N': 'Not Hispanic: Black or African American alone',
            'P2_007N': 'Not Hispanic: American Indian and Alaska Native alone',
            'P2_008N': 'Not Hispanic: Asian alone',
            'P2_009N': 'Not Hispanic: Native Hawaiian and Other Pacific Islander alone',
            'P2_010N': 'Not Hispanic: Some Other Race alone',
            'P2_011N': 'Not Hispanic: Two or More Races',
        }
    },
    'P3': {
        'name': 'Race for the Population 18 Years and Over',
        'file': 'pl2',
        'columns': {
            'P3_001N': 'Total 18+',
            'P3_002N': 'One Race',
            'P3_003N': 'White alone',
            'P3_004N': 'Black or African American alone',
            'P3_005N': 'American Indian and Alaska Native alone',
            'P3_006N': 'Asian alone',
            'P3_007N': 'Native Hawaiian and Other Pacific Islander alone',
            'P3_008N': 'Some Other Race alone',
            'P3_009N': 'Two or More Races',
        }
    },
    'P4': {
        'name': 'Hispanic or Latino, and Not Hispanic by Race for 18+',
        'file': 'pl2',
        'columns': {
            'P4_001N': 'Total 18+',
            'P4_002N': 'Hispanic or Latino',
            'P4_003N': 'Not Hispanic or Latino',
            'P4_004N': 'Not Hispanic: One Race',
            'P4_005N': 'Not Hispanic: White alone',
            'P4_006N': 'Not Hispanic: Black or African American alone',
            'P4_007N': 'Not Hispanic: American Indian and Alaska Native alone',
            'P4_008N': 'Not Hispanic: Asian alone',
            'P4_009N': 'Not Hispanic: Native Hawaiian and Other Pacific Islander alone',
            'P4_010N': 'Not Hispanic: Some Other Race alone',
            'P4_011N': 'Not Hispanic: Two or More Races',
        }
    },
    'P5': {
        'name': 'Group Quarters Population by Major Group Quarters Type',
        'file': 'pl3',
        'columns': {
            'P5_001N': 'Total GQ Population',
            'P5_002N': 'Institutionalized',
            'P5_003N': 'Correctional facilities for adults',
            'P5_004N': 'Juvenile facilities',
            'P5_005N': 'Nursing facilities',
            'P5_006N': 'Other institutional',
            'P5_007N': 'Noninstitutionalized',
            'P5_008N': 'College/University housing',
            'P5_009N': 'Military quarters',
            'P5_010N': 'Other noninstitutional',
        }
    },
    'H1': {
        'name': 'Housing Occupancy',
        'file': 'pl2',
        'columns': {
            'H1_001N': 'Total Housing Units',
            'H1_002N': 'Occupied',
            'H1_003N': 'Vacant',
        }
    },
}

# 2020 PL File column specifications (simplified - actual specs are more complex)
# These are the key columns we need from the geographic header file
# Field names verified against the Census 2020 PL 94-171 States Technical
# Documentation, Ch. 2 "Geographic Header Record, Figure 2-4" (#1944):
# CHARITER (characteristic iteration, 3 A/N), AIANHH (American Indian Area/
# Alaska Native Area/Hawaiian Home Land (Census), 4 A/N) and AIHHTLI (American
# Indian Trust Land/Hawaiian Home Land Indicator, 1 A/N).
GEO_COLUMNS_2020 = [
    'FILEID', 'STUSAB', 'SUMLEV', 'GEOVAR', 'GEOCOMP', 'CHARITER', 'CIFSN',
    'LOGRECNO', 'GEOID', 'GEOCODE', 'REGION', 'DIVISION', 'STATE', 'STATENS',
    'COUNTY', 'COUNTYCC', 'COUNTYNS', 'COUSUB', 'COUSUBCC', 'COUSUBNS',
    'SUBMCD', 'SUBMCDCC', 'SUBMCDNS', 'ESTATE', 'ESTATECC', 'ESTATENS',
    'CONCIT', 'CONCITCC', 'CONCITNS', 'PLACE', 'PLACECC', 'PLACENS',
    'TRACT', 'BLKGRP', 'BLOCK', 'AIANHH', 'AIHHTLI'
]

# #1944: the geo-header fields were renamed from the misspellings on the left to
# the verified Census 2020 PL names on the right. For one release, callers that
# still reference the old output-column names get them back as a deprecated copy
# (DeprecationWarning) unless they opt out; the aliases will be removed in the
# release after 9.0.0.
_PL_DEPRECATED_COLUMN_ALIASES = {
    'CHAESSION': 'CHARITER',
    'AIESSION': 'AIANHH',
    'AESSION': 'AIHHTLI',
}


def _apply_deprecated_column_aliases(df: pd.DataFrame) -> pd.DataFrame:
    """Re-add the pre-#1944 misspelled column names as deprecated copies.

    Only adds an old name when its renamed column is present and the old name is
    not already a column. Emits a single DeprecationWarning naming the renames.
    """
    added = {
        old: new
        for old, new in _PL_DEPRECATED_COLUMN_ALIASES.items()
        if new in df.columns and old not in df.columns
    }
    if not added:
        return df
    for old, new in added.items():
        df[old] = df[new]
    warnings.warn(
        "PL output columns were renamed to the verified Census 2020 PL names "
        "(#1944): "
        + ", ".join(f"{old!r}->{new!r}" for old, new in sorted(added.items()))
        + ". The old names are emitted as deprecated aliases for one release; "
        "pass include_deprecated_aliases=False to drop them now, and migrate "
        "before the next release.",
        DeprecationWarning,
        stacklevel=3,
    )
    return df


# =============================================================================
# PL FILE DOWNLOADER
# =============================================================================

class PLFileDownloader:
    """
    Downloader for PL 94-171 redistricting data files.

    This class handles downloading, caching, and parsing PL files
    from the Census Bureau.
    """

    def __init__(
        self,
        cache_dir: Optional[Union[str, Path]] = None,
        timeout: int = PL_REQUEST_TIMEOUT
    ):
        """
        Initialize the PL file downloader.

        Args:
            cache_dir: Directory for caching files
            timeout: Request timeout in seconds
        """
        self.cache_dir = Path(cache_dir) if cache_dir else _default_cache_dir()
        _ensure_cache_directory(self.cache_dir)
        self.timeout = timeout

        log.info(f"Initialized PLFileDownloader (cache: {self.cache_dir})")

    def _download_archive(self, url: str, dest: Path) -> None:
        """Stream a state archive to ``dest`` on disk, with the download size cap."""
        _stream_download_to_file(url, dest, timeout=self.timeout, max_bytes=PL_MAX_DOWNLOAD_BYTES)

    def _archive_once(self, url: str) -> "_ArchiveOnce":
        """Return a per-call handle that downloads ``url`` at most once."""
        return _ArchiveOnce(self, url)

    def get_data(
        self,
        state: str,
        year: int = 2020,
        geography: str = 'tract',
        county: Optional[str] = None,
        tables: Optional[List[str]] = None,
        include_deprecated_aliases: bool = True,
    ) -> pd.DataFrame:
        """
        Get PL 94-171 data for a state.

        Args:
            state: State name, abbreviation, or FIPS code
            year: Census year (2020; 2010 parsing is not implemented)
            geography: Geographic level ('state', 'county', 'tract', 'block_group', 'block')
            county: Optional county FIPS code to filter to
            tables: List of tables to include (e.g., ['P1', 'P2', 'H1']).
                   If None, includes all tables.

        Returns:
            DataFrame with PL data at specified geography level

        Raises:
            ValueError: For the unsupported 2010 file layout, an unknown
                geography, a segment missing from the archive, a segment
                whose width does not match the 2020 layout, a record whose
                field count differs from the first record's, or file text
                that is not valid UTF-8.
        """
        _validate_parse_year(year)

        # Normalize state
        state_fips = normalize_state_identifier(state)
        state_abbr = FIPS_TO_STATE.get(state_fips, state.upper())

        log.info(f"Getting PL {year} data for {state_abbr} at {geography} level")

        # Get summary level code
        geo_lower = geography.lower().replace(' ', '_').replace('-', '_')
        if geo_lower == 'blockgroup':
            geo_lower = 'block_group'

        if geo_lower not in SUMMARY_LEVELS:
            raise ValueError(
                f"Unknown geography level: '{geography}'. "
                f"Valid options: {list(SUMMARY_LEVELS.keys())}"
            )

        sumlev = SUMMARY_LEVELS[geo_lower]

        # The geo header and all segments share one state archive: download it
        # at most once for this call (only on a cache miss), then remove it.
        archive = self._archive_once(self._build_geo_url(state_abbr, year))
        try:
            geo_df = self._get_geographic_file(state_abbr, year, archive)
            data_df = self._get_data_files(state_abbr, year, tables, archive)
        finally:
            archive.cleanup()

        # Merge geographic and data
        merged = geo_df.merge(data_df, on='LOGRECNO', how='inner')

        # Filter to requested summary level
        merged = merged[merged['SUMLEV'] == sumlev].copy()

        # Filter to county if specified
        if county:
            county = str(county).zfill(3)
            merged = merged[merged['COUNTY'] == county].copy()

        # Construct proper GEOID
        merged = self._construct_geoid(merged, geo_lower)

        # One-release soft landing for the #1944 geo-header field renames.
        if include_deprecated_aliases:
            merged = _apply_deprecated_column_aliases(merged)

        log.info(f"Retrieved {len(merged)} {geography} records")
        return merged

    def _get_geographic_file(
        self, state_abbr: str, year: int, archive: Optional[_ArchiveOnce] = None,
    ) -> pd.DataFrame:
        """Load the geographic header from cache, or parse it from the state archive."""
        _validate_parse_year(year)
        cache_file = self.cache_dir / f"geo_v{_PL_CACHE_SCHEMA_VERSION}_{state_abbr}_{year}.parquet"

        if self._is_cache_valid(cache_file):
            log.debug(f"Loading geo file from cache: {cache_file.name}")
            cached = read_cache_or_miss(
                pd.read_parquet, cache_file,
                what=f"geo cache {cache_file.name}",
            )
            if cached is not None:
                return cached

        owned = archive is None
        if owned:
            archive = self._archive_once(self._build_geo_url(state_abbr, year))
        try:
            df = self._parse_geo_archive(archive.path(), year, archive.url)
        finally:
            if owned:
                archive.cleanup()

        # Cache (skip persisting if no parquet engine is installed, #2006)
        if parquet_engine_available():
            with atomic_write_path(cache_file) as tmp:
                df.to_parquet(tmp, index=False)
        else:
            log.warning(
                "no parquet engine installed; skipping geo cache write for %s "
                "(install pyarrow or fastparquet to persist)", cache_file.name,
            )
        return df

    def _get_data_files(
        self,
        state_abbr: str,
        year: int,
        tables: Optional[List[str]] = None,
        archive: Optional[_ArchiveOnce] = None,
    ) -> pd.DataFrame:
        """Load data segments from cache, or parse them from the state archive."""
        _validate_parse_year(year)
        if tables is None:
            tables = list(PL_TABLES.keys())

        # Determine which file segments we need
        files_needed = set()
        for table in tables:
            if table in PL_TABLES:
                files_needed.add(PL_TABLES[table]['file'])

        owned = archive is None
        if owned:
            archive = self._archive_once(self._build_geo_url(state_abbr, year))
        try:
            return self._merge_segments(state_abbr, year, sorted(files_needed), archive)
        finally:
            if owned:
                archive.cleanup()

    def _merge_segments(
        self,
        state_abbr: str,
        year: int,
        file_types: List[str],
        archive: _ArchiveOnce,
    ) -> pd.DataFrame:
        """Load or parse each segment and merge them on LOGRECNO."""
        all_data = None

        for file_type in file_types:
            cache_file = self.cache_dir / f"data_v{_PL_CACHE_SCHEMA_VERSION}_{file_type}_{state_abbr}_{year}.parquet"

            df = None
            if self._is_cache_valid(cache_file):
                log.debug(f"Loading {file_type} from cache")
                df = read_cache_or_miss(
                    pd.read_parquet, cache_file,
                    what=f"{file_type} cache {cache_file.name}",
                )
            if df is None:
                df = self._parse_data_archive(archive.path(), year, file_type, archive.url)
                if parquet_engine_available():
                    with atomic_write_path(cache_file) as tmp:
                        df.to_parquet(tmp, index=False)
                else:
                    log.warning(
                        "no parquet engine installed; skipping %s cache write "
                        "for %s", file_type, cache_file.name,
                    )

            # Geographic metadata comes from the geo header. Repeated segment
            # linking fields otherwise collide when all three files are merged.
            df = df.drop(columns=['FILEID', 'STUSAB', 'CHARITER', 'CIFSN'], errors='ignore')

            if all_data is None:
                all_data = df
            else:
                # Merge on LOGRECNO
                all_data = all_data.merge(df, on='LOGRECNO', how='outer')

        return all_data

    def _build_geo_url(self, state_abbr: str, year: int) -> str:
        """Build URL for geographic header file."""
        if year == 2020:
            # 2020 format: state_name/ca2020.pl.zip (for California)
            state_lower = state_abbr.lower()
            state_name = self._get_state_name_for_url(state_abbr)
            return f"{PL_2020_BASE_URL}/{state_name}/{state_lower}2020.pl.zip"
        elif year == 2010:
            state_name = self._get_state_name_for_url(state_abbr)
            state_lower = state_abbr.lower()
            return f"{PL_2010_BASE_URL}/{state_name}/{state_lower}2010.pl.zip"
        else:
            raise ValueError(f"PL files only available for 2010 and 2020, not {year}")

    def _build_data_url(self, state_abbr: str, year: int, file_type: str) -> str:
        """Build URL for data segment file."""
        # Data files are included in the same zip as geo
        return self._build_geo_url(state_abbr, year)

    def _get_state_name_for_url(self, state_abbr: str) -> str:
        """Get state name formatted for Census URL."""
        # Map abbreviation to full name with underscores
        state_names = {
            'AL': 'Alabama', 'AK': 'Alaska', 'AZ': 'Arizona', 'AR': 'Arkansas',
            'CA': 'California', 'CO': 'Colorado', 'CT': 'Connecticut', 'DE': 'Delaware',
            'DC': 'District_of_Columbia', 'FL': 'Florida', 'GA': 'Georgia', 'HI': 'Hawaii',
            'ID': 'Idaho', 'IL': 'Illinois', 'IN': 'Indiana', 'IA': 'Iowa',
            'KS': 'Kansas', 'KY': 'Kentucky', 'LA': 'Louisiana', 'ME': 'Maine',
            'MD': 'Maryland', 'MA': 'Massachusetts', 'MI': 'Michigan', 'MN': 'Minnesota',
            'MS': 'Mississippi', 'MO': 'Missouri', 'MT': 'Montana', 'NE': 'Nebraska',
            'NV': 'Nevada', 'NH': 'New_Hampshire', 'NJ': 'New_Jersey', 'NM': 'New_Mexico',
            'NY': 'New_York', 'NC': 'North_Carolina', 'ND': 'North_Dakota', 'OH': 'Ohio',
            'OK': 'Oklahoma', 'OR': 'Oregon', 'PA': 'Pennsylvania', 'RI': 'Rhode_Island',
            'SC': 'South_Carolina', 'SD': 'South_Dakota', 'TN': 'Tennessee', 'TX': 'Texas',
            'UT': 'Utah', 'VT': 'Vermont', 'VA': 'Virginia', 'WA': 'Washington',
            'WV': 'West_Virginia', 'WI': 'Wisconsin', 'WY': 'Wyoming',
            'PR': 'Puerto_Rico',
        }
        return state_names.get(state_abbr.upper(), state_abbr)

    def _download_and_parse_geo(self, url: str, year: int) -> pd.DataFrame:
        """Download the state archive once and parse its geographic header."""
        _validate_parse_year(year)
        archive = self._archive_once(url)
        try:
            return self._parse_geo_archive(archive.path(), year, url)
        finally:
            archive.cleanup()

    def _parse_geo_archive(self, archive_path: Path, year: int, url: str) -> pd.DataFrame:
        """Parse the geographic header from a state archive on disk."""
        _validate_parse_year(year)
        with zipfile.ZipFile(archive_path) as zf:
            # Find the geo file (ends with 'geo2020.pl' or similar)
            geo_filename = None
            for name in zf.namelist():
                if 'geo' in name.lower() and name.endswith('.pl'):
                    geo_filename = name
                    break

            if geo_filename is None:
                # Try alternate naming
                for name in zf.namelist():
                    if name.endswith('geo.pl') or 'geo20' in name.lower():
                        geo_filename = name
                        break

            if geo_filename is None:
                raise ValueError(f"Could not find geographic file in {url}")

            # Permissive prefix parsing, not full publisher-schema validation:
            # the Census 2020 PL technical documentation, Chapter 2 (pp. 2-1,
            # 2-4; Figure 2-4, pp. 2-7 to 2-10), defines the full geographic
            # header, but GEO_COLUMNS_2020 names only its leading fields. So
            # the header is held to a uniform record width while streaming,
            # and to the required named fields below, rather than to an exact
            # field count. Its text fields are kept literally (quotes included).
            # The member is streamed rather than decoded whole in memory.
            with zf.open(geo_filename) as member:
                df = _read_pl_member(
                    _ValidatedPipeText(member, geo_filename, f"{year} PL geographic header")
                )

        # Name the documented prefix once, so GEOID construction reads STATE
        # (not the preceding DIVISION) and the other components by name. Keep
        # additional fields under unique string names for Parquet compatibility.
        df.columns = GEO_COLUMNS_2020[:len(df.columns)] + [
            f'GEO_EXTRA_{i}' for i in range(len(GEO_COLUMNS_2020), len(df.columns))
        ]
        required = ['LOGRECNO', 'SUMLEV', 'STATE', 'COUNTY', 'TRACT', 'BLKGRP', 'BLOCK']
        missing = [column for column in required if column not in df.columns]
        if missing:
            raise ValueError(
                f"2020 PL geographic header is missing required columns: {', '.join(missing)}"
            )

        return df

    def _download_and_parse_data(
        self,
        url: str,
        year: int,
        file_type: str
    ) -> pd.DataFrame:
        """Download the state archive once and parse one data segment."""
        _validate_parse_year(year)
        archive = self._archive_once(url)
        try:
            return self._parse_data_archive(archive.path(), year, file_type, url)
        finally:
            archive.cleanup()

    def _parse_data_archive(
        self, archive_path: Path, year: int, file_type: str, url: str,
    ) -> pd.DataFrame:
        """Parse one data segment from a state archive on disk."""
        _validate_parse_year(year)
        with zipfile.ZipFile(archive_path) as zf:
            # Find the data file
            file_num = {'pl1': '1', 'pl2': '2', 'pl3': '3', 'pl4': '4'}.get(file_type, '1')
            data_filename = None

            for name in zf.namelist():
                # Look for files like ca000012020.pl (segment 1) or ca000022020.pl (segment 2)
                if f'0000{file_num}' in name and name.endswith('.pl'):
                    data_filename = name
                    break

            if data_filename is None:
                raise ValueError(
                    f"PL data segment {file_type} not found in {url}; "
                    f"archive members: {sorted(zf.namelist())}"
                )

            # Every record must have the first record's width and digit-only
            # (or empty) counts; the exact segment width is checked in
            # _assign_data_columns. The member is streamed, not read whole.
            with zf.open(data_filename) as member:
                df = _read_pl_member(
                    _ValidatedPipeText(
                        member, data_filename, f"{year} PL {file_type}",
                        count_columns=_segment_columns(file_type),
                    )
                )

        # Assign column names based on file type
        df = self._assign_data_columns(df, file_type, year)

        return df

    def _assign_data_columns(
        self,
        df: pd.DataFrame,
        file_type: str,
        year: int
    ) -> pd.DataFrame:
        """Assign column names to data segment."""
        _validate_parse_year(year)
        all_cols = _segment_columns(file_type)
        if all_cols is None:
            return df

        if len(df.columns) != len(all_cols):
            raise ValueError(
                f"{year} PL {file_type} has {len(df.columns)} columns; "
                f"expected {len(all_cols)} including the five linking fields"
            )
        df.columns = all_cols

        return df

    def _construct_geoid(self, df: pd.DataFrame, geography: str) -> pd.DataFrame:
        """Construct proper GEOID column."""
        df = df.copy()

        if geography == 'state':
            df['GEOID'] = df['STATE'].str.zfill(2)
        elif geography == 'county':
            df['GEOID'] = df['STATE'].str.zfill(2) + df['COUNTY'].str.zfill(3)
        elif geography == 'tract':
            df['GEOID'] = (
                df['STATE'].str.zfill(2) +
                df['COUNTY'].str.zfill(3) +
                df['TRACT'].str.zfill(6)
            )
        elif geography == 'block_group':
            df['GEOID'] = (
                df['STATE'].str.zfill(2) +
                df['COUNTY'].str.zfill(3) +
                df['TRACT'].str.zfill(6) +
                df['BLKGRP'].str.zfill(1)
            )
        elif geography == 'block':
            df['GEOID'] = (
                df['STATE'].str.zfill(2) +
                df['COUNTY'].str.zfill(3) +
                df['TRACT'].str.zfill(6) +
                df['BLOCK'].str.zfill(4)
            )

        return df

    def _is_cache_valid(self, cache_file: Path) -> bool:
        """Check if cache file exists and is not expired."""
        if not cache_file.exists():
            return False

        file_mtime = datetime.fromtimestamp(cache_file.stat().st_mtime)
        age = datetime.now() - file_mtime

        if age > timedelta(days=PL_CACHE_TIMEOUT_DAYS):
            return False

        return True

    def clear_cache(self) -> int:
        """Clear all cached PL files."""
        deleted = 0
        for f in self.cache_dir.glob('*.parquet'):
            f.unlink()
            deleted += 1
        log.info(f"Cleared {deleted} cached PL files")
        return deleted


# =============================================================================
# CONVENIENCE FUNCTIONS
# =============================================================================

_default_downloader: Optional[PLFileDownloader] = None
_default_downloader_lock = threading.Lock()


def _get_downloader() -> PLFileDownloader:
    """Get or create default downloader."""
    global _default_downloader
    if _default_downloader is None:
        with _default_downloader_lock:
            if _default_downloader is None:
                _default_downloader = PLFileDownloader()
    return _default_downloader


def get_pl_data(
    state: str,
    year: int = 2020,
    geography: str = 'tract',
    county: Optional[str] = None,
    tables: Optional[List[str]] = None,
    include_deprecated_aliases: bool = True,
) -> pd.DataFrame:
    """
    Get PL 94-171 redistricting data.

    Args:
        state: State name, abbreviation, or FIPS code
        year: Census year (2020; 2010 parsing is not implemented)
        geography: Geographic level
        county: Optional county FIPS filter
        tables: Tables to include (default: all)
        include_deprecated_aliases: when True (default, one-release soft
            landing for #1944), also emit the pre-rename misspelled geo-header
            column names (CHAESSION/AIESSION/AESSION) as deprecated copies of
            CHARITER/AIANHH/AIHHTLI with a DeprecationWarning. Set False to
            receive only the verified Census 2020 PL names.

    Returns:
        DataFrame with PL data

    Raises:
        ValueError: For the unsupported 2010 file layout, a segment missing
            from the archive, a segment width that does not match 2020, a
            record whose field count differs from the first record's, or file
            text that is not valid UTF-8.

    Example:
        # Get California tract data
        df = get_pl_data(state='CA', geography='tract')

        # Get LA County block data
        df = get_pl_data(state='CA', geography='block', county='037')
    """
    return _get_downloader().get_data(
        state=state,
        year=year,
        geography=geography,
        county=county,
        tables=tables,
        include_deprecated_aliases=include_deprecated_aliases,
    )


def get_pl_blocks(
    state: str,
    county: Optional[str] = None,
    year: int = 2020,
    tables: Optional[List[str]] = None
) -> pd.DataFrame:
    """
    Get block-level PL 94-171 data.

    This is the primary function for redistricting analysis as it
    provides the finest geographic detail available.

    Args:
        state: State identifier
        county: Optional county FIPS to filter
        year: Census year
        tables: Tables to include

    Returns:
        DataFrame with block-level PL data
    """
    return get_pl_data(
        state=state,
        year=year,
        geography='block',
        county=county,
        tables=tables
    )


def get_pl_tracts(
    state: str,
    county: Optional[str] = None,
    year: int = 2020,
    tables: Optional[List[str]] = None
) -> pd.DataFrame:
    """
    Get tract-level PL 94-171 data.

    Args:
        state: State identifier
        county: Optional county FIPS filter
        year: Census year
        tables: Tables to include

    Returns:
        DataFrame with tract-level PL data
    """
    return get_pl_data(
        state=state,
        year=year,
        geography='tract',
        county=county,
        tables=tables
    )


def download_pl_file(
    state: str,
    year: int = 2020,
    output_dir: Optional[Union[str, Path]] = None
) -> Path:
    """
    Download raw PL 94-171 zip file.

    Args:
        state: State identifier
        year: Census year
        output_dir: Directory to save file

    Returns:
        Path to downloaded file
    """
    downloader = _get_downloader()
    state_fips = normalize_state_identifier(state)
    state_abbr = FIPS_TO_STATE.get(state_fips, state.upper())

    url = downloader._build_geo_url(state_abbr, year)

    output_dir = Path(output_dir) if output_dir else downloader.cache_dir
    _ensure_cache_directory(output_dir)

    output_file = output_dir / f"{state_abbr.lower()}{year}.pl.zip"

    log.info(f"Downloading {url} to {output_file}")
    _stream_download_to_file(url, output_file, timeout=PL_REQUEST_TIMEOUT)
    log.info(f"Downloaded {output_file.stat().st_size / 1024 / 1024:.1f} MB")

    return output_file


def list_available_pl_files(year: int = 2020) -> List[Dict]:
    """
    List available PL 94-171 files.

    Args:
        year: Census year

    Returns:
        List of available states with file info
    """
    available = []
    for abbr in sorted(STATE_FIPS_CODES.keys()):
        fips = STATE_FIPS_CODES[abbr]
        available.append({
            'state_abbr': abbr,
            'state_fips': fips,
            'year': year,
            'tables': list(PL_TABLES.keys()),
        })
    return available
