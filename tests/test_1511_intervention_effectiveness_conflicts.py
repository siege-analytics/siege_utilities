"""Regression tests for #1511 — InterventionMapper.

Two defects:
  * effectiveness() groups purely by action, so outcomes from different signals
    AND overridden-vs-rule-driven outcomes are pooled together — a rule's
    effectiveness is blended with human overrides and with unrelated signals
    that happen to share an action;
  * two rules for the same signal with equal priority but different actions are
    resolved silently (input order wins), with no signal that the mapping is
    ambiguous.
"""
import warnings

import pytest

from siege_utilities.analytics.intervention import (
    InterventionMapper,
    MappingRule,
)


@pytest.fixture
def mapper():
    return InterventionMapper(
        rules=[
            MappingRule(signal="a", action="shared", priority=0),
            MappingRule(signal="b", action="shared", priority=0),
        ]
    )


# --- effectiveness no longer pools across signals / override status ---------

def test_effectiveness_separates_signals_sharing_an_action(mapper):
    # Same action "shared" reached by two different signals.
    mapper.record_outcome("a", "shared", success=True)
    mapper.record_outcome("b", "shared", success=False)
    reports = mapper.effectiveness()
    # Must NOT be pooled into one 50%-row; one per signal.
    by_signal = {r.signal: r for r in reports}
    assert set(by_signal) == {"a", "b"}
    assert by_signal["a"].success_rate == 1.0
    assert by_signal["b"].success_rate == 0.0


def test_effectiveness_separates_override_from_rule_driven(mapper):
    mapper.record_outcome("a", "shared", success=True)  # rule-driven
    mapper.record_outcome(
        "a", "shared", success=False, overridden=True, override_reason="manual"
    )
    reports = mapper.effectiveness()
    # The rule-driven success must not be blended with the overridden failure.
    rule = [r for r in reports if not r.overridden]
    override = [r for r in reports if r.overridden]
    assert len(rule) == 1 and rule[0].success_rate == 1.0
    assert len(override) == 1 and override[0].success_rate == 0.0


# --- equal-priority conflicting rules are no longer silent ------------------

def test_equal_priority_conflict_warns():
    with pytest.warns(UserWarning, match="priority"):
        InterventionMapper(
            rules=[
                MappingRule(signal="x", action="one", priority=5),
                MappingRule(signal="x", action="two", priority=5),
            ]
        )


def test_equal_priority_same_action_is_not_a_conflict():
    # Same action, same priority -> no ambiguity, no warning.
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        InterventionMapper(
            rules=[
                MappingRule(signal="x", action="one", priority=5),
                MappingRule(signal="x", action="one", priority=5),
            ]
        )


def test_different_priority_is_not_a_conflict():
    # Higher-priority rule wins deterministically; no warning.
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        m = InterventionMapper(
            rules=[
                MappingRule(signal="x", action="low", priority=10),
                MappingRule(signal="x", action="high", priority=1),
            ]
        )
    assert m.map("x") == "high"
