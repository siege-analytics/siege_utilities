"""Tests for siege_utilities.analytics.forecast."""

import pytest

from siege_utilities.analytics.forecast import (
    ForecastAnalyzer,
    ForecastReport,
    _compute_accuracy,
    _grade_mape,
)


class TestGradeMape:
    def test_excellent(self):
        assert _grade_mape(5.0) == "Excellent"

    def test_good(self):
        assert _grade_mape(12.0) == "Good"

    def test_fair(self):
        assert _grade_mape(20.0) == "Fair"

    def test_poor(self):
        assert _grade_mape(30.0) == "Poor"

    def test_boundary_excellent(self):
        assert _grade_mape(9.99) == "Excellent"

    def test_boundary_good(self):
        assert _grade_mape(10.0) == "Good"


class TestComputeAccuracy:
    def test_mismatched_lengths_raises(self):
        with pytest.raises(ValueError, match="same length"):
            _compute_accuracy([100], [90, 80])

    def test_empty_raises(self):
        with pytest.raises(ValueError, match="At least one"):
            _compute_accuracy([], [])

    def test_all_zeros_raises(self):
        with pytest.raises(ValueError, match="All observations have actual=0"):
            _compute_accuracy([0, 0], [10, 20])

    def test_perfect_forecast(self):
        result = _compute_accuracy([100, 200, 300], [100, 200, 300])
        assert result.mape == 0.0
        assert result.bias == 0.0
        assert result.bias_direction == "neutral"
        assert result.grade == "Excellent"
        assert result.n_excluded == 0

    def test_over_forecasting(self):
        result = _compute_accuracy([100, 100], [120, 130])
        assert result.bias > 0
        assert result.bias_direction == "over-forecasting"

    def test_under_forecasting(self):
        result = _compute_accuracy([100, 100], [80, 70])
        assert result.bias < 0
        assert result.bias_direction == "under-forecasting"

    def test_zero_actual_excluded(self):
        result = _compute_accuracy([100, 0, 200], [90, 50, 180])
        assert result.n_excluded == 1
        assert result.n_observations == 3


class TestForecastAnalyzer:
    def test_mismatched_lengths_raises(self):
        with pytest.raises(ValueError, match="same length"):
            ForecastAnalyzer(actuals=[100], forecasts=[90, 80])

    def test_empty_raises(self):
        with pytest.raises(ValueError, match="At least one"):
            ForecastAnalyzer(actuals=[], forecasts=[])

    def test_categories_length_mismatch_raises(self):
        with pytest.raises(ValueError, match="categories must have same"):
            ForecastAnalyzer(
                actuals=[100, 200],
                forecasts=[90, 180],
                categories=["A"],
            )

    def test_periods_length_mismatch_raises(self):
        with pytest.raises(ValueError, match="periods must have same"):
            ForecastAnalyzer(
                actuals=[100, 200],
                forecasts=[90, 180],
                periods=["Q1"],
            )

    def test_happy_path(self):
        analyzer = ForecastAnalyzer(
            actuals=[100, 200, 150],
            forecasts=[110, 190, 160],
        )
        report = analyzer.analyze()
        assert isinstance(report, ForecastReport)
        assert report.overall.mape > 0
        assert report.overall.n_observations == 3
        assert report.by_category == []
        assert report.trend == []

    def test_category_breakdown(self):
        analyzer = ForecastAnalyzer(
            actuals=[100, 200, 150, 300],
            forecasts=[110, 190, 160, 280],
            categories=["East", "East", "West", "West"],
        )
        report = analyzer.analyze()
        assert len(report.by_category) == 2
        cats = {cb.category for cb in report.by_category}
        assert cats == {"East", "West"}

    def test_trend_improving(self):
        analyzer = ForecastAnalyzer(
            actuals=[100, 100, 100, 100],
            forecasts=[130, 125, 110, 102],
            periods=["Q1", "Q2", "Q3", "Q4"],
        )
        report = analyzer.analyze()
        assert len(report.trend) == 4
        assert report.trend_direction == "improving"

    def test_trend_degrading(self):
        analyzer = ForecastAnalyzer(
            actuals=[100, 100, 100, 100],
            forecasts=[102, 110, 125, 130],
            periods=["Q1", "Q2", "Q3", "Q4"],
        )
        report = analyzer.analyze()
        assert report.trend_direction == "degrading"

    def test_trend_stable(self):
        analyzer = ForecastAnalyzer(
            actuals=[100, 100],
            forecasts=[110, 110],
            periods=["Q1", "Q2"],
        )
        report = analyzer.analyze()
        assert report.trend_direction == "stable"

    def test_single_period_no_trend(self):
        analyzer = ForecastAnalyzer(
            actuals=[100],
            forecasts=[110],
            periods=["Q1"],
        )
        report = analyzer.analyze()
        assert report.trend_direction is None


