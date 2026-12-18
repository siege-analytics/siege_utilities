"""Regression test pinning CPI-U annual averages to the BLS source (#1542).

The 2024/2025 entries were unsourced (313.2 / 319.5) and could not come from
the cited January-2024 PDF. They are pinned here to BLS series CUUR0000SA0
annual average (period M13), U.S. city average, all items. These values fail on
v4.0.0 (which had 313.2 for 2024).
"""

import pytest

from siege_utilities.geo.timeseries.longitudinal_data import (
    CPI_U_ANNUAL,
    inflation_factor,
)

# BLS CUUR0000SA0, annual average (M13) — retrieved 2026-12-18.
BLS_ANNUAL = {
    2022: 292.655,
    2023: 304.702,
    2024: 313.689,
    2025: 321.943,
}


class TestCPIUSourced:
    @pytest.mark.parametrize("year,expected", sorted(BLS_ANNUAL.items()))
    def test_recent_years_match_bls_to_one_decimal(self, year, expected):
        # Every entry must agree with the BLS annual average at least to the
        # table's precision; pre-fix 2024 was 313.2 (0.5 off) and 2025 319.5.
        assert round(CPI_U_ANNUAL[year], 1) == round(expected, 1)

    def test_2024_is_the_bls_value_not_the_unsourced_3132(self):
        assert CPI_U_ANNUAL[2024] == 313.689
        assert CPI_U_ANNUAL[2024] != 313.2  # the removed unsourced value

    def test_2025_is_the_bls_value_not_the_unsourced_3195(self):
        assert CPI_U_ANNUAL[2025] == 321.943
        assert CPI_U_ANNUAL[2025] != 319.5

    def test_inflation_factor_uses_sourced_2024(self):
        # 2023 -> 2024 factor derived from the BLS values.
        expected = 313.689 / 304.7
        assert inflation_factor(2023, 2024) == pytest.approx(expected, rel=1e-9)
