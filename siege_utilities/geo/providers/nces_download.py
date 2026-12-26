"""
NCES data download infrastructure for locale boundaries and school locations.

Downloads pre-computed locale boundary polygons, school geocoded locations,
and district administrative data from the NCES EDGE program.

Uses siege_utilities.files.remote for HTTP downloads and caches locally
to avoid re-downloading.
"""

from __future__ import annotations

import logging
import errno
import os
import shutil
import tempfile
import uuid
import zipfile
from pathlib import Path
from typing import Optional

from siege_utilities.config.nces_constants import (
    AVAILABLE_NCES_YEARS,
    DEFAULT_NCES_YEAR,
    NCES_DOWNLOAD_ENDPOINTS,
    NCES_FILE_PATTERNS,
)
from siege_utilities.files.paths import _safe_extractall

log = logging.getLogger(__name__)

# Match the spatial downloader's explicit opt-in; SSL failures otherwise raise.
_ALLOW_INSECURE_SSL = os.environ.get("SIEGE_INSECURE_SSL", "").lower() in ("1", "true", "yes")

__all__ = [
    'DISTRICT_DATA_COLUMNS',
    'LOCALE_BOUNDARY_COLUMNS',
    'SCHOOL_LOCATION_COLUMNS',
    'NCESDownloadError',
    'NCESDownloader',
]

# Column name mappings for NCES locale boundary shapefiles
LOCALE_BOUNDARY_COLUMNS = {
    "LOCALE": "locale_code",
    "LOCALE_TYPE": "locale_category",
    "NAME": "name",
}

# Column name mappings for school location files
SCHOOL_LOCATION_COLUMNS = {
    "NCESSCH": "ncessch",
    "SCH_NAME": "school_name",
    "LEAID": "lea_id",
    "ST": "state_abbr",
    "LOCALE": "locale_code",
    "LAT": "latitude",
    "LON": "longitude",
    "SURVYEAR": "survey_year",
}

# Column name mappings for district administrative data
DISTRICT_DATA_COLUMNS = {
    "LEAID": "lea_id",
    "LEA_NAME": "lea_name",
    "ST": "state_abbr",
    "LOCALE": "locale_code",
    "SURVYEAR": "survey_year",
}


# 9.0 (#2594): join the SiegeError hierarchy so `except SiegeError` catches geo failures.
from siege_utilities.exceptions import SiegeGeoError  # noqa: E402


class NCESDownloadError(SiegeGeoError):
    """Raised when an NCES download fails."""


