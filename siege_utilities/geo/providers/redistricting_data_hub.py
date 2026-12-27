"""
Redistricting Data Hub (RDH) API client for siege_utilities.

Provides authenticated access to redistrictingdatahub.org datasets:
- PL 94-171 redistricting data (population by race at block level)
- CVAP special tabulation (citizen voting age population)
- Legislative boundary shapefiles (enacted congressional + state leg)
- Precinct boundaries with election results
- ACS 5-year demographic estimates
- Population projections

Authentication requires a "designated API user" account.
Contact info@redistrictingdatahub.org to request access.

Usage::

    import os
    from siege_utilities.geo.providers.redistricting_data_hub import RDHClient

    # Prefer env vars (RDH_USERNAME / RDH_PASSWORD); never hardcode
    client = RDHClient(
        username=os.environ["RDH_USERNAME"],
        password=os.environ["RDH_PASSWORD"],
    )
    datasets = client.list_datasets(states=["VA"], format="csv")
    df = client.download_dataset(datasets[0])
"""

from __future__ import annotations

import contextlib
import errno
import json
import logging
import os
import re
import secrets
import shutil
import stat
import tempfile
import warnings
import zipfile
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, BinaryIO, Dict, List, Optional, Union
from urllib.parse import parse_qsl, quote, unquote, urlparse, urlunparse

from siege_utilities.core._http import redact_url_secrets
from siege_utilities.files.paths import _safe_extractall

try:
    import pandas as pd
    HAS_PANDAS = True
except ImportError:
    HAS_PANDAS = False

try:
    import geopandas as gpd
    HAS_GEOPANDAS = True
except ImportError:
    HAS_GEOPANDAS = False

try:
    import requests
    HAS_REQUESTS = True
except ImportError:
    HAS_REQUESTS = False

try:
    from siege_utilities.core.logging import log_info, log_warning, log_error, log_debug
except ImportError:
    def log_info(msg: str) -> None: pass
    def log_warning(msg: str) -> None: pass
    def log_error(msg: str) -> None: pass
    def log_debug(msg: str) -> None: pass

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

RDH_BASE_URL = "https://redistrictingdatahub.org/wp-json/download/list"
RDH_SITE_URL = "https://redistrictingdatahub.org"

# Maximum datasets returned per request (WordPress API limit). A response of
# this size may be truncated; ``_fetch_datasets`` warns when it is reached.
RDH_MAX_RESULTS = 1000

# Geography levels recognised in RDH dataset titles, as token phrases. Matched
# longest first so "block group" is never read as "block". (#1571)
_GEOGRAPHY_PHRASES = (
    "block group",
    "block",
    "tract",
    "county",
    "place",
    "precinct",
    "vtd",
    "state",
)

# Columns that hold FIPS/GEOID codes and must keep their leading zeros:
# GEOID*, *FP / *CE / *NS (Census FIPS, code, and ANSI fields, optionally
# with a vintage suffix such as STATEFP20). (#1571)
_GEOID_LIKE_COLUMN = re.compile(r"^GEOID|^GEO_ID|^[A-Z]*(FP|CE|NS)\d*$")

# US state abbreviations for iteration
US_STATES = [
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA",
    "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD",
    "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ",
    "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC",
    "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY",
    "DC", "PR",
]


class RDHDataFormat(str, Enum):
    """File format for RDH downloads."""
    CSV = "csv"
    SHAPEFILE = "shp"


class RDHDatasetType(str, Enum):
    """Categories of RDH datasets."""
    PL94171 = "pl94171"
    CVAP = "cvap"
    ACS5 = "acs5"
    ELECTION = "election"
    LEGISLATIVE = "legislative"
    PRECINCT = "precinct"
    VOTER_FILE = "voter_file"
    PROJECTION = "projection"


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------


def _filename_from_url(url: str) -> str:
    """Return the on-disk filename for a download URL.

    The RDH catalog hands back a download URL that carries its credential
    query string after the file component
    (``.../VA+2020+Block.zip?username=...&password=...``), so a naive
    ``rsplit("/")`` would fold the whole query -- including the credentials --
    into the filename. The path component is isolated first, then its
    percent-escapes are decoded so a space-bearing name
    (``VA%202020%20Block.zip``) lands on disk as ``VA 2020 Block.zip``. (#1124)
    """
    if not url:
        return ""
    return unquote(urlparse(url).path.rsplit("/", 1)[-1])


@dataclass
class RDHDataset:
    """Metadata for a single RDH dataset entry."""
    title: str
    url: str
    state: str = ""
    format: str = ""
    year: str = ""
    geography: str = ""
    dataset_type: str = ""
    official: bool = False
    file_size: str = ""
    raw: Dict[str, Any] = field(default_factory=dict)

    @property
    def filename(self) -> str:
        """Extract filename from URL."""
        return _filename_from_url(self.url)

    @property
    def is_shapefile(self) -> bool:
        return self.format.lower() in ("shp", "shapefile")

    @property
    def is_csv(self) -> bool:
        return self.format.lower() == "csv"


@dataclass
class CompactnessScores:
    """Compactness metrics for a district geometry."""
    district_id: str
    polsby_popper: float = 0.0
    reock: float = 0.0
    convex_hull_ratio: float = 0.0
    schwartzberg: float = 0.0


# ---------------------------------------------------------------------------
# Selection helpers
# ---------------------------------------------------------------------------

def _tokens(text: str) -> List[str]:
    """Lower-case word tokens, splitting on whitespace and underscores."""
    return [t for t in re.split(r"[\s_]+", text.lower()) if t]


def _title_geography(title: str, phrases: tuple = _GEOGRAPHY_PHRASES) -> Optional[str]:
    """Return the geography level a dataset title names, or None.

    Titles are tokenised on spaces and underscores, and phrases are tried
    longest first at each position, so ``"VA PL 94-171 2020 Block Group"``
    and ``"VA_CVAP_block_group"`` are both ``"block group"``, never
    ``"block"``. Returns None when the title names no level, or names more
    than one distinct level (ambiguous). (#1571)
    """
    tokens = _tokens(title)
    ordered = sorted({tuple(_tokens(p)) for p in phrases}, key=len, reverse=True)
    found = set()
    i = 0
    while i < len(tokens):
        for phrase in ordered:
            if tuple(tokens[i:i + len(phrase)]) == phrase:
                found.add(" ".join(phrase))
                i += len(phrase)
                break
        else:
            i += 1
    return found.pop() if len(found) == 1 else None


def _select_by_geography(
    datasets: List["RDHDataset"],
    geography: Optional[str],
    label: str,
    state: str,
    year: Optional[str],
) -> List["RDHDataset"]:
    """Keep the datasets whose geography equals ``geography``.

    Uses the dataset's explicit ``geography`` metadata when present, otherwise
    the level named in its title. Applies even to a single dataset, and raises
    instead of falling back to an unfiltered list. (#1571)
    """
    where = f"{state}" + (f" year={year}" if year else "")
    if not datasets:
        raise FileNotFoundError(f"No {label} data found for {where}")
    if not geography:
        return datasets
    wanted = " ".join(_tokens(geography))
    phrases = _GEOGRAPHY_PHRASES + (wanted,)
    matched = [
        ds for ds in datasets
        if _title_geography(ds.geography or ds.title, phrases) == wanted
    ]
    if not matched:
        available = sorted(ds.title for ds in datasets)
        raise FileNotFoundError(
            f"No {label} data found for {where} at geography={geography!r}; "
            f"available datasets: {available}"
        )
    return matched


# ---------------------------------------------------------------------------
# Chamber matching (enacted-plan selection)
# ---------------------------------------------------------------------------

# Whole-token keywords per chamber. Multi-word phrases (``"state senate"``)
# match as adjacent tokens after normalisation.
_CHAMBER_KEYWORDS = {
    "congress": ["congressional", "congress", "cd"],
    "state_senate": ["state senate", "upper", "sldu", "senate"],
    "state_house": ["state house", "lower", "sldl", "house"],
}


