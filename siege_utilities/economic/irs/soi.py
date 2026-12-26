"""IRS Statistics of Income — ZIP-code-level data downloader + parser.

The IRS publishes per-state individual income tax return statistics
grouped by ZIP code.  Files are published annually at
``irs.gov/pub/irs-soi/`` with no API key required.

Lift origin: this module was first written in socialwarehouse and
graduated to siege_utilities per the SU-first rule (SU#539).
Downstream consumers should ``from siege_utilities.economic.irs import IRSSOIFiles``.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

import pandas as pd
import requests

from siege_utilities.config._home import _ensure_cache_directory, _home_directory
from siege_utilities.files.operations import atomic_write_path

logger = logging.getLogger(__name__)

__all__ = [
    "DEFAULT_CACHE_DIR",
    "IRSSOIFiles",
]

# DEFAULT_CACHE_DIR is resolved lazily so importing this module never requires a
# home directory (#2022); it falls back to the no-home temp root when
# Path.home() is unavailable, and memoizes on first access.
DEFAULT_CACHE_DIR: Path
globals().pop("DEFAULT_CACHE_DIR", None)


def _default_cache_dir() -> Path:
    if "DEFAULT_CACHE_DIR" not in globals():
        globals()["DEFAULT_CACHE_DIR"] = _home_directory() / ".siege_utilities" / "cache" / "irs_soi"
    return globals()["DEFAULT_CACHE_DIR"]


def __getattr__(name: str) -> Path:
    if name == "DEFAULT_CACHE_DIR":
        return _default_cache_dir()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

# The IRS publishes a single ALL-STATES ZIP-code file per tax year, named
# with a TWO-DIGIT year, e.g. ``20zpallagi.csv`` for tax year 2020. There is
# no per-state file (the earlier ``{tax_year}zpallagi{state}.csv`` form 404s);
# callers select a state by filtering the ``STATE`` column after download.
_SOI_URL_PATTERN = (
    "https://www.irs.gov/pub/irs-soi/{yy}zpallagi.csv"
)


class IRSSOIFiles:
    """Thin wrapper around IRS SOI ZIP-code data files.

    Downloads per-state CSV files for a given tax year from
    ``irs.gov/pub/irs-soi/``, caches locally, and parses into a
    DataFrame.

    Example::

        files = IRSSOIFiles()
        df = files.load(tax_year=2020, state_abbrev="tx")

    The IRS ships one all-states file per tax year; ``state_abbrev`` filters
    the downloaded data rather than selecting a per-state URL. Pass
    ``url_override`` when the IRS reshapes the published file name.
    """

    _MAX_DOWNLOAD_BYTES = 128 * 1024 * 1024  # 128 MB cap
    _CHUNK_SIZE = 64 * 1024

    def __init__(
        self,
        cache_dir: Optional[Path] = None,
        timeout: int = 60,
    ):
        self.cache_dir = Path(cache_dir) if cache_dir else _default_cache_dir()
        _ensure_cache_directory(self.cache_dir)
        self.timeout = timeout

    def url_for(self, tax_year: int, url_override: Optional[str] = None) -> str:
        """Build the download URL for the all-states file of a tax year.

        Args:
            tax_year: The tax year (e.g. 2020).
            url_override: Exact URL to use instead of the built-in pattern,
                for when the IRS reshapes the published file name.

        Returns:
            Full URL to the all-states CSV file.
        """
        if url_override:
            return url_override
        return _SOI_URL_PATTERN.format(yy=f"{tax_year % 100:02d}")

    def _stream_download_to_file(self, url: str, dest: Path) -> None:
        """Stream an HTTP response directly to disk with a size cap."""
        downloaded = 0
        with requests.get(url, stream=True, timeout=self.timeout) as resp:
            resp.raise_for_status()
            with atomic_write_path(dest) as tmp:
                with open(tmp, "wb") as f:
                    for chunk in resp.iter_content(chunk_size=self._CHUNK_SIZE):
                        downloaded += len(chunk)
                        if downloaded > self._MAX_DOWNLOAD_BYTES:
                            raise ValueError(
                                f"Download from {url} exceeds "
                                f"{self._MAX_DOWNLOAD_BYTES / 1024 / 1024:.0f} MB limit"
                            )
                        f.write(chunk)

    def download(self, tax_year: int, url_override: Optional[str] = None) -> Path:
        """Download (or return cached) the all-states SOI CSV for a year.

        Args:
            tax_year: Tax year to fetch.
            url_override: Exact URL to use instead of the built-in pattern.

        Returns:
            Path to the local CSV file.
        """
        csv_path = self.cache_dir / f"{tax_year}_zpallagi.csv"

        if csv_path.exists():
            logger.debug("IRS SOI %s already cached at %s", tax_year, csv_path)
            return csv_path

        url = self.url_for(tax_year, url_override)
        logger.info("Downloading IRS SOI %s from %s", tax_year, url)
        self._stream_download_to_file(url, csv_path)
        return csv_path

    def parse(
        self, csv_path: Path, state_abbrev: Optional[str] = None
    ) -> pd.DataFrame:
        """Parse a downloaded IRS SOI CSV into a DataFrame.

        The IRS SOI files use a ``ZIPCODE`` column (5-digit string) as
        the geographic key.  ``STATEFIPS`` and ``STATE`` identify the
        state.  ``agi_stub`` encodes the AGI bracket (1-6).

        Args:
            csv_path: Path to the downloaded all-states CSV.
            state_abbrev: If given, keep only rows whose ``STATE`` column
                matches (case-insensitive); the file is all-states.

        Returns:
            DataFrame with string-typed ZIP and FIPS columns.
        """
        dtype = {"ZIPCODE": str, "STATEFIPS": str, "STATE": str}
        df = pd.read_csv(csv_path, dtype=dtype)
        if "ZIPCODE" in df.columns:
            df["ZIPCODE"] = df["ZIPCODE"].str.zfill(5)
        if "STATEFIPS" in df.columns:
            df["STATEFIPS"] = df["STATEFIPS"].str.zfill(2)
        if state_abbrev and "STATE" in df.columns:
            mask = df["STATE"].str.upper() == state_abbrev.upper()
            df = df[mask].reset_index(drop=True)
        return df

    def load(
        self,
        tax_year: int,
        state_abbrev: Optional[str] = None,
        url_override: Optional[str] = None,
    ) -> pd.DataFrame:
        """Download + parse in one call.

        Args:
            tax_year: Tax year to fetch.
            state_abbrev: Optional two-letter state abbreviation; filters
                the all-states file by its ``STATE`` column. ``None``
                returns every state.
            url_override: Exact URL to use instead of the built-in pattern.

        Returns:
            Parsed DataFrame of IRS SOI data, filtered to the state if given.
        """
        csv_path = self.download(tax_year, url_override)
        return self.parse(csv_path, state_abbrev=state_abbrev)
