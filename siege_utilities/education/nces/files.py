"""NCES CCD + EDGE open data files — downloader + parser.

NCES publishes Common Core of Data (CCD) and Education Demographic and
Geographic Estimates (EDGE) as open data files (no API key). This
module covers downstream warehouse needs (e.g., socialwarehouse F):

- CCD Directory (LEA + per-school)
- CCD Nonfiscal Survey (enrollment + staff)
- CCD F-33 Finance Survey (revenues + expenditures)
- EDGE per-district demographic estimates

Lift origin: this module was first written in socialwarehouse and
graduated to siege_utilities per the SU-first rule (SU#534).
Downstream consumers should `from siege_utilities.education.nces import NCESFiles`.
"""

from __future__ import annotations

import io
import logging
import zipfile
from pathlib import Path
from typing import Optional

import pandas as pd
import requests

from siege_utilities.config._home import _ensure_cache_directory, _home_directory
from siege_utilities.files.operations import atomic_write_path
from siege_utilities.files.paths import _stream_zip_member


logger = logging.getLogger(__name__)

__all__ = [
    "CCD_DIRECTORY_URL",
    "CCD_F33_URL",
    "CCD_NONFISCAL_URL",
    "CCD_SCHOOL_DIRECTORY_URL",
    "CCD_SCHOOL_NONFISCAL_URL",
    "DEFAULT_CACHE_DIR",
    "EDGE_DISTRICT_DEMOGRAPHICS_URL",
    "NCESFiles",
]

# Default cache location.
# DEFAULT_CACHE_DIR is resolved lazily so importing this module never requires a
# home directory (#2022); it falls back to the no-home temp root when
# Path.home() is unavailable, and memoizes on first access.
DEFAULT_CACHE_DIR: Path
globals().pop("DEFAULT_CACHE_DIR", None)


def _default_cache_dir() -> Path:
    if "DEFAULT_CACHE_DIR" not in globals():
        globals()["DEFAULT_CACHE_DIR"] = _home_directory() / ".siege_utilities" / "cache" / "nces"
    return globals()["DEFAULT_CACHE_DIR"]


def __getattr__(name: str) -> Path:
    if name == "DEFAULT_CACHE_DIR":
        return _default_cache_dir()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

# NCES URL patterns. Published CCD file names carry an unpredictable
# release-date suffix (e.g. ``ccd_lea_029_2223_w_1a_083023.zip``) that cannot
# be templated, so every loader accepts a ``url_override`` kwarg to pass the
# exact published URL when the built-in pattern does not resolve.
CCD_DIRECTORY_URL = (
    "https://nces.ed.gov/ccd/data/zip/ccd_lea_029_{end_2digit}_l_1a.zip"
)
CCD_NONFISCAL_URL = (
    "https://nces.ed.gov/ccd/data/zip/ccd_lea_052_{end_2digit}_l_1a.zip"
)
CCD_F33_URL = (
    "https://nces.ed.gov/ccd/data/zip/sdf{end_2digit}_1a.zip"
)
CCD_SCHOOL_DIRECTORY_URL = (
    "https://nces.ed.gov/ccd/data/zip/ccd_sch_029_{end_2digit}_l_1a.zip"
)
CCD_SCHOOL_NONFISCAL_URL = (
    "https://nces.ed.gov/ccd/data/zip/ccd_sch_052_{end_2digit}_l_1a.zip"
)
EDGE_DISTRICT_DEMOGRAPHICS_URL = (
    "https://nces.ed.gov/programs/edge/data/EDGE_ACS_{acs_endpoint}_DISTRICT.csv"
)

# CCD identifier columns that carry leading zeros and MUST be read as str:
# state FIPS (FIPST), county FIPS (CONUM), location/mailing ZIP codes
# (LZIP/MZIP and their +4 forms), and the state LEA id (ST_LEAID). Parsed as
# ints, "02134" becomes 2134 and "06" becomes 6. Keys absent from a given file
# are ignored by pandas, so one map is safe to apply to every CCD loader.
_CCD_STR_DTYPES = {
    "LEAID": str,
    "NCESSCH": str,
    "STATEFIPS": str,
    "FIPST": str,
    "CONUM": str,
    "LZIP": str,
    "MZIP": str,
    "LZIP4": str,
    "MZIP4": str,
    "ST_LEAID": str,
}


