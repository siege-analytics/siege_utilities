"""Mutation-kill coverage for ``siege_utilities.geo._acs_moe.usable_moe``
(#2732, part of #2655).

``usable_moe`` is the single rule for which ACS margin-of-error values are
usable; the crosswalk processor (which *combines* MOEs) and the time-series
builder (which *reports* them) both defer to it, so a wrong answer here is a
wrong statistical bound everywhere downstream. The mutation audit surfaced a
surviving ``NumberReplacer`` on the ``0`` literal in ``moe.mask(moe < 0)``
(geo/_acs_moe.py:25): mutating the threshold (``< 0`` → ``< -1``) leaves a
*negative* margin in the (-1, 0) band unmasked — a margin of error is never
negative, so it must become missing.

These tests pin the exact sign boundary so any off-by-threshold mutation of
that literal (``0`` → ``-1`` / ``1`` / ``2`` …) and any relational-operator
mutation flips at least one cell and fails.
"""

import math

import pandas as pd

from siege_utilities.geo._acs_moe import usable_moe


def test_zero_margin_is_kept_not_masked():
    """A margin of exactly 0 is a valid (exact) bound and must survive.

    Kills ``0`` → ``1`` / ``2`` (which would mask 0 as NaN) and
    ``<`` → ``<=`` (0 <= 0 masks a valid zero)."""
    out = usable_moe(pd.Series([0.0]))
    assert out.tolist() == [0.0]


def test_small_negative_margin_in_minus_one_band_is_masked():
    """A small negative margin (-0.5) is invalid and must become NaN.

    Kills ``0`` → ``-1`` (``moe < -1`` would leave -0.5 unmasked) — the
    surviving mutant from the #2732 audit."""
    out = usable_moe(pd.Series([-0.5]))
    assert len(out) == 1
    assert math.isnan(out.iloc[0])


def test_sign_boundary_across_the_full_band():
    """Every non-negative value is kept verbatim; every negative — including
    the -1 boundary and the Census jam values — becomes NaN."""
    values = pd.Series([0.0, -0.5, -1.0, 0.5, 10.0, -555555555.0, -222222222.0])
    out = usable_moe(values)
    # non-negatives kept exactly, in place
    assert out.iloc[0] == 0.0
    assert out.iloc[3] == 0.5
    assert out.iloc[4] == 10.0
    # every negative masked to NaN
    for i in (1, 2, 5, 6):
        assert math.isnan(out.iloc[i]), f"index {i} should be NaN"


def test_negative_one_exactly_is_masked():
    """-1 itself must be masked (``moe < 0`` → True); the ``< -1`` mutant
    would leave it as -1.0."""
    out = usable_moe(pd.Series([-1.0]))
    assert math.isnan(out.iloc[0])
