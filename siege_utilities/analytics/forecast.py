"""
Forecast accuracy measurement.

MAPE calculation with per-category breakdown, bias detection, and
accuracy trend analysis.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from fractions import Fraction

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ForecastAccuracy:
    """Accuracy, or None metrics and an insufficient-data label for missing data.

    n_observations counts all input pairs. n_excluded counts pairs with a
    zero actual or a missing/non-finite value.
    """

    mape: float | None
    bias: float | None
    bias_direction: str
    grade: str
    n_observations: int
    n_excluded: int


@dataclass(frozen=True)
class CategoryBreakdown:
    """Per-category forecast accuracy."""

    category: str
    accuracy: ForecastAccuracy


@dataclass(frozen=True)
class TrendPoint:
    """Accuracy at a single time period."""

    period: str
    mape: float
    bias: float


@dataclass(frozen=True)
class ForecastReport:
    """Complete forecast accuracy report."""

    overall: ForecastAccuracy
    by_category: list[CategoryBreakdown]
    trend: list[TrendPoint]
    trend_direction: str | None


def _mean_percent(values: list[float]) -> float:
    """Return the mean of ``values`` times 100, overflow-safe.

    The mean is formed with power-of-two scaling so a finite percentage
    result does not overflow through the intermediate sum: about 200
    per-observation errors of ``1.5e306`` have a finite mean (``1.5e306``)
    and a finite mean-times-100 (``1.5e308``), yet their naive
    ``sum(values)`` overflows to ``inf`` (issue #1960). Scaling by a power
    of two is exact, so ordinary inputs are bit-identical to
    ``sum(values) / len(values) * 100``.

    The result is always a Python ``float``, because :func:`math.ldexp`
    returns one. A NumPy ``float16`` mean of 700 percent therefore
    round-trips as ``700.0`` instead of overflowing the float16 range
    (65504) to ``inf`` (issue #1961).

    When the true mean, or the mean times 100, is not representable as a
    float, the result is ``inf``; the caller decides how to report a
    non-finite value.

    ``values`` must be non-empty.
    """
    n = len(values)
    peak = max(abs(v) for v in values)
    if peak == 0.0:
        return 0.0
    _, exp = math.frexp(peak)
    # ldexp(v, -exp) scales every value by the same power of two (exact),
    # bringing the largest magnitude into [0.5, 1) so the sum cannot
    # overflow; ldexp back by exp restores the true magnitude.
    scaled_sum = sum(math.ldexp(v, -exp) for v in values)
    return math.ldexp(scaled_sum / n, exp) * 100


def _grade_mape(mape: float | None) -> str:
    if mape is None or not math.isfinite(mape):
        return "Insufficient data"
    if mape < 10:
        return "Excellent"
    if mape < 15:
        return "Good"
    if mape < 25:
        return "Fair"
    return "Poor"


def _compute_accuracy(
    actuals: list[float | None],
    forecasts: list[float | None],
) -> ForecastAccuracy:
    """Compute MAPE and bias from parallel lists.

    Observations where actual == 0 are excluded from MAPE
    (division by zero) but counted in n_excluded. If either series contains
    None or a non-finite value, the entire group's result is insufficient
    data: MAPE and bias are None, grade is "Insufficient data", and
    bias_direction is "insufficient-data". Partial data is not graded.
    """
    if len(actuals) != len(forecasts):
        raise ValueError(
            f"actuals and forecasts must have same length, "
            f"got {len(actuals)} and {len(forecasts)}"
        )
    if not actuals:
        raise ValueError("At least one observation is required")

    errors = []
    biases = []
    excluded = 0
    incomplete = False

    for actual, forecast in zip(actuals, forecasts):
        if (
            actual is None or forecast is None
            or not math.isfinite(actual) or not math.isfinite(forecast)
        ):
            incomplete = True
            excluded += 1
            continue
        if actual == 0:
            excluded += 1
            continue
        pct_error = abs(actual - forecast) / abs(actual)
        errors.append(pct_error)
        biases.append((forecast - actual) / abs(actual))

    if incomplete:
        return ForecastAccuracy(
            mape=None,
            bias=None,
            bias_direction="insufficient-data",
            grade="Insufficient data",
            n_observations=len(actuals),
            n_excluded=excluded,
        )

    if not errors:
        raise ValueError(
            "All observations have actual=0; MAPE is undefined"
        )

    # Overflow-safe means in Python float space (issues #1960, #1961).
    mape = round(_mean_percent(errors), 2)
    bias = round(_mean_percent(biases), 2)

    # Grade and bias direction are derived from the reported, rounded
    # values, so a raw MAPE of 9.996 reported as 10.0 grades as 10.0 and a
    # raw bias of 1.004 reported as 1.0 is neutral (issue #1961).
    if bias > 1.0:
        bias_direction = "over-forecasting"
    elif bias < -1.0:
        bias_direction = "under-forecasting"
    else:
        bias_direction = "neutral"

    return ForecastAccuracy(
        mape=mape,
        bias=bias,
        bias_direction=bias_direction,
        grade=_grade_mape(mape),
        n_observations=len(actuals),
        n_excluded=excluded,
    )


class ForecastAnalyzer:
    """Forecast accuracy engine.

    Parameters
    ----------
    actuals : list[float | None]
        Actual observed values. Missing or non-finite values produce an
        insufficient-data result for the overall series and affected groups.
    forecasts : list[float | None]
        Forecasted values (same length as actuals), with the same missing-data
        policy as actuals.
    categories : list[str] | None
        Optional category labels for per-category breakdown.
    periods : list[str] | None
        Optional sortable time period labels (e.g. ISO dates or YYYY-Qn).
        Labels are sorted lexicographically and valid periods are treated as
        equally spaced. Direction uses an exact OLS fit of the reported
        (two-decimal) period MAPEs: a fitted change below -1 percentage
        point is improving, above +1 is degrading, otherwise stable.
        Zero-only and insufficient-data periods, and periods whose MAPE or
        bias overflows to a non-finite value, are omitted; fewer than two
        valid periods gives no direction.

    Raises
    ------
    ValueError
        If inputs have mismatched lengths or are empty.
    """

    def __init__(
        self,
        actuals: list[float | None],
        forecasts: list[float | None],
        categories: list[str] | None = None,
        periods: list[str] | None = None,
    ) -> None:
        if len(actuals) != len(forecasts):
            raise ValueError(
                f"actuals and forecasts must have same length, "
                f"got {len(actuals)} and {len(forecasts)}"
            )
        if not actuals:
            raise ValueError("At least one observation is required")
        if categories is not None and len(categories) != len(actuals):
            raise ValueError(
                f"categories must have same length as actuals, "
                f"got {len(categories)} and {len(actuals)}"
            )
        if periods is not None and len(periods) != len(actuals):
            raise ValueError(
                f"periods must have same length as actuals, "
                f"got {len(periods)} and {len(actuals)}"
            )

        self._actuals = list(actuals)
        self._forecasts = list(forecasts)
        self._categories = list(categories) if categories else None
        self._periods = list(periods) if periods else None

        logger.info(
            "ForecastAnalyzer initialized with %d observations",
            len(self._actuals),
        )

    def analyze(self) -> ForecastReport:
        """Run full forecast accuracy analysis.

        Returns
        -------
        ForecastReport
        """
        try:
            overall = _compute_accuracy(self._actuals, self._forecasts)
        except ValueError:
            # Every actual is zero → MAPE is undefined for the whole series.
            # Degrade to insufficient-data rather than crashing the report,
            # consistent with the per-category and per-period paths which
            # already swallow this exact condition. Mismatched-length and
            # empty inputs are rejected in __init__, so the only ValueError
            # reachable here is the all-zero case (#2386).
            overall = ForecastAccuracy(
                mape=None,
                bias=None,
                bias_direction="insufficient-data",
                grade="Insufficient data",
                n_observations=len(self._actuals),
                n_excluded=len(self._actuals),
            )

        by_category = self._category_breakdown()
        trend, trend_direction = self._trend_analysis()

        report = ForecastReport(
            overall=overall,
            by_category=by_category,
            trend=trend,
            trend_direction=trend_direction,
        )

        logger.info(
            "Forecast analysis: MAPE=%s (%s), bias=%s (%s)",
            overall.mape,
            overall.grade,
            overall.bias,
            overall.bias_direction,
        )

        return report

    def _category_breakdown(self) -> list[CategoryBreakdown]:
        if self._categories is None:
            return []

        groups: dict[str, tuple[list[float | None], list[float | None]]] = {}
        for actual, forecast, cat in zip(
            self._actuals, self._forecasts, self._categories
        ):
            if cat not in groups:
                groups[cat] = ([], [])
            groups[cat][0].append(actual)
            groups[cat][1].append(forecast)

        results = []
        for cat in sorted(groups.keys()):
            cat_actuals, cat_forecasts = groups[cat]
            try:
                accuracy = _compute_accuracy(cat_actuals, cat_forecasts)
                results.append(CategoryBreakdown(category=cat, accuracy=accuracy))
            except ValueError:
                logger.warning(
                    "Category %r skipped: all actuals are zero", cat
                )

        return results

    def _trend_analysis(self) -> tuple[list[TrendPoint], str | None]:
        if self._periods is None:
            return [], None

        groups: dict[str, tuple[list[float | None], list[float | None]]] = {}
        for actual, forecast, period in zip(
            self._actuals, self._forecasts, self._periods
        ):
            if period not in groups:
                groups[period] = ([], [])
            groups[period][0].append(actual)
            groups[period][1].append(forecast)

        points = []
        for period in sorted(groups):
            p_actuals, p_forecasts = groups[period]
            try:
                acc = _compute_accuracy(p_actuals, p_forecasts)
                if acc.mape is None or acc.bias is None:
                    logger.warning("Period %r skipped: insufficient data", period)
                    continue
                if not (math.isfinite(acc.mape) and math.isfinite(acc.bias)):
                    # Finite inputs can still overflow, e.g. a forecast of
                    # 1e10 against an actual of 1e-306.
                    logger.warning(
                        "Period %r skipped: MAPE or bias is not finite", period
                    )
                    continue
                points.append(TrendPoint(
                    period=period,
                    mape=acc.mape,
                    bias=acc.bias,
                ))
            except ValueError:
                logger.warning(
                    "Period %r skipped: all actuals are zero", period
                )

        if len(points) < 2:
            return points, None

        # OLS slope across every valid period, using equally spaced indices.
        # The fit is exact rational arithmetic on the reported MAPEs, so a
        # large MAPE can neither overflow the sums nor cancel out the smaller
        # periods. Each MAPE is read from its decimal string, the value the
        # report shows (two decimal places after rounding), so the +/-1 band
        # applies to reported values: 0.1 and 1.1 differ by exactly 1, while
        # their binary floats differ by slightly more. str() also handles
        # NumPy float16, float32 and longdouble scalars, which Fraction()
        # rejects. The offsets 2*i - (n - 1) are integers that sum to zero,
        # so the mean MAPE drops out of the slope; one period is two offset
        # units.
        n = len(points)
        offsets = [2 * i - (n - 1) for i in range(n)]
        slope = 2 * sum(
            offset * Fraction(str(point.mape))
            for offset, point in zip(offsets, points)
        ) / sum(offset * offset for offset in offsets)
        fitted_change = slope * (n - 1)
        if fitted_change < -1:
            direction = "improving"
        elif fitted_change > 1:
            direction = "degrading"
        else:
            direction = "stable"

        return points, direction