def _normalize_chamber_text(title: str) -> str:
    """Normalise a dataset title for whole-token chamber matching.

    Splits the seams where RDH catalogue titles glue a keyword to digits or
    to another word so forms like ``cd118``, ``sldu2021`` and ``StateSenate``
    resolve to the same tokens as their spaced spellings (#1912):

    - ``StateSenate`` -> ``state senate`` (camel-case boundary)
    - ``cd118`` -> ``cd 118`` (letter->digit boundary)
    - ``2021plan`` -> ``2021 plan`` (digit->letter boundary)
    - ``U.S.`` / ``U. S.`` -> ``us`` so ``US House`` is a single token pair

    Underscores and hyphens become spaces; remaining dots are dropped. The
    result is lower-cased. This only inserts separators; it never joins
    letters, so ``household`` stays ``household`` and does not gain a
    ``house`` token.
    """
    s = title.replace("_", " ").replace("-", " ")
    s = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", s)      # camelCase -> camel Case
    s = re.sub(r"(?<=[A-Za-z])(?=\d)", " ", s)       # letter->digit
    s = re.sub(r"(?<=\d)(?=[A-Za-z])", " ", s)       # digit->letter
    s = re.sub(r"\bu\.?\s*s\.?\b", "us", s, flags=re.IGNORECASE)  # U.S. -> us
    s = s.replace(".", " ")
    return re.sub(r"\s+", " ", s).strip().lower()


def _chamber_matches(title: str, chamber: str) -> bool:
    """Whether a dataset title names *chamber* as a whole-token match.

    A congressional ``US House`` title is excluded from ``state_house`` so a
    chamber lookup cannot cross-contaminate (#1912). Matching is on the
    normalised title (see :func:`_normalize_chamber_text`).
    """
    text = _normalize_chamber_text(title)
    keywords = _CHAMBER_KEYWORDS.get(chamber.lower(), [chamber.lower()])
    pattern = re.compile(
        r"\b(?:" + "|".join(re.escape(kw) for kw in keywords) + r")\b"
    )
    if not pattern.search(text):
        return False
    # "US House" is the federal lower chamber, not a state house.
    if chamber.lower() == "state_house" and re.search(r"\bus house\b", text):
        return False
    return True


def _is_enacted(dataset: "RDHDataset") -> bool:
    """Whether a dataset is an enacted/adopted/official plan."""
    title = dataset.title.lower()
    return "enacted" in title or "adopted" in title or bool(dataset.official)


def _match_enacted_plans(datasets: List["RDHDataset"], chamber: str) -> List["RDHDataset"]:
    """Every enacted plan in *datasets* whose title names *chamber*."""
    return [
        ds for ds in datasets
        if _chamber_matches(ds.title, chamber) and _is_enacted(ds)
    ]


def _require_unique_plan(
    matches: List["RDHDataset"], descriptor: str,
) -> Optional["RDHDataset"]:
    """Return the single match, ``None`` if empty, or raise on ambiguity.

    The shared uniqueness guard for single-plan callers
    (:meth:`RDHClient.get_enacted_plan`, :func:`fetch_precinct_results`,
    ``RDHProvider.get_boundary``). Keeping the guard here means the listing
    paths (:meth:`RDHClient.list_enacted_plans`, :meth:`RDHClient.get_precinct_data`)
    never raise on multiplicity; only single-selection callers do (#1912).
    """
    if len(matches) > 1:
        raise ValueError(
            f"Ambiguous {descriptor}: {len(matches)} datasets match: "
            f"{sorted(ds.title for ds in matches)}. "
            "Narrow the year filter or use list_datasets() to choose a dataset."
        )
    return matches[0] if matches else None


def _single_member(directory: Path, pattern: str, kind: str) -> Path:
    """Return the one file in ``directory`` matching ``pattern``; raise otherwise."""
    members = sorted(directory.glob(pattern))
    if not members:
        raise FileNotFoundError(f"No {kind} files found in {directory}")
    if len(members) > 1:
        names = [str(m.relative_to(directory)) for m in members]
        raise ValueError(
            f"Ambiguous {kind} selection in {directory}: {len(members)} candidates "
            f"{names}; load the intended file by path."
        )
    return members[0]


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------

def _create_new_file(path: Path) -> BinaryIO:
    """Create *path* exclusively for binary writing, with a new file's usual mode.

    Mode 0o666 lets the process umask (and any default ACL) apply exactly as
    for any new file. ``tempfile`` would force an owner-only 0o600, which a
    published cache entry would keep. ``O_EXCL`` raises instead of reusing an
    existing file, such as another download's partial file.
    """
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    descriptor = os.open(path, flags, 0o666)
    try:
        return os.fdopen(descriptor, "wb")
    except BaseException:
        os.close(descriptor)
        raise


def _keep_existing_mode(dest: Path, replacement: Path) -> None:
    """Give *replacement* the permission bits of the *dest* entry it replaces.

    A refresh must not narrow a shared cache entry to the refreshing process's
    umask. When *dest* does not exist, *replacement* keeps its umask-derived
    mode.
    """
    try:
        mode = stat.S_IMODE(dest.stat().st_mode)
    except FileNotFoundError:
        return
    os.chmod(replacement, mode)


def _received_wire_size(resp: Any, written_size: int) -> int:
    """Return the number of response-body bytes that arrived on the wire.

    Content-Length counts wire bytes. Without a Content-Encoding (or with
    ``identity``) those are the bytes written to the file. Otherwise requests
    may have decoded them, so the written count does not describe the wire;
    use the count urllib3 read from the connection (``HTTPResponse.tell``),
    which counts raw bytes before decoding in urllib3 1.26 and 2.x. A
    response object that cannot report it raises rather than skipping the
    check. urllib3 does not count chunked reads, so a server that sends
    chunked transfer together with Content-Length and an encoding (which
    RFC 7230 forbids) fails the check rather than being cached.
    """
    encoding = resp.headers.get("Content-Encoding", "").strip().lower()
    if encoding in ("", "identity"):
        return written_size
    tell = getattr(getattr(resp, "raw", None), "tell", None)
    wire_size = tell() if callable(tell) else None
    if not isinstance(wire_size, int):
        raise requests.RequestException(
            f"Cannot verify the size of a {encoding!r}-encoded response: "
            "the transport does not report the bytes received"
        )
    return wire_size


def _parse_content_length(value: str) -> int:
    """Parse a Content-Length header value as a non-negative byte count.

    urllib3 joins repeated headers with ", ", so identical repeated values
    (``"10, 10"``) are accepted as one. Anything else that is not a single
    non-negative integer raises, rather than skipping the size check.
    """
    parts = {part.strip() for part in value.split(",")}
    # At most 19 digits (any 64-bit size), so int() never meets Python's
    # integer string-conversion limit on a hostile header.
    if len(parts) != 1 or not re.fullmatch(r"[0-9]{1,19}", next(iter(parts))):
        raise requests.RequestException(f"Invalid Content-Length header: {value!r}")
    return int(next(iter(parts)))


# Errors that mean the platform or filesystem cannot sync a directory at all,
# as opposed to a sync that was attempted and failed (for example EIO).
_DIRECTORY_SYNC_UNSUPPORTED = frozenset(
    getattr(errno, name)
    for name in ("EINVAL", "ENOTSUP", "EOPNOTSUPP", "EBADF", "EACCES", "EPERM")
    if hasattr(errno, name)
)


def _sync_directory(directory: Path) -> None:
    """Persist a completed rename in *directory*, best effort, on POSIX.

    The replacement is already published and its contents are synced, so a
    failure here only risks the rename itself not surviving a crash; it is
    logged, not raised. A filesystem or sandbox that cannot sync a directory
    (EINVAL, ENOTSUP, EOPNOTSUPP, EBADF, EACCES, EPERM) is logged at debug
    level; any other error, such as EIO, is a real durability failure and
    logged as a warning. Other platforms cannot open a directory for fsync and
    are skipped.
    """
    if os.name != "posix":
        return
    try:
        directory_fd = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except OSError as exc:
        # Deliberately not raised: the complete, fsynced file is already
        # published, so raising would report a successful download as failed.
        # No result is fabricated; only the rename's crash durability is lost.
        if exc.errno in _DIRECTORY_SYNC_UNSUPPORTED:
            log.debug("Directory fsync unavailable for %s", directory, exc_info=True)
        else:
            log.warning(
                "Directory fsync failed for %s (%s); the new cache entry is "
                "published but its rename may not survive a crash",
                directory, exc,
            )


