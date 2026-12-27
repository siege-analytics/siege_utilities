"""
Google Analytics Integration Module

This module provides comprehensive Google Analytics integration capabilities:
- Connect to GA accounts via OAuth2 or a service account
- Retrieve data from GA4 properties
- Save data as Pandas or Spark dataframes
- Associate GA accounts with client profiles
- Batch data retrieval and processing

Universal Analytics is not supported: Google shut down the Universal Analytics
API in July 2024, so UA requests can no longer return data.
"""

import json
import logging
import pathlib
import re
import subprocess
import warnings
from datetime import datetime
from typing import Dict, Any, Optional, List
import pandas as pd

from siege_utilities.files.secure_write import secure_write_text

logger = logging.getLogger(__name__)

# GA4 accepts these relative-date keywords in place of an absolute date.
# Only the strict documented forms are accepted: ``today``, ``yesterday``,
# or ``NdaysAgo`` (e.g. ``"7daysAgo"``). The GA API itself rejects spaced
# variants like ``"7 daysAgo"`` with a 400 — we mirror that strictness
# locally so the failure happens at validation time, not deep in a batch
# run.
_GA_RELATIVE_DATE_RE = re.compile(r"^(today|yesterday|\d+daysAgo)$")

_GA_SCOPES = ['https://www.googleapis.com/auth/analytics.readonly']

# Google shut down the Universal Analytics API in July 2024 (standard UA
# properties stopped processing data in July 2023). There is no replacement
# API for UA data, so UA requests are rejected here with an explanation
# instead of failing at Google (#1472).
_UA_SUNSET_MESSAGE = (
    "Universal Analytics is not supported: Google shut down the Universal "
    "Analytics API in July 2024 (standard UA properties stopped processing "
    "data in July 2023), so UA requests can no longer return data. Use a GA4 "
    "property ID instead. See "
    "https://support.google.com/analytics/answer/11583528."
)

# The OAuth out-of-band redirect is retired; desktop authorization uses
# InstalledAppFlow.run_local_server, which supplies its own loopback URI.
_OOB_REDIRECT_URIS = frozenset({
    "urn:ietf:wg:oauth:2.0:oob",
    "urn:ietf:wg:oauth:2.0:oob:auto",
    "oob",
})
_LOOPBACK_REDIRECT_URI = "http://localhost"

_CREDENTIAL_KINDS = ("oauth-token", "service-account")
_ACCOUNT_TYPES = ("ga4", "both", "ua")

try:
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from google.auth.transport.requests import Request
    from google.analytics.data_v1beta import BetaAnalyticsDataClient
    from google.analytics.data_v1beta.types import (
        RunReportRequest, DateRange, Metric, Dimension
    )
    from google.auth.exceptions import GoogleAuthError
    from google.api_core.exceptions import GoogleAPICallError
    GOOGLE_ANALYTICS_AVAILABLE = True
    _GA_AUTH_ERRORS = (GoogleAuthError, GoogleAPICallError, ValueError)
    _GA_API_ERRORS = (GoogleAPICallError, KeyError, ValueError)
except ImportError:
    GOOGLE_ANALYTICS_AVAILABLE = False
    _GA_AUTH_ERRORS = (ValueError, OSError)
    _GA_API_ERRORS = (KeyError, ValueError)


class IncompleteReportError(RuntimeError):
    """A GA4 report could not return every advertised row (pagination stopped
    at an empty page before the row count was reached).

    A subclass of :class:`RuntimeError` so existing callers that catch
    ``RuntimeError`` keep catching it, while :func:`batch_retrieve_ga_data` can
    catch exactly this class per account — record it and continue to the next
    account — without widening its handler to a broad ``except`` (#2136).
    """

try:
    from pyspark.sql import DataFrame as SparkDataFrame
    from pyspark.sql import SparkSession
    SPARK_AVAILABLE = True
except ImportError:
    SPARK_AVAILABLE = False
    # Create dummy types for type hints when Spark is not available
    SparkDataFrame = Any
    SparkSession = Any

# Import logging functions from main package
try:
    from siege_utilities.core.logging import log_info, log_warning, log_error, log_debug
