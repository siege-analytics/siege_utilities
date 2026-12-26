"""
OMB / Census CBSA delineation-file provider — principal cities (#2186).

NCES City/Suburb locale classification turns on *principal-city membership*:
a location inside an Urbanized Area is a City (codes 11-13) only if it also
sits inside a principal city of a CBSA, otherwise it is a Suburb (21-23). The
authoritative list of principal cities is the OMB delineation "List 2",
published by the Census Bureau as a static spreadsheet with no API and no
credentials — the same access class as the TIGER/Line shapefiles the library
already downloads.

This provider downloads and caches that file (like
:class:`siege_utilities.geo.providers.nces_download.NCESDownloader` caches
TIGER/NCES data) and parses it into principal-city place GEOIDs keyed exactly
the way :class:`siege_utilities.geo.locale.NCESLocaleClassifier` wants them:
7-digit ``state FIPS (2) + place FIPS (5)``.

The parser reads the ``.xlsx`` (OOXML) delineation files with the standard
library only (``zipfile`` + ``xml``) so it adds no dependency and runs in every
CI leg, including the "geo without GDAL" leg. Vintages published only in the
legacy ``.xls`` (BIFF) binary format are not parsed here — the provider raises
a precise error naming the supported vintages rather than guessing.

Usage::

    from siege_utilities.geo.providers.omb_delineation import OMBDelineationProvider

    provider = OMBDelineationProvider(cache_dir="./omb_cache")
    pc_geoids = provider.principal_city_geoids(2023)   # frozenset[str], 7-digit
    "0644000" in pc_geoids   # Los Angeles city, CA -> True
"""

from __future__ import annotations

import logging
import os
import tempfile
import zipfile
import xml.etree.ElementTree as ET

from siege_utilities.core._xml_safety import parse_xml_no_dtd
from pathlib import Path
from typing import Dict, FrozenSet, List, Optional

log = logging.getLogger(__name__)

# Match the spatial/NCES downloaders' explicit SSL opt-in.
_ALLOW_INSECURE_SSL = os.environ.get("SIEGE_INSECURE_SSL", "").lower() in ("1", "true", "yes")

__all__ = [
    "OMBDelineationError",
    "OMBDelineationProvider",
]

_BASE_URL = (
    "https://www2.census.gov/programs-surveys/metro-micro/geographies/"
    "reference-files"
)

# Vintage -> relative path of the "List 2. Principal Cities" workbook. Only
# vintages published in the OOXML ``.xlsx`` format are listed; the stdlib
# reader cannot parse the legacy ``.xls`` BIFF binary (e.g. the 2020 vintage),
# so those are deliberately absent and raise an actionable error.
_PRINCIPAL_CITY_FILES: Dict[int, str] = {
    2023: "2023/delineation-files/list2_2023.xlsx",
}

# OOXML spreadsheet namespace.
_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"

# Column headers we rely on in List 2 (row 3 of the sheet).
_STATE_HEADER = "FIPS State Code"
_PLACE_HEADER = "FIPS Place Code"
_CBSA_CODE_HEADER = "CBSA Code"
_CBSA_TITLE_HEADER = "CBSA Title"
_CITY_NAME_HEADER = "Principal City Name"


# 9.0 (#2594): join the SiegeError hierarchy so `except SiegeError` catches geo failures.
from siege_utilities.exceptions import SiegeGeoError  # noqa: E402


class OMBDelineationError(SiegeGeoError):
    """Raised when an OMB delineation file cannot be fetched or parsed."""


