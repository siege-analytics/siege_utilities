"""Connector retrieval failures must stop social report collection (#1469)."""
import datetime

import pytest

from siege_utilities.analytics._social_protocol import SocialMediaError
from siege_utilities.reporting.social_media_reports import SocialMediaReportGenerator


class _FailingConnector:
    platform_name = "fakebook"

    def get_account_info(self):
        raise RuntimeError("info failed")

    def get_account_insights(self, start, end):
        raise RuntimeError("insights failed")

    def get_posts(self, start, end, limit=50):
        raise RuntimeError("posts failed")


def test_collect_platform_data_raises_on_connector_failures(tmp_path):
    gen = SocialMediaReportGenerator("client", output_dir=tmp_path)
    with pytest.raises(SocialMediaError, match=r"account info from fakebook \(RuntimeError\)") as exc:
        gen._collect_platform_data(
            [_FailingConnector()], datetime.date(2024, 1, 1), datetime.date(2024, 1, 31)
        )
    # The connector's text and the chained cause are withheld: they can carry
    # credentials (see test_1469_social_media_report_totals secret controls).
    assert "info failed" not in str(exc.value)
    assert exc.value.__cause__ is None
    assert exc.value.__suppress_context__ is True
    assert exc.value.__context__ is None


import logging

from siege_utilities.analytics._social_protocol import SocialMediaRateLimitError
from siege_utilities.reporting import social_media_reports as _smr


class _RateLimitedConnector:
    platform_name = "fakebook"

    def get_account_info(self):
        raise SocialMediaRateLimitError("slow down", retry_after=30.0)

    def get_account_insights(self, start, end):  # pragma: no cover - not reached
        raise RuntimeError("insights failed")

    def get_posts(self, start, end, limit=50):  # pragma: no cover - not reached
        raise RuntimeError("posts failed")


def test_rate_limit_retry_after_is_propagated_and_logged(tmp_path, caplog):
    """A connector rate-limit's retry_after back-off hint survives the sanitizing
    wrapper so a caller can honor it, and the failure is logged (#1915b)."""
    gen = SocialMediaReportGenerator("client", output_dir=tmp_path)
    with caplog.at_level(logging.WARNING, logger=_smr.log.name):
        with pytest.raises(SocialMediaRateLimitError, match=r"account info from fakebook") as exc:
            gen._collect_platform_data(
                [_RateLimitedConnector()], datetime.date(2024, 1, 1), datetime.date(2024, 1, 31)
            )
    assert exc.value.retry_after == 30.0
    assert "slow down" not in str(exc.value)       # connector text still withheld
    assert exc.value.__context__ is None
    # The failure is observable in the log (platform/operation/type only).
    assert any("retrieval failed" in r.message and "fakebook" in r.getMessage()
               for r in caplog.records)


def test_non_rate_limit_failure_is_logged_without_retry_after(tmp_path, caplog):
    """A plain connector failure logs a warning and stays a SocialMediaError
    (no retry_after attribute), not upgraded to a rate-limit (#1915b)."""
    gen = SocialMediaReportGenerator("client", output_dir=tmp_path)
    with caplog.at_level(logging.WARNING, logger=_smr.log.name):
        with pytest.raises(SocialMediaError) as exc:
            gen._collect_platform_data(
                [_FailingConnector()], datetime.date(2024, 1, 1), datetime.date(2024, 1, 31)
            )
    assert not isinstance(exc.value, SocialMediaRateLimitError)
    assert any("retrieval failed" in r.message for r in caplog.records)
