"""Regression test for #1834.

``InstagramConnector.get_posts`` treated ``limit=0`` as falsy (= unlimited),
inconsistent with the cross-provider convention (#1429) where ``limit=0`` is an
explicit zero-row request and ``limit=None`` means no limit.
"""

from datetime import date
from unittest.mock import MagicMock

from siege_utilities.analytics.instagram import InstagramConnector

START = date(2026, 1, 1)
END = date(2026, 1, 31)


def _connector():
    c = InstagramConnector("TOK", ig_user_id="123")
    c._authenticated = True
    return c


def test_limit_zero_returns_empty_and_does_not_fetch(monkeypatch):
    c = _connector()
    iter_pages = MagicMock()
    monkeypatch.setattr(c, "_iter_pages", iter_pages)
    result = c.get_posts(START, END, limit=0)
    assert len(result) == 0
    iter_pages.assert_not_called()


def test_limit_none_still_fetches(monkeypatch):
    # Contrast: no limit must still page the API AND return the fetched rows
    # (#2538) — the old test discarded the result, so a get_posts that paged
    # but dropped the data still passed.
    c = _connector()
    page = {"data": [
        {"id": "p1", "timestamp": "2026-01-15T00:00:00+0000", "media_type": "IMAGE"},
    ]}
    iter_pages = MagicMock(return_value=iter([page]))
    monkeypatch.setattr(c, "_iter_pages", iter_pages)
    result = c.get_posts(START, END, limit=None)
    iter_pages.assert_called_once()
    assert list(result["id"]) == ["p1"]
