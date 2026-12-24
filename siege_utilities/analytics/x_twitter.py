"""
X (Twitter) API v2 analytics connector.

Provides read-only access to X/Twitter account and tweet metrics via
the X API v2. Implements :class:`SocialMediaProtocol` for cross-platform
reporting composition.

X API uses pay-per-use pricing — reads cost $0.005/call. This connector
tracks estimated costs and supports a configurable budget cap to prevent
runaway API charges.

Requires an X API Bearer token (app-only auth) or OAuth 2.0 PKCE user
token. Basic access tier provides 100 reads/month free; pay-per-use
scales to 2M reads/month.
"""

from __future__ import annotations

import json
import logging
import pathlib
import re
import time
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from math import isfinite
from typing import Any, Mapping
from urllib.parse import quote

import pandas as pd

try:
    import requests

    REQUESTS_AVAILABLE = True
except ImportError:  # pragma: no cover
    REQUESTS_AVAILABLE = False

from siege_utilities.analytics._social_protocol import (
    SocialMediaAuthError,
    SocialMediaError,
    SocialMediaRateLimitError,
)

from siege_utilities.files.secure_write import secure_write_text

log = logging.getLogger(__name__)

# X API v2 is the current/primary version; the version number lives in the
# request path (https://api.x.com/2/...). Reviewed against the X API v2 docs
# (docs.x.com/x-api, OpenAPI spec 2.166) on 2026-12-24: v2 is the only
# supported version and carries no announced retirement — the legacy v1.1 and
# enterprise APIs are the ones being retired, not v2. Unlike Meta's Graph API
# (see instagram.API_VERSION / facebook_business), X does not date-stamp
# version retirements, so there is no expiry to track. The default
# `user.fields` / `tweet.fields` / `public_metrics` selections below are v2
# field names (#1836).
API_VERSION = "2"
BASE_URL = f"https://api.x.com/{API_VERSION}"
DEFAULT_TIMEOUT = 30
DEFAULT_RETRY_ATTEMPTS = 3
DEFAULT_RETRY_BACKOFF = 2.0
DEFAULT_MAX_RETRY_WAIT = 900.0
COST_PER_READ = 0.005
_POST_COLUMNS = [
    "id", "platform", "post_type", "text", "media_url", "published_at", "permalink",
    "retweet_count", "reply_count", "like_count", "quote_count", "bookmark_count",
    "impression_count", "metrics",
]

__all__ = [
    "XTwitterConnector",
    "create_x_account_profile",
    "load_x_account_profile",
    "save_x_account_profile",
]


