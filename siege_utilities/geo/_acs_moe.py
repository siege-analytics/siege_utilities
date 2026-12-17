"""The one rule for which ACS margin-of-error values are usable (#1477).

Shared by the crosswalk processor, which combines MOEs, and the temporal
time-series builder, which reports them, so the two cannot disagree on what a
missing margin is.
"""

from __future__ import annotations

import pandas as pd

__all__ = ["usable_moe"]


def usable_moe(values: pd.Series) -> pd.Series:
    """Return MOE values as floats, with unusable entries as NaN.

    A numeric string (``"10"``) is coerced. A non-numeric entry (such as the
    Census annotation ``"***"``) or a negative one (a Census jam value such as
    ``-555555555`` or ``-222222222``; a margin of error is never negative) is
    not a usable margin and is missing, as is an entry that is already
    missing.
    """
    moe = pd.to_numeric(values, errors="coerce").astype(float)
    return moe.mask(moe < 0)