class RDHClient:
    """Client for the Redistricting Data Hub download API.

    Parameters
    ----------
    username : str, optional
        RDH account email. Falls back to ``RDH_USERNAME`` env var.
    password : str, optional
        RDH account password. Falls back to ``RDH_PASSWORD`` env var.
    base_url : str, optional
        Override API endpoint (for testing).
    cache_dir : Path or str, optional
        Directory for caching downloaded files. Defaults to
        ``~/.cache/siege_utilities/rdh/``.
    """

    def __init__(
        self,
        username: Optional[str] = None,
        password: Optional[str] = None,
        base_url: str = RDH_BASE_URL,
        cache_dir: Optional[Union[str, Path]] = None,
    ):
        # Set the close-state sentinel FIRST so __del__/close() never
        # AttributeError on a partially-constructed instance when the
        # dependency guard below raises (#2295 geo lazy-load regression).
        self._closed = False
        if not HAS_REQUESTS:
            raise ImportError(
                "requests is required for RDH integration. "
                "Install with: pip install requests"
            )

        self.username = username or os.environ.get("RDH_USERNAME", "")
        self.password = password or os.environ.get("RDH_PASSWORD", "")
        self.base_url = base_url

        if cache_dir is None:
            self.cache_dir = Path.home() / ".cache" / "siege_utilities" / "rdh"
        else:
            self.cache_dir = Path(cache_dir)

        self._session = requests.Session()

    def close(self) -> None:
        """Close the underlying HTTP session."""
        # Defensive against a half-built instance (the dependency guard in
        # __init__ raised before _session/_closed were set): getattr fallbacks
        # make close()/__del__ a no-op rather than an AttributeError.
        if not getattr(self, "_closed", True):
            session = getattr(self, "_session", None)
            if session is not None:
                session.close()
            self._closed = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def __del__(self):
        self.close()

    # -- Authentication check -------------------------------------------------

    def credentials_present(self) -> bool:
        """Return True if a username and password are both set.

        This is a *presence* check only -- it does NOT contact RDH or verify
        that the credentials authenticate. A live check is impractical here:
        the RDH catalog endpoint is WAF-gated to allowlisted ingest hosts
        (#1115), so from other hosts an authenticated-style request returns
        the website HTML rather than the JSON API. Callers needing a true
        liveness check should call :meth:`list_datasets` and handle the
        ``ValueError`` it now raises on an API error envelope.
        """
        if not self.username or not self.password:
            log_warning("RDH credentials not set. Set RDH_USERNAME/RDH_PASSWORD or pass to constructor.")
            return False
        return True

    def validate_credentials(self) -> bool:
        """Backward-compatible alias for :meth:`credentials_present`.

        Retained for existing callers. The name is a misnomer kept for
        compatibility: it checks credential *presence*, not live
        authentication (see :meth:`credentials_present`). (#1115)
        """
        return self.credentials_present()

    def _is_rdh_host(self, url: str) -> bool:
        """Whether ``url`` targets the RDH host or one of its subdomains.

        Credentials -- whether appended as params or substituted into a
        catalog-provided download URL -- are only ever attached for a URL on
        this host, so they are never leaked to an unrelated URL a caller
        passes. (#1115, #1124)
        """
        host = urlparse(url).hostname
        base_host = urlparse(self.base_url).hostname
        return bool(host) and (
            host == base_host
            or host == "redistrictingdatahub.org"
            or host.endswith(".redistrictingdatahub.org")
        )

    def _auth_params(self, url: str) -> Dict[str, str]:
        """Return RDH auth query params for a request to the RDH host.

        RDH's WP API authenticates via ``username``/``password`` query
        parameters on every request (no login/cookie/nonce). Credentials are
        only attached for URLs on the RDH host, so they are never leaked to an
        unrelated download URL passed by a caller. Returns an empty dict when
        credentials are unset or the URL targets a different host. (#1115)

        Returns an empty dict too when the URL already carries a ``username``
        or ``password`` query parameter: a catalog download URL embeds literal
        ``YOURUSERNAME``/``YOURPASSWORD`` placeholders that
        ``_prepare_download_url`` substitutes in place, and appending a second
        pair here would send duplicate params and auth-fail. (#1124)
        """
        if not (self.username and self.password):
            return {}
        if not self._is_rdh_host(url):
            return {}
        existing = {key.lower() for key, _ in parse_qsl(urlparse(url).query)}
        if "username" in existing or "password" in existing:
            return {}
        return {"username": self.username, "password": self.password}

    def _prepare_download_url(self, url: str) -> str:
        """Normalise a catalog download URL before the authenticated GET.

        Two RDH quirks are corrected, both only for URLs on the RDH host so a
        caller-supplied foreign URL is never rewritten with real credentials:

        * **Placeholder substitution.** The catalog embeds literal
          ``username=YOURUSERNAME`` / ``password=YOURPASSWORD`` placeholders in
          the download URL. They are replaced with the real, percent-encoded
          credentials in place, so the GET carries exactly one credential pair
          (``_auth_params`` then appends nothing -- see its docstring). This
          matches the working consumer client, which substitutes rather than
          appends. (#1124)
        * **Path ``+`` -> ``%20``.** RDH returns ``+`` for spaces in the URL
          *path*, but ``+`` only denotes a space in the query string, so a GET
          of the raw path 404s. The path's ``+`` are normalised to ``%20``;
          the query string is left untouched. (#1124)
        """
        parsed = urlparse(url)
        if "+" in parsed.path:
            parsed = parsed._replace(path=parsed.path.replace("+", "%20"))
            url = urlunparse(parsed)
        has_placeholder = (
            "username=YOURUSERNAME" in url or "password=YOURPASSWORD" in url
        )
        if (
            has_placeholder
            and self.username
            and self.password
            and self._is_rdh_host(url)
        ):
            url = url.replace(
                "username=YOURUSERNAME",
                f"username={quote(str(self.username), safe='')}",
            ).replace(
                "password=YOURPASSWORD",
                f"password={quote(str(self.password), safe='')}",
            )
        return url

    # -- Listing datasets -----------------------------------------------------

    def list_datasets(
        self,
        states: Optional[List[str]] = None,
        format: Optional[Union[str, RDHDataFormat]] = None,
        year: Optional[str] = None,
        dataset_type: Optional[str] = None,
        geography: Optional[str] = None,
        official: Optional[bool] = None,
    ) -> List[RDHDataset]:
        """List available datasets with optional filters.

        Parameters
        ----------
        states : list of str, optional
            State abbreviations to filter (e.g. ``["VA", "MD"]``).
            Due to API limits, queries more than 4 states sequentially.
        format : str, optional
            ``"csv"`` or ``"shp"``.
        year : str, optional
            Four-digit year.
        dataset_type : str, optional
            Filter keyword in title.
        geography : str, optional
            Geographic level filter.
        official : bool, optional
            If True, only return official/enacted datasets.

        Returns
        -------
        list of RDHDataset
        """
        if not self.validate_credentials():
            raise ValueError("RDH credentials are invalid or missing")

        if format is not None:
            format = format.value if isinstance(format, RDHDataFormat) else format

        # Handle state batching (API returns max 1000 per request)
        if states and len(states) > 4:
            all_datasets = []
            for i in range(0, len(states), 4):
                batch = states[i:i + 4]
                all_datasets.extend(
                    self._fetch_datasets(batch, format, year, dataset_type, geography, official)
                )
            return all_datasets

        return self._fetch_datasets(states, format, year, dataset_type, geography, official)

    def _fetch_datasets(
        self,
        states: Optional[List[str]],
        format: Optional[str],
        year: Optional[str],
        dataset_type: Optional[str],
        geography: Optional[str],
        official: Optional[bool],
    ) -> List[RDHDataset]:
        """Perform a single API request to fetch dataset listings."""
        params: Dict[str, str] = dict(self._auth_params(self.base_url))
        if states:
            params["states"] = ",".join(states)
        if format:
            params["format"] = format
        if year:
            params["year"] = str(year)

        error = None
        try:
            resp = self._session.get(self.base_url, params=params, timeout=60)
            resp.raise_for_status()
        except requests.RequestException as e:
            error = ConnectionError(redact_url_secrets(f"RDH API request failed: {e}"))
        if error is not None:
            # Raising outside the handler avoids retaining the credential-bearing context.
            raise error from None

        raw_data = resp.json()
        # The RDH WP API returns error envelopes as HTTP 200 with a
        # {"code", "message", ...} body (e.g. rest_cannot_access / 401), so
        # raise_for_status() above does not catch them. Without this check the
        # envelope's "data" object is silently coerced into an empty dataset
        # list -- "0 datasets found" while an auth/API failure goes unreported
        # (the SU-1 "errors are not data" hazard). (#1115)
        if isinstance(raw_data, dict) and "code" in raw_data:
            msg = raw_data.get("message", raw_data.get("code", ""))
            if "0 states" in str(msg) or "unknown states" in str(msg):
                return []  # documented "no datasets for these states" case
            raise ValueError(redact_url_secrets(f"RDH API error: {msg}"))
        if not isinstance(raw_data, list):
            raw_data = raw_data.get("data", []) if isinstance(raw_data, dict) else []

        if len(raw_data) >= RDH_MAX_RESULTS:
            # This client does not page; a full response means the listing may be
            # silently truncated. (#1571)
            log_warning(
                f"RDH: listing returned {len(raw_data)} entries, the per-request "
                f"cap (RDH_MAX_RESULTS={RDH_MAX_RESULTS}); results may be truncated. "
                f"Narrow the query (states={states!r}, format={format!r}, year={year!r})."
            )

        datasets = []
        for entry in raw_data:
            ds = self._parse_dataset_entry(entry)
            if ds is None:
                continue

            # Apply client-side filters
            if dataset_type and dataset_type.lower() not in ds.title.lower():
                continue
            if geography and geography.lower() not in ds.title.lower():
                continue
            if official is not None and ds.official != official:
                continue

            datasets.append(ds)

        log_info(f"RDH: {len(datasets)} datasets found")
        return datasets

    def _parse_dataset_entry(self, entry: Dict[str, Any]) -> Optional[RDHDataset]:
        """Parse a raw API entry into an RDHDataset."""
        if not isinstance(entry, dict):
            return None

        title = entry.get("title", entry.get("name", ""))
        # The live RDH catalog returns the download link under the capitalised
        # key ``URL`` (as the working consumer client reads it); the lowercase
        # variants are kept for mocks and older shapes. Missing it entirely
        # drops the dataset, so the capital key must be in the lookup. (#1124)
        url = entry.get("url") or entry.get("URL") or entry.get(
            "download_url") or entry.get("link", "")

        if not url:
            return None

        # Infer format from URL
        fmt = ""
        url_lower = url.lower()
        if url_lower.endswith(".csv") or "_csv" in url_lower:
            fmt = "csv"
        elif url_lower.endswith(".zip"):
            # Shapefiles come as ZIP
            fmt = "shp" if "shp" in url_lower or "shape" in url_lower else "zip"

        # Infer state from entry or title
        state = entry.get("state", "")
        if not state:
            for abbr in US_STATES:
                if f"_{abbr}_" in title or f" {abbr} " in title or title.startswith(f"{abbr}_"):
                    state = abbr
                    break

        return RDHDataset(
            title=title,
            url=url,
            state=state,
            format=entry.get("format", fmt),
            year=str(entry.get("year", "")),
            geography=entry.get("geography", ""),
            dataset_type=entry.get("type", ""),
            official=bool(entry.get("official", False)),
            file_size=str(entry.get("file_size", "")),
            raw=entry,
        )

    # -- Downloading ----------------------------------------------------------

    def download_dataset(
        self,
        dataset: Union[RDHDataset, str],
        output_dir: Optional[Union[str, Path]] = None,
        use_cache: bool = True,
    ) -> Path:
        """Download a dataset file and publish it to the cache atomically.

        New downloads must match Content-Length when the server supplies it.
        For a content-encoded response, the bytes received on the wire are
        compared, since the stored bytes may be decoded. The file is fsynced
        before it is published, and on POSIX the directory after. Failed
        downloads remove their temporary file and preserve any existing cache
        entry. Existing cache entries are reused without a network or size
        check.

        Parameters
        ----------
        dataset : RDHDataset or str
            Dataset object or direct download URL.
        output_dir : Path, optional
            Where to save. Defaults to cache_dir.
        use_cache : bool
            If True, skip download if file already exists.

        Returns
        -------
        Path to the downloaded file (or extracted directory for ZIPs).

        Raises
        ------
        requests.RequestException
            The request fails, Content-Length is malformed, the received size
            differs from it, or an encoded response's received size cannot be
            determined.
        OSError
            Writing, syncing or publishing the cache file fails.
        """
        if isinstance(dataset, str):
            url = dataset
        else:
            url = dataset.url

        # Substitute catalog credential placeholders and fix path encoding
        # before deriving the filename or issuing the GET, so the on-disk name
        # excludes the query string and the request carries one credential
        # pair. (#1124)
        url = self._prepare_download_url(url)
        filename = _filename_from_url(url)

        if output_dir is None:
            output_dir = self.cache_dir
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)

        dest = output_dir / filename

        if use_cache and dest.exists():
            log_info(redact_url_secrets(f"RDH: Using cached {filename}"))
            # Same return kind as a first download: the extracted directory
            # for a ZIP, not the archive itself. (#1571)
            if dest.suffix.lower() == ".zip":
                return self._extract_zip(dest, output_dir)
            return dest

        log_info(redact_url_secrets(f"RDH: Downloading {filename}..."))
        error = None
        temporary_path = None
        try:
            # Set the path first so the finally clause also covers a failure
            # between creating the file and opening it for writing.
            temporary_path = dest.with_name(f"{dest.name}.{secrets.token_hex(16)}.part")
            with _create_new_file(temporary_path) as output:
                with contextlib.closing(self._session.get(
                    url, params=self._auth_params(url), timeout=300, stream=True,
                    # Compare the stored bytes to the unencoded response length.
                    headers={"Accept-Encoding": "identity"},
                )) as resp:
                    resp.raise_for_status()
                    expected_size = (
                        _parse_content_length(resp.headers["Content-Length"])
                        if "Content-Length" in resp.headers else None
                    )
                    written_size = 0
                    for chunk in resp.iter_content(chunk_size=8192):
                        written_size += output.write(chunk)
                    if expected_size is not None:
                        received_size = _received_wire_size(resp, written_size)
                        if received_size != expected_size:
                            raise requests.RequestException(
                                f"Content-Length mismatch: expected {expected_size} "
                                f"bytes, received {received_size}"
                            )
                _keep_existing_mode(dest, temporary_path)
                # Make the bytes and mode durable before the rename publishes
                # them, so a crash cannot expose an empty or short entry where
                # fsync reaches stable storage (on macOS, os.fsync does not
                # flush the drive cache; that needs F_FULLFSYNC).
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary_path, dest)
            # Persist the rename too, so a refresh (use_cache=False) that
            # returned cannot revert to the entry it replaced after a crash.
            _sync_directory(dest.parent)
        except requests.RequestException as e:
            message = redact_url_secrets(f"RDH download failed: {e}")
            log_error(message)
            error = type(e)(message)
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
        if error is not None:
            # A fresh exception drops request/response URLs and suppressed context.
            raise error from None

        log_info(redact_url_secrets(f"RDH: Saved {filename} ({dest.stat().st_size:,} bytes)"))

        # Auto-extract ZIP files
        if dest.suffix.lower() == ".zip":
            return self._extract_zip(dest, output_dir)

        return dest

    # Completion marker written inside a published extraction directory. It
    # records the source archive's size+mtime so a cache hit can tell a
    # complete extraction of THIS archive from a stale or interrupted one.
    _EXTRACT_MARKER = ".rdh_extracted.json"

    @staticmethod
    def _archive_fingerprint(zip_path: Path) -> Dict[str, int]:
        info = zip_path.stat()
        return {"size": info.st_size, "mtime_ns": info.st_mtime_ns}

    def _extract_zip(self, zip_path: Path, output_dir: Path) -> Path:
        """Extract a ZIP archive atomically and return the extraction directory.

        Extraction is not done in place (#1925): an interrupted ``extractall``
        used to leave a partial directory that the next call treated as
        complete, and every call -- including cache hits -- rewrote every
        member in place, which a concurrent reader could observe mid-write.

        Instead: if a completion marker records a complete extraction of this
        exact archive, return it without touching the directory. Otherwise
        extract into a fresh sibling temp directory, write the marker, and
        publish it with ``os.replace`` (moving any previous directory aside
        first), so the final directory only ever holds a complete extraction.
        """
        extract_dir = output_dir / zip_path.stem
        fingerprint = self._archive_fingerprint(zip_path)

        # Cache hit: a complete extraction of this archive already exists.
        marker = extract_dir / self._EXTRACT_MARKER
        if marker.is_file():
            try:
                recorded = json.loads(marker.read_text())
            except (ValueError, OSError):
                recorded = None
            if recorded == fingerprint:
                return extract_dir

        # A fresh sibling temp directory in output_dir (same filesystem, so the
        # os.replace below is atomic). tempfile.mkdtemp creates it uniquely with
        # 0700 perms; the ``.part`` suffix marks it as a transient staging dir.
        tmp_dir = Path(tempfile.mkdtemp(
            dir=output_dir, prefix=f"{zip_path.stem}.", suffix=".part"
        ))
        old_dir = output_dir / f"{zip_path.stem}.{secrets.token_hex(8)}.old"
        try:
            with zipfile.ZipFile(zip_path, "r") as zf:
                _safe_extractall(zf, tmp_dir)
            # Write the completion marker INSIDE the temp dir, so it is published
            # atomically with the extracted members (via the os.replace below) --
            # never torn at the final path. The literal name must equal
            # self._EXTRACT_MARKER (the atomic-write guard only recognises a
            # tempfile.mkdtemp dir joined with a string literal as a safe write).
            (tmp_dir / ".rdh_extracted.json").write_text(json.dumps(fingerprint))
            # Publish. Move any existing (stale) directory aside first with an
            # atomic rename, so the final path always points at a complete
            # extraction, then swap the new one in. If the swap fails, restore
            # the previous directory rather than leaving the final path empty.
            if extract_dir.exists():
                os.replace(extract_dir, old_dir)
            try:
                os.replace(tmp_dir, extract_dir)
            except BaseException:
                if old_dir.exists() and not extract_dir.exists():
                    os.replace(old_dir, extract_dir)
                raise
            _sync_directory(output_dir)
            shutil.rmtree(old_dir, ignore_errors=True)
        except BaseException:
            # An interrupted extraction leaves the final directory untouched
            # (absent, or the previous complete extraction); clean the temps.
            shutil.rmtree(tmp_dir, ignore_errors=True)
            shutil.rmtree(old_dir, ignore_errors=True)
            raise

        log_info(redact_url_secrets(f"RDH: Extracted to {extract_dir}"))
        return extract_dir

    # -- Loading into DataFrames ----------------------------------------------

    def load_csv(
        self,
        dataset: Union[RDHDataset, str, Path],
        **kwargs,
    ) -> "pd.DataFrame":
        """Download (if needed) and load a CSV dataset into a DataFrame.

        Parameters
        ----------
        dataset : RDHDataset, str, or Path
            Dataset to load. A directory must contain exactly one ``.csv``.
        **kwargs
            Passed to ``pd.read_csv()``. Unless ``dtype`` is given, GEOID-like
            columns (``GEOID*``, ``*FP``, ``*CE``, ``*NS``) are read as ``str``
            so leading zeros survive.

        Raises
        ------
        FileNotFoundError
            The directory contains no CSV.
        ValueError
            The directory contains more than one CSV, so the choice would be
            arbitrary.
        """
        if not HAS_PANDAS:
            raise ImportError("pandas is required to load CSV data")

        if isinstance(dataset, Path) and dataset.exists():
            path = dataset
        elif isinstance(dataset, (RDHDataset, str)):
            path = self.download_dataset(dataset)
        else:
            path = Path(dataset)

        if path.is_dir():
            path = _single_member(path, "*.csv", "CSV")

        if "dtype" not in kwargs:
            header_kwargs = {
                k: v for k, v in kwargs.items()
                if k in ("sep", "delimiter", "encoding", "header", "skiprows", "compression")
            }
            header = pd.read_csv(path, nrows=0, **header_kwargs).columns
            geoid_cols = {
                c: str for c in header
                if isinstance(c, str) and _GEOID_LIKE_COLUMN.match(c.upper())
            }
            if geoid_cols:
                kwargs["dtype"] = geoid_cols

        return pd.read_csv(path, **kwargs)

    def load_shapefile(
        self,
        dataset: Union[RDHDataset, str, Path],
        **kwargs,
    ) -> "gpd.GeoDataFrame":
        """Download (if needed) and load a shapefile into a GeoDataFrame.

        Parameters
        ----------
        dataset : RDHDataset, str, or Path
            Dataset to load. A directory must contain exactly one ``.shp``
            (searched recursively).
        **kwargs
            Passed to ``gpd.read_file()``.

        Raises
        ------
        FileNotFoundError
            The directory contains no shapefile.
        ValueError
            The directory contains more than one shapefile, so the choice
            would be arbitrary.
        """
        if not HAS_GEOPANDAS:
            raise ImportError(
                "geopandas is required to load shapefiles. "
                "Install with: pip install 'siege-utilities[geo]'"
            )

        if isinstance(dataset, Path) and dataset.exists():
            path = dataset
        elif isinstance(dataset, (RDHDataset, str)):
            path = self.download_dataset(dataset)
        else:
            path = Path(dataset)

        if path.is_dir():
            path = _single_member(path, "**/*.shp", ".shp")

        return gpd.read_file(path, **kwargs)

    # -- Convenience functions ------------------------------------------------

    def list_enacted_plans(
        self,
        state: str,
        chamber: str = "congress",
        year: Optional[str] = None,
        format: str = "shp",
    ) -> List[RDHDataset]:
        """List every enacted redistricting plan for a state and chamber.

        This is the listing path: it returns all matches and never raises on
        multiplicity. A state with plans from more than one redistricting
        cycle returns one entry per cycle. Use :meth:`get_enacted_plan` when
        exactly one plan is required (#1912).

        Chamber keywords match whole tokens. Titles are normalised first
        (see :func:`_normalize_chamber_text`), so glued forms such as
        ``cd118``, ``sldu2021`` and ``StateSenate`` resolve to the right
        chamber, while a federal ``US House`` title is excluded from
        ``state_house``. SLDU identifies the upper chamber (state senate) and
        SLDL the lower chamber (state house).

        Parameters
        ----------
        state : str
            Two-letter state abbreviation.
        chamber : str
            ``"congress"``, ``"state_senate"``, or ``"state_house"``.
        year : str, optional
            Filter by year.
        format : str, default "shp"
            Dataset format filter. Only ``"shp"`` is loadable via
            :meth:`load_shapefile`; other formats are returned as metadata
            only.

        Returns
        -------
        List[RDHDataset]
            Every enacted plan matching the chamber (possibly empty).
        """
        datasets = self.list_datasets(
            states=[state],
            format=format,
            year=year,
        )
        return _match_enacted_plans(datasets, chamber)

    def get_enacted_plan(
        self,
        state: str,
        chamber: str = "congress",
        year: Optional[str] = None,
        format: str = "shp",
    ) -> Optional[RDHDataset]:
        """Return the single enacted plan for a state and chamber.

        The single-selection counterpart to :meth:`list_enacted_plans`. It
        applies the uniqueness guard: ``None`` when nothing matches, the one
        dataset when exactly one matches, and :class:`ValueError` when more
        than one matches. This prevents :func:`fetch_enacted_plan` and
        ``RDHProvider.get_boundary`` from loading an arbitrary plan when a
        state has plans from more than one redistricting cycle (#1912).

        Parameters
        ----------
        state : str
            Two-letter state abbreviation.
        chamber : str
            ``"congress"``, ``"state_senate"``, or ``"state_house"``.
        year : str, optional
            Filter by year.
        format : str, default "shp"
            Dataset format filter. Only ``"shp"`` is loadable via
            :meth:`load_shapefile`.

        Returns
        -------
        Optional[RDHDataset]
            The single matching dataset, or ``None`` if none match.

        Raises
        ------
        ValueError
            More than one dataset matches. Narrow the year filter or use
            :meth:`list_enacted_plans` / :meth:`list_datasets` to choose a
            dataset for loading directly.
        """
        matches = self.list_enacted_plans(
            state, chamber=chamber, year=year, format=format,
        )
        descriptor = f"enacted {chamber} plan for {state}" + (
            f" year={year}" if year else ""
        )
        return _require_unique_plan(matches, descriptor)

    def get_enacted_plans(
        self,
        state: str,
        chamber: str = "congress",
        year: Optional[str] = None,
        format: str = "shp",
    ) -> List[RDHDataset]:
        """Deprecated alias for :meth:`list_enacted_plans` (#1912).

        Before #1912 this name raised on more than one match, mixing a
        listing name with single-selection semantics. It now forwards to
        :meth:`list_enacted_plans` (returns every match, never raises on
        multiplicity). Use :meth:`list_enacted_plans` to list, or
        :meth:`get_enacted_plan` to select the single plan.

        .. deprecated::
            Use :meth:`list_enacted_plans` or :meth:`get_enacted_plan`.
        """
        warnings.warn(
            "RDHClient.get_enacted_plans is deprecated; use list_enacted_plans "
            "to list every match or get_enacted_plan to select the single plan.",
            DeprecationWarning,
            stacklevel=2,
        )
        return self.list_enacted_plans(
            state, chamber=chamber, year=year, format=format,
        )

    def get_precinct_data(
        self,
        state: str,
        year: Optional[str] = None,
        format: str = "shp",
    ) -> List[RDHDataset]:
        """Find precinct-level datasets for a state."""
        datasets = self.list_datasets(
            states=[state],
            format=format,
            year=year,
        )
        return [
            ds for ds in datasets
            if "precinct" in ds.title.lower() or "vtd" in ds.title.lower()
        ]

    def get_cvap_data(
        self,
        state: str,
        year: Optional[str] = None,
    ) -> List[RDHDataset]:
        """Find CVAP (Citizen Voting Age Population) datasets."""
        datasets = self.list_datasets(
            states=[state],
            format="csv",
            year=year,
        )
        return [ds for ds in datasets if "cvap" in ds.title.lower()]

    def get_pl94171_data(
        self,
        state: str,
        year: Optional[str] = None,
    ) -> List[RDHDataset]:
        """Find PL 94-171 redistricting data datasets."""
        datasets = self.list_datasets(
            states=[state],
            year=year,
        )
        return [
            ds for ds in datasets
            if ("pl" in ds.title.lower() and "94" in ds.title.lower())
            or ("redistricting" in ds.title.lower() and "data" in ds.title.lower())
        ]

    # -- Cross-tabulation integration -----------------------------------------

    @staticmethod
    def to_crosstab_input(
        df: "pd.DataFrame",
        geography_col: str = "GEOID",
        variable_cols: Optional[List[str]] = None,
    ) -> "pd.DataFrame":
        """Reshape an RDH DataFrame into long format for cross-tabulation.

        Returns a DataFrame with columns ``[geography, variable, value]`` suitable
        for use with :func:`siege_utilities.data.cross_tabulation.contingency_table`.

        Parameters
        ----------
        df : DataFrame
            Wide-format data (one row per geography, numeric columns as variables).
        geography_col : str
            Column identifying the geographic unit.
        variable_cols : list of str, optional
            Columns to melt. If ``None``, all numeric columns except the geography
            column are used.

        Returns
        -------
        DataFrame with columns ``geography``, ``variable``, ``value``.
        """
        if not HAS_PANDAS:
            raise ImportError("pandas is required")

        if variable_cols is None:
            variable_cols = [
                c for c in df.columns
                if c != geography_col and df[c].dtype.kind in ("i", "f")
            ]

        melted = df[[geography_col] + variable_cols].melt(
            id_vars=[geography_col],
            var_name="variable",
            value_name="value",
        )
        melted = melted.rename(columns={geography_col: "geography"})
        return melted