class OMBDelineationProvider:
    """Download, cache, and parse OMB CBSA principal-city delineation files.

    Args:
        cache_dir: Directory for caching downloaded files. Defaults to a
            temporary directory (created once per instance).
        timeout: HTTP request timeout in seconds.
    """

    DEFAULT_VINTAGE = 2023
    SUPPORTED_VINTAGES: FrozenSet[int] = frozenset(_PRINCIPAL_CITY_FILES)

    def __init__(self, cache_dir: Optional[str] = None, timeout: int = 120):
        if cache_dir:
            self.cache_dir = Path(cache_dir)
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        else:
            self.cache_dir = Path(tempfile.mkdtemp(prefix="omb_delineation_"))
        self.timeout = timeout

    # ------------------------------------------------------------------
    # Download / cache
    # ------------------------------------------------------------------

    def _file_url(self, vintage: int) -> str:
        """Return the download URL for a vintage's principal-cities workbook."""
        if vintage not in _PRINCIPAL_CITY_FILES:
            raise OMBDelineationError(
                f"No parseable OMB principal-cities file for vintage {vintage}. "
                f"Supported vintages (published as .xlsx): "
                f"{sorted(_PRINCIPAL_CITY_FILES)}. Vintages published only as "
                f"legacy .xls (e.g. 2020) are not parsed by this provider."
            )
        return f"{_BASE_URL}/{_PRINCIPAL_CITY_FILES[vintage]}"

    def _download(self, vintage: int) -> Path:
        """Download the principal-cities workbook for *vintage*, caching it.

        A non-empty cached file is reused (same cache-hit discipline as the
        TIGER/NCES downloaders); otherwise it is fetched once.
        """
        from siege_utilities.files.remote import download_file

        url = self._file_url(vintage)
        cached = self.cache_dir / f"list2_{vintage}.xlsx"
        if cached.exists() and cached.stat().st_size > 0:
            log.info("Using cached OMB principal-cities file for %d at %s", vintage, cached)
            return cached

        log.info("Downloading OMB principal-cities file for %d from %s", vintage, url)
        try:
            download_file(
                url, str(cached), timeout=self.timeout,
                allow_insecure_fallback=_ALLOW_INSECURE_SSL,
            )
        except (OSError, ConnectionError) as exc:
            # Do not leave a partial/empty file masquerading as a cache hit.
            if cached.exists() and cached.stat().st_size == 0:
                cached.unlink()
            raise OMBDelineationError(
                f"Failed to download OMB principal-cities file for vintage "
                f"{vintage} from {url}"
            ) from exc
        return cached

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def principal_cities(self, vintage: int = DEFAULT_VINTAGE) -> List[Dict[str, str]]:
        """Return principal-city records for *vintage*.

        Each record is a dict with ``geoid`` (7-digit state+place FIPS),
        ``cbsa_code``, ``cbsa_title`` and ``city_name``. Rows missing a usable
        state/place FIPS pair are skipped (trailing footnote rows in the
        workbook carry no FIPS codes).

        Raises:
            OMBDelineationError: If the file cannot be fetched or its expected
                columns are not found.
        """
        path = self._download(vintage)
        return self._parse_principal_cities(path, vintage)

    def principal_city_geoids(self, vintage: int = DEFAULT_VINTAGE) -> FrozenSet[str]:
        """Return the set of 7-digit principal-city place GEOIDs for *vintage*.

        This is the membership set :class:`NCESLocaleClassifier` tests to split
        City (in a principal city) from Suburb (in a UA but not a principal
        city).
        """
        return frozenset(rec["geoid"] for rec in self.principal_cities(vintage))

    # ------------------------------------------------------------------
    # Parsing (stdlib OOXML reader — no openpyxl/pandas dependency)
    # ------------------------------------------------------------------

    def _parse_principal_cities(self, path: Path, vintage: int) -> List[Dict[str, str]]:
        try:
            rows = _read_xlsx_rows(path)
        except (zipfile.BadZipFile, ET.ParseError, KeyError, OSError) as exc:
            raise OMBDelineationError(
                f"Could not parse OMB principal-cities workbook {path} "
                f"(vintage {vintage}): {exc}"
            ) from exc

        header_idx, header = _find_header_row(
            rows, required=(_STATE_HEADER, _PLACE_HEADER),
        )
        if header is None:
            raise OMBDelineationError(
                f"OMB principal-cities workbook {path} (vintage {vintage}) has "
                f"no header row containing '{_STATE_HEADER}' and "
                f"'{_PLACE_HEADER}'. The file layout may have changed."
            )

        col = {name: i for i, name in enumerate(header) if name}
        state_i = col[_STATE_HEADER]
        place_i = col[_PLACE_HEADER]
        cbsa_code_i = col.get(_CBSA_CODE_HEADER)
        cbsa_title_i = col.get(_CBSA_TITLE_HEADER)
        city_i = col.get(_CITY_NAME_HEADER)

        records: List[Dict[str, str]] = []
        for row in rows[header_idx + 1:]:
            state = _cell(row, state_i).strip()
            place = _cell(row, place_i).strip()
            if not state or not place:
                # Footnote / blank trailing rows carry no FIPS codes.
                continue
            # The workbook stores FIPS as text, but guard against a numeric
            # read that dropped leading zeros (state "6" -> "06").
            state = state.zfill(2)
            place = place.zfill(5)
            if not (state.isdigit() and place.isdigit()):
                continue
            records.append({
                "geoid": state + place,
                "cbsa_code": _cell(row, cbsa_code_i).strip() if cbsa_code_i is not None else "",
                "cbsa_title": _cell(row, cbsa_title_i).strip() if cbsa_title_i is not None else "",
                "city_name": _cell(row, city_i).strip() if city_i is not None else "",
            })

        if not records:
            raise OMBDelineationError(
                f"OMB principal-cities workbook {path} (vintage {vintage}) "
                f"yielded no principal-city rows with usable FIPS codes."
            )
        return records