except ImportError:
    # Fallback if main package not available yet
    def log_info(message): pass
    def log_warning(message): pass
    def log_error(message): pass
    def log_debug(message): pass


def _drop_oob_redirect_uri(redirect_uri: Optional[str]) -> Optional[str]:
    """Ignore the retired OAuth out-of-band redirect URI, with a warning."""
    if redirect_uri in _OOB_REDIRECT_URIS:
        warnings.warn(
            f"redirect_uri={redirect_uri!r} is the retired OAuth out-of-band "
            "redirect and is ignored; desktop authorization uses a localhost "
            "loopback redirect. Omit redirect_uri.",
            DeprecationWarning,
            stacklevel=3,
        )
        return None
    return redirect_uri


def _both_is_ga4_message(ga_property_id: str) -> str:
    return (
        f"GA account {ga_property_id}: account_type 'both' is treated as GA4 "
        "only. Universal Analytics data is no longer available because Google "
        "shut down the Universal Analytics API in July 2024."
    )


def _check_credential_kind(credential_kind: Optional[str]) -> None:
    if credential_kind is None or credential_kind in _CREDENTIAL_KINDS:
        return
    raise ValueError(
        f"credential_kind must be one of {_CREDENTIAL_KINDS} or None; "
        f"got {credential_kind!r}"
    )


def _resolve_credential_kind(account: Dict[str, Any],
                             credential_data: Dict[str, Any]) -> str:
    """Return the profile's credential kind, inferring it when unset (#1472).

    A JSON object with ``"type": "service_account"`` is a service-account
    key; any other JSON object is treated as an OAuth authorized-user token.
    """
    credential_kind = account.get('credential_kind')
    _check_credential_kind(credential_kind)
    if credential_kind is not None:
        return credential_kind
    if credential_data.get('type') == 'service_account':
        return 'service-account'
    return 'oauth-token'


def _connector_for_account(
    account: Dict[str, Any], creds_path: pathlib.Path,
) -> "GoogleAnalyticsConnector":
    """Build an authenticated connector for the profile's credential kind."""
    with open(creds_path, 'r', encoding='utf-8') as creds_f:
        credential_data = json.load(creds_f)
    # Both Google loaders need an object; the batch records this ValueError
    # for the account and moves on. Only the type name is reported.
    if not isinstance(credential_data, dict):
        raise ValueError(
            "credential file must contain a JSON object, got "
            f"{type(credential_data).__name__}"
        )

    if _resolve_credential_kind(account, credential_data) == 'service-account':
        return GoogleAnalyticsConnector(
            auth_method="service_account",
            service_account_data=credential_data,
        )

    connector = GoogleAnalyticsConnector(auth_method="oauth2")
    # The file exists (checked by the caller), so this loads and, if needed,
    # refreshes the saved token; it never starts an interactive flow.
    connector.authenticate(token_file=str(creds_path))
    return connector


__all__ = [
    "GoogleAnalyticsConnector",
    "batch_retrieve_ga_data",
    "create_ga_account_profile",
    "create_ga_connector_from_1password",
    "create_ga_connector_with_oauth2",
    "create_ga_connector_with_service_account",
    "list_ga_accounts_for_client",
    "load_ga_account_profile",
    "save_ga_account_profile",
]


