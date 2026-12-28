"""
Social media report generator.

Composes data from multiple :class:`SocialMediaProtocol` connectors into
unified cross-platform PDF reports. Follows the same pattern as
:class:`AnalyticsReportGenerator` for GA data.
"""

from __future__ import annotations

import logging
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from siege_utilities.analytics._social_protocol import (
    SocialMediaError,
    SocialMediaRateLimitError,
)
from siege_utilities.reporting.chart_generator import ChartGenerator
from siege_utilities.reporting.report_generator import ReportGenerator
from siege_utilities.reporting._facade_content import _render_facade_report

log = logging.getLogger(__name__)

__all__ = [
    "SocialMediaReportGenerator",
]


def _known_sum(values) -> Any:
    """Sum available values, preserving unknown when none are available."""
    known = [value for value in values if pd.notna(value)]
    return sum(known) if known else None


def _format_metric(value: Any, spec: str = ",") -> str:
    if not pd.notna(value):
        return "unavailable"
    # A count column that also holds a missing value is float (Python float,
    # numpy float64, or numpy float32 from a nullable Float32 column), so a
    # known count of 7 arrives as 7.0; render integral values as integers
    # unless the caller asked for an explicit precision.
    if "." not in spec and isinstance(value, (float, np.floating)) and float(value).is_integer():
        value = int(value)
    return format(value, spec)


def _retrieval_error(operation: str, platform: str, exc: Exception) -> SocialMediaError:
    """Name the platform, operation and error type without the error's text.

    Connector errors can carry request URLs or headers with access tokens, so
    their text is never copied. Callers raise this ``from None`` and then clear
    its ``__context__``, so the original error is neither chained into
    tracebacks nor reachable from the raised error.

    The failure is logged at WARNING with the same non-secret fields so an
    operator sees more than the raised type name (#1915b). When the underlying
    error is a :class:`SocialMediaRateLimitError`, its ``retry_after`` back-off
    hint is carried onto the returned error (a number, not secret-bearing text)
    so a caller can honor the platform's throttle instead of losing it.
    """
    message = f"Failed to get {operation} from {platform} ({type(exc).__name__})"
    log.warning("Social media retrieval failed: %s", message)
    if isinstance(exc, SocialMediaRateLimitError) and exc.retry_after is not None:
        return SocialMediaRateLimitError(message, retry_after=exc.retry_after)
    return SocialMediaError(message)


def _numeric_likes(posts: pd.DataFrame) -> pd.Series:
    """Like counts as numbers; unparseable, missing or infinite counts become NaN.

    Mirrors the finiteness floor in ``_numeric_count`` (#1915a). ``pd.to_numeric``
    turns the text ``"inf"``/``"Infinity"`` into ``float("inf")``; left in place
    it reaches ``int(total)`` in the engagement chart and
    ``int(likes_by_position.iloc[...])`` in the top-post insight, where
    ``int(float("inf"))`` raises ``OverflowError``. A non-finite like count is
    not a known value, so treat it as missing like a coerce failure.
    """
    likes = pd.to_numeric(posts.get("like_count", pd.Series(dtype=float)), errors="coerce")
    return likes.where(np.isfinite(likes), other=np.nan)


def _numeric_count(value: Any) -> int | float | None:
    """An account count as a number; missing, unparseable or infinite counts become None.

    Connectors may return counts as text (``"1200"``), so every report section
    reads counts through this helper instead of the raw value. A known count is
    finite: ``inf``/``-inf`` (numeric or text such as ``"inf"``) is unavailable,
    never a known value or 0. Only floating values can be infinite, so integers
    are never converted to float for this check.

    Inherited ``pd.to_numeric`` limits (#1915d): a very large integer is coerced
    through a float, so magnitudes above ~2**53 lose precision (for example
    ``10**30`` becomes ``1000000000000000019884624838656``) — acceptable for a
    display count, not for exact arithmetic. A Python ``int`` above the float
    range (for example ``10**400``, far beyond any real follower count) cannot be
    converted to a float at all; rather than let that ``OverflowError`` crash
    report generation it is treated as unavailable (``None``), consistent with
    the ``inf`` case. (Tie-breaking when two platforms share the largest audience
    is a separate concern handled in the largest-audience insight, which keeps
    the first platform in input order.)
    """
    try:
        number = pd.to_numeric(pd.Series([value], dtype=object), errors="coerce").iloc[0]
    except OverflowError:
        # An int beyond the float range (e.g. 10**400) is not a representable
        # count; treat it as unavailable rather than crashing (#1915d).
        return None
    if pd.isna(number):
        return None
    if isinstance(number, (float, np.floating)) and not np.isfinite(number):
        return None
    return int(number) if float(number).is_integer() else float(number)


def _followers(info: dict[str, Any]) -> int | float | None:
    return _numeric_count(info.get("followers_count"))


