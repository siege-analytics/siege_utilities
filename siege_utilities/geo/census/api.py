"""
HTTP transport, caching, and response processing for Census API queries.

Handles all I/O: network requests, file/Django caching, rate limiting,
retry logic, and DataFrame post-processing.
"""

import hashlib
import logging
import os
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Union, Any
from urllib.parse import quote, quote_plus, urlsplit

import pandas as pd
import requests

from siege_utilities.conf import settings
from siege_utilities.config import (
    CENSUS_API_BASE_URL,
)
from siege_utilities.config.user_config import get_user_config
from siege_utilities.config._home import _ensure_cache_directory, _home_directory
from siege_utilities.core._http import redact_url_secrets
from .variable_registry import (  # noqa: F401 -- the sentinel sets are re-exported here
    ACS_SENTINELS, ACS_SENTINEL_STRINGS, VariableRegistry, _mask_acs_sentinels,
)
from .dataset_selector import DatasetSelector

from siege_utilities.files.operations import atomic_write_path

__all__ = [
    'CENSUS_API_CACHE_TIMEOUT',
    'CENSUS_API_DEFAULT_TIMEOUT',
    'CENSUS_API_RATE_LIMIT_RETRY_DELAY',
    'CensusAPI',
]

log = logging.getLogger(__name__)

# Cache timeout for API responses (24 hours, matches geometry cache)
CENSUS_API_CACHE_TIMEOUT = 86400  # seconds

# Default API timeout
CENSUS_API_DEFAULT_TIMEOUT = 30  # seconds

# Retry count, governed by settings.CENSUS_RETRY_ATTEMPTS (SIEGE_CENSUS_RETRY_ATTEMPTS
# / siege_utilities.yaml / default 5), resolved at import (#1538). Kept as a module
# attribute so operators tune it via settings and tests can still patch it here.
CENSUS_RETRY_ATTEMPTS = settings.CENSUS_RETRY_ATTEMPTS

# Rate limit handling
CENSUS_API_RATE_LIMIT_RETRY_DELAY = 60  # seconds

# ACS detailed-table estimates and MOEs: the only columns carrying jam values.
_ACS_ESTIMATE_OR_MOE = re.compile(r'[BC][0-9]{5}[A-Z]*_[0-9]{3}[EM]')
# Annotation variables (estimate/MOE annotations, incl. profile percent ones).
_ANNOTATION_VARIABLE = re.compile(r'.+_[0-9]{3,4}P?[EM]A')
# Identifier columns that are uppercase like variables but are not data.
_IDENTIFIER_COLUMNS = frozenset({'GEOID', 'NAME', 'GEO_ID', 'UCGID'})
# Version of the processed-response format, part of every cache key. Raise it
# whenever _process_response changes what it returns, so frames cached by an
# earlier version are not read back. Version 2: ACS jam values become NaN, and
# identifiers, geography components and annotations keep their text (#1403);
# version 4.0.0 keys carried no version.
_PROCESSED_CACHE_VERSION = 2


def _is_census_variable_column(col: Any) -> bool:
    """True for Census data variables (uppercase codes such as ``P1_001N``).

    The Census API returns requested variables under their uppercase codes and
    geography components under lowercase names (``'state'``, ``'us'``,
    ``'zip code tabulation area'``), so any column with a lowercase letter is a
    geography component or other non-variable field.
    """
    name = str(col)
    if name.upper() in _IDENTIFIER_COLUMNS:
        return False
    if name != name.upper():
        return False
    return _ANNOTATION_VARIABLE.fullmatch(name) is None


# The Census API redirects a data request with no key, or a rejected key, to an
# HTML page under /data/ instead of answering with JSON (#1996).
_KEY_REDIRECT_MESSAGES = {
    "missing_key": (
        "Census API key required: the Census API redirected this request to "
        "its missing-key page. Set the CENSUS_API_KEY environment variable or "
        "configure a 'census' API key in your siege_utilities user profile."
    ),
    "invalid_key": (
        "Census API key rejected: the Census API redirected this request to "
        "its invalid-key page. Check the CENSUS_API_KEY value or the 'census' "
        "API key in your siege_utilities user profile."
    ),
}