class TestOverflowSafeMean:
    """Issue #1960: finite inputs must not overflow the intermediate sum."""

    def test_mape_finite_when_sum_overflows_but_mean_representable(self):
        # 200 errors of 1.5e306: naive sum = 3e308 overflows to inf, but
        # the mean (1.5e306) and mean*100 (1.5e308) are both representable.
        # actual=1.0, forecast=1.5e306 -> error = 1.5e306.
        actuals = [1.0] * 200
        forecasts = [1.5e306] * 200
        acc = _compute_accuracy(actuals, forecasts)
        import math

        # The defining behaviour: the result is finite (develop reports inf
        # because sum(errors) overflows). The value is the mean (1.5e306)
        # times 100; assert to within a few ULPs since the final ``* 100``
        # rounds, rather than pinning an exact rounding path.
        assert math.isfinite(acc.mape)
        assert acc.mape == pytest.approx(1.5e308, rel=1e-12)
        # bias = (f - a)/|a| = 1.5e306 too.
        assert math.isfinite(acc.bias)
        assert acc.bias == pytest.approx(1.5e308, rel=1e-12)

    def test_mape_inf_when_mean_times_100_unrepresentable(self):
        # mean = 1.8e306 -> *100 = 1.8e308 exceeds the largest float, so
        # the result is honestly non-finite (documented boundary).
        actuals = [1.0] * 10
        forecasts = [1.8e306] * 10
        acc = _compute_accuracy(actuals, forecasts)
        assert acc.mape == float("inf")
        assert acc.grade == "Insufficient data"

    def test_ordinary_inputs_bit_identical(self):
        # Power-of-two scaling is exact, so ordinary results are unchanged.
        actuals = [100.0, 200.0, 150.0, 300.0]
        forecasts = [110.0, 180.0, 160.0, 270.0]
        errors = [abs(a - f) / abs(a) for a, f in zip(actuals, forecasts)]
        expected_mape = round(sum(errors) / len(errors) * 100, 2)
        acc = _compute_accuracy(actuals, forecasts)
        assert acc.mape == expected_mape


class TestFloat16Rounding:
    """Issue #1961: float16 rounding and rounded-value grading."""

    def test_float16_mape_700_not_inf(self):
        import numpy as np

        # A single float16 observation with a 700% error: round() in
        # float16 space overflows past 65504 to inf; in float space it is
        # reported as 700.0.
        actuals = [np.float16(1.0)]
        forecasts = [np.float16(8.0)]  # |1-8|/1 = 7.0 -> 700%
        acc = _compute_accuracy(actuals, forecasts)
        assert acc.mape == 700.0

    def test_float16_trend_matches_float64(self):
        import numpy as np

        # Periods with MAPEs 700, 10, 20, 30 percent. If the 700% period
        # overflows to inf it is dropped and the direction flips.
        def analyzer(cast):
            return ForecastAnalyzer(
                actuals=[cast(1.0), cast(1.0), cast(1.0), cast(1.0)],
                forecasts=[cast(8.0), cast(1.1), cast(1.2), cast(1.3)],
                periods=["Q1", "Q2", "Q3", "Q4"],
            )

        f16 = analyzer(np.float16).analyze().trend_direction
        f64 = analyzer(float).analyze().trend_direction
        assert f16 == f64


class TestRoundedGrading:
    """Issue #1961: grade and bias direction use the reported value."""

    def test_grade_from_rounded_mape_at_boundary(self):
        # Raw MAPE 9.996 rounds to 10.0 and must grade as 10.0 ("Good"),
        # not as the sub-10 "Excellent".
        acc = _compute_accuracy([100000.0], [90004.0])  # 9996/100000 = 9.996%
        assert acc.mape == 10.0
        assert acc.grade == "Good"

    def test_bias_direction_from_rounded_value_at_boundary(self):
        # Raw bias 1.004 rounds to 1.0, which is not > 1.0, so the
        # direction is neutral rather than over-forecasting.
        acc = _compute_accuracy([100000.0], [101004.0])  # +1.004%
        assert acc.bias == 1.0
        assert acc.bias_direction == "neutral"
