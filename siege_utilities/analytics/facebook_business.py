"""
Facebook Business Integration Module

This module provides comprehensive Facebook Business integration capabilities:
- Connect to Facebook Business accounts via OAuth2
- Retrieve data from Facebook Ads, Pages, and Business Manager
- Save data as Pandas or Spark dataframes
- Associate Facebook accounts with client profiles
- Batch data retrieval and processing
"""

import json
import logging
import pathlib

from datetime import datetime, timedelta, timezone
from typing import Dict, Any, Optional, List
import pandas as pd

from siege_utilities.files.secure_write import secure_write_text

logger = logging.getLogger(__name__)

try:
    import facebook_business
    from facebook_business.api import FacebookAdsApi
    from facebook_business.session import FacebookSession
    from facebook_business.adobjects.adaccount import AdAccount
    from facebook_business.adobjects.page import Page
    from facebook_business.adobjects.business import Business
    # Bind the adobjects.user submodule so the fully-qualified reference in
    # get_ad_accounts (facebook_business.adobjects.user.User) resolves. The SDK
    # does not import it transitively via adaccount/page/business (those import
    # User only inside methods), so without this get_ad_accounts raised
    # AttributeError: module 'facebook_business.adobjects' has no attribute
    # 'user' (#1918 item 5).
    import facebook_business.adobjects.user  # noqa: F401
    from facebook_business.exceptions import FacebookRequestError
    FACEBOOK_BUSINESS_AVAILABLE = True
    _FB_API_ERRORS = (FacebookRequestError, KeyError, ValueError)
except ImportError:
    FACEBOOK_BUSINESS_AVAILABLE = False
    _FB_API_ERRORS = (KeyError, ValueError)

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

__all__ = [
    "FacebookBusinessConnector",
    "batch_retrieve_facebook_data",
    "create_facebook_account_profile",
    "list_facebook_accounts_for_client",
    "load_facebook_account_profile",
    "save_facebook_account_profile",
]


def _page_insight_measured_day(end_time: str) -> str:
    """Return the measured day (YYYY-MM-DD) for a period=day Page Insights value.

    Facebook stamps each daily value with the end of its period. The end_time
    is normalized to UTC first, so equivalent instants get the same label on
    any host: a naive timestamp is read as UTC, never as host local time. One
    calendar day is then subtracted. An empty end_time stays empty rather than
    being given a fabricated date; an unparseable one raises ValueError.
    """
    if not end_time:
        return end_time
    moment = datetime.fromisoformat(end_time)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    measured_day = moment.astimezone(timezone.utc).date() - timedelta(days=1)
    return measured_day.isoformat()