class GoogleAnalyticsConnector:
    """Google Analytics connection and data retrieval manager."""

    def __init__(self, client_id: str = None, client_secret: str = None,
                 redirect_uri: Optional[str] = None,
                 auth_method: str = "oauth2",
                 service_account_data: Dict[str, Any] = None):
        """
        Initialize Google Analytics connector.

        Args:
            client_id: OAuth2 client ID from Google Cloud Console (for OAuth2)
            client_secret: OAuth2 client secret from Google Cloud Console (for OAuth2)
            redirect_uri: OAuth2 redirect URI (for OAuth2). Leave as ``None``:
                desktop authorization uses a localhost loopback redirect. The
                retired out-of-band URI ``urn:ietf:wg:oauth:2.0:oob`` is
                ignored with a ``DeprecationWarning``.
            auth_method: Authentication method ("oauth2" or "service_account")
            service_account_data: Service account credentials dict (for service account auth)
        """
        if not GOOGLE_ANALYTICS_AVAILABLE:
            raise ImportError("Google Analytics libraries not available. Install: pip install google-auth-oauthlib google-auth-httplib2 google-api-python-client google-analytics-data")

        self.auth_method = auth_method
        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = _drop_oob_redirect_uri(redirect_uri)
        self.service_account_data = service_account_data
        self.credentials = None
        self.analytics_service = None
        self.ga4_client = None

        # Auto-authenticate with service account. Only a literal ``None`` means
        # "not provided, look it up in 1Password". A provided mapping — even an
        # empty or incomplete one — is used directly and fails closed, so a
        # named service-account credential never silently falls back to the
        # default 1Password item (#2137). Truthiness here previously treated an
        # empty ``{}`` key file as "not provided".
        if auth_method == "service_account" and service_account_data is not None:
            self.authenticate_service_account()
        elif auth_method == "service_account":
            # Not provided: look up the default service account in 1Password.
            try:
                from ..config import get_google_service_account_from_1password
                self.service_account_data = get_google_service_account_from_1password()
                self.authenticate_service_account()
            except ImportError:
                raise RuntimeError(
                    "service_account auth requested but no service_account_data "
                    "provided and the 1Password config module is not available. "
                    "Either pass service_account_data or install the config extras."
                )
            except subprocess.CalledProcessError as exc:
                raise RuntimeError(
                    "service_account auth requested but 1Password credential "
                    f"lookup failed: {exc}"
                ) from exc

        log_info(f"Initialized Google Analytics connector with {auth_method} authentication")

    def authenticate(self, token_file: str = "ga_token.json") -> None:
        """
        Authenticate with Google Analytics using OAuth2.

        Args:
            token_file: Path to store/retrieve OAuth token

        Raises:
            google.auth.exceptions.*: On authentication failure.
            OSError: If token file cannot be read/written.
        """
        token_path = pathlib.Path(token_file)

        if token_path.exists():
            self.credentials = Credentials.from_authorized_user_file(
                str(token_path), _GA_SCOPES
            )

            if self.credentials.expired and self.credentials.refresh_token:
                self.credentials.refresh(Request())
                self._save_credentials(token_path)
                log_info("Refreshed expired Google Analytics credentials")
            else:
                log_info("Loaded existing Google Analytics credentials")
        else:
            redirect_uri = self.redirect_uri or _LOOPBACK_REDIRECT_URI
            flow = InstalledAppFlow.from_client_config(
                {
                    "installed": {
                        "client_id": self.client_id,
                        "client_secret": self.client_secret,
                        "redirect_uris": [redirect_uri],
                        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                        "token_uri": "https://oauth2.googleapis.com/token"
                    }
                },
                _GA_SCOPES
            )

            self.credentials = flow.run_local_server(port=0)
            self._save_credentials(token_path)
            log_info("Completed new Google Analytics authentication")

        # The Universal Analytics (Analytics v3) client is no longer built:
        # Google shut that API down in July 2024 (#1472).
        self.ga4_client = BetaAnalyticsDataClient(credentials=self.credentials)

    def _save_credentials(self, token_path: pathlib.Path):
        """Save OAuth credentials to file."""
        secure_write_text(token_path, self.credentials.to_json())
        log_info(f"Saved credentials to: {token_path}")

    def authenticate_service_account(self) -> None:
        """
        Authenticate with Google Analytics using service account.
        Based on working implementation from GA project.

        Raises:
            ValueError: If no service account data is available.
            google.auth.exceptions.*: On authentication failure.
            OSError: If temp file operations fail.
        """
        from google.oauth2 import service_account
        from ..config import create_temporary_service_account_file

        if not self.service_account_data:
            raise ValueError("No service account data available for authentication")

        with create_temporary_service_account_file(self.service_account_data) as temp_file:
            self.credentials = service_account.Credentials.from_service_account_file(
                temp_file,
                scopes=_GA_SCOPES
            )

            self.ga4_client = BetaAnalyticsDataClient(credentials=self.credentials)

            log_info(f"Service account authentication successful: {self.service_account_data['client_email']}")

    @staticmethod
    def _validate_ga_date(value: str, field: str) -> None:
        """Reject malformed GA date strings before the API call.

        GA4 silently accepts and then 400s on bad date strings, often
        deep inside a batch run. Catch the obvious mistakes — wrong
        format, swapped components, locale-formatted dates — up front.
        """
        if not isinstance(value, str) or not value:
            raise ValueError(
                f"{field} must be a non-empty string (YYYY-MM-DD or GA "
                f"relative keyword like 'today'/'7daysAgo'); got {value!r}"
            )
        if _GA_RELATIVE_DATE_RE.match(value):
            return
        try:
            datetime.strptime(value, "%Y-%m-%d")
        except ValueError as e:
            raise ValueError(
                f"{field}={value!r} is not a valid YYYY-MM-DD date or "
                f"recognized GA relative keyword (today, yesterday, "
                f"NdaysAgo): {e}"
            ) from e

    def get_ga4_data(self, property_id: str, start_date: str, end_date: str,
                     metrics: List[str], dimensions: List[str] = None,
                     row_limit: int = 100000) -> pd.DataFrame:
        """
        Retrieve data from Google Analytics 4.

        Args:
            property_id: GA4 property ID
            start_date: Start date as ``YYYY-MM-DD`` (also accepts the GA4
                relative keywords ``today``, ``yesterday``, or ``NdaysAgo``).
                Interpreted in the **property's configured timezone**, not
                the caller's local time — set this in the GA admin UI.
            end_date: End date, same format / TZ rules as ``start_date``.
            metrics: List of metrics to retrieve
            dimensions: List of dimensions to retrieve
            row_limit: Maximum rows per API request. All report rows are
                retrieved using offsets, even when the total exceeds this.

        Returns:
            Pandas DataFrame with GA4 data

        Raises:
            ValueError: If ``start_date`` / ``end_date`` is not a valid
                ``YYYY-MM-DD`` date or recognized GA4 relative keyword.
                Previously, malformed dates were forwarded raw to the GA
                API and returned an opaque 400 hours later in a batch run.
            IncompleteReportError: If an empty page arrives before the
                advertised row count is reached, leaving an incomplete report.
                A subclass of ``RuntimeError``; :func:`batch_retrieve_ga_data`
                records it per account and continues (#2136).
        """
        self._validate_ga_date(start_date, "start_date")
        self._validate_ga_date(end_date, "end_date")
        try:
            if not self.ga4_client:
                raise ValueError("Not authenticated. Call authenticate() first.")

            # Build request
            request = RunReportRequest(
                property=f"properties/{property_id}",
                date_ranges=[DateRange(start_date=start_date, end_date=end_date)],
                metrics=[Metric(name=metric) for metric in metrics],
                dimensions=[Dimension(name=dim) for dim in (dimensions or [])],
                limit=row_limit,
                offset=0,
            )

            # Execute request
            response = self.ga4_client.run_report(request)

            # Convert to DataFrame
            dimension_headers = [h.name for h in response.dimension_headers]
            metric_headers = [h.name for h in response.metric_headers]
            data = []
            # Lightweight clients may omit row_count for unpaginated results.
            row_count = getattr(response, "row_count", len(response.rows))
            while True:
                for row in response.rows:
                    row_data = {}
                    for i, dim_value in enumerate(row.dimension_values):
                        row_data[dimension_headers[i]] = dim_value.value
                    for i, metric_value in enumerate(row.metric_values):
                        row_data[metric_headers[i]] = metric_value.value
                    data.append(row_data)

                log_debug(f"Retrieved {len(data)} of {row_count} rows from GA4 property {property_id}")
                if len(data) >= row_count:
                    break
                if not response.rows:
                    raise IncompleteReportError(
                        f"Incomplete GA4 report: received {len(data)} of "
                        f"{row_count} rows before an empty page."
                    )
                request.offset = len(data)
                response = self.ga4_client.run_report(request)

            df = pd.DataFrame(data)
            # GA4 API returns all values as strings; coerce metric columns to numeric
            for col in metric_headers:
                if col in df.columns:
                    df[col] = pd.to_numeric(df[col], errors='coerce')
            log_info(f"Retrieved {len(df)} rows from GA4 property {property_id}")
            return df

        except Exception as e:
            logger.error("Failed to retrieve GA4 data: %s", e, exc_info=True)
            raise

    def get_ua_data(self, view_id: str, start_date: str, end_date: str,
                    metrics: List[str], dimensions: List[str] = None,
                    max_results: int = 100000) -> pd.DataFrame:
        """
        Universal Analytics retrieval is no longer supported.

        Google shut down the Universal Analytics API in July 2024, so there is
        no API left to query. The method is kept so existing callers get a
        clear error instead of an ``AttributeError`` or a Google API failure.

        Args:
            view_id: UA view ID (unused)
            start_date: Start date (unused)
            end_date: End date (unused)
            metrics: Metrics (unused)
            dimensions: Dimensions (unused)
            max_results: Maximum results (unused)

        Raises:
            NotImplementedError: Always, naming the UA API shutdown. Query a
                GA4 property with :meth:`get_ga4_data` instead.
        """
        # Deliberate: the UA API no longer exists (#1472).
        raise NotImplementedError(_UA_SUNSET_MESSAGE)

    def save_as_pandas(self, df: pd.DataFrame, output_path: str,
                       format: str = 'parquet') -> None:
        """
        Save DataFrame as Pandas format.

        Args:
            df: Pandas DataFrame to save
            output_path: Output file path
            format: Output format (parquet, csv, excel, etc.)

        Raises:
            ValueError: If the format is unsupported.
            OSError: If the file cannot be written.
        """
        output_path = pathlib.Path(output_path)
        from siege_utilities.files.validation import reject_unsafe_new_file_path
        reject_unsafe_new_file_path(output_path)  # #2513: caller-supplied output_path + its new parents
        output_path.parent.mkdir(parents=True, exist_ok=True)

        from siege_utilities.files.operations import atomic_write_path

        if format.lower() == 'parquet':
            with atomic_write_path(output_path) as tmp:
                df.to_parquet(tmp, index=False)
        elif format.lower() == 'csv':
            with atomic_write_path(output_path) as tmp:
                df.to_csv(tmp, index=False)
        elif format.lower() == 'excel':
            with atomic_write_path(output_path) as tmp:
                df.to_excel(tmp, index=False)
        else:
            raise ValueError(f"Unsupported format: {format}")

        log_info(f"Saved DataFrame to {output_path} ({format} format)")

    def save_as_spark(self, df: pd.DataFrame, output_path: str,
                      spark_session: Optional[SparkSession] = None,
                      mode: str = 'errorifexists') -> None:
        """
        Save DataFrame as Spark DataFrame and optionally to storage.

        Args:
            df: Pandas DataFrame to convert
            output_path: Output path for Spark DataFrame
            spark_session: Optional SparkSession (will create if not provided)
            mode: Spark save mode, case-insensitive. Defaults to
                ``'errorifexists'`` so an existing path is NOT silently
                overwritten (#2008); pass ``mode='overwrite'`` to replace it
                deliberately. Validated before any write.

        Raises:
            ImportError: If PySpark is not available.
            ValueError: If ``mode`` is not a recognized Spark save mode.
            OSError: If the output path cannot be written.
        """
        if not SPARK_AVAILABLE:
            raise ImportError("PySpark not available. Install: pip install pyspark")

        from siege_utilities.distributed.spark_utils import _validate_spark_write_mode
        mode = _validate_spark_write_mode(mode)

        if not spark_session:
            spark_session = SparkSession.builder \
                .appName("GoogleAnalyticsData") \
                .getOrCreate()

        spark_df = spark_session.createDataFrame(df)
        spark_df.write.mode(mode).parquet(output_path)

        log_info(f"Saved DataFrame as Spark DataFrame to {output_path} with mode '{mode}'")


