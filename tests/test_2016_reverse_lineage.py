"""#2016 - reverse place_history lineage: items 2, 3, 4.

Follow-up to #1434/#1772. This covers the buildable items:

  2. ``place_history()`` now accepts ``min_weight`` and forwards it; reverse
     pruning works when reverse shares are present.
  3. A 1:1 IDENTICAL reverse step with no explicit reverse share now publishes a
     trivial share of 1.0 (was an empty ``terminal_weights``).
  4. A degenerate crosswalk record (nan/inf/zero/negative weight) is dropped
     with a warning naming the source/target GEOIDs, the years and the weight
     (was a silent skip).

Item 1 (the dual meaning of ``LineageStep.weight`` in reverse) is a
public-surface representation decision held pending a product ruling; it is not
covered here.

Tamper check: revert the IDENTICAL reverse_weight=1.0 branch and item-3 goes
RED; drop the ``log.warning`` and item-4 goes RED; remove ``min_weight`` from
``place_history`` (or its forwarding) and item-2 goes RED.
"""

import logging

import pytest

from siege_utilities.geo.place_history import (
    DictCrosswalkProvider,
    _build_lineage,
    place_history,
)

pytestmark = pytest.mark.unit

_LOGGER = "siege_utilities.geo.place_history"


# --- item 3: IDENTICAL 1:1 reverse share is trivially 1.0 -----------------------

def test_identical_reverse_without_share_publishes_unit_weight():
    provider = DictCrosswalkProvider()
    # A10 -> A20, identical and unchanged, no explicit reverse_weight.
    provider.add(2010, 2020, "A10", "A20", weight=1.0, relationship="IDENTICAL")

    lineage = _build_lineage("A20", 2020, 2010, provider)

    assert lineage.terminal_geoids == ["A10"]
    assert lineage.terminal_weights == pytest.approx({"A10": 1.0})


def test_non_identical_reverse_without_share_still_omits_weights():
    """Guard: the 1.0 shortcut is IDENTICAL-only; a SPLIT with no share stays empty."""
    provider = DictCrosswalkProvider()
    provider.add(2010, 2020, "A10", "A20", weight=1.0, relationship="SPLIT")

    lineage = _build_lineage("A20", 2020, 2010, provider)

    assert lineage.terminal_geoids == ["A10"]
    assert lineage.terminal_weights == {}


def test_fractional_weight_identical_reverse_without_share_stays_unknown():
    """Guard: a fractional record defaulted to IDENTICAL is not genuinely 1:1,
    so its missing reverse share stays unknown (no 1.0 shortcut)."""
    provider = DictCrosswalkProvider()
    provider.add(2010, 2020, "A10", "A20", weight=0.3, relationship="IDENTICAL")

    lineage = _build_lineage("A20", 2020, 2010, provider)

    assert lineage.terminal_geoids == ["A10"]
    assert lineage.terminal_weights == {}


# --- item 4: degenerate records are dropped with a warning ----------------------

@pytest.mark.parametrize("bad_weight", [float("nan"), float("inf"), 0.0, -0.5])
def test_degenerate_record_is_dropped_with_a_warning(bad_weight, caplog):
    provider = DictCrosswalkProvider()
    provider.add(2000, 2010, "A00", "T10", weight=bad_weight)

    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        lineage = _build_lineage("A00", 2000, 2010, provider)

    # The record is still dropped (no step produced for the bad row).
    assert lineage.steps == []
    warnings = [r for r in caplog.records if r.name == _LOGGER and r.levelno == logging.WARNING]
    assert warnings, "expected a warning naming the skipped record"
    message = warnings[-1].getMessage()
    assert "A00" in message and "T10" in message
    assert "2000" in message and "2010" in message


def test_valid_record_emits_no_degenerate_warning(caplog):
    provider = DictCrosswalkProvider()
    provider.add(2000, 2010, "A00", "T10", weight=1.0)

    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        _build_lineage("A00", 2000, 2010, provider)

    assert not [
        r for r in caplog.records
        if r.name == _LOGGER and "skipping crosswalk record" in r.getMessage()
    ]


# --- item 2: place_history exposes min_weight; reverse pruning with shares ------

def _shared_reverse_provider():
    provider = DictCrosswalkProvider()
    # Reverse shares present: T20 <- M10 (1.0); M10 <- A00 (0.3), B00 (0.7).
    provider.add(2000, 2010, "A00", "M10", weight=0.6, reverse_weight=0.3)
    provider.add(2000, 2010, "B00", "M10", weight=0.4, reverse_weight=0.7)
    provider.add(2010, 2020, "M10", "T20", weight=1.0, reverse_weight=1.0)
    return provider


def test_place_history_accepts_min_weight_and_prunes_reverse_with_shares():
    provider = _shared_reverse_provider()

    kept = place_history("T20", 2020, 2000, provider=provider, min_weight=0.01)
    assert kept.errors == []
    assert set(kept.lineage.terminal_geoids) == {"A00", "B00"}
    assert kept.lineage.terminal_weights == pytest.approx({"A00": 0.3, "B00": 0.7})

    # A higher threshold prunes the small-share ancestor (0.3 < 0.5), keeps 0.7.
    pruned = place_history("T20", 2020, 2000, provider=provider, min_weight=0.5)
    assert pruned.errors == []
    assert pruned.lineage.terminal_geoids == ["B00"]
    assert pruned.lineage.terminal_weights == pytest.approx({"B00": 0.7})


def test_place_history_min_weight_defaults_to_prior_behaviour():
    provider = _shared_reverse_provider()
    # Default min_weight (0.01) keeps both ancestors — unchanged from before.
    result = place_history("T20", 2020, 2000, provider=provider)
    assert set(result.lineage.terminal_geoids) == {"A00", "B00"}