# ---------------------------------------------------------------------------
# Compactness scoring
# ---------------------------------------------------------------------------

_EQUAL_AREA_CRS = "ESRI:54009"


def _antimeridian_safe_centre(geographic_geom):
    """Return the (lon, lat) centroid of a lon/lat geometry, robust to the
    antimeridian.

    A planar centroid of a ring in EPSG:4326 lands near longitude 0 when the
    shape straddles +/-180 (e.g. parts at 179 and -179 average to ~0), which
    would place the local AEQD projection on the opposite side of the globe and
    corrupt every shape-based compactness metric (#1954). A geometry spanning
    more than 180 degrees of longitude can only do so by crossing the
    antimeridian (no real district covers over half the globe), so in that case
    unwrap negative longitudes by +360 before taking the centroid, then
    normalise the result back to [-180, 180]. Ordinary districts keep the plain
    centroid, so their centre -- and their scores -- are unchanged.
    """
    import numpy as np
    from shapely.ops import transform

    minx, _, maxx, _ = geographic_geom.bounds
    if maxx - minx <= 180.0:
        centre = geographic_geom.centroid
        return centre.x, centre.y

    def _unwrap(x, y, z=None):
        x = np.asarray(x, dtype=float)
        x = np.where(x < 0.0, x + 360.0, x)
        return (x, y) if z is None else (x, y, z)

    centre = transform(_unwrap, geographic_geom).centroid
    lon = ((centre.x + 180.0) % 360.0) - 180.0
    return lon, centre.y