def _key_redirect_message(response: requests.Response) -> Optional[str]:
    """Return the key error for a response redirected to a key page, else None.

    Looks at the path of the final URL and of each redirect's ``Location``
    (only string values are considered). The query string is ignored, so a
    request whose parameters mention a page name is not mistaken for one.
    """
    candidates = [getattr(response, "url", None)]
    history = getattr(response, "history", None)
    if isinstance(history, (list, tuple)):
        candidates += [getattr(hop, "headers", {}).get("Location") for hop in history]
    paths = [urlsplit(candidate).path for candidate in candidates if isinstance(candidate, str)]
    for page, message in _KEY_REDIRECT_MESSAGES.items():
        if any(path.endswith(f"/{page}.html") for path in paths):
            return message
    return None


class CensusAPI:
    """
    HTTP transport layer for Census Bureau API.

    Responsibilities: API key resolution, request building, retry/rate-limit
    handling, caching (parquet or Django), and response normalization.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        timeout: Optional[int] = None,
        cache_dir: Optional[Union[str, Path]] = None,
        cache_backend: str = 'parquet',
        cache_ttl: int = CENSUS_API_CACHE_TIMEOUT,
    ):
        self.api_key = self._resolve_api_key(api_key)
        if self.api_key is None:
            log.warning(
                "No Census API key configured. Census Bureau data requests, "
                "including ACS tables, now need a key: without one the API "
                "redirects them to a missing-key page and the request fails "
                "with CensusAPIKeyError. A key's rate limit is 50,000 "
                "requests a day. "
                "Set the CENSUS_API_KEY environment variable or configure "
                "a 'census' API key in your siege_utilities user profile."
            )
        # An explicit timeout wins; otherwise the request timeout is governed by
        # settings.CENSUS_TIMEOUT (SIEGE_CENSUS_TIMEOUT / siege_utilities.yaml /
        # default 45), so an operator can actually tune it (#1538). Previously
        # this read a hard-coded module value and the setting was ignored.
        self.timeout = timeout if timeout is not None else settings.CENSUS_TIMEOUT
        self.base_url = CENSUS_API_BASE_URL
        self.cache_backend = cache_backend
        self.cache_ttl = cache_ttl
        self._registry = VariableRegistry()

        # Setup cache directory (parquet backend only)
        if cache_backend == 'parquet':
            if cache_dir:
                self.cache_dir = Path(cache_dir)
            else:
                self.cache_dir = _home_directory() / '.siege_utilities' / 'cache' / 'census_api'
            _ensure_cache_directory(self.cache_dir)
        else:
            self.cache_dir = None

        log.info(
            f"Initialized CensusAPI "
            f"(API key: {'provided' if self.api_key else 'not set'}, "
            f"cache: {cache_backend})"
        )

    # ------------------------------------------------------------------
    # API key resolution
    # ------------------------------------------------------------------

    @staticmethod
    def _resolve_api_key(explicit_key: Optional[str]) -> Optional[str]:
        """Resolve API key: explicit → UserProfile → env → None."""
        if explicit_key:
            return explicit_key

        try:
            user_config = get_user_config()
            profile_key = user_config.get_api_key('census')
            if profile_key:
                return profile_key
        except (ImportError, OSError, ValueError, KeyError, AttributeError) as e:
            log.debug(redact_url_secrets(f"Could not get API key from user profile: {e}"))

        env_key = os.environ.get('CENSUS_API_KEY')
        if env_key:
            return env_key

        return None

    def _redact(self, text: object) -> str:
        """Redact the configured API key verbatim, then URL/query secrets.

        ``_build_url`` appends ``&key=<api_key>`` unencoded, so a requests
        exception's URL carries the key as-is. A malformed or pasted key
        (quotes, a leading/inner space or tab, ``&``, ``#``, ``<>``, a
        ``Bearer `` prefix) makes ``redact_url_secrets`` stop at the first
        delimiter and leak the tail. Replacing the configured key as a whole
        value first removes it in full, whatever characters it contains; the
        name-based ``redact_url_secrets`` pass then handles any other query
        secrets. Whole-value replacement is deliberately used instead of
        ``redact_secrets``' header/form passes, which would over-consume an
        adjacent query parameter when the key's own name is header-like
        (``apiKey``) (#2013).
        """
        text = str(text)
        key = self.api_key
        if key:
            # Longest first so a longer encoding is replaced before a shorter
            # substring of it. Skip very short forms to avoid blanking common
            # strings; a real Census key is 40 hex characters.
            forms = {form for form in (key, quote(key, safe=""), quote_plus(key)) if len(form) >= 8}
            for form in sorted(forms, key=len, reverse=True):
                text = text.replace(form, "[REDACTED]")
        return redact_url_secrets(text)

    # ------------------------------------------------------------------
    # Core fetch
    # ------------------------------------------------------------------

    def fetch_data(
        self,
        variables: Union[str, List[str]],
        year: int,
        dataset: str = 'acs5',
        geography: str = 'county',
        state_fips: Optional[str] = None,
        county_fips: Optional[str] = None,
        include_moe: bool = True,
    ) -> pd.DataFrame:
        """
        Fetch demographic data from the Census API.

        Delegates variable resolution to VariableRegistry and geography
        validation to DatasetSelector, then handles the HTTP round-trip.
        Exhausted HTTP 5xx, connection/DNS failures, and timeouts raise
        CensusServerError; rate limits raise CensusRateLimitError. Other
        HTTP errors raise CensusAPIError. Retry delays occur only between
        attempts.

        Args:
            variables: Variable name(s) to fetch (resolved via VariableRegistry).
            year: Census data year.
            dataset: Census dataset identifier (e.g., 'acs5', 'dec/sf1').
            geography: Geographic level (e.g., 'nation', 'county', 'tract', 'zcta').
            state_fips: State FIPS filter (required for sub-state geographies).
            county_fips: County FIPS filter.
            include_moe: If True and dataset is ACS, append margin-of-error
                variables. Silently ignored for non-ACS datasets.

        Returns:
            DataFrame with per-return retrieval metadata in
            ``attrs['census_source']``: origin URLs in ``location``, built
            without the API key (``&key=[REDACTED]`` marks that one was sent),
            a ``cache_hit`` boolean, and served cache paths/keys in ``cache_paths``.
        """
        # Resolve variables via registry
        var_list = self._registry.resolve_variables(variables)

        if include_moe and dataset.startswith('acs'):
            var_list = self._registry.add_moe_variables(var_list)

        # Validate geography via selector
        geography = DatasetSelector.validate_geography(geography, state_fips, county_fips)

        if state_fips:
            state_fips = DatasetSelector.normalize_state(state_fips)

        # Check cache
        cache_key = self._generate_cache_key(var_list, year, dataset, geography, state_fips, county_fips)
        url = self._build_url(var_list, year, dataset, geography, state_fips, county_fips)
        # Provenance is built from a URL that never contained the key: a
        # malformed key (quotes, spaces, a "Bearer " prefix) can slip past
        # redact_url_secrets, so redacting the keyed URL is not enough.
        origin = self._build_url(
            var_list, year, dataset, geography, state_fips, county_fips, with_key=False,
        ) + ("&key=[REDACTED]" if self.api_key else "")
        cached_df = self._get_from_cache(cache_key)
        if cached_df is not None:
            cache_location = (
                f"django:census_api:{cache_key}" if self.cache_backend == 'django'
                else str(self.cache_dir / f"{cache_key}.parquet")
            )
            cached_df.attrs['census_source'] = {
                'location': (origin,),
                'cache_hit': True, 'cache_paths': (cache_location,),
            }
            log.info(f"Returning cached data for {geography} ({len(cached_df)} rows)")
            return cached_df

        # Request with retry
        df = self._make_request_with_retry(url)

        # Process response
        df = self._process_response(df, geography)

        # Cache
        self._save_to_cache(cache_key, df)
        # Metadata belongs to this return, not to mutable client-wide state or
        # the cached frame. A later cache hit supplies its own retrieval origin.
        df.attrs['census_source'] = {
            'location': (origin,),
            'cache_hit': False, 'cache_paths': (),
        }

        log.info(f"Fetched {len(df)} rows of {geography}-level data for year {year}")
        return df

    # ------------------------------------------------------------------
    # URL building
    # ------------------------------------------------------------------

    def _build_url(
        self,
        variables: List[str],
        year: int,
        dataset: str,
        geography: str,
        state_fips: Optional[str],
        county_fips: Optional[str],
        *,
        with_key: bool = True,
    ) -> str:
        dataset_path = DatasetSelector.get_dataset_path(year, dataset)
        var_str = ','.join(['NAME'] + variables)
        geo_clause = DatasetSelector.build_geography_clause(geography, state_fips, county_fips)

        url = f"{self.base_url}/{dataset_path}?get={var_str}&{geo_clause}"

        if with_key and self.api_key:
            url += f"&key={self.api_key}"

        return url

    # ------------------------------------------------------------------
    # HTTP + retry
    # ------------------------------------------------------------------

    def _make_request_with_retry(self, url: str) -> pd.DataFrame:
        # Import here to avoid a cycle with the CensusAPIClient facade.
        from siege_utilities.geo.census_api_client import (
            CensusRateLimitError, CensusAPIError, CensusServerError, CensusAPIKeyError,
        )
        last_exception = None

        # Read the module-level CENSUS_RETRY_ATTEMPTS (settings-derived) through
        # globals() so a test monkeypatching this module's attribute takes effect.
        max_attempts = CENSUS_RETRY_ATTEMPTS
        for attempt in range(max_attempts):
            try:
                log.debug(f"Making Census API request (attempt {attempt + 1})")
                response = requests.get(url, timeout=self.timeout)

                if response.status_code == 429:
                    raise CensusRateLimitError("Census API rate limit exceeded")

                response.raise_for_status()

                # A missing or rejected key is redirected to an HTML page;
                # retrying cannot change that answer.
                key_problem = _key_redirect_message(response)
                if key_problem:
                    # Only the URL without its query string: a malformed key
                    # (quotes, spaces, a "Bearer " prefix) can slip past
                    # redact_url_secrets, and the query is where the key is.
                    raise CensusAPIKeyError(f"{key_problem} Request: {url.split('?', 1)[0]}")

                # requests' JSONDecodeError is also a RequestException, so it
                # would be retried; a body that is not JSON will not parse on
                # another attempt. The error is raised after the except block so
                # the unredacted parse error is not kept as its __context__.
                parse_error = None
                try:
                    data = response.json()
                except ValueError as e:
                    content_type = response.headers.get("Content-Type", "unknown")
                    log.error(self._redact(f"Failed to parse API response: {e}"))
                    parse_error = self._redact(
                        f"Invalid API response (content type {content_type!r}): {e}"
                    )
                if parse_error is not None:
                    raise CensusAPIError(parse_error)

                if not data or len(data) < 2:
                    raise CensusAPIError("Census API returned empty response (< 2 rows)")

                df = pd.DataFrame(data[1:], columns=data[0])
                return df

            except (CensusAPIError, requests.exceptions.RequestException, ValueError) as e:
                retry_delay = 2 ** attempt
                if isinstance(e, CensusRateLimitError):
                    log.warning(f"Rate limit hit (attempt {attempt + 1})")
                    retry_delay = CENSUS_API_RATE_LIMIT_RETRY_DELAY
                    last_exception = CensusRateLimitError(
                        f"Census API rate limit exceeded after {attempt + 1} attempts"
                    )
                elif isinstance(e, requests.exceptions.Timeout):
                    log.warning(f"Request timeout (attempt {attempt + 1})")
                    last_exception = CensusServerError(
                        f"Census API request timed out after {attempt + 1} attempts"
                    )
                elif isinstance(e, requests.exceptions.RequestException):
                    log.warning(self._redact(f"Request failed: {e}"))
                    # 408 is a server-side request timeout: treat it like a
                    # transport timeout so it retries and can fall back.
                    is_server_error = isinstance(e, requests.exceptions.ConnectionError) or (
                        isinstance(e, requests.exceptions.HTTPError)
                        and e.response is not None
                        and (500 <= e.response.status_code < 600 or e.response.status_code == 408)
                    )
                    error_type = CensusServerError if is_server_error else CensusAPIError
                    last_exception = error_type(
                        self._redact(f"Census API request failed: {e}")
                    )
                    # Other 4xx (429 is handled above) are permanent client
                    # errors: retrying cannot change the answer.
                    status = getattr(getattr(e, "response", None), "status_code", None)
                    if not is_server_error and status is not None and 400 <= status < 500:
                        break
                elif isinstance(e, ValueError):
                    log.error(self._redact(f"Failed to parse API response: {e}"))
                    last_exception = CensusAPIError(self._redact(f"Invalid API response: {e}"))
                    break
                else:
                    raise

                if attempt + 1 < max_attempts:
                    log.warning("Retrying Census API request in %ss", retry_delay)
                    time.sleep(retry_delay)

        if last_exception:
            raise last_exception from None
        raise CensusAPIError("Census API request failed after all retries")

    # ------------------------------------------------------------------
    # Response processing
    # ------------------------------------------------------------------

    def _process_response(
        self,
        df: pd.DataFrame,
        geography: str,
    ) -> pd.DataFrame:
        if df.empty:
            return df

        df = self._construct_geoid(df, geography)
        df = self._convert_numeric_columns(df)

        cols = df.columns.tolist()
        priority_cols = ['GEOID', 'NAME']
        other_cols = [c for c in cols if c not in priority_cols]
        df = df[priority_cols + other_cols]

        return df

    @staticmethod
    def _construct_geoid(df: pd.DataFrame, geography: str) -> pd.DataFrame:
        df = df.copy()
        if geography == 'nation':
            # Match the empty FIPS tail of Summary File 0100000US records.
            df['GEOID'] = ''
        elif geography == 'state':
            df['GEOID'] = df['state']
        elif geography == 'county':
            df['GEOID'] = df['state'] + df['county']
        elif geography == 'tract':
            df['GEOID'] = df['state'] + df['county'] + df['tract']
        elif geography == 'block_group':
            df['GEOID'] = df['state'] + df['county'] + df['tract'] + df['block group']
        elif geography == 'place':
            df['GEOID'] = df['state'] + df['place']
        elif geography == 'urban_area':
            # The API returns the 5-digit UACE under the lowercase geography
            # component column named 'urban area'. UAs are not state-nested,
            # so the UACE alone is the full GEOID.
            if 'urban area' in df.columns:
                df['GEOID'] = df['urban area']
            else:
                raise ValueError(
                    f"Cannot construct GEOID for urban_area: no 'urban area' "
                    f"column found in response columns {list(df.columns)}"
                )
        elif geography == 'zcta':
            zcta_col = None
            for col in df.columns:
                if 'zip' in col.lower() or 'zcta' in col.lower():
                    zcta_col = col
                    break
            if zcta_col:
                df['GEOID'] = df[zcta_col]
            else:
                raise ValueError(
                    f"Cannot construct GEOID for zcta: no column matching "
                    f"'zip' or 'zcta' found in response columns {list(df.columns)}"
                )

        cols_to_drop = ['us', 'state', 'county', 'tract', 'block group', 'place', 'urban area']
        cols_to_drop = [c for c in cols_to_drop if c in df.columns]
        df = df.drop(columns=cols_to_drop, errors='ignore')

        return df

    @staticmethod
    def _convert_numeric_columns(df: pd.DataFrame) -> pd.DataFrame:
        """Convert Census variables to numbers, preserving identifiers and annotations.

        Every variable column of every dataset (``B01001_001E``, ``P1_001N``,
        ``POP_2020``) becomes numeric. Identifier columns (``GEOID``, ``NAME``,
        ``GEO_ID``, ``ucgid``), geography components (the API names them in
        lowercase, e.g. ``'zip code tabulation area'``) and annotation
        variables (``..._001EA`` / ``..._001MA``) keep their text. ACS jam
        values become NaN only in ACS detailed-table estimate/MOE columns;
        values that are not numbers become NaN, as on v4.0.0.
        """
        df = df.copy()
        for col in df.columns:
            if not _is_census_variable_column(col):
                continue
            try:
                parsed = pd.to_numeric(df[col], errors='coerce')
                if _ACS_ESTIMATE_OR_MOE.fullmatch(str(col)):
                    # By value after parsing, so padded, decimal and
                    # scientific encodings of a jam value are masked too.
                    parsed = _mask_acs_sentinels(parsed, col)
                df[col] = parsed
            except (ValueError, TypeError) as exc:
                log.warning(
                    "Could not convert column %s to numeric: %s",
                    redact_url_secrets(str(col)), redact_url_secrets(str(exc)),
                )
        return df

    # ------------------------------------------------------------------
    # Caching
    # ------------------------------------------------------------------

    def _generate_cache_key(
        self,
        variables: List[str],
        year: int,
        dataset: str,
        geography: str,
        state_fips: Optional[str],
        county_fips: Optional[str],
    ) -> str:
        key_parts = [
            ','.join(sorted(variables)),
            str(year),
            dataset,
            geography,
            state_fips or '',
            county_fips or '',
            # Frames cached before the current processed format have other
            # keys, so they are re-fetched instead of returned unnormalized.
            f'processed-v{_PROCESSED_CACHE_VERSION}',
        ]
        key_str = '|'.join(key_parts)
        # Known bandit B324 finding, suppressed here and tracked in #1754.
        return hashlib.md5(key_str.encode()).hexdigest()  # nosec B324

    def _get_from_cache(self, cache_key: str) -> Optional[pd.DataFrame]:
        if self.cache_backend == 'django':
            return self._django_cache_get(cache_key)
        return self._parquet_cache_get(cache_key)

    def _save_to_cache(self, cache_key: str, df: pd.DataFrame) -> None:
        if self.cache_backend == 'django':
            return self._django_cache_set(cache_key, df)
        return self._parquet_cache_set(cache_key, df)

    def _parquet_cache_get(self, cache_key: str) -> Optional[pd.DataFrame]:
        cache_file = self.cache_dir / f"{cache_key}.parquet"
        try:
            file_mtime = datetime.fromtimestamp(cache_file.stat().st_mtime)
            if datetime.now() - file_mtime > timedelta(seconds=self.cache_ttl):
                log.debug(f"Cache expired for {cache_key}")
                cache_file.unlink(missing_ok=True)
                return None
        except FileNotFoundError:
            # Another worker may remove the key before stat or during expiry.
            return None

        try:
            return pd.read_parquet(cache_file)
        except (OSError, ValueError, TypeError) as e:
            log.warning(redact_url_secrets(f"Failed to read cache file: {e}"))
            return None

    def _parquet_cache_set(self, cache_key: str, df: pd.DataFrame) -> None:
        cache_file = self.cache_dir / f"{cache_key}.parquet"
        try:
            with atomic_write_path(cache_file) as tmp:
                df.to_parquet(tmp, index=False)
            log.debug(f"Cached data to {cache_file}")
        except (OSError, ValueError, TypeError) as e:
            log.warning(redact_url_secrets(f"Failed to cache data: {e}"))

    def _django_cache_get(self, cache_key: str) -> Optional[pd.DataFrame]:
        try:
            from django.core.cache import cache
            data = cache.get(f"census_api:{cache_key}")
            if data is not None:
                log.debug(f"Django cache hit for {cache_key}")
                return pd.DataFrame(data)
            return None
        except (ImportError, AttributeError, ValueError, TypeError, OSError) as e:
            log.warning(redact_url_secrets(f"Django cache get failed: {e}"))
            return None

    def _django_cache_set(self, cache_key: str, df: pd.DataFrame) -> None:
        try:
            from django.core.cache import cache
            cache.set(
                f"census_api:{cache_key}",
                df.to_dict(orient='list'),
                timeout=self.cache_ttl,
            )
            log.debug(f"Django cache set for {cache_key}")
        except (ImportError, AttributeError, ValueError, TypeError, OSError) as e:
            log.warning(redact_url_secrets(f"Django cache set failed: {e}"))

    def clear_cache(self) -> None:
        """Clear cached API responses from the parquet file cache.

        Only clears the local parquet cache. Has no effect when
        ``cache_backend='django'`` (Django cache must be cleared via
        ``django.core.cache.cache.clear()``).
        """
        if self.cache_dir is None:
            log.debug("clear_cache called but no parquet cache_dir configured (django backend?)")
            return
        try:
            for cache_file in self.cache_dir.glob('*.parquet'):
                cache_file.unlink()
            log.info("Cleared Census API cache")
        except OSError as e:
            log.warning(redact_url_secrets(f"Failed to clear cache: {e}"))

    # ------------------------------------------------------------------
    # Variable metadata (delegates to registry)
    # ------------------------------------------------------------------

    def get_variable_metadata(
        self, variable: str, year: int, dataset: str = 'acs5',
    ) -> Dict[str, Any]:
        return self._registry.get_variable_metadata(
            variable, year, dataset, base_url=self.base_url, timeout=self.timeout,
        )

    def list_available_variables(
        self, year: int, dataset: str = 'acs5', search: Optional[str] = None,
    ) -> pd.DataFrame:
        return self._registry.list_available_variables(
            year, dataset, search, base_url=self.base_url, timeout=self.timeout,
        )
