"""Concrete chart-label formatting regressions (#2024 item 2, #2038 item 3).

- #2024 item 2: a pie-legend value that is a whole-number float too large for
  fixed point was printed in scientific notation (``9.2...e+18``) instead of
  grouped digits.
- #2038 item 3: a ``float32`` column value (12.4 stored as 12.399999618530273)
  was labelled ``12.40`` where the float64 12.4 is labelled ``12.4``.
"""
import inspect

import pytest

pytest.importorskip("numpy")
import numpy as np  # noqa: E402

from siege_utilities.reporting.engines import bar_engine  # noqa: E402
from siege_utilities.reporting.engines.bar_engine import (  # noqa: E402
    _legend_value_text,
)

_default_value_format = next(
    cls for _, cls in inspect.getmembers(bar_engine, inspect.isclass)
    if hasattr(cls, "_default_value_format")
)._default_value_format


# --- #2024 item 2: pie-legend large whole numbers -> grouped digits ----------
def test_pie_legend_large_whole_float_uses_grouped_digits_not_exponent():
    # float(2**63) is whole but f"{v:,}" renders it as 9.2...e+18.
    assert _legend_value_text(float(2 ** 63)) == "9,223,372,036,854,775,808"


def test_pie_legend_keeps_fractional_and_small_values_unchanged():
    # Pinned by #1988: a Decimal written with a fraction stays a float "88.0".
    assert _legend_value_text(88.0) == "88.0"
    assert _legend_value_text(2.0) == "2.0"
    # Ints and small fractions are untouched.
    assert _legend_value_text(1000) == "1,000"
    assert _legend_value_text(7) == "7"
    assert _legend_value_text(0.25) == "0.25"


# --- #2038 item 3: float32 labels match float64 ------------------------------
@pytest.mark.parametrize("value, expected", [
    (np.float32(12.4), ",.1f"),   # was ,.2f: float32's widening error forced an extra digit
    (12.4, ",.1f"),               # float64 baseline
    (np.float32(12.34), ",.2f"),  # genuinely needs two decimals -> unchanged
    (np.float32(12.0), ",.0f"),   # whole -> no decimals
])
def test_float32_label_decimals_match_float64(value, expected):
    assert _default_value_format([value]) == expected


def test_float64_precision_is_not_widened_by_the_float32_fix():
    # A genuine float64 that needs two decimals must still get them; the fix
    # only rounds float32 inputs, it does not loosen the float64 tolerance.
    assert _default_value_format([12.400001]) == ",.2f"
