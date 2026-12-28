"""#1915 follow-up: report-level text like counts + top-posts display contract.

The earlier #1915 work (merged in #2446/#2481) added the finite/numeric rule to
``_numeric_likes`` and pinned the non-finite (``inf``) cases. What was still
unpinned (issue #1915, third review comment): a *report-level* test that feeds
**text** like counts through report assembly, and the decision about what the
top-posts table shows.

These tests pin both:

* **Analytics** (likes chart total, average, top-post insight) apply the
  finite/numeric rule — numeric text (``"12"``) counts; other text (``"n/a"``)
  and non-finite text (``"inf"``) are excluded and never crash.
* **The top-posts table** is a *fidelity listing*: it shows the source
  like/comment value verbatim through ``_format_metric`` (missing →
  ``"unavailable"``; ``"12"`` → 12; other text, incl. ``"n/a"``/``"inf"``, as
  given), and never raises.
"""

from datetime import date

import pandas as pd
import pytest
import requests
from unittest.mock import Mock

from siege_utilities.analytics._social_protocol import SocialMediaRateLimitError
from siege_utilities.reporting.social_media_reports import SocialMediaReportGenerator

START, END = date(2026, 1, 1), date(2026, 1, 31)


@pytest.fixture
def assembler(monkeypatch):
    # No HTTP may happen during report assembly.
    monkeypatch.setattr(
        requests.Session, "request", Mock(side_effect=AssertionError("Unexpected HTTP"))
    )
    gen = object.__new__(SocialMediaReportGenerator)
    gen.client_name = "Dummy client"
    return gen


def _platform(name, followers, posts):
    return {
        "platform": name,
        "account_info": {"followers_count": followers, "following_count": None},
        "posts": posts,
        "insights": pd.DataFrame(),
    }


def _likes_chart(report):
    return next(c for c in report["charts"] if "like" in c.get("title", "").lower())


def _top_posts_table(report):
    return next(t for t in report["tables"] if "top" in t.get("title", "").lower())


def test_text_like_counts_analytics_apply_finite_numeric_rule(assembler):
    """Numeric text counts; non-numeric and non-finite text are excluded from the
    likes chart total, the average and the top-post pick, and nothing raises."""
    posts = pd.DataFrame(
        {
            "text": ["numeric text", "not a number", "infinite text", "known int", "missing"],
            "like_count": ["12", "n/a", "inf", 8, None],
            "published_at": ["2026-01-02", "2026-01-03", "2026-01-04", "2026-01-05", "2026-01-06"],
        }
    )
    report = assembler._build_report_data([_platform("instagram", 100, posts)], START, END)

    # Likes chart totals only the known numeric likes: 12 + 8 = 20.
    assert _likes_chart(report)["data"]["datasets"][0]["data"] == [20]
    # Average counts only the two known likes (12, 8) -> 10, over 2 of 5 posts.
    assert any(
        "average 10 likes" in item and "2 of 5 analyzed posts" in item
        for item in report["insights"]
    )
    # Top-post insight names the largest *known* like count (12), not inf.
    assert any("12 likes" in item for item in report["insights"])
    # No coerced non-number leaks into the analytics text (chart/insight numbers).
    analytics_text = (str(report["charts"]) + str(report["insights"])).lower()
    assert "nan" not in analytics_text
    assert "inf" not in analytics_text


def test_top_posts_table_shows_source_values_verbatim(assembler):
    """The top-posts table is a fidelity listing: numeric text, non-numeric text
    and non-finite text are shown exactly as returned; a missing value is
    "unavailable"; and rendering never raises (#1915a-remaining)."""
    posts = pd.DataFrame(
        {
            "text": ["num", "na", "inf", "int", "miss"],
            "like_count": ["12", "n/a", "inf", 8, None],
            "comments_count": [3, "x", None, 1, 2],
            "published_at": ["2026-01-02", "2026-01-03", "2026-01-04", "2026-01-05", "2026-01-06"],
        }
    )
    report = assembler._build_report_data([_platform("instagram", 100, posts)], START, END)

    likes_cells = [row[1] for row in _top_posts_table(report)["data"]]
    # Source values are shown verbatim; only a genuinely missing value is masked.
    assert "12" in likes_cells  # numeric text as given
    assert "n/a" in likes_cells  # non-numeric text as given, NOT masked
    assert "8" in likes_cells  # integer as given
    assert "unavailable" in likes_cells  # missing -> unavailable
    assert any(cell in ("inf", "Infinity") for cell in likes_cells)  # non-finite text as given
    # Non-numeric comment text is also shown verbatim, not a crash.
    comment_cells = [row[2] for row in _top_posts_table(report)["data"]]
    assert "x" in comment_cells


class _RateLimitedOnPosts:
    """Fixture connector that fails rate-limited on the posts pull."""

    platform_name = "fakebook"

    def get_account_info(self):
        return {"followers_count": 10, "username": "acct"}

    def get_account_insights(self, *a, **k):
        return pd.DataFrame()

    def get_posts(self, *a, **k):
        raise SocialMediaRateLimitError("slow down (token=SECRET)", retry_after=45.0)


def test_rate_limit_subclass_survives_broad_except_on_posts_path(assembler):
    """The broad ``except SocialMediaError`` re-raise on the posts path must NOT
    collapse a typed subclass: a connector ``SocialMediaRateLimitError`` keeps
    its class and ``retry_after`` back-off hint, and its secret-bearing text does
    not reach the sanitized wrapper message (hub connector trap)."""
    with pytest.raises(SocialMediaRateLimitError) as excinfo:
        assembler._collect_platform_data([_RateLimitedOnPosts()], START, END)
    err = excinfo.value
    assert isinstance(err, SocialMediaRateLimitError)
    assert err.retry_after == 45.0
    assert "posts" in str(err) and "fakebook" in str(err)
    assert "SECRET" not in str(err)
    assert err.__context__ is None