def _reproject_geometry(geom, source_crs, target_crs=None):
    """Project to a centroid-centred local AEQD unless a target CRS is given.

    Geometries without CRS metadata are treated as already planar. Empty and
    missing geometries pass through for the metric functions' NaN handling.
    """
    if source_crs is None or geom is None or geom.is_empty:
        return geom

    from pyproj import Transformer
    from shapely.ops import transform

    if target_crs is None:
        from pyproj import CRS

        to_geographic = Transformer.from_crs(source_crs, "EPSG:4326", always_xy=True)
        if CRS.from_user_input(source_crs).is_projected:
            # Projected coordinates are continuous across the antimeridian.
            # Transforming the whole ring to longitude/latitude would wrap it
            # at +/-180 degrees and move a planar centroid of the wrapped ring
            # far from the shape, so take the centroid in the source CRS and
            # convert only that point.
            planar_centre = geom.centroid
            lon, lat = to_geographic.transform(planar_centre.x, planar_centre.y)
        else:
            # Geographic, geocentric and any other non-projected source: the
            # source XY is not a plane (geocentric XY drops the Z axis, which
            # carries the latitude), so convert the whole ring to
            # longitude/latitude and take an antimeridian-safe centroid there --
            # a wrapped planar centroid would sit near longitude 0 for a
            # district straddling +/-180 and project it on the wrong side (#1954).
            lon, lat = _antimeridian_safe_centre(transform(to_geographic.transform, geom))
        target_crs = (
            f"+proj=aeqd +lat_0={lat} +lon_0={lon} "
            "+datum=WGS84 +units=m"
        )

    transformer = Transformer.from_crs(source_crs, target_crs, always_xy=True)
    return transform(transformer.transform, geom)


