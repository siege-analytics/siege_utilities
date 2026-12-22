"""Regression tests for #1593.

``BaseReportTemplate`` resolves branding logo URLs through an on-disk cache.
Two defects covered here:

1. The disk-cache lookup used an extension guessed from the *URL* text, while
   the file was saved under an extension taken from the response
   ``Content-Type``. When the two disagree (a ``.png`` URL served as
   ``image/jpeg``, or a URL with no suffix) the lookup never matched the saved
   file, so the logo was re-downloaded on the first page of *every* report
   build (a fresh process per build never hits the cache). The in-memory
   per-document cache masks this within a single document but not across
   documents/processes.
2. The streamed download was unbounded in size.
"""

import tempfile
from pathlib import Path
from unittest import mock

import pytest

from siege_utilities.reporting.templates.base_template import (
    REPORTLAB_AVAILABLE,
    BaseReportTemplate,
)

pytestmark = pytest.mark.skipif(
    not REPORTLAB_AVAILABLE, reason="reportlab is required for BaseReportTemplate"
)

# A .png URL that the server returns as image/jpeg: suffix disagrees with
# Content-Type, which is the exact condition in the issue title.
URL = "https://cdn.example.com/brand/logo.png"
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


class _FakeResponse:
    def __init__(self, content_type, payload):
        self.headers = {"Content-Type": content_type}
        self._payload = payload

    def raise_for_status(self):
        pass

    def iter_content(self, chunk_size=8192):
        for i in range(0, len(self._payload), chunk_size):
            yield self._payload[i : i + chunk_size]


def _template_with_cache(cache_dir, branding):
    """Build a template whose image cache points at ``cache_dir``."""
    with mock.patch.object(
        BaseReportTemplate,
        "_create_cache_dir",
        lambda self: setattr(self, "cache_dir", Path(cache_dir)),
    ):
        return BaseReportTemplate(
            "/tmp/_test_1593.pdf",
            branding_config=branding,
            fetch_remote_assets=True,
        )


def test_disk_cache_hits_across_documents_despite_suffix_mismatch():
    """A second document reusing the on-disk cache must not re-download.

    Fails on the pre-fix code: document two guesses ``.png`` from the URL,
    misses the saved ``.jpg``, and downloads again (two requests).
    """
    branding = {"logo": {"image_url": URL, "width": 1.0}}
    calls = {"n": 0}

    def fake_get(url, stream=True, timeout=30):
        calls["n"] += 1
        return _FakeResponse("image/jpeg", _PNG_MAGIC + b"x" * 200)

    with tempfile.TemporaryDirectory() as cache, mock.patch(
        "requests.get", side_effect=fake_get
    ):
        first = _template_with_cache(cache, branding)
        path_one = first._get_image_data_for_reportlab(URL)
        assert path_one is not None

        # A brand-new template instance models a separate report build sharing
        # only the persistent on-disk cache (no shared in-memory state).
        second = _template_with_cache(cache, branding)
        path_two = second._get_image_data_for_reportlab(URL)
        assert path_two is not None

        assert calls["n"] == 1, (
            f"expected a single download across two documents, got {calls['n']}"
        )
        assert Path(path_two).exists()


def test_oversized_logo_download_is_size_bounded():
    """A logo larger than the cap is refused rather than cached whole.

    Fails on the pre-fix code: the stream is written in full and a path is
    returned.
    """
    branding = {"logo": {"image_url": URL, "width": 1.0}}
    oversize = _PNG_MAGIC + b"x" * (BaseReportTemplate._MAX_LOGO_BYTES + 1)

    def fake_get(url, stream=True, timeout=30):
        return _FakeResponse("image/png", oversize)

    with tempfile.TemporaryDirectory() as cache, mock.patch(
        "requests.get", side_effect=fake_get
    ):
        tmpl = _template_with_cache(cache, branding)
        result = tmpl._get_image_data_for_reportlab(URL)

        assert result is None, "oversized logo must not be used"
        # Nothing may be left behind in the cache directory.
        assert list(Path(cache).glob("*")) == []


def test_unreachable_logo_not_retried_within_a_document():
    """Negative-caching regression guard (already fixed in #1993).

    One failed request per logo per document, not one per page.
    """
    branding = {"logo": {"image_url": URL, "width": 1.0}}
    calls = {"n": 0}

    import requests

    def fake_get(url, stream=True, timeout=30):
        calls["n"] += 1
        raise requests.exceptions.ConnectionError("host down")

    with tempfile.TemporaryDirectory() as cache, mock.patch(
        "requests.get", side_effect=fake_get
    ):
        tmpl = _template_with_cache(cache, branding)
        for _ in range(5):  # five pages
            assert tmpl._get_image_data_for_reportlab(URL) is None
        assert calls["n"] == 1