# ---------------------------------------------------------------------------
# Minimal stdlib OOXML (.xlsx) reader
# ---------------------------------------------------------------------------


def _col_index(cell_ref: str) -> int:
    """Convert an A1-style cell reference to a 0-based column index.

    ``"A4" -> 0``, ``"F10" -> 5``. Non-letter tail (the row number) is ignored.
    """
    idx = 0
    for ch in cell_ref:
        if not ch.isalpha():
            break
        idx = idx * 26 + (ord(ch.upper()) - ord("A") + 1)
    return idx - 1


def _read_xlsx_rows(path: Path) -> List[List[str]]:
    """Read the first worksheet of an .xlsx as a list of row cell-value lists.

    Values are returned as strings, positionally aligned by their spreadsheet
    column (gaps filled with ``""``). Shared strings and inline strings are
    resolved; numeric cells are returned as their raw text.
    """
    with zipfile.ZipFile(path) as zf:
        shared: List[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            sst = parse_xml_no_dtd(zf.read("xl/sharedStrings.xml"))
            for si in sst.findall(f"{_NS}si"):
                shared.append("".join(t.text or "" for t in si.iter(f"{_NS}t")))

        # The first worksheet is conventionally sheet1.xml; fall back to the
        # lexicographically first worksheet part if not.
        sheet_names = [n for n in zf.namelist() if n.startswith("xl/worksheets/") and n.endswith(".xml")]
        if not sheet_names:
            raise KeyError("no worksheet part found in workbook")
        sheet_part = "xl/worksheets/sheet1.xml" if "xl/worksheets/sheet1.xml" in sheet_names else sorted(sheet_names)[0]
        sheet = parse_xml_no_dtd(zf.read(sheet_part))

    rows: List[List[str]] = []
    for row_el in sheet.iter(f"{_NS}row"):
        cells: List[str] = []
        for c in row_el.findall(f"{_NS}c"):
            ref = c.get("r", "")
            ci = _col_index(ref) if ref else len(cells)
            while len(cells) <= ci:
                cells.append("")
            cells[ci] = _cell_value(c, shared)
        rows.append(cells)
    return rows


def _cell_value(c: ET.Element, shared: List[str]) -> str:
    """Resolve a single ``<c>`` cell element to its string value."""
    ctype = c.get("t")
    if ctype == "inlineStr":
        is_el = c.find(f"{_NS}is")
        if is_el is not None:
            return "".join(t.text or "" for t in is_el.iter(f"{_NS}t"))
        return ""
    v = c.find(f"{_NS}v")
    if v is None or v.text is None:
        return ""
    if ctype == "s":
        try:
            return shared[int(v.text)]
        except (ValueError, IndexError):
            return ""
    return v.text


def _find_header_row(rows: List[List[str]], required):
    """Return ``(index, header_row)`` for the first row holding all *required*
    header names, or ``(-1, None)`` if none qualifies."""
    required = tuple(required)
    for i, row in enumerate(rows):
        if all(any(cell == name for cell in row) for name in required):
            return i, row
    return -1, None


def _cell(row: List[str], i: Optional[int]) -> str:
    """Safe positional cell read; empty string when out of range or ``None``."""
    if i is None or i < 0 or i >= len(row):
        return ""
    return row[i]
