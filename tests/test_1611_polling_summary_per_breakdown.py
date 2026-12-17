"""Regression test for #1611.

``create_polling_summary`` summed the metric across *every* breakdown frame and
used that inflated total both as the headline and as the denominator for each
leader's share. With N alternative breakdowns of one population, the headline
was N× too big and every share was 1/N of its true value.
"""

import pytest

pytest.importorskip("reportlab")

import pandas as pd  # noqa: E402

from siege_utilities.reporting.analytics.polling_analyzer import PollingAnalyzer  # noqa: E402


def test_shares_and_headline_use_one_breakdown_total():
    p = PollingAnalyzer()
    reg = pd.DataFrame({"region": ["NE", "S", "W"], "value": [400, 350, 250]})
    seg = pd.DataFrame({"segment": ["Dem", "Rep"], "value": [600, 400]})

    summary = p.create_polling_summary({"region": reg, "segment": seg})

    # Headline is one breakdown's population (1,000), not the sum of both (2,000).
    assert "1,000 value" in summary
    assert "2,000" not in summary
    # Each leader's share is against its OWN breakdown total.
    assert "NE leads region with 400 value (40.0%)" in summary
    assert "Dem leads segment with 600 value (60.0%)" in summary
    # The understated halves must be gone.
    assert "(20.0%)" not in summary
    assert "(30.0%)" not in summary


def test_share_uses_each_frames_own_total_when_breakdown_totals_differ():
    # Breakdowns need not share an identical total (e.g. one excludes
    # refusals): each leader's share must use ITS frame's total, not the
    # headline frame's. This distinguishes the per-frame-share fix from the
    # headline fix.
    p = PollingAnalyzer()
    reg = pd.DataFrame({"region": ["NE", "S", "W"], "value": [400, 350, 250]})  # 1000
    seg = pd.DataFrame({"segment": ["Dem", "Rep"], "value": [500, 300]})        # 800

    summary = p.create_polling_summary({"region": reg, "segment": seg})

    # Dem is 500/800 = 62.5%, not 500/1000 = 50.0%.
    assert "Dem leads segment with 500 value (62.5%)" in summary
    assert "(50.0%)" not in summary