class NCESDownloader:
    """Download NCES locale boundaries, school locations, and district data.

    Downloads from the NCES EDGE (Education Demographic and Geographic
    Estimates) program and returns data as GeoDataFrames.

    Args:
        cache_dir: Directory for caching downloaded files. Defaults to
            a temporary directory.
        timeout: HTTP request timeout in seconds.

    Example::

        downloader = NCESDownloader(cache_dir="./nces_cache")
        boundaries = downloader.download_locale_boundaries(2023)
        # GeoDataFrame with 12 locale territory polygons
    """

    def __init__(
        self,
        cache_dir: Optional[str] = None,
        timeout: int = 120,
    ):
        if cache_dir:
            self.cache_dir = Path(cache_dir)
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        else:
            self.cache_dir = Path(tempfile.mkdtemp(prefix="nces_"))
        self.timeout = timeout

    def _validate_year(self, year: int) -> None:
        """Validate that the requested year is available."""
        if year not in AVAILABLE_NCES_YEARS:
            raise ValueError(
                f"NCES year {year} not available. "
                f"Available years: {AVAILABLE_NCES_YEARS}"
            )

    def _build_url(self, data_type: str, year: int) -> str:
        """Build the download URL for a given data type and year."""
        base = NCES_DOWNLOAD_ENDPOINTS[data_type]
        filename = NCES_FILE_PATTERNS[data_type].format(year=year)
        return f"{base}/{filename}"

    def _check_url_accessible(self, url: str) -> bool:
        """Check if a URL is accessible via HEAD request."""
        from siege_utilities.files.remote import is_downloadable

        return is_downloadable(url, timeout=self.timeout)

    def _download_and_extract(self, url: str, data_type: str, year: int) -> Path:
        """Download a ZIP file and extract it, returning the extract directory."""
        from siege_utilities.files.remote import download_file

        # Check cache first
        extract_dir = self.cache_dir / f"{data_type}_{year}"
        if extract_dir.exists() and any(extract_dir.iterdir()):
            log.info(f"Using cached {data_type} data for {year} at {extract_dir}")
            return extract_dir

        # Download
        zip_path = str(self.cache_dir / f"{data_type}_{year}.zip")
        log.info(f"Downloading {data_type} data for {year} from {url}")

        try:
            download_file(
                url, zip_path, timeout=self.timeout,
                allow_insecure_fallback=_ALLOW_INSECURE_SSL,
            )
        except (OSError, ConnectionError) as e:
            raise NCESDownloadError(
                f"Failed to download {data_type} for year {year} from {url}"
            ) from e

        # Extract
        # A non-empty final directory is a cache hit, so publish it only after
        # every member has been extracted. Interrupted extraction is discarded.
        staging = self.cache_dir / f"nces_extract_{uuid.uuid4().hex}"
        # mkdir applies umask, retaining shared-cache directory permissions.
        staging.mkdir()
        try:
            with zipfile.ZipFile(zip_path, "r") as zf:
                _safe_extractall(zf, staging)
            try:
                os.replace(staging, extract_dir)
            except OSError as exc:
                # Another downloader may have published a complete directory
                # while this one was extracting. Never remove its cache.
                if (exc.errno not in (errno.EEXIST, errno.ENOTEMPTY)
                        or not extract_dir.is_dir() or not any(extract_dir.iterdir())):
                    raise
        finally:
            shutil.rmtree(staging, ignore_errors=True)

        log.info(f"Extracted {data_type} data to {extract_dir}")

        # Clean up zip
        try:
            os.remove(zip_path)
        except OSError:
            pass

        return extract_dir

    def _find_shapefile(self, directory: Path) -> Path:
        """Find the .shp file in a directory."""
        shapefiles = list(directory.rglob("*.shp"))
        if not shapefiles:
            raise NCESDownloadError(
                f"No shapefile found in {directory}"
            )
        if len(shapefiles) > 1:
            log.warning(
                f"Multiple shapefiles found in {directory}, using first: {shapefiles[0]}"
            )
        return shapefiles[0]

    def _find_csv(self, directory: Path) -> Path:
        """Find a tabular data file (CSV, else XLSX) in a directory."""
        csvfiles = list(directory.rglob("*.csv"))
        if not csvfiles:
            # Fall back to xlsx
            xlsxfiles = list(directory.rglob("*.xlsx"))
            if xlsxfiles:
                return xlsxfiles[0]
            raise NCESDownloadError(
                f"No CSV or XLSX file found in {directory}"
            )
        return csvfiles[0]

    def _read_table(self, path: Path):
        """Read a CSV or XLSX NCES data file as all-string columns.

        `_find_csv` returns an ``.xlsx`` when an archive ships no CSV; feeding
        that to ``pd.read_csv`` raised a raw ``UnicodeDecodeError`` / parser
        error (an XLSX is a ZIP container). Dispatch on the file suffix and wrap
        any parse failure in :class:`NCESDownloadError`.
        """
        import pandas as pd

        try:
            if path.suffix.lower() in (".xlsx", ".xls"):
                return pd.read_excel(path, dtype=str)
            return pd.read_csv(path, dtype=str, low_memory=False)
        except (ValueError, OSError, UnicodeDecodeError, pd.errors.ParserError) as e:
            raise NCESDownloadError(
                f"Failed to parse NCES data file {path}: {e}"
            ) from e

    @staticmethod
    def _coerce_locale_codes(series):
        """Coerce locale codes to a nullable ``Int64``.

        A missing or unparseable code stays ``<NA>`` (never the integer ``0``,
        which is indistinguishable from real data and would invent a phantom
        locale in a ``groupby``).
        """
        import pandas as pd

        return pd.to_numeric(series, errors="coerce").astype("Int64")

    def download_locale_boundaries(
        self,
        year: int = DEFAULT_NCES_YEAR,
        *,
        crs: str | None = None,
    ):
        """Download NCES locale boundary polygons.

        Returns a GeoDataFrame with 12 rows — one polygon per locale territory
        (codes 11-43). Each polygon represents the geographic extent of that
        locale classification.

        Args:
            year: NCES publication year.
            crs: Output CRS. Defaults to
                :func:`~siege_utilities.geo.crs.get_default_crs`.

        Returns:
            GeoDataFrame with columns: locale_code, locale_category,
            locale_subcategory, name, geometry.
        """
        import geopandas as gpd

        from siege_utilities.config.nces_constants import (
            get_locale_category,
            get_locale_subcategory,
        )
        self._validate_year(year)
        url = self._build_url("locale_boundaries", year)

        extract_dir = self._download_and_extract(url, "locale_boundaries", year)
        shp_path = self._find_shapefile(extract_dir)

        gdf = gpd.read_file(shp_path)

        # Normalize column names — NCES shapefiles vary by year
        col_upper = {c: c.upper() for c in gdf.columns if c != "geometry"}
        gdf = gdf.rename(columns=col_upper)

        # Find locale code column
        locale_col = None
        for candidate in ("LOCALE", "ULOCALE", "LOCALE_CODE"):
            if candidate in gdf.columns:
                locale_col = candidate
                break

        if locale_col is None:
            raise NCESDownloadError(
                f"No locale code column found in {shp_path}. "
                f"Available columns: {list(gdf.columns)}"
            )

        # Nullable integer codes — a missing/unparseable locale stays <NA>
        # instead of crashing astype(int) on a single null.
        gdf["locale_code"] = self._coerce_locale_codes(gdf[locale_col])

        # Add derived columns only for rows with a valid locale code; leave the
        # rest unclassified rather than mapping a <NA>.
        valid_codes = gdf["locale_code"].between(11, 43).fillna(False)
        gdf["locale_category"] = None
        gdf["locale_subcategory"] = None
        gdf.loc[valid_codes, "locale_category"] = (
            gdf.loc[valid_codes, "locale_code"].apply(get_locale_category)
        )
        gdf.loc[valid_codes, "locale_subcategory"] = (
            gdf.loc[valid_codes, "locale_code"].apply(get_locale_subcategory)
        )

        # Add name column if not present
        if "NAME" not in gdf.columns:
            gdf["name"] = gdf["locale_subcategory"].str.replace("_", " ").str.title()
        else:
            gdf["name"] = gdf["NAME"]

        # Reproject to requested CRS (or global default)
        from siege_utilities.geo.crs import reproject_if_needed
        gdf = reproject_if_needed(gdf, crs)

        # Select final columns
        keep_cols = ["locale_code", "locale_category", "locale_subcategory", "name", "geometry"]
        gdf = gdf[[c for c in keep_cols if c in gdf.columns]]

        log.info(f"Loaded {len(gdf)} locale boundary polygons for year {year}")
        return gdf

    def download_school_locations(
        self,
        year: int = DEFAULT_NCES_YEAR,
        state_abbr: Optional[str] = None,
        *,
        crs: str | None = None,
    ):
        """Download geocoded school locations.

        Returns a GeoDataFrame of school point locations with NCES locale codes.

        Args:
            year: NCES publication year.
            state_abbr: Optional 2-letter state abbreviation to filter.
            crs: Output CRS. Defaults to
                :func:`~siege_utilities.geo.crs.get_default_crs`.

        Returns:
            GeoDataFrame with columns: ncessch, school_name, lea_id,
            state_abbr, locale_code, locale_category, locale_subcategory, geometry.
        """
        import geopandas as gpd
        import pandas as pd
        from shapely.geometry import Point

        from siege_utilities.config.nces_constants import (
            get_locale_category,
            get_locale_subcategory,
        )
        self._validate_year(year)
        url = self._build_url("school_locations", year)

        extract_dir = self._download_and_extract(url, "school_locations", year)

        # School location data may be shapefile or CSV with lat/lon
        try:
            shp_path = self._find_shapefile(extract_dir)
            gdf = gpd.read_file(shp_path)
        except NCESDownloadError as shp_err:
            # Try CSV with lat/lon columns
            csv_path = self._find_csv(extract_dir)
            df = self._read_table(csv_path)
            # Normalize column names
            col_upper = {c: c.upper() for c in df.columns}
            df = df.rename(columns=col_upper)

            lat_col = next((c for c in ("LAT", "LATITUDE", "LAT1920") if c in df.columns), None)
            lon_col = next((c for c in ("LON", "LONGITUDE", "LON1920") if c in df.columns), None)

            if lat_col is None or lon_col is None:
                raise NCESDownloadError(
                    f"Cannot find lat/lon columns in {csv_path}. "
                    f"Available: {list(df.columns)}"
                ) from shp_err

            df[lat_col] = pd.to_numeric(df[lat_col], errors="coerce")
            df[lon_col] = pd.to_numeric(df[lon_col], errors="coerce")
            valid = df[lat_col].notna() & df[lon_col].notna()
            df = df[valid]

            geometry = [Point(lon, lat) for lon, lat in zip(df[lon_col], df[lat_col])]
            gdf = gpd.GeoDataFrame(df, geometry=geometry, crs="EPSG:4326")

        # Normalize column names
        col_upper = {c: c.upper() for c in gdf.columns if c != "geometry"}
        gdf = gdf.rename(columns=col_upper)

        # Map to standard names
        rename_map = {}
        for src, dst in SCHOOL_LOCATION_COLUMNS.items():
            if src in gdf.columns:
                rename_map[src] = dst
        gdf = gdf.rename(columns=rename_map)

        # Filter by state if requested
        if state_abbr and "state_abbr" in gdf.columns:
            gdf = gdf[gdf["state_abbr"] == state_abbr.upper()].copy()

        # Add locale classification columns
        if "locale_code" in gdf.columns:
            gdf["locale_code"] = self._coerce_locale_codes(gdf["locale_code"])
            valid_codes = gdf["locale_code"].between(11, 43).fillna(False)
            gdf.loc[valid_codes, "locale_category"] = gdf.loc[valid_codes, "locale_code"].apply(get_locale_category)
            gdf.loc[valid_codes, "locale_subcategory"] = gdf.loc[valid_codes, "locale_code"].apply(get_locale_subcategory)

        # Reproject to requested CRS (or global default)
        from siege_utilities.geo.crs import reproject_if_needed
        gdf = reproject_if_needed(gdf, crs)

        log.info(f"Loaded {len(gdf)} school locations for year {year}")
        return gdf

    def download_district_data(self, year: int = DEFAULT_NCES_YEAR):
        """Download district administrative data with locale codes.

        Returns a DataFrame (not GeoDataFrame) of school district
        administrative records keyed by LEA ID.

        Args:
            year: NCES publication year.

        Returns:
            DataFrame with columns: lea_id, lea_name, state_abbr,
            locale_code, locale_category, locale_subcategory, survey_year.
        """
        from siege_utilities.config.nces_constants import (
            get_locale_category,
            get_locale_subcategory,
        )

        self._validate_year(year)
        url = self._build_url("district_boundaries", year)

        extract_dir = self._download_and_extract(url, "district_boundaries", year)
        csv_path = self._find_csv(extract_dir)

        df = self._read_table(csv_path)

        # Normalize column names
        col_upper = {c: c.upper() for c in df.columns}
        df = df.rename(columns=col_upper)

        # Map to standard names
        rename_map = {}
        for src, dst in DISTRICT_DATA_COLUMNS.items():
            if src in df.columns:
                rename_map[src] = dst
        df = df.rename(columns=rename_map)

        # Parse locale codes
        if "locale_code" in df.columns:
            df["locale_code"] = self._coerce_locale_codes(df["locale_code"])
            valid_codes = df["locale_code"].between(11, 43).fillna(False)
            df.loc[valid_codes, "locale_category"] = df.loc[valid_codes, "locale_code"].apply(get_locale_category)
            df.loc[valid_codes, "locale_subcategory"] = df.loc[valid_codes, "locale_code"].apply(get_locale_subcategory)

        log.info(f"Loaded {len(df)} district records for year {year}")
        return df