def _following(info: dict[str, Any]) -> int | float | None:
    return _numeric_count(info.get("following_count", info.get("follows_count")))


class SocialMediaReportGenerator:
    """Cross-platform social media report builder.

    Accepts a list of SocialMediaProtocol connectors, pulls data from
    each, normalizes into comparable shapes, and produces PDF
    reports via existing reporting infrastructure.

    Usage::

        from siege_utilities.reporting import SocialMediaReportGenerator
        from siege_utilities.analytics import InstagramConnector, XTwitterConnector

        ig = InstagramConnector(access_token=os.environ["META_TOKEN"])
        ig.authenticate()
        tw = XTwitterConnector(bearer_token=os.environ["X_TOKEN"], username="acme")
        tw.authenticate()

        gen = SocialMediaReportGenerator("Acme Corp")
        report = gen.create_social_media_report(
            connectors=[ig, tw],
            start_date=date(2026, 1, 1),
            end_date=date(2026, 6, 1),
        )
    """

    def __init__(
        self,
        client_name: str,
        output_dir: Path | None = None,
        branding_config: dict[str, Any] | None = None,
        fetch_remote_assets: bool = False,
    ) -> None:
        """Initialize the social media report generator.

        Args:
            client_name: Name of the client for branding.
            output_dir: Directory for output reports.
            branding_config: Branding dictionary passed to ``ReportGenerator``;
                ``None`` looks the branding up by ``client_name``.
            fetch_remote_assets: Download ``http(s)`` logo URLs when building
                the PDF; off by default, so builds make no network calls.

        Raises:
            TypeError: If ``branding_config`` is neither None nor a dict.
            BrandingConfigError: If the branding has a malformed entry.
        """
        self.client_name = client_name
        self.output_dir = output_dir or Path.cwd() / "reports"
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.report_generator = ReportGenerator(
            client_name, output_dir,
            branding_config=branding_config, fetch_remote_assets=fetch_remote_assets,
        )
        self.chart_generator = ChartGenerator()

    def create_social_media_report(
        self,
        connectors: list[Any],
        start_date: date,
        end_date: date,
        title: str = "",
        *,
        posts_limit: int = 50,
    ) -> Path:
        """Generate a cross-platform social media PDF report.

        Args:
            connectors: Authenticated SocialMediaProtocol instances.
            start_date: Inclusive start of the reporting window.
            end_date: Inclusive end of the reporting window.
            title: Custom report title. Defaults to
                ``"Social Media Report — {client_name}"``.
            posts_limit: Positive maximum number of posts to request from each
                platform's connector. Defaults to 50. Connectors promise only
                this maximum, not which posts within the reporting window or in
                what order, so post counts, likes, rankings and averages
                describe the returned sample, not the full reporting window.

        Returns:
            Path to the generated PDF.

        Raises:
            SocialMediaError: if any connector fails during data retrieval.
            ValueError: if posts_limit is not a positive integer.
        """
        if isinstance(posts_limit, bool) or not isinstance(posts_limit, int) or posts_limit <= 0:
            raise ValueError("posts_limit must be a positive integer")
        if not title:
            title = f"Social Media Report — {self.client_name}"

        platform_data = self._collect_platform_data(connectors, start_date, end_date, posts_limit)
        report_data = self._build_report_data(platform_data, start_date, end_date, posts_limit)

        report_path = _render_facade_report(self.report_generator, report_data, title)
        log.info("Social media report created: %s", report_path)
        return report_path

    # ------------------------------------------------------------------
    # Data collection
    # ------------------------------------------------------------------

    def _collect_platform_data(
        self,
        connectors: list[Any],
        start_date: date,
        end_date: date,
        posts_limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Pull data from each connector and return normalized dicts."""
        results: list[dict[str, Any]] = []
        for conn in connectors:
            platform = conn.platform_name
            log.info("Collecting data from %s", platform)

            try:
                try:
                    account_info = conn.get_account_info()
                except Exception as exc:
                    raise _retrieval_error("account info", platform, exc) from None

                try:
                    insights_df = conn.get_account_insights(start_date, end_date)
                except Exception as exc:
                    raise _retrieval_error("account insights", platform, exc) from None

                try:
                    posts_df = conn.get_posts(start_date, end_date, limit=posts_limit)
                except Exception as exc:
                    raise _retrieval_error("posts", platform, exc) from None
            except SocialMediaError as error:
                # ``from None`` hides the connector error from tracebacks but
                # still leaves it on ``__context__``; clear it so its text
                # cannot be reached from the raised error.
                error.__context__ = None
                raise

            results.append({
                "platform": platform,
                "account_info": account_info,
                "insights": insights_df,
                "posts": posts_df,
            })
        return results

    # ------------------------------------------------------------------
    # Report assembly
    # ------------------------------------------------------------------

    def _build_report_data(
        self,
        platform_data: list[dict[str, Any]],
        start_date: date,
        end_date: date,
        posts_limit: int = 50,
    ) -> dict[str, Any]:
        """Assemble the report payload expected by ReportGenerator."""
        return {
            "executive_summary": self._executive_summary(platform_data, start_date, end_date, posts_limit),
            "metrics": self._aggregate_metrics(platform_data, posts_limit),
            "charts": self._build_charts(platform_data),
            "tables": self._build_tables(platform_data, posts_limit),
            "insights": self._generate_insights(platform_data),
        }

    def _executive_summary(
        self,
        platform_data: list[dict[str, Any]],
        start_date: date,
        end_date: date,
        posts_limit: int = 50,
    ) -> str:
        platforms = [d["platform"] for d in platform_data]
        total_followers = _known_sum(_followers(d["account_info"]) for d in platform_data)
        total_posts = sum(len(d["posts"]) for d in platform_data)

        return (
            f"Cross-platform social media report for {self.client_name} "
            f"covering {start_date} through {end_date}. "
            f"Analyzed {len(platforms)} platform(s) ({', '.join(platforms)}) "
            f"with {_format_metric(total_followers)} total followers and {total_posts:,} "
            f"posts analyzed (up to {posts_limit:,} per platform "
            f"within the reporting window). Post metrics describe this sample."
        )

    def _aggregate_metrics(
        self, platform_data: list[dict[str, Any]], posts_limit: int = 50,
    ) -> dict[str, Any]:
        metrics: dict[str, Any] = {}

        total_followers = _known_sum(_followers(d["account_info"]) for d in platform_data)
        total_posts = 0
        for d in platform_data:
            info = d["account_info"]
            platform = d["platform"]
            followers = _followers(info)

            metrics[f"{platform} — Followers"] = {
                "value": _format_metric(followers),
                "change": "N/A",
                "status": "stable",
            }

            post_count = len(d["posts"])
            total_posts += post_count
            metrics[f"{platform} — Posts analyzed (up to {posts_limit:,})"] = {
                "value": f"{post_count:,}",
                "change": "N/A",
                "status": "stable",
            }

        metrics["Total Followers (all platforms)"] = {
            "value": _format_metric(total_followers),
            "change": "N/A",
            "status": "stable",
        }
        metrics[f"Posts analyzed (all platforms; up to {posts_limit:,} each)"] = {
            "value": f"{total_posts:,}",
            "change": "N/A",
            "status": "stable",
        }
        return metrics

    def _build_charts(
        self, platform_data: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        charts: list[dict[str, Any]] = []

        # Cross-platform followers comparison
        platforms = [d["platform"] for d in platform_data]
        followers = [_followers(d["account_info"]) for d in platform_data]
        if any(f is not None and f > 0 for f in followers):
            charts.append({
                "type": "bar",
                "title": "Followers by Platform",
                "data": {
                    "labels": platforms,
                    "datasets": [{"label": "Followers", "data": followers}],
                },
            })

        # Cross-platform engagement comparison (posts with like_count)
        engagement: list[int | None] = []
        for d in platform_data:
            posts = d["posts"]
            if isinstance(posts, pd.DataFrame) and not posts.empty:
                total = _known_sum(_numeric_likes(posts))
                engagement.append(int(total) if total is not None else None)
            else:
                engagement.append(0)

        if any(e is not None and e > 0 for e in engagement):
            charts.append({
                "type": "bar",
                "title": "Likes from analyzed posts by Platform",
                "data": {
                    "labels": platforms,
                    "datasets": [{"label": "Likes", "data": engagement}],
                },
            })

        # Per-platform engagement time-series
        for d in platform_data:
            insights = d["insights"]
            if isinstance(insights, pd.DataFrame) and not insights.empty and "date" in insights.columns:
                # Boolean insight columns are intentionally NOT charted here
                # (#1915c): select_dtypes(include="number") excludes pandas bool,
                # and a flag column (e.g. is_verified) is not a continuous daily
                # engagement series — charting it as 0/1 would mislead. Numeric
                # metrics (ints, floats, nullable Int64/Float64) are included.
                numeric_cols = [
                    c for c in insights.select_dtypes(include="number").columns
                    if c != "date"
                ]
                if numeric_cols:
                    datasets = []
                    for col in numeric_cols[:3]:
                        datasets.append({
                            "label": col.replace("_", " ").title(),
                            "data": [value if pd.notna(value) else None for value in insights[col]],
                        })
                    charts.append({
                        "type": "line",
                        "title": f"{d['platform'].replace('_', ' ').title()} — Daily Metrics",
                        "data": {
                            "labels": insights["date"].tolist(),
                            "datasets": datasets,
                        },
                    })

        return charts

    def _build_tables(
        self, platform_data: list[dict[str, Any]], posts_limit: int = 50,
    ) -> list[dict[str, Any]]:
        tables: list[dict[str, Any]] = []

        # Platform comparison table
        comparison_data: list[list[str]] = []
        for d in platform_data:
            info = d["account_info"]
            comparison_data.append([
                d["platform"].replace("_", " ").title(),
                _format_metric(_followers(info)),
                _format_metric(_following(info)),
                str(len(d["posts"])),
            ])

        if comparison_data:
            tables.append({
                "title": "Platform Comparison",
                "headers": [
                    "Platform", "Followers", "Following",
                    f"Posts analyzed (up to {posts_limit:,})",
                ],
                "data": comparison_data,
            })

        # Top posts per platform
        for d in platform_data:
            posts = d["posts"]
            if isinstance(posts, pd.DataFrame) and not posts.empty:
                sort_col = "like_count" if "like_count" in posts.columns else None
                if sort_col:
                    # Rank by numeric likes; unknown likes sort last and are
                    # still listed as "unavailable".
                    top = posts.sort_values(
                        sort_col, ascending=False, kind="stable", na_position="last",
                        key=lambda s: pd.to_numeric(s, errors="coerce"),
                    ).head(10)
                else:
                    top = posts.head(10)

                # Display contract (#1915a-remaining): the top-posts table is a
                # fidelity listing of what each connector returned, so a raw
                # like/comment value is shown verbatim through ``_format_metric``
                # — a missing value as "unavailable", numeric text such as "12"
                # as 12, and any other text (e.g. "n/a" or the coerced-to-inf
                # "Infinity") exactly as given. Only a genuinely missing value
                # becomes "unavailable"; non-numeric or non-finite text is NOT
                # masked here. The finite/numeric rule (``_numeric_likes``) is
                # applied to the *analytics* — the likes chart total, the average
                # and the top-post insight — not to this source-value table, so
                # an operator can still see the exact value the platform sent.
                # ``_format_metric`` never raises on these inputs, so a text or
                # non-finite like count is listed, not a crash.
                post_rows: list[list[str]] = []
                for _, row in top.iterrows():
                    text = str(row.get("text", ""))[:80]
                    if len(str(row.get("text", ""))) > 80:
                        text += "…"
                    post_rows.append([
                        text,
                        _format_metric(row.get("like_count"), ""),
                        _format_metric(row.get("comments_count", row.get("reply_count")), ""),
                        str(row.get("published_at", ""))[:10],
                    ])

                tables.append({
                    "title": f"Top analyzed posts — {d['platform'].replace('_', ' ').title()}",
                    "headers": ["Post", "Likes", "Comments/Replies", "Date"],
                    "data": post_rows,
                })

        return tables

    def _generate_insights(
        self, platform_data: list[dict[str, Any]]
    ) -> list[str]:
        insights: list[str] = []

        # A comparison needs at least two known follower counts; with one, no
        # platform is shown to be largest. When some counts are unknown, the
        # claim is limited to the platforms that have one. Counts are read
        # through _followers, so numeric text counts as a number and
        # unparseable text is unknown.
        known_audiences = [
            (d, followers) for d in platform_data
            if (followers := _followers(d["account_info"])) is not None
        ]
        if len(known_audiences) > 1:
            best, best_followers = max(known_audiences, key=lambda pair: pair[1])
            scope = (
                "" if len(known_audiences) == len(platform_data)
                else f" among the {len(known_audiences)} of {len(platform_data)} platforms "
                     "with known follower counts"
            )
            insights.append(
                f"{best['platform'].replace('_', ' ').title()} has the largest "
                f"audience{scope} with {_format_metric(best_followers)} followers."
            )

        for d in platform_data:
            posts = d["posts"]
            if isinstance(posts, pd.DataFrame) and not posts.empty:
                if "like_count" in posts.columns:
                    likes = _numeric_likes(posts)
                    known_likes = likes.dropna()
                    avg_likes = known_likes.mean() if not known_likes.empty else None
                    insights.append(
                        f"{d['platform'].replace('_', ' ').title()}: average "
                        f"{_format_metric(avg_likes, ',.0f')} likes per post among "
                        f"{len(known_likes)} of {len(posts)} analyzed posts "
                        "with known like counts."
                    )

                    if known_likes.empty:
                        continue
                    # Select by position: connector frames may repeat index
                    # labels, and a label lookup would return several rows.
                    likes_by_position = likes.reset_index(drop=True)
                    top_position = likes_by_position.idxmax()
                    top = posts.iloc[top_position]
                    text_preview = str(top.get("text", ""))[:60]
                    if text_preview:
                        insights.append(
                            f"Top performing {d['platform']} post among analyzed posts: "
                            f'"{text_preview}…" with {int(likes_by_position.iloc[top_position]):,} likes.'
                        )

        return insights