def _is_geographic_crs(crs) -> bool:
    """Return True if crs is a geographic (lat/lon) coordinate system."""
    from pyproj import CRS

    parsed = CRS.from_user_input(crs)
    return parsed.is_geographic


def polsby_popper(geometry, source_crs=None) -> float:
    """Compute Polsby-Popper compactness score for a geometry.

    Score = (4 * pi * area) / perimeter^2
    Range: 0 (least compact) to 1 (circle).

    Parameters
    ----------
    geometry : shapely geometry
        Must use a shape-faithful local projection when source_crs is omitted.
    source_crs : optional
        If provided, geometry is reprojected to a centroid-centred local
        azimuthal equidistant (AEQD) CRS before calculation.
    """
    import math

    if geometry is None or geometry.is_empty:
        return float("nan")
    geometry = _reproject_geometry(geometry, source_crs)
    area = geometry.area
    perimeter = geometry.length
    if perimeter == 0:
        return float("nan")
    return (4.0 * math.pi * area) / (perimeter ** 2)


def reock(geometry, source_crs=None) -> float:
    """Compute Reock compactness score for a geometry.

    Score = area / area_of_minimum_bounding_circle
    Range: 0 (least compact) to 1 (circle).

    Parameters
    ----------
    geometry : shapely geometry
        Must use a shape-faithful local projection when source_crs is omitted.
    source_crs : optional
        If provided, geometry is reprojected to a centroid-centred local AEQD CRS.
    """
    import math
    from shapely import minimum_bounding_radius

    if geometry is None or geometry.is_empty:
        return float("nan")
    geometry = _reproject_geometry(geometry, source_crs)
    area = geometry.area
    radius = minimum_bounding_radius(geometry)
    circle_area = math.pi * radius**2
    if circle_area == 0:
        return float("nan")
    return area / circle_area


def convex_hull_ratio(geometry, source_crs=None) -> float:
    """Compute convex hull ratio for a geometry.

    Score = area / convex_hull_area
    Range: 0 to 1.

    Parameters
    ----------
    geometry : shapely geometry
        Must be in a projected (equal-area) CRS for meaningful results.
    source_crs : optional
        If provided and geographic, geometry is reprojected to equal-area.
    """
    if geometry is None or geometry.is_empty:
        return float("nan")
    if source_crs is not None and _is_geographic_crs(source_crs):
        geometry = _reproject_geometry(geometry, source_crs, _EQUAL_AREA_CRS)
    hull = geometry.convex_hull
    if hull.is_empty or hull.area == 0:
        return float("nan")
    return geometry.area / hull.area


def schwartzberg(geometry, source_crs=None) -> float:
    """Compute Schwartzberg compactness score.

    Score = 1 / (perimeter / circumference_of_equal_area_circle)
    Range: 0 to 1.

    Parameters
    ----------
    geometry : shapely geometry
        Must use a shape-faithful local projection when source_crs is omitted.
    source_crs : optional
        If provided, geometry is reprojected to a centroid-centred local AEQD CRS.
    """
    import math

    if geometry is None or geometry.is_empty:
        return float("nan")
    geometry = _reproject_geometry(geometry, source_crs)
    area = geometry.area
    perimeter = geometry.length
    if perimeter == 0 or area == 0:
        return float("nan")
    circle_circumference = 2.0 * math.pi * math.sqrt(area / math.pi)
    return circle_circumference / perimeter