def create_ga_account_profile(client_id: str, ga_property_id: str,
                             account_type: str = 'ga4',
                             credentials_file: str = None,
                             credential_kind: Optional[str] = None) -> Dict[str, Any]:
    """
    Create a Google Analytics account profile linked to a client.

    Args:
        client_id: Client ID from client management system
        ga_property_id: GA4 property ID
        account_type: ``'ga4'``. ``'both'`` is accepted and treated as GA4,
            with a warning, because Universal Analytics no longer exists.
        credentials_file: Path to the credential JSON: either an OAuth
            authorized-user token (as written by
            :meth:`GoogleAnalyticsConnector.authenticate`) or a service-account
            key file.
        credential_kind: ``'oauth-token'``, ``'service-account'`` or ``None``.
            With ``None`` the kind is inferred when the batch runs: a JSON file
            with ``"type": "service_account"`` is a service-account key, and
            anything else is treated as an OAuth authorized-user token.

    Returns:
        GA account profile dictionary

    Raises:
        NotImplementedError: If ``account_type`` is ``'ua'``; Google shut down
            the Universal Analytics API in July 2024.
        ValueError: If ``account_type`` or ``credential_kind`` is not one of
            the values above.
    """
    if account_type == 'ua':
        # Deliberate: the UA API no longer exists (#1472).
        raise NotImplementedError(_UA_SUNSET_MESSAGE)
    if account_type not in _ACCOUNT_TYPES:
        raise ValueError(
            "account_type must be 'ga4' (or 'both', treated as GA4); "
            f"got {account_type!r}"
        )
    if account_type == 'both':
        logger.warning(_both_is_ga4_message(ga_property_id))
    _check_credential_kind(credential_kind)

    profile = {
        'ga_account_id': f"ga_{ga_property_id}",
        'client_id': client_id,
        'ga_property_id': ga_property_id,
        'account_type': account_type,
        'credentials_file': credentials_file,
        'credential_kind': credential_kind,
        'created_date': datetime.now().isoformat(),
        'last_accessed': None,
        'status': 'active',
        'metadata': {
            'data_retrieval_count': 0,
            'last_data_retrieval': None,
            'total_rows_retrieved': 0
        }
    }

    log_info(f"Created GA account profile: {ga_property_id} for client: {client_id}")
    return profile