class NCESFiles:
    """Thin wrapper around NCES CCD + EDGE open data files.

    Loads (district directory + nonfiscal + finance) per school-year +
    (school directory + nonfiscal) per school-year + EDGE demographics
    per ACS endpoint. Cached on disk after first download.

    Example:
        files = NCESFiles()
        district = files.load_ccd_directory("2022-23")
        nonfiscal = files.load_ccd_nonfiscal("2022-23")
        finance = files.load_ccd_finance("2022-23")
        edge = files.load_edge_district_demographics("2018-22")
    """

    def __init__(self, cache_dir: Optional[Path] = None, timeout: int = 120):
        self.cache_dir = Path(cache_dir) if cache_dir else _default_cache_dir()
        _ensure_cache_directory(self.cache_dir)
        self.timeout = timeout

    @staticmethod
    def _parse_school_year(school_year: str) -> tuple[int, int]:
        """'2022-23' -> (2022, 2023); '2099-00' -> (2099, 2100).

        School years span two consecutive calendar years; the '-NN'
        suffix is decorative for the human reader. We just take the
        start year and add 1.
        """
        if "-" not in school_year:
            raise ValueError(f"school_year must be like '2022-23'; got {school_year!r}")
        start_str, _ = school_year.split("-", 1)
        start = int(start_str)
        return start, start + 1

    _MAX_DOWNLOAD_BYTES = 512 * 1024 * 1024  # 512 MB cap
    _CHUNK_SIZE = 64 * 1024

    def _stream_download(self, url: str) -> bytes:
        """Stream-download a URL into memory with a size cap."""
        chunks = []
        downloaded = 0
        with requests.get(url, stream=True, timeout=self.timeout) as resp:
            resp.raise_for_status()
            for chunk in resp.iter_content(chunk_size=self._CHUNK_SIZE):
                downloaded += len(chunk)
                if downloaded > self._MAX_DOWNLOAD_BYTES:
                    raise ValueError(
                        f"Download from {url} exceeds "
                        f"{self._MAX_DOWNLOAD_BYTES / 1024 / 1024:.0f} MB limit"
                    )
                chunks.append(chunk)
        return b''.join(chunks)

    def _download_zip(self, url: str, cache_name: str) -> Path:
        """Download + cache one NCES zip; return CSV path inside cache_dir."""
        csv_path = self.cache_dir / f"{cache_name}.csv"
        if csv_path.exists():
            return csv_path
        logger.info("Downloading NCES file: %s", url)
        content = self._stream_download(url)
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            csv_name = next((n for n in zf.namelist() if n.endswith((".csv", ".txt"))), None)
            if not csv_name:
                raise ValueError(f"No CSV/TXT inside {url}")
            with atomic_write_path(csv_path) as tmp:
                with open(tmp, "wb") as dst:
                    _stream_zip_member(zf, csv_name, dst)
        return csv_path

    # ── District-level CCD loaders ────────────────────────────────────

    def load_ccd_directory(
        self, school_year: str, url_override: Optional[str] = None
    ) -> pd.DataFrame:
        _, end = self._parse_school_year(school_year)
        url = url_override or CCD_DIRECTORY_URL.format(end_2digit=str(end)[-2:])
        path = self._download_zip(url, f"ccd_lea_directory_{school_year}")
        return pd.read_csv(path, dtype=_CCD_STR_DTYPES, low_memory=False)

    def load_ccd_nonfiscal(
        self, school_year: str, url_override: Optional[str] = None
    ) -> pd.DataFrame:
        _, end = self._parse_school_year(school_year)
        url = url_override or CCD_NONFISCAL_URL.format(end_2digit=str(end)[-2:])
        path = self._download_zip(url, f"ccd_lea_nonfiscal_{school_year}")
        return pd.read_csv(path, dtype=_CCD_STR_DTYPES, low_memory=False)

    def load_ccd_finance(
        self, school_year: str, url_override: Optional[str] = None
    ) -> pd.DataFrame:
        _, end = self._parse_school_year(school_year)
        url = url_override or CCD_F33_URL.format(end_2digit=str(end)[-2:])
        path = self._download_zip(url, f"ccd_lea_finance_{school_year}")
        return pd.read_csv(path, dtype=_CCD_STR_DTYPES, low_memory=False)

    # ── School-level CCD loaders ─────────────────────────────────────

    def load_ccd_school_directory(
        self, school_year: str, url_override: Optional[str] = None
    ) -> pd.DataFrame:
        _, end = self._parse_school_year(school_year)
        url = url_override or CCD_SCHOOL_DIRECTORY_URL.format(end_2digit=str(end)[-2:])
        path = self._download_zip(url, f"ccd_sch_directory_{school_year}")
        return pd.read_csv(path, dtype=_CCD_STR_DTYPES, low_memory=False)

    def load_ccd_school_nonfiscal(
        self, school_year: str, url_override: Optional[str] = None
    ) -> pd.DataFrame:
        _, end = self._parse_school_year(school_year)
        url = url_override or CCD_SCHOOL_NONFISCAL_URL.format(end_2digit=str(end)[-2:])
        path = self._download_zip(url, f"ccd_sch_nonfiscal_{school_year}")
        return pd.read_csv(path, dtype=_CCD_STR_DTYPES, low_memory=False)

    # ── EDGE per-district demographics ───────────────────────────────

    def load_edge_district_demographics(
        self, acs_endpoint: str, url_override: Optional[str] = None
    ) -> pd.DataFrame:
        """Load EDGE per-school-district demographic estimates.

        `acs_endpoint` is the ACS 5-year endpoint range like "2018-22".
        Returns a DataFrame with LEAID + the EDGE demographic variables.
        Unlike CCD files, EDGE is a direct CSV (no zip). Pass `url_override`
        to use an exact published URL when the built-in pattern changes.
        """
        url = url_override or EDGE_DISTRICT_DEMOGRAPHICS_URL.format(
            acs_endpoint=acs_endpoint
        )
        cache_name = f"edge_district_{acs_endpoint}"
        csv_path = self.cache_dir / f"{cache_name}.csv"
        if not csv_path.exists():
            logger.info("Downloading EDGE district demographics: %s", url)
            content = self._stream_download(url)
            with atomic_write_path(csv_path) as tmp:
                tmp.write_bytes(content)
        return pd.read_csv(
            csv_path,
            dtype={"LEAID": str, "STATEFP": str, "STATEFIPS": str},
            low_memory=False,
        )