class XTwitterConnector:
    """X/Twitter API v2 connector implementing SocialMediaProtocol.

    Set ``user_context=True`` only with an OAuth user token to request
    non-public and organic post insights. App-only tokens request public
    metrics by default.

    User/post IDs accept 1 to 19 ASCII digits; usernames accept 1 to 15
    ASCII letters, digits or underscores. Invalid identifiers raise ValueError.
    Retry hints above ``max_retry_wait`` (900 seconds by default) raise
    SocialMediaRateLimitError without sleeping. Backoff waits use the same cap.

    Usage::

        from siege_utilities.analytics.x_twitter import XTwitterConnector

        conn = XTwitterConnector(
            bearer_token=os.environ["X_BEARER_TOKEN"],
            username="siege_analytics",
            budget_limit=10.00,
        )
        conn.authenticate()
        info = conn.get_account_info()
        tweets = conn.get_posts(date(2026, 1, 1), date(2026, 6, 1))
        print(f"Estimated API cost: ${conn.estimated_cost:.2f}")
    """

    def __init__(
        self,
        bearer_token: str,
        *,
        username: str | None = None,
        user_id: str | None = None,
        user_context: bool = False,
        budget_limit: float | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        retry_attempts: int = DEFAULT_RETRY_ATTEMPTS,
        retry_backoff: float = DEFAULT_RETRY_BACKOFF,
        max_retry_wait: float = DEFAULT_MAX_RETRY_WAIT,
    ) -> None:
        if not REQUESTS_AVAILABLE:  # pragma: no cover
            raise ImportError(
                "XTwitterConnector requires `requests`. "
                "Install via `pip install siege-utilities`."
            )
        if not bearer_token:
            raise ValueError("bearer_token is required.")
        if not isfinite(max_retry_wait) or max_retry_wait < 0:
            raise ValueError("max_retry_wait must be finite and nonnegative.")
        if not isfinite(retry_backoff) or retry_backoff < 0:
            raise ValueError("retry_backoff must be finite and nonnegative.")

        self._bearer_token = bearer_token
        self._username = username
        self._user_id = user_id
        self._user_context = user_context
        self._budget_limit = budget_limit
        self._estimated_cost = 0.0
        self._timeout = timeout
        self._retry_attempts = max(1, retry_attempts)
        self._retry_backoff = retry_backoff
        self._max_retry_wait = max_retry_wait
        self._authenticated = False
        self._session = requests.Session()
        self._session.headers.update({
            "Authorization": f"Bearer {bearer_token}",
            "Accept": "application/json",
            "User-Agent": "siege_utilities/XTwitterConnector",
        })
        log.info("XTwitterConnector initialised")

    def close(self) -> None:
        """Close the underlying HTTP session."""
        self._session.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    # ------------------------------------------------------------------
    # SocialMediaProtocol implementation
    # ------------------------------------------------------------------

    @property
    def platform_name(self) -> str:
        return "x_twitter"

    @property
    def estimated_cost(self) -> float:
        """Running total of estimated API costs in USD."""
        return self._estimated_cost

    def reset_cost_tracking(self) -> None:
        """Reset the estimated cost accumulator to zero."""
        self._estimated_cost = 0.0

    def authenticate(self) -> None:
        """Validate bearer token and resolve user ID."""
        if self._user_id is not None:
            user_id = self._validate_identifier(self._user_id)
            data = self._request("GET", f"/users/{quote(user_id, safe='')}", params={
                "user.fields": "username,id",
            })
            user = data.get("data", {})
            if not user:
                raise SocialMediaAuthError(
                    f"User {self._user_id} not found or token lacks access."
                )
            self._username = user.get("username", self._username)
            self._authenticated = True
            log.info("Authenticated as @%s (id=%s)", self._username, self._user_id)
            return

        if self._username is not None:
            username = self._validate_identifier(self._username, username=True)
            data = self._request("GET", f"/users/by/username/{quote(username, safe='')}", params={
                "user.fields": "id,username",
            })
            user = data.get("data", {})
            if not user:
                raise SocialMediaAuthError(
                    f"User @{self._username} not found or token lacks access."
                )
            self._user_id = user["id"]
            self._authenticated = True
            log.info("Authenticated as @%s (id=%s)", self._username, self._user_id)
            return

        data = self._request("GET", "/users/me", params={
            "user.fields": "id,username",
        })
        user = data.get("data", {})
        if not user:
            raise SocialMediaAuthError(
                "Bearer token does not support /users/me (app-only tokens "
                "require a username or user_id parameter)."
            )
        self._user_id = user["id"]
        self._username = user.get("username")
        self._authenticated = True
        log.info("Authenticated as @%s (id=%s)", self._username, self._user_id)

    def is_connected(self) -> bool:
        return self._authenticated

    def get_account_info(self) -> dict[str, Any]:
        """Account metadata: username, followers, tweet count, verified status."""
        self._ensure_connected()
        user_id = self._validate_identifier(self._user_id)
        data = self._request("GET", f"/users/{quote(user_id, safe='')}", params={
            "user.fields": (
                "username,name,description,profile_image_url,"
                "public_metrics,verified,created_at,location,url"
            ),
        })
        user = data.get("data", {})
        metrics = user.pop("public_metrics", {})
        user.update({
            "followers_count": metrics.get("followers_count"),
            "following_count": metrics.get("following_count"),
            "tweet_count": metrics.get("tweet_count"),
            "listed_count": metrics.get("listed_count"),
            "like_count": metrics.get("like_count"),
        })
        return user

    def get_account_insights(
        self,
        start_date: date,
        end_date: date,
        metrics: list[str] | None = None,
    ) -> pd.DataFrame:
        """Account-level metrics snapshot.

        X API v2 does not provide historical time-series for account
        metrics. This returns a single-row DataFrame with the current
        public_metrics as a point-in-time snapshot labelled with the UTC
        date. For trend analysis, call periodically and store results
        externally. Unavailable metrics are null, including requested keys
        absent from X.
        """
        self._ensure_connected()
        info = self.get_account_info()
        # X API v2 `public_metrics` keys for a user object (see API_VERSION).
        metric_keys = metrics or [
            "followers_count", "following_count", "tweet_count",
            "listed_count", "like_count",
        ]
        row = {"date": datetime.now(timezone.utc).date().isoformat()}
        for k in metric_keys:
            row[k] = info.get(k)
        return pd.DataFrame([row])

    def get_posts(
        self,
        start_date: date,
        end_date: date,
        *,
        limit: int | None = None,
    ) -> pd.DataFrame:
        """Tweets published in the given date range.

        The window covers the UTC calendar days ``start_date`` through
        ``end_date``: ``start_time`` is 00:00:00Z on ``start_date`` and
        ``end_time`` is 23:59:59Z on ``end_date``, whatever the host
        timezone is. This matches the UTC date that labels
        :meth:`get_account_insights`.

        ``limit=0`` returns an empty frame with the post columns without
        authentication or API requests. ``None`` retrieves all matching tweets.
        ``published_at`` is UTC-aware (NaT if unavailable); ``metrics`` holds
        the available public metrics alongside the existing count columns.

        Return collected tweets with a warning if a later page exhausts rate
        limit retries. First-page failures and other errors propagate.
        """
        if limit == 0:
            return self._tweets_to_dataframe([])
        self._ensure_connected()
        user_id = self._validate_identifier(self._user_id)
        all_tweets: list[dict[str, Any]] = []
        max_results = max(5, min(limit or 100, 100))

        # Aware UTC bounds (#1444), formatted with the "Z" suffix X expects.
        start_utc = datetime.combine(start_date, datetime.min.time(), timezone.utc)
        end_utc = datetime.combine(end_date, datetime.max.time(), timezone.utc)
        params: dict[str, Any] = {
            # X API v2 tweet-object field names (see API_VERSION).
            "tweet.fields": "created_at,public_metrics,text,entities",
            "max_results": max_results,
            "start_time": start_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "end_time": end_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }

        next_token = None
        while True:
            if next_token:
                params["pagination_token"] = next_token

            try:
                data = self._request("GET", f"/users/{quote(user_id, safe='')}/tweets", params=params)
            except SocialMediaRateLimitError:
                if not all_tweets:
                    raise
                log.warning(
                    "X rate limit exhausted; returning partial results (%d tweets)",
                    len(all_tweets),
                )
                break
            tweets = data.get("data", [])
            if not tweets:
                break

            for tweet in tweets:
                all_tweets.append(tweet)
                if limit and len(all_tweets) >= limit:
                    return self._tweets_to_dataframe(all_tweets)

            meta = data.get("meta", {})
            next_token = meta.get("next_token")
            if not next_token:
                break

        return self._tweets_to_dataframe(all_tweets)

    def get_post_insights(
        self,
        post_id: str,
        metrics: list[str] | None = None,
    ) -> pd.DataFrame:
        """Tweet metrics with public, then non-public, then organic precedence.

        Non-public and organic metrics require a user-context token and
        ``user_context=True`` on the connector.
        """
        self._ensure_connected()
        post_id = self._validate_identifier(post_id)
        fields = "public_metrics,created_at"
        if self._user_context:
            fields += ",non_public_metrics,organic_metrics"
        data = self._request("GET", f"/tweets/{quote(post_id, safe='')}", params={
            "tweet.fields": fields,
        })
        tweet = data.get("data", {})
        combined: dict[str, Any] = {}
        for group in ("public_metrics", "non_public_metrics", "organic_metrics"):
            for key, value in (tweet.get(group) or {}).items():
                combined.setdefault(key, value)

        rows: list[dict[str, Any]] = []
        metric_keys = metrics or list(combined.keys())
        for key in metric_keys:
            if key in combined:
                rows.append({
                    "metric": key,
                    "value": combined[key],
                    "period": "lifetime",
                })

        return pd.DataFrame(rows)

    # ------------------------------------------------------------------
    # HTTP plumbing
    # ------------------------------------------------------------------

    @staticmethod
    def _validate_identifier(value: Any, *, username: bool = False) -> str:
        pattern = r"[A-Za-z0-9_]{1,15}" if username else r"[0-9]{1,19}"
        text = str(value)
        if not re.fullmatch(pattern, text):
            kind = "username" if username else "user/post ID"
            raise ValueError(f"Invalid X {kind} format.")
        return text

    def _within_wait_budget(self, waited: float, delay: float) -> bool:
        """Whether sleeping ``delay`` more keeps this request within max_retry_wait.

        Written as ``<=`` so a NaN delay fails closed.
        """
        return waited + delay <= self._max_retry_wait

    def _backoff_delay(self, attempt: int) -> float:
        try:
            return min(self._retry_backoff ** attempt, self._max_retry_wait)
        except OverflowError:
            return self._max_retry_wait

    def _ensure_connected(self) -> None:
        if not self._authenticated:
            raise SocialMediaAuthError(
                "Not authenticated. Call authenticate() first."
            )

    def _check_budget(self) -> None:
        if self._budget_limit is not None and self._estimated_cost >= self._budget_limit:
            raise SocialMediaError(
                f"API budget limit reached: ${self._estimated_cost:.2f} "
                f"(limit: ${self._budget_limit:.2f}). Call reset_cost_tracking() "
                f"to continue or increase budget_limit."
            )

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Send an authenticated request to the X API v2.

        The budget cap is checked before every attempt, including retries after
        a 429, 5xx or transport error, so no request is sent once the estimated
        cost has reached ``budget_limit``.
        """
        url = f"{BASE_URL}/{path.lstrip('/')}"
        req_params = dict(params) if params else {}
        last_exc: BaseException | None = None
        # max_retry_wait bounds the total sleep across this request's retries.
        waited = 0.0
        attempts_made = 0

        for attempt in range(1, self._retry_attempts + 1):
            self._check_budget()
            attempts_made = attempt
            try:
                resp = self._session.request(
                    method, url,
                    params=req_params,
                    timeout=self._timeout,
                )
            except requests.exceptions.RequestException as exc:
                last_exc = exc
                log.warning(
                    "X API %s %s attempt %d/%d failed: %s",
                    method, url, attempt, self._retry_attempts, exc,
                )
                if attempt < self._retry_attempts:
                    delay = self._backoff_delay(attempt)
                    if not self._within_wait_budget(waited, delay):
                        break
                    waited += delay
                    time.sleep(delay)
                continue

            self._estimated_cost += COST_PER_READ

            if resp.status_code in (401, 403):
                error_msg = self._extract_error_message(resp)
                raise SocialMediaAuthError(
                    f"X API {resp.status_code}: {error_msg}"
                )

            if resp.status_code == 429:
                retry_after = self._parse_retry_after(resp)
                error = SocialMediaRateLimitError(
                    f"X API rate limit hit on {method} {path}.",
                    retry_after=retry_after,
                )
                if attempt == self._retry_attempts or (
                    retry_after is not None and retry_after > self._max_retry_wait
                ):
                    raise error
                delay = retry_after if retry_after is not None else self._backoff_delay(attempt)
                if not self._within_wait_budget(waited, delay):
                    raise error
                waited += delay
                log.warning(
                    "X rate limit on %s %s attempt %d/%d; retrying in %s seconds",
                    method, path, attempt, self._retry_attempts, delay,
                )
                time.sleep(delay)
                continue

            if 500 <= resp.status_code < 600:
                last_exc = SocialMediaError(
                    f"X API {resp.status_code} on {method} {path}."
                )
                log.warning(
                    "X API %s %s 5xx %d attempt %d/%d",
                    method, url, resp.status_code, attempt, self._retry_attempts,
                )
                if attempt < self._retry_attempts:
                    delay = self._backoff_delay(attempt)
                    if not self._within_wait_budget(waited, delay):
                        break
                    waited += delay
                    time.sleep(delay)
                continue

            if not (200 <= resp.status_code < 300):
                error_msg = self._extract_error_message(resp)
                raise SocialMediaError(
                    f"X API {resp.status_code}: {error_msg}"
                )

            try:
                result = resp.json()
            except ValueError as exc:
                raise SocialMediaError(
                    f"X API returned non-JSON on {method} {path}: "
                    f"{resp.text[:200]!r}"
                ) from exc

            remaining = resp.headers.get("x-rate-limit-remaining")
            if remaining is not None:
                try:
                    r = int(remaining)
                    if r <= 5:
                        log.warning("X API rate limit nearly exhausted: %d remaining", r)
                except ValueError:
                    pass

            log.debug(
                "X API %s %s → %d (est. cost: $%.3f)",
                method, path, resp.status_code, self._estimated_cost,
            )
            return result

        raise SocialMediaError(
            f"X API {method} {path} failed after {attempts_made} "
            f"attempts: {last_exc}"
        )

    @staticmethod
    def _extract_error_message(resp: requests.Response) -> str:
        try:
            body = resp.json()
            if "detail" in body:
                return body["detail"]
            errors = body.get("errors", [])
            if errors:
                return errors[0].get("message", resp.text[:200])
            return body.get("title", resp.text[:200])
        except ValueError:
            return resp.text[:200]

    @staticmethod
    def _parse_retry_after(resp: requests.Response) -> float | None:
        header = resp.headers.get("Retry-After")
        if header:
            try:
                delay = float(header)
            except ValueError:
                try:
                    retry_at = parsedate_to_datetime(header)
                    # A "-0000" zone parses as naive; HTTP dates are UTC.
                    if retry_at.tzinfo is None:
                        retry_at = retry_at.replace(tzinfo=timezone.utc)
                    delay = retry_at.timestamp() - time.time()
                    # A date already past gives no wait hint; use the backoff.
                    if delay <= 0:
                        delay = None
                except (ValueError, TypeError, OverflowError):
                    delay = None
            if delay is not None and isfinite(delay):
                return max(0.0, delay)
        reset = resp.headers.get("x-rate-limit-reset")
        if reset:
            try:
                reset_ts = int(reset)
                wait = reset_ts - int(time.time())
                return max(1.0, float(wait))
            except OverflowError:
                return float("inf")
            except ValueError:
                pass
        return None

    # ------------------------------------------------------------------
    # DataFrame helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _tweets_to_dataframe(tweets: list[dict[str, Any]]) -> pd.DataFrame:
        rows: list[dict[str, Any]] = []
        for t in tweets:
            metrics = dict(t.get("public_metrics") or {})
            rows.append({
                "id": t.get("id"),
                "platform": "x_twitter",
                "post_type": "tweet",
                "text": t.get("text"),
                "media_url": None,
                "published_at": t.get("created_at"),
                "permalink": f"https://x.com/i/status/{t.get('id')}" if t.get("id") else None,
                "retweet_count": metrics.get("retweet_count"),
                "reply_count": metrics.get("reply_count"),
                "like_count": metrics.get("like_count"),
                "quote_count": metrics.get("quote_count"),
                "bookmark_count": metrics.get("bookmark_count"),
                "impression_count": metrics.get("impression_count"),
                "metrics": metrics,
            })
        df = pd.DataFrame(rows, columns=_POST_COLUMNS)
        df["published_at"] = pd.to_datetime(df["published_at"], format="ISO8601", utc=True, errors="coerce")
        if not df.empty:
            log.info("Retrieved %d tweets (est. cost: accumulated in connector)", len(df))
        return df


# ---------------------------------------------------------------------------
# Profile management
# ---------------------------------------------------------------------------


def create_x_account_profile(
    client_id: str,
    username: str,
    bearer_token: str,
) -> dict[str, Any]:
    """Create an X/Twitter account profile linked to a client."""
    return {
        "x_account_id": f"x_{username}",
        "client_id": client_id,
        "username": username,
        "bearer_token": bearer_token,
        "platform": "x_twitter",
        "created_at": datetime.now().isoformat(),
    }


def save_x_account_profile(
    profile: dict[str, Any],
    config_directory: str | None = None,
) -> str:
    """Save X/Twitter account profile to JSON under ~/.siege_utilities/x_twitter by default."""
    config_dir = (pathlib.Path(config_directory) if config_directory is not None
                  else pathlib.Path.home() / ".siege_utilities") / "x_twitter"

    account_id = profile["x_account_id"]
    config_file = config_dir / f"x_account_{account_id}.json"

    secure_write_text(config_file, json.dumps(profile, indent=2))

    log.info("Saved X/Twitter profile to %s", config_file)
    return str(config_file)


def load_x_account_profile(
    account_id: str,
    config_directory: str | None = None,
) -> dict[str, Any] | None:
    """Load X/Twitter account profile from JSON file."""
    config_dir = (pathlib.Path(config_directory) if config_directory is not None
                  else pathlib.Path.home() / ".siege_utilities") / "x_twitter"
    config_file = config_dir / f"x_account_{account_id}.json"

    if not config_file.exists():
        return None

    with open(config_file, "r", encoding="utf-8") as f:
        return json.load(f)
