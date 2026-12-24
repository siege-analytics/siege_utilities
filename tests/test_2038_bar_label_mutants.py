"""Kill the surviving value-label mutants from the #1745 review (#2038 item 1-3).

``BarChartMixin._default_value_format`` chooses the fewest decimals (0 for whole
numbers) that show every value within a magnitude-relative tolerance, growing to
two significant digits of the smallest value below 0.1 and capped at nine
decimals. These tests pin the exact format string for inputs chosen so that a
single-character change to any of the rule's constants — the ``_LABEL_MAX_DECIMALS``
floor, the ``_LABEL_DECIMALS_LIMIT`` cap, the ``1 - floor(log10(...))`` two-sig-digit
rule, the ``1e-9`` tolerance, or its ``max(1.0, abs(value))`` scale — changes the
output and reds a test. ``_label_float`` is pinned for the float32 case.
"""

import pytest

from siege_utilities.reporting.engines.bar_engine import BarChartMixin, _label_float

_fmt = BarChartMixin._default_value_format


@pytest.mark.parametrize(
    "values, expected, kills",
    [
        # Whole numbers -> zero decimals (the _LABEL_MAX_DECIMALS floor path).
        ([100, 200, 300], ",.0f", "whole-number floor"),
        # float64 fractional -> fewest decimals that show every value.
        ([12.4, 3.1], ",.1f", "fewest-decimals"),
        # 0.123 (>=0.1) needs 2 decimals = _LABEL_MAX_DECIMALS; a mutant lowering
        # the floor to 1 caps it and drops the second decimal.
        ([0.123], ",.2f", "_LABEL_MAX_DECIMALS = 2 floor"),
        # 0.1 is NOT below 0.1, so the two-sig-digit growth does not trigger;
        # cap stays at _LABEL_MAX_DECIMALS (2) and 0.1 shows at 1 decimal.
        ([0.1], ",.1f", "two-sig boundary (>=0.1)"),
        # 0.00012 is below 0.1 -> two significant digits need exactly 5 decimals.
        # A mutant using THREE sig digits (2 - floor) would give ',.6f'.
        ([0.00012], ",.5f", "two-sig-digit rule (not three)"),
        # 1.5e-8 needs 9 decimals for two sig digits, exactly the
        # _LABEL_DECIMALS_LIMIT cap. A mutant lowering the limit to 6 gives ',.6f'.
        ([1.5e-8], ",.9f", "decimals limit = 9 (not 6)"),
        # Below 1e-9 the tolerance treats the value as zero -> shows as 0.
        ([5e-10], ",.0f", "sub-1e-9 shows as 0"),
        # 10,000,000.004: |v - round(v,0)| = 0.004 <= 1e-9 * max(1, 1e7) = 0.01,
        # so 0 decimals suffice. A mutant dropping the max(1.0, abs(value)) scale
        # (tol = 1e-9) would force 2 decimals.
        ([10000000.004], ",.0f", "magnitude-relative tolerance (max scale)"),
        # Just past the tolerance -> cents are shown, pinning the boundary direction.
        ([10000000.02], ",.2f", "tolerance boundary direction"),
    ],
)
def test_default_value_format_exact(values, expected, kills):
    assert _fmt(values) == expected, f"mutant should be killed: {kills}"


def test_tiny_nonzero_bar_sets_decimals_for_every_label():
    """#2038 item 2 (documented limit): the decimals count is GLOBAL across the
    series, so one tiny non-zero value lengthens every label — e.g. a 0.00012
    bar makes 1,000,000 render as '1,000,000.00000'. Pinned as the current,
    intended behaviour; changing the global-decimals design would change this."""
    fmt = _fmt([1000000, 0.00012])
    assert fmt == ",.5f"
    assert format(1000000, fmt) == "1,000,000.00000"


def test_float32_is_labelled_like_float64_not_with_a_spurious_digit():
    """#2038 item 3: a numpy.float32 must label like its float64 intent (12.4,
    not 12.40). _label_float rounds through the shortest round-tripping decimal;
    without it, float(np.float32(12.4)) == 12.399999... would need more decimals."""
    np = pytest.importorskip("numpy")
    assert _label_float(np.float32(12.4)) == 12.4
    assert _fmt([np.float32(12.4)]) == ",.1f"
    # Contrast: the un-widened float would not minimise to one decimal.
    assert _fmt([float(np.float32(12.4))]) != ",.1f"