class FacebookBusinessConnector:
    """Facebook Business connection and data retrieval manager."""

    def __init__(self, access_token: str, app_id: str = None, app_secret: str = None):
        """
        Initialize Facebook Business connector.

        Args:
            access_token: Facebook access token
            app_id: Facebook app ID (optional)
            app_secret: Facebook app secret (optional)
        """
        if not FACEBOOK_BUSINESS_AVAILABLE:
            raise ImportError("Facebook Business libraries not available. Install: pip install facebook-business")

        self.access_token = access_token
        self.app_id = app_id
        self.app_secret = app_secret
        # Own the session without replacing the SDK's process-wide default.
        self.api = FacebookAdsApi(FacebookSession(
            app_id=app_id, app_secret=app_secret, access_token=access_token,
        ))
        log_info("Initialized Facebook Business connector")

    def get_ad_accounts(self) -> List[Dict[str, Any]]:
        """
        Get list of accessible ad accounts.

        Returns:
            List of ad account information
        """
        try:
            me = facebook_business.adobjects.user.User(fbid='me', api=self.api)
            ad_accounts = me.get_ad_accounts()

            accounts = []
            for account in ad_accounts:
                account_data = {
                    'id': account['id'],
                    'name': account['name'],
                    'account_status': account['account_status'],
                    'currency': account['currency'],
                    'timezone_name': account['timezone_name']
                }
                accounts.append(account_data)

            log_info(f"Retrieved {len(accounts)} Facebook ad accounts")
            return accounts

        except (*_FB_API_ERRORS, AttributeError) as e:
            logger.error("Failed to retrieve ad accounts: %s", e, exc_info=True)
            raise

    def get_ad_insights(self, ad_account_id: str, start_date: str, end_date: str,
                        fields: List[str] = None, breakdowns: List[str] = None,
                        time_increment: "Any" = 1) -> pd.DataFrame:
        """
        Retrieve ad insights from Facebook Ads.

        Args:
            ad_account_id: Facebook ad account ID
            start_date: Start date (YYYY-MM-DD)
            end_date: End date (YYYY-MM-DD)
            fields: List of insight fields to retrieve; ad identifiers and dates
                are always included
            breakdowns: List of breakdowns to apply
            time_increment: row granularity passed to the Graph API. Default
                ``1`` = one row per day. Accepts an int number of days, or the
                Graph strings ``'all_days'`` / ``'monthly'``.
                ⚠️ Several default fields are **not additive across days** —
                ``reach`` (unique people), ``frequency`` (impressions per
                person), and the ratios ``cpm`` / ``cpc`` / ``ctr`` — so
                summing or averaging the daily rows does **not** give the
                range-level figure. To get a correct range-level value for
                those fields, request a coarser ``time_increment`` (e.g.
                ``'all_days'``) so the API aggregates server-side, rather than
                aggregating the daily rows yourself.

        Returns:
            Pandas DataFrame with ad insights at the requested granularity
            (daily by default), including ad_id, ad_name, date_start, and
            date_stop. Missing metrics are NaN.
        """
        try:
            if not fields:
                fields = [
                    'impressions', 'clicks', 'spend', 'reach', 'frequency',
                    'cpm', 'cpc', 'ctr', 'actions', 'action_values'
                ]
            fields = list(dict.fromkeys([
                *fields, 'ad_id', 'ad_name', 'date_start', 'date_stop',
            ]))

            ad_account = AdAccount(ad_account_id, api=self.api)
            insights = ad_account.get_insights(
                fields=fields,
                params={
                    'time_range': {
                        'since': start_date,
                        'until': end_date
                    },
                    'breakdowns': breakdowns or [],
                    'level': 'ad',
                    'time_increment': time_increment
                }
            )

            # Convert to DataFrame
            data = []
            for insight in insights:
                insight_data = {}
                for field in fields:
                    insight_data[field] = insight.get(field, float('nan'))

                # Add breakdown data
                if breakdowns:
                    for breakdown in breakdowns:
                        insight_data[f'breakdown_{breakdown}'] = insight.get(breakdown, '')

                data.append(insight_data)

            df = pd.DataFrame(data)
            log_info(f"Retrieved {len(df)} ad insights from account {ad_account_id}")
            return df

        except Exception as e:
            logger.error("Failed to retrieve ad insights: %s", e, exc_info=True)
            raise

    def get_page_insights(self, page_id: str, start_date: str, end_date: str,
                          metrics: List[str] = None) -> pd.DataFrame:
        """
        Retrieve page insights from Facebook Pages.

        Args:
            page_id: Facebook page ID
            start_date: Start date (YYYY-MM-DD)
            end_date: End date (YYYY-MM-DD)
            metrics: List of metrics to retrieve

        Returns:
            Pandas DataFrame with columns ``['date', *metrics]`` in requested
            order and one row per measured day. The date column is YYYY-MM-DD:
            end_time normalized to UTC (a naive end_time is read as UTC), minus
            one day, for period=day. Missing values and metric/day pairs are
            NaN; a known 0 stays 0. Returned metrics that were not requested
            are dropped, and an empty response gives a zero-row frame with the
            same columns.

        Raises:
            ValueError: an insight in the response has no metric name, even
                when its values list is empty; or a requested metric carries an
                unparseable ``end_time`` (the message names the page and metric).

        A requested metric absent from the response, and a returned metric that
        was not requested, are each logged at warning level (naming the metrics)
        rather than failing. A value entry with no ``end_time`` has no measured
        day and is dropped with a warning (naming the page and metric) rather
        than collapsed into a single ``''``-keyed row.
        """
        try:
            if not metrics:
                # Current Page Insights names supported by Graph v22.0+,
                # reviewed 2026-10-18; the installed Business SDK selects the
                # API version. Follows count followers, and post engagements
                # count interactions rather than unique engaged users.
                metrics = [
                    'page_media_view', 'page_post_engagements', 'page_follows',
                    'page_views_total', 'page_actions_post_reactions_total'
                ]

            page = Page(page_id, api=self.api)
            insights = page.get_insights(
                params={
                    # Page Insights expects comma-separated metric names; the
                    # SDK would JSON-encode a Python list.
                    'metric': ','.join(metrics),
                    'period': 'day',
                    'since': start_date,
                    'until': end_date
                }
            )

            # The response holds one insight object per metric, each with one
            # value entry per day. Key every value by its insight's own metric
            # name and its measured day; never collapse to values[0] or copy
            # one metric's number into another column (#1812, #1435).
            insight_list = list(insights)
            # Validate every name before projecting any value, so an unnamed
            # insight raises even when its values list is empty (#1474).
            for insight in insight_list:
                if not insight.get('name'):
                    raise ValueError(
                        f"Facebook Page Insights for page {page_id} returned an "
                        "insight without a metric name; its values cannot be attributed."
                    )
            requested = set(metrics)
            seen_metrics = set()
            dropped_metrics = []
            data_by_date = {}
            for insight in insight_list:
                metric = insight.get('name')
                if metric not in requested:
                    # Named but not requested: dropped without creating rows
                    # or reading its values. Logged below so a response that
                    # silently substitutes metric names is visible (#1918).
                    dropped_metrics.append(metric)
                    continue
                seen_metrics.add(metric)
                for entry in insight.get('values') or []:
                    raw_end_time = entry.get('end_time', '')
                    if not raw_end_time:
                        # #1918 item 6: an entry with no end_time has no measured
                        # day. Keying it by '' collapsed every such entry for the
                        # metric into a single row, with later values silently
                        # overwriting earlier ones. Drop it and warn instead of
                        # fabricating a row under an empty date.
                        log_warning(
                            f"Facebook Page Insights for page {page_id}, metric "
                            f"{metric!r}: dropping a value with no end_time "
                            f"(cannot assign it a measured day)."
                        )
                        continue
                    try:
                        date = _page_insight_measured_day(raw_end_time)
                    except ValueError as exc:
                        # Name the page and metric so an unparseable end_time on
                        # a REQUESTED metric is diagnosable, not a bare datetime
                        # message (#1918 item 2).
                        raise ValueError(
                            f"Facebook Page Insights for page {page_id}, metric "
                            f"{metric!r}: could not parse end_time "
                            f"{raw_end_time!r}: {exc}"
                        ) from exc
                    row = data_by_date.setdefault(date, {'date': date})
                    # A missing value is unavailable (NaN); a known 0 stays 0.
                    value = entry.get('value')
                    row[metric] = float('nan') if value is None else value

            # Observability (#1918 item 4): a dropped unrequested metric or an
            # absent requested metric is otherwise invisible — the only other
            # log line counts rows — so a misspelled/retired metric name just
            # yields an all-NaN column silently. Warn, naming the metrics.
            if dropped_metrics:
                log_warning(
                    f"Facebook Page Insights for page {page_id} returned "
                    f"{len(set(dropped_metrics))} metric(s) that were not "
                    f"requested; dropped without reading values: "
                    f"{sorted(set(dropped_metrics))}."
                )
            absent_metrics = requested - seen_metrics
            if absent_metrics:
                log_warning(
                    f"Facebook Page Insights for page {page_id}: "
                    f"{len(absent_metrics)} requested metric(s) absent from the "
                    f"response (all-NaN column): {sorted(absent_metrics)}."
                )

            # Fixed schema: 'date' plus the requested metrics in requested
            # order; an absent metric is a column of NaN and an empty or
            # unrequested-only response is a zero-row frame with this schema.
            df = pd.DataFrame(list(data_by_date.values()), columns=['date', *metrics])
            log_info(f"Retrieved {len(df)} page insights from page {page_id}")
            return df

        except Exception as e:
            logger.error("Failed to retrieve page insights: %s", e, exc_info=True)
            raise

    def get_business_insights(self, business_id: str, start_date: str, end_date: str,
                              metrics: List[str] = None) -> pd.DataFrame:
        """
        Retrieve business insights from Facebook Business Manager.

        Args:
            business_id: Facebook business ID
            start_date: Start date (YYYY-MM-DD)
            end_date: End date (YYYY-MM-DD)
            metrics: List of metrics to retrieve

        Returns:
            Pandas DataFrame with business insights. Missing metrics are NaN.
        """
        try:
            if not metrics:
                metrics = [
                    'spend', 'impressions', 'clicks', 'reach', 'frequency',
                    'cpm', 'cpc', 'ctr', 'actions', 'action_values'
                ]

            business = Business(business_id, api=self.api)
            insights = business.get_insights(
                fields=metrics,
                params={
                    'time_range': {
                        'since': start_date,
                        'until': end_date
                    },
                    'level': 'business'
                }
            )

            # Convert to DataFrame
            data = []
            for insight in insights:
                insight_data = {}
                for metric in metrics:
                    insight_data[metric] = insight.get(metric, float('nan'))
                data.append(insight_data)

            df = pd.DataFrame(data)
            log_info(f"Retrieved {len(df)} business insights from business {business_id}")
            return df

        except Exception as e:
            logger.error("Failed to retrieve business insights: %s", e, exc_info=True)
            raise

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
                .appName("FacebookBusinessData") \
                .getOrCreate()

        spark_df = spark_session.createDataFrame(df)
        spark_df.write.mode(mode).parquet(output_path)

        log_info(f"Saved DataFrame as Spark DataFrame to {output_path} with mode '{mode}'")