def _compactness_scores(geometry, source_crs):
    """Share district projection and metric definitions across plan APIs."""
    local_geometry = _reproject_geometry(geometry, source_crs)
    return {
        "polsby_popper": polsby_popper(local_geometry),
        "reock": reock(local_geometry),
        "convex_hull_ratio": convex_hull_ratio(geometry, source_crs=source_crs),
        "schwartzberg": schwartzberg(local_geometry),
    }


def compute_compactness(
    gdf: "gpd.GeoDataFrame",
    district_id_col: str = "GEOID",
    geometry_col: str = "geometry",
) -> "pd.DataFrame":
    """Compute all compactness metrics for a GeoDataFrame of districts.

    With CRS metadata, each district is projected to its own centroid-centred
    local AEQD CRS for Polsby-Popper, Reock and Schwartzberg. Convex hull ratio
    uses an equal-area CRS for geographic input. Without CRS metadata,
    coordinates are treated as already planar.

    Parameters
    ----------
    gdf : GeoDataFrame
        Districts with geometry.
    district_id_col : str
        Column name for district identifiers.
    geometry_col : str
        Column name for geometry.

    Returns
    -------
    DataFrame with columns: district_id, polsby_popper, reock,
    convex_hull_ratio, schwartzberg.
    """
    if not HAS_PANDAS:
        raise ImportError("pandas is required")

    records = []
    for _, row in gdf.iterrows():
        geom = row[geometry_col]
        records.append({
            "district_id": row[district_id_col],
            **_compactness_scores(geom, gdf.crs),
        })

    return pd.DataFrame(records)


# ---------------------------------------------------------------------------
# Plan comparison
# ---------------------------------------------------------------------------

def compare_plans(
    plan_a: "gpd.GeoDataFrame",
    plan_b: "gpd.GeoDataFrame",
    population_col: str = "TOTPOP",
    district_id_col: str = "GEOID",
) -> Dict[str, Any]:
    """Compare two redistricting plans on key metrics.

    Parameters
    ----------
    plan_a, plan_b : GeoDataFrame
        District plans with population and geometry.
    population_col : str
        Column with total population.
    district_id_col : str
        Column with district identifier.

    Returns
    -------
    dict with comparison metrics. Each plan includes ``compactness_mean_pp``,
    ``compactness_mean_reock`` and ``compactness_mean_schwartzberg``, rounded
    to four decimals, using the same per-district projections as
    :func:`compute_compactness`. ``compactness_delta`` compares mean
    Polsby-Popper scores.
    """
    if not HAS_PANDAS:
        raise ImportError("pandas is required")

    def _plan_stats(gdf, label):
        if gdf.empty:
            raise ValueError(f"Cannot compute plan stats: '{label}' has no districts")
        pops = gdf[population_col]
        num_districts = int(gdf[district_id_col].nunique()) if district_id_col in gdf.columns else len(gdf)
        ideal = pops.sum() / num_districts
        if ideal == 0:
            raise ValueError(
                f"Cannot compute plan stats: '{label}' has zero total population"
            )
        scores = pd.DataFrame([
            _compactness_scores(geom, gdf.crs) for geom in gdf.geometry
        ])
        return {
            "label": label,
            "num_districts": num_districts,
            "total_population": int(pops.sum()),
            "ideal_population": round(ideal, 1),
            "max_deviation": round((pops.max() - ideal) / ideal * 100, 2),
            "min_deviation": round((pops.min() - ideal) / ideal * 100, 2),
            "range_pct": round((pops.max() - pops.min()) / ideal * 100, 2),
            "std_dev": round(pops.std(), 1),
            "compactness_mean_pp": round(scores["polsby_popper"].mean(), 4),
            "compactness_mean_reock": round(scores["reock"].mean(), 4),
            "compactness_mean_schwartzberg": round(
                scores["schwartzberg"].mean(), 4
            ),
        }

    stats_a = _plan_stats(plan_a, "Plan A")
    stats_b = _plan_stats(plan_b, "Plan B")

    return {
        "plan_a": stats_a,
        "plan_b": stats_b,
        "population_difference": abs(stats_a["total_population"] - stats_b["total_population"]),
        "district_count_match": stats_a["num_districts"] == stats_b["num_districts"],
        "compactness_delta": round(
            stats_a["compactness_mean_pp"] - stats_b["compactness_mean_pp"], 4
        ),
    }


# ---------------------------------------------------------------------------
# Demographic overlay
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# High-level fetch functions (list → download → load in one call)
# ---------------------------------------------------------------------------

def fetch_enacted_plan(
    state: str,
    chamber: str = "congress",
    year: Optional[str] = None,
    client: Optional["RDHClient"] = None,
) -> "gpd.GeoDataFrame":
    """Fetch enacted district plan as GeoDataFrame with boundaries + attributes.

    Parameters
    ----------
    state : str
        Two-letter state abbreviation.
    chamber : str
        ``"congress"``, ``"state_senate"``, or ``"state_house"``.
    year : str, optional
        Filter by year.
    client : RDHClient, optional
        Existing client instance.  Created from env vars if omitted.

    Returns
    -------
    GeoDataFrame with district boundaries and attributes.

    Raises
    ------
    FileNotFoundError
        If no matching enacted plan dataset is found.
    ValueError
        If multiple enacted plan datasets match. Narrow the year filter or
        use :meth:`RDHClient.list_datasets` and load the chosen dataset directly.
    """
    if not HAS_GEOPANDAS:
        raise ImportError(
            "geopandas is required. Install with: pip install 'siege-utilities[geo]'"
        )
    c = client or RDHClient()
    # Single-selection path: get_enacted_plan raises ValueError on ambiguity.
    dataset = c.get_enacted_plan(state, chamber=chamber, year=year)
    if dataset is None:
        raise FileNotFoundError(
            f"No enacted {chamber} plan found for {state}"
            + (f" year={year}" if year else "")
        )
    return c.load_shapefile(dataset)


def fetch_precinct_results(
    state: str,
    year: Optional[str] = None,
    client: Optional["RDHClient"] = None,
) -> "gpd.GeoDataFrame":
    """Fetch precinct boundaries with election results as GeoDataFrame.

    Parameters
    ----------
    state : str
        Two-letter state abbreviation.
    year : str, optional
        Election year filter.
    client : RDHClient, optional
        Existing client instance.

    Returns
    -------
    GeoDataFrame with precinct boundaries and vote columns.

    Raises
    ------
    FileNotFoundError
        If no matching precinct dataset is found.
    ValueError
        If more than one precinct dataset matches. Precinct selection applies
        the same ambiguity guard as the enacted-plan selectors (#1912): narrow
        the year filter or use :meth:`RDHClient.get_precinct_data` /
        :meth:`RDHClient.list_datasets` and load the chosen dataset directly.
    """
    if not HAS_GEOPANDAS:
        raise ImportError(
            "geopandas is required. Install with: pip install 'siege-utilities[geo]'"
        )
    c = client or RDHClient()
    descriptor = f"precinct dataset for {state}" + (f" year={year}" if year else "")
    dataset = _require_unique_plan(
        c.get_precinct_data(state, year=year, format="shp"), descriptor,
    )
    if dataset is None:
        raise FileNotFoundError(
            f"No precinct data found for {state}"
            + (f" year={year}" if year else "")
        )
    return c.load_shapefile(dataset)


def fetch_cvap(
    state: str,
    year: Optional[str] = None,
    geography: str = "tract",
    client: Optional["RDHClient"] = None,
) -> "pd.DataFrame":
    """Fetch CVAP (Citizen Voting Age Population) data as DataFrame.

    Parameters
    ----------
    state : str
        Two-letter state abbreviation.
    year : str, optional
        Data year filter.
    geography : str
        Geographic level (e.g. ``"tract"``, ``"block_group"``). Only datasets
        at exactly this level are eligible; ``None`` or ``""`` disables the
        filter.
    client : RDHClient, optional
        Existing client instance.

    Returns
    -------
    DataFrame with CVAP estimates.

    Raises
    ------
    FileNotFoundError
        No CVAP dataset exists, or none at the requested geography (the
        message lists the available titles).
    """
    if not HAS_PANDAS:
        raise ImportError("pandas is required to load CVAP data")
    c = client or RDHClient()
    datasets = _select_by_geography(
        c.get_cvap_data(state, year=year), geography, "CVAP", state, year,
    )
    return c.load_csv(datasets[0])