def save_ga_account_profile(profile: Dict[str, Any],
                           config_directory: str | None = None) -> str:
    """
    Save GA account profile to JSON file.

    Args:
        profile: GA account profile dictionary
        config_directory: Config root; defaults to ~/.siege_utilities

    Returns:
        Path to saved config file
    """
    config_dir = (pathlib.Path(config_directory) if config_directory is not None
                  else pathlib.Path.home() / ".siege_utilities") / "google_analytics"

    account_id = profile['ga_account_id']
    config_file = config_dir / f"ga_account_{account_id}.json"

    secure_write_text(config_file, json.dumps(profile, indent=2))

    log_info(f"Saved GA account profile to: {config_file}")
    return str(config_file)


def load_ga_account_profile(account_id: str,
                           config_directory: str | None = None) -> Optional[Dict[str, Any]]:
    """
    Load GA account profile from JSON file.

    Args:
        account_id: GA account ID to load
        config_directory: Config root; defaults to ~/.siege_utilities

    Returns:
        GA account profile dictionary or None if not found
    """
    config_dir = (pathlib.Path(config_directory) if config_directory is not None
                  else pathlib.Path.home() / ".siege_utilities") / "google_analytics"
    config_file = config_dir / f"ga_account_{account_id}.json"

    if not config_file.exists():
        return None

    try:
        with open(config_file, 'r', encoding='utf-8') as f:
            profile = json.load(f)

        log_info(f"Loaded GA account profile: {account_id}")
        return profile

    except (OSError, json.JSONDecodeError) as e:
        raise RuntimeError(
            f"Failed to load GA account profile {account_id}: {e}"
        ) from e