def create_facebook_account_profile(client_id: str, fb_account_id: str,
                                   account_type: str = 'ad_account',
                                   access_token: str = None) -> Dict[str, Any]:
    """
    Create a Facebook account profile linked to a client.

    Args:
        client_id: Client ID from client management system
        fb_account_id: Facebook account ID
        account_type: Type of FB account (ad_account, page, business)
        access_token: Facebook access token

    Returns:
        Facebook account profile dictionary
    """
    profile = {
        'fb_account_id': f"fb_{fb_account_id}",
        'client_id': client_id,
        'fb_account_id_raw': fb_account_id,
        'account_type': account_type,
        'access_token': access_token,
        'created_date': datetime.now().isoformat(),
        'last_accessed': None,
        'status': 'active',
        'metadata': {
            'data_retrieval_count': 0,
            'last_data_retrieval': None,
            'total_rows_retrieved': 0
        }
    }

    log_info(f"Created Facebook account profile: {fb_account_id} for client: {client_id}")
    return profile


def save_facebook_account_profile(profile: Dict[str, Any],
                                 config_directory: str | None = None) -> str:
    """
    Save Facebook account profile to JSON file.

    Args:
        profile: Facebook account profile dictionary
        config_directory: Config root; defaults to ~/.siege_utilities

    Returns:
        Path to saved config file
    """
    config_dir = (pathlib.Path(config_directory) if config_directory is not None
                  else pathlib.Path.home() / ".siege_utilities") / "facebook_business"

    account_id = profile['fb_account_id']
    config_file = config_dir / f"fb_account_{account_id}.json"

    secure_write_text(config_file, json.dumps(profile, indent=2))

    log_info(f"Saved Facebook account profile to: {config_file}")
    return str(config_file)


