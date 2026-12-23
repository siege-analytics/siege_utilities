"""#2406 — analytics.scoring trend consistency + previous_score validation.

- The trend direction is derived from the REPORTED (rounded) composite and the
  rounded trend, so it can no longer contradict the displayed numbers (a
  reported 70.0 vs a previous 70.0 is "stable", not "improving" off a
  sub-0.01 raw difference).
- previous_score is validated like the dimension scores, so NaN / inf /
  out-of-range values raise instead of producing a garbage trend direction.
"""
import pytest

from siege_utilities.analytics.scoring import Dimension, HealthScorer


def _one_dim_scorer():
    return HealthScorer(dimensions=[Dimension(name="d", weight=100.0)])


def test_trend_direction_matches_rounded_reported_value():
    """reported 70.0 vs previous 70.0 -> trend 0.0 / stable, not 'improving'."""
    scorer = _one_dim_scorer()
    result = scorer.score("e", {"d": 70.004}, previous_score=70.0)
    assert result.composite_score == pytest.approx(70.0)
    assert result.trend == pytest.approx(0.0)
    assert result.trend_direction == "stable"


def test_trend_direction_agrees_with_displayed_trend_sign():
    scorer = _one_dim_scorer()
    up = scorer.score("e", {"d": 75.0}, previous_score=70.0)
    assert up.trend == pytest.approx(5.0)
    assert up.trend_direction == "improving"
    down = scorer.score("e", {"d": 65.0}, previous_score=70.0)
    assert down.trend == pytest.approx(-5.0)
    assert down.trend_direction == "declining"


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), 150.0, -1.0])
def test_previous_score_rejects_non_finite_or_out_of_range(bad):
    scorer = _one_dim_scorer()
    with pytest.raises(ValueError, match=r"previous_score"):
        scorer.score("e", {"d": 50.0}, previous_score=bad)


def test_previous_score_none_gives_no_trend():
    scorer = _one_dim_scorer()
    result = scorer.score("e", {"d": 50.0})
    assert result.trend is None
    assert result.trend_direction is None