def list_ga_accounts_for_client(client_id: str,
                                config_directory: str | None = None) -> List[Dict[str, Any]]:
    """
    List all GA accounts associated with a client.

    Args:
        client_id: Client ID to search for
        config_directory: Config root; defaults to ~/.siege_utilities

    Returns:
        List of GA account profiles
    """
    config_dir = (pathlib.Path(config_directory) if config_directory is not None
                  else pathlib.Path.home() / ".siege_utilities") / "google_analytics"

    if not config_dir.exists():
        return []

    accounts = []
    for config_file in config_dir.glob("ga_account_*.json"):
        try:
            with open(config_file, 'r', encoding='utf-8') as f:
                profile = json.load(f)

            if profile.get('client_id') == client_id:
                accounts.append(profile)

        except (OSError, json.JSONDecodeError) as e:
            logger.error("Error reading GA account file %s: %s", config_file, e, exc_info=True)

    log_info(f"Found {len(accounts)} GA accounts for client: {client_id}")
    return accounts


def batch_retrieve_ga_data(client_id: str, start_date: str, end_date: str,
                          metrics: List[str], dimensions: List[str] = None,
                          output_format: str = 'pandas',
                          output_directory: str = "output/ga_data",
                          config_directory: str | None = None) -> Dict[str, Any]:
    """
    Batch retrieve GA data for all accounts associated with a client.

    Each account authenticates with the credential kind its profile records,
    or the kind inferred from its credential file.

    These failures are recorded for the account in ``errors`` and the batch
    moves on to the next account: a Google authentication error (including
    ``RefreshError``) or API error, a ``ValueError`` or ``KeyError`` (for
    example a credential file that is malformed JSON, not a JSON object, or
    missing fields), an ``OSError``, a ``ua`` or unknown ``account_type``,
    a missing credentials file, and an :class:`IncompleteReportError` (the
    report :meth:`get_ga4_data` could not fully paginate) — that account is
    recorded in ``errors`` and the batch continues, so earlier accounts'
    output files and the summary for the healthy accounts are still returned
    (#2136). Any other exception stops the batch.

    Args:
        client_id: Client ID to retrieve data for
        start_date: Start date for data retrieval
        end_date: End date for data retrieval
        metrics: List of metrics to retrieve
        dimensions: List of dimensions to retrieve
        output_format: Output format (pandas, spark, or both)
        output_directory: Directory to save output files
        config_directory: Config root the profiles were saved under; defaults
            to ~/.siege_utilities, as in :func:`save_ga_account_profile`

    Returns:
        Dictionary with retrieval results. ``success`` is False when any
        account failed; ``errors`` names each failed account.
    """
    try:
        # Get client's GA accounts
        accounts = list_ga_accounts_for_client(client_id, config_directory=config_directory)

        if not accounts:
            return {
                'success': False,
                'error': f'No GA accounts found for client: {client_id}',
                'accounts_processed': 0,
                'total_rows': 0
            }

        # Setup output directory
        from siege_utilities.files.validation import reject_unsafe_new_directory_names
        output_dir = pathlib.Path(output_directory)
        reject_unsafe_new_directory_names(output_dir)  # #2513: caller-supplied output_directory + its new parents
        output_dir.mkdir(parents=True, exist_ok=True)

        results = {
            'success': True,
            'client_id': client_id,
            'start_date': start_date,
            'end_date': end_date,
            'accounts_processed': 0,
            'total_rows': 0,
            'output_files': [],
            'errors': []
        }

        # Process each account
        for account in accounts:
            try:
                account_id = account['ga_account_id']
                account_type = account.get('account_type', 'ga4')
                # Universal Analytics has no API left; report it without
                # spending an authentication on it (#1472).
                if account_type == 'ua':
                    results['errors'].append(
                        f"Error processing account {account_id}: "
                        f"{_UA_SUNSET_MESSAGE}"
                    )
                    continue
                if account_type not in _ACCOUNT_TYPES:
                    results['errors'].append(
                        f"Error processing account {account_id}: "
                        f"unknown account_type {account_type!r}"
                    )
                    continue
                if account_type == 'both':
                    property_id = account['ga_property_id']
                    logger.warning(_both_is_ga4_message(property_id))

                # Load credentials and authenticate
                if not account.get('credentials_file'):
                    results['errors'].append(f"No credentials for account: {account['ga_account_id']}")
                    continue

                creds_path = pathlib.Path(account['credentials_file'])
                if not creds_path.exists():
                    results['errors'].append(f"Credentials file not found: {creds_path}")
                    continue
                connector = _connector_for_account(account, creds_path)

                df = connector.get_ga4_data(
                    account['ga_property_id'], start_date, end_date, metrics, dimensions
                )

                if not df.empty:
                    # Save data
                    output_file = output_dir / f"{account['ga_account_id']}_{start_date}_{end_date}.parquet"

                    if output_format in ['pandas', 'both']:
                        connector.save_as_pandas(df, str(output_file), 'parquet')
                        results['output_files'].append(str(output_file))

                    if output_format in ['spark', 'both'] and SPARK_AVAILABLE:
                        spark_output = output_dir / f"{account['ga_account_id']}_{start_date}_{end_date}_spark"
                        connector.save_as_spark(df, str(spark_output))
                        results['output_files'].append(str(spark_output))

                    results['total_rows'] += len(df)
                    results['accounts_processed'] += 1

                    log_info(f"Processed GA account: {account['ga_account_id']} - {len(df)} rows")

            # _GA_AUTH_ERRORS includes GoogleAuthError (and RefreshError),
            # so one rejected credential no longer aborts the batch (#1472).
            # IncompleteReportError (a RuntimeError subclass, caught explicitly
            # rather than by widening to RuntimeError) records one account's
            # incomplete report and moves on, instead of aborting the batch and
            # losing earlier accounts' summaries (#2136).
            except (*_GA_API_ERRORS, *_GA_AUTH_ERRORS, OSError,
                    json.JSONDecodeError, IncompleteReportError) as e:
                error_msg = f"Error processing account {account['ga_account_id']}: {e}"
                results['errors'].append(error_msg)
                logger.error("Error processing account %s", account['ga_account_id'], exc_info=True)

        results['success'] = not results['errors']
        log_info(f"Batch GA data retrieval completed: {results['accounts_processed']} accounts, {results['total_rows']} rows")
        return results

    except (OSError, KeyError, AttributeError) as e:
        raise RuntimeError(
            f"Batch GA data retrieval failed: {e}"
        ) from e