def load_facebook_account_profile(account_id: str,
                                 config_directory: str | None = None) -> Optional[Dict[str, Any]]:
    """
    Load Facebook account profile from JSON file.

    Args:
        account_id: Facebook account ID to load
        config_directory: Config root; defaults to ~/.siege_utilities

    Returns:
        Facebook account profile dictionary or None if not found
    """
    config_dir = (pathlib.Path(config_directory) if config_directory is not None
                  else pathlib.Path.home() / ".siege_utilities") / "facebook_business"
    config_file = config_dir / f"fb_account_{account_id}.json"

    if not config_file.exists():
        return None

    try:
        with open(config_file, 'r', encoding='utf-8') as f:
            profile = json.load(f)

        log_info(f"Loaded Facebook account profile: {account_id}")
        return profile

    except (OSError, json.JSONDecodeError) as e:
        raise RuntimeError(
            f"Failed to load Facebook account profile {account_id}: {e}"
        ) from e


def list_facebook_accounts_for_client(client_id: str,
                                     config_directory: str | None = None) -> List[Dict[str, Any]]:
    """
    List all Facebook accounts associated with a client.

    Args:
        client_id: Client ID to search for
        config_directory: Config root; defaults to ~/.siege_utilities

    Returns:
        List of Facebook account profiles
    """
    config_dir = (pathlib.Path(config_directory) if config_directory is not None
                  else pathlib.Path.home() / ".siege_utilities") / "facebook_business"

    if not config_dir.exists():
        return []

    accounts = []
    for config_file in config_dir.glob("fb_account_*.json"):
        try:
            with open(config_file, 'r', encoding='utf-8') as f:
                profile = json.load(f)

            if profile.get('client_id') == client_id:
                accounts.append(profile)

        except (OSError, json.JSONDecodeError) as e:
            logger.error("Error reading Facebook account file %s: %s", config_file, e, exc_info=True)

    log_info(f"Found {len(accounts)} Facebook accounts for client: {client_id}")
    return accounts