def fetch_pl94171(
    state: str,
    year: Optional[str] = None,
    geography: str = "block",
    client: Optional["RDHClient"] = None,
) -> "pd.DataFrame":
    """Fetch PL 94-171 redistricting population data as DataFrame.

    Parameters
    ----------
    state : str
        Two-letter state abbreviation.
    year : str, optional
        Decennial year filter.
    geography : str
        Geographic level (e.g. ``"block"``, ``"tract"``). Only datasets at
        exactly this level are eligible (``"block"`` never matches
        "Block Group"); ``None`` or ``""`` disables the filter.
    client : RDHClient, optional
        Existing client instance.

    Returns
    -------
    DataFrame with PL 94-171 population data.

    Raises
    ------
    FileNotFoundError
        No PL 94-171 dataset exists, or none at the requested geography (the
        message lists the available titles).
    """
    if not HAS_PANDAS:
        raise ImportError("pandas is required to load PL 94-171 data")
    c = client or RDHClient()
    datasets = _select_by_geography(
        c.get_pl94171_data(state, year=year), geography, "PL 94-171", state, year,
    )
    return c.load_csv(datasets[0])


def fetch_demographic_summary(
    state: str,
    year: Optional[str] = None,
    client: Optional["RDHClient"] = None,
) -> "pd.DataFrame":
    """Fetch ACS 5-year demographic summary by district.

    Parameters
    ----------
    state : str
        Two-letter state abbreviation.
    year : str, optional
        ACS year filter.
    client : RDHClient, optional
        Existing client instance.

    Returns
    -------
    DataFrame with ACS demographic columns.
    """
    if not HAS_PANDAS:
        raise ImportError("pandas is required to load demographic data")
    c = client or RDHClient()
    datasets = c.list_datasets(
        states=[state],
        format="csv",
        year=year,
        dataset_type="acs",
    )
    if not datasets:
        raise FileNotFoundError(
            f"No ACS demographic data found for {state}"
            + (f" year={year}" if year else "")
        )
    return c.load_csv(datasets[0])


class _DistrictsWithoutUnitsWarning(UserWarning):
    """``demographic_profile`` warning naming districts that received no unit.

    A ``UserWarning`` for callers; the RDH loader recognises this category so it
    can report those districts through its own skip accounting instead.
    """


def _python_scalar(value):
    """Return a plain Python scalar for a column total of any pandas dtype.

    A NumPy-backed sum has ``.item()``; object and Arrow-backed sums already
    return Python scalars, which have no ``.item()``.

    NumPy ``datetime64``/``timedelta64`` scalars are kept as the pandas scalar
    the result's district column holds (``Timestamp``/``Timedelta``) rather than
    passed through ``.item()``: at nanosecond resolution ``.item()`` collapses
    them to a bare integer count of nanoseconds, which no longer equals the
    value in the result's district column (#1953).
    """
    import numpy as np  # numpy is always installed alongside pandas

    if isinstance(value, np.datetime64):
        return pd.Timestamp(value)
    if isinstance(value, np.timedelta64):
        return pd.Timedelta(value)
    return value.item() if hasattr(value, "item") else value


def demographic_profile(
    plan_gdf: "gpd.GeoDataFrame",
    census_gdf: "gpd.GeoDataFrame",
    district_id_col: str = "GEOID",
    population_cols: Optional[List[str]] = None,
) -> "pd.DataFrame":
    """Overlay Census ACS data onto a redistricting plan.

    Assigns each Census block/tract wholly to the district containing its
    representative (interior) point, then aggregates demographics per district.
    A point on a shared district edge goes to the first matching district with
    a non-null ID in ``plan_gdf`` row order, so each unit is counted exactly
    once. Plan rows without a district ID are ignored. Units whose interior
    point intersects no district with a non-null ID are excluded, and a
    ``UserWarning`` (also logged) reports how many were excluded and their
    summed population per column. Every district in ``plan_gdf`` appears in
    the result, with zeros where no unit is assigned. Districts that receive
    no unit are named in a ``UserWarning`` (also logged) and listed, in plan
    order, in ``result.attrs["districts_without_units"]`` (empty when every
    district receives a unit), so their zeros can be told apart from real
    zero totals. ``DataFrame.attrs`` may be dropped by later pandas
    operations, so read it from the returned frame directly. Rows follow the
    first-occurrence order of district IDs in ``plan_gdf``; v4.0.0 returned
    them sorted by district ID.

    Parameters
    ----------
    plan_gdf : GeoDataFrame
        District plan with geometries.
    census_gdf : GeoDataFrame
        Census data with geometries and demographic columns.
    district_id_col : str
        Column in plan_gdf identifying districts.
    population_cols : list of str, optional
        Demographic columns to aggregate. Defaults to common ACS fields.

    Returns
    -------
    DataFrame with one row per district in ``plan_gdf`` and summed
    demographic columns, with ``attrs["districts_without_units"]`` set.
    """
    if not HAS_GEOPANDAS:
        raise ImportError("geopandas is required for spatial overlay")

    if population_cols is None:
        # Common ACS fields
        population_cols = [
            c for c in census_gdf.columns
            if c.upper().startswith(("B01", "B02", "B03", "B19", "TOTPOP", "VAP"))
            and census_gdf[c].dtype in ("int64", "float64", "int32", "float32")
        ]

    if not population_cols:
        raise ValueError(
            "No population columns found for demographic overlay. "
            "Expected columns starting with B01, B02, B03, B19, TOTPOP, or VAP "
            f"with numeric dtype. Available columns: {list(census_gdf.columns)}"
        )

    # Ensure same CRS
    if plan_gdf.crs != census_gdf.crs:
        census_gdf = census_gdf.to_crs(plan_gdf.crs)

    # Assign each unit to exactly one district via its interior point. A point
    # on a shared district edge intersects both districts, so keep the first
    # matching plan row: the unit is neither dropped nor counted twice.
    census_points = gpd.GeoDataFrame(
        census_gdf[population_cols].copy(),
        geometry=census_gdf.representative_point(),
        crs=census_gdf.crs,
    )
    census_points["_unit_row"] = range(len(census_points))
    # Rows without a district ID cannot receive population (groupby drops a
    # null key), so they must not win the first-match tie-break either.
    plan_keys = plan_gdf.loc[
        plan_gdf[district_id_col].notna(), [district_id_col, "geometry"]
    ].copy()
    plan_keys["_plan_row"] = range(len(plan_keys))
    joined = gpd.sjoin(census_points, plan_keys, predicate="intersects")
    joined = joined.sort_values(["_unit_row", "_plan_row"]).drop_duplicates(
        "_unit_row", keep="first"
    )

    unmatched = ~census_points["_unit_row"].isin(joined["_unit_row"])
    if unmatched.any():
        excluded = {
            col: _python_scalar(census_points.loc[unmatched, col].sum())
            for col in population_cols
        }
        message = (
            f"demographic_profile: {int(unmatched.sum())} census unit(s) have "
            f"interior points that intersect no district with a non-null ID and are excluded; "
            f"excluded totals: {excluded}"
        )
        log.warning(message)
        warnings.warn(message, UserWarning, stacklevel=2)

    # Every plan district appears, with zeros where no unit is assigned.
    districts = pd.unique(plan_gdf[district_id_col].dropna())
    # observed=True: with a categorical ID, the default would add every category
    # with a zero total, hiding the districts that received no unit.
    sums = joined.groupby(district_id_col, observed=True)[population_cols].sum()
    # Plain Python values: attrs is serialized as JSON (e.g. by to_parquet), and
    # integer IDs would otherwise be NumPy scalars.
    without_units = [
        _python_scalar(district) for district in districts if district not in sums.index
    ]
    if without_units:
        named = ", ".join(str(district) for district in without_units[:5])
        more = f" (and {len(without_units) - 5} more)" if len(without_units) > 5 else ""
        message = (
            f"demographic_profile: {len(without_units)} district(s) received no census "
            f"unit and are reported with zero totals: {named}{more}"
        )
        log.warning(message)
        warnings.warn(message, _DistrictsWithoutUnitsWarning, stacklevel=2)
    result = sums.reindex(districts, fill_value=0)
    result.index.name = district_id_col
    result = result.reset_index()
    result.attrs["districts_without_units"] = list(without_units)
    return result


# ---------------------------------------------------------------------------
# Module exports
# ---------------------------------------------------------------------------

__all__ = [
    "RDH_BASE_URL",
    "RDH_MAX_RESULTS",
    "RDH_SITE_URL",
    "US_STATES",
    "CompactnessScores",
    "RDHClient",
    "RDHDataFormat",
    "RDHDataset",
    "RDHDatasetType",
    "compare_plans",
    "compute_compactness",
    "convex_hull_ratio",
    "demographic_profile",
    "fetch_cvap",
    "fetch_demographic_summary",
    "fetch_enacted_plan",
    "fetch_pl94171",
    "fetch_precinct_results",
    "polsby_popper",
    "reock",
    "schwartzberg",
]