def create_ga_connector_with_service_account(service_account_data: Dict[str, Any] = None) -> GoogleAnalyticsConnector:
    """
    Create a GoogleAnalyticsConnector using service account authentication.

    Args:
        service_account_data: Service account credentials dict (optional, will try 1Password if None)

    Returns:
        GoogleAnalyticsConnector instance configured for service account auth
    """
    return GoogleAnalyticsConnector(
        auth_method="service_account",
        service_account_data=service_account_data
    )


def create_ga_connector_from_1password(item_title: str = "Google Analytics Service Account - Multi-Client Reporter") -> Optional[GoogleAnalyticsConnector]:
    """
    Create a GoogleAnalyticsConnector using service account from 1Password.

    .. deprecated::
        The auth mechanism (1Password) should not leak into an analytics API
        surface. Use the explicit two-step path instead:

        .. code-block:: python

            from siege_utilities.config import get_google_service_account_from_1password
            from siege_utilities.analytics import create_ga_connector_with_service_account

            data = get_google_service_account_from_1password(item_title)
            connector = create_ga_connector_with_service_account(data)

        This function will be removed in v4.0.0. See
        `docs/INTENT.md` (D1) and ELE-2442 for the rationale.

    Args:
        item_title: Title of the 1Password item containing service account

    Returns:
        GoogleAnalyticsConnector instance or None if failed
    """
    import warnings
    warnings.warn(
        "create_ga_connector_from_1password is deprecated and will be "
        "removed in v4.0.0; use get_google_service_account_from_1password() + "
        "create_ga_connector_with_service_account() explicitly. "
        "See docs/INTENT.md D1.",
        DeprecationWarning,
        stacklevel=2,
    )
    try:
        from ..config import get_google_service_account_from_1password
    except ImportError as e:
        logger.error("Could not import 1Password function: %s", e, exc_info=True)
        return None

    service_account_data = get_google_service_account_from_1password(item_title)
    return create_ga_connector_with_service_account(service_account_data)


def create_ga_connector_with_oauth2(client_id: str, client_secret: str,
                                   redirect_uri: Optional[str] = None) -> GoogleAnalyticsConnector:
    """
    Create a GoogleAnalyticsConnector using OAuth2 authentication.

    Args:
        client_id: OAuth2 client ID from Google Cloud Console
        client_secret: OAuth2 client secret from Google Cloud Console
        redirect_uri: OAuth2 redirect URI. Leave as ``None`` to use the
            localhost loopback redirect; the retired out-of-band URI is ignored
            with a ``DeprecationWarning``.

    Returns:
        GoogleAnalyticsConnector instance configured for OAuth2 auth
    """
    return GoogleAnalyticsConnector(
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=redirect_uri,
        auth_method="oauth2"
    )