def batch_retrieve_facebook_data(client_id: str, start_date: str, end_date: str,
                                 data_types: List[str] = None, output_format: str = 'pandas',
                                 output_directory: str = "output/facebook_data",
                                 config_directory: str | None = None) -> Dict[str, Any]:
    """
    Batch retrieve Facebook data for all accounts associated with a client.

    Args:
        client_id: Client ID to retrieve data for
        start_date: Start date for data retrieval
        end_date: End date for data retrieval
        data_types: Types of data to retrieve (ad_account, page, business)
        output_format: Output format (pandas, spark, or both)
        output_directory: Directory to save output files
        config_directory: Config root for all account types; defaults to ~/.siege_utilities

    Returns:
        Dictionary with retrieval results
    """
    try:
        # Get client's Facebook accounts
        accounts = list_facebook_accounts_for_client(
            client_id, config_directory=config_directory,
        )

        if not accounts:
            return {
                'success': False,
                'error': f'No Facebook accounts found for client: {client_id}',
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

        _VALID_DATA_TYPES = {'ad_account', 'page', 'business'}
        if data_types is not None:
            unknown = set(data_types) - _VALID_DATA_TYPES
            if unknown:
                import warnings
                warnings.warn(
                    f"batch_retrieve_facebook_data: unrecognized data_types "
                    f"{sorted(unknown)}; valid values are {sorted(_VALID_DATA_TYPES)}",
                    stacklevel=2,
                )

        # Process each account
        for account in accounts:
            try:
                # Skip accounts whose type doesn't match the requested data_types
                if data_types is not None and account['account_type'] not in data_types:
                    continue

                # Load access token
                if not account.get('access_token'):
                    results['errors'].append(f"No access token for account: {account['fb_account_id']}")
                    continue

                # Create connector
                connector = FacebookBusinessConnector(account['access_token'])

                # Retrieve data based on account type
                if account['account_type'] == 'ad_account':
                    df = connector.get_ad_insights(
                        account['fb_account_id_raw'], start_date, end_date
                    )
                elif account['account_type'] == 'page':
                    df = connector.get_page_insights(
                        account['fb_account_id_raw'], start_date, end_date
                    )
                elif account['account_type'] == 'business':
                    df = connector.get_business_insights(
                        account['fb_account_id_raw'], start_date, end_date
                    )
                else:
                    results['errors'].append(f"Unknown account type: {account['account_type']}")
                    continue

                if not df.empty:
                    # Save data
                    output_file = output_dir / f"{account['fb_account_id']}_{start_date}_{end_date}.parquet"

                    if output_format in ['pandas', 'both']:
                        connector.save_as_pandas(df, str(output_file), 'parquet')
                        results['output_files'].append(str(output_file))

                    if output_format in ['spark', 'both'] and SPARK_AVAILABLE:
                        spark_output = output_dir / f"{account['fb_account_id']}_{start_date}_{end_date}_spark"
                        connector.save_as_spark(df, str(spark_output))
                        results['output_files'].append(str(spark_output))

                    results['total_rows'] += len(df)
                    results['accounts_processed'] += 1

                    log_info(f"Processed Facebook account: {account['fb_account_id']} - {len(df)} rows")

            except (*_FB_API_ERRORS, OSError, TypeError) as e:
                error_msg = f"Error processing account {account['fb_account_id']}: {e}"
                results['errors'].append(error_msg)
                logger.error("Error processing account %s", account['fb_account_id'], exc_info=True)

        log_info(f"Batch Facebook data retrieval completed: {results['accounts_processed']} accounts, {results['total_rows']} rows")
        return results

    except (OSError, KeyError, AttributeError) as e:
        raise RuntimeError(
            f"Batch Facebook data retrieval failed: {e}"
        ) from e
