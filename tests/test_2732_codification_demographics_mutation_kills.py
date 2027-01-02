"""Mutation-kill coverage for
``siege_utilities.geo.codification_demographics`` (#2732, part of #2655).

``compute_demographic_signature`` produces address-weighted race/housing/voting
shares for a codified area. A wrong weight, a wrong denominator, or a dropped
block is a wrong demographic signature — the correctness class this audit must
kill. Survivors addressed here:

* ``BlockDemographics`` zero-defaults (a block with no data must default to 0
  population/housing, not 1) — lines 46-54.
* ``BlockDemographicsProvider.get_demographics`` abstractness — line 94.
* the ``continue`` that skips a missing-demographics block (a ``break`` would
  drop every later block) — line 155.
* the ``pop > 0`` / ``housing_total > 0`` inclusion thresholds (a ``> 1`` mutant
  drops a 1-person / 1-unit block) — lines 171, 174.
* the final ``/ total_addresses`` rate divisions for asian/other — lines 188-189.

(The ``pop != 0`` / ``> 0`` -> ``!= 0`` comparison mutants on lines 163/171/174
are triaged equivalent: population and housing counts are non-negative, so the
two predicates coincide on the valid domain. See mutation/triage.)
"""

import pytest

from siege_utilities.geo.codification_demographics import (
    BlockDemographics,
    BlockDemographicsProvider,
    compute_demographic_signature,
)


# --- BlockDemographics zero-defaults (lines 46-54) --------------------------

def test_block_demographics_defaults_are_zero():
    """A block constructed with no data defaults to 0 everywhere (and "" geoid).
    Kills NumberReplacer on every dataclass default (0 -> 1/-1)."""
    d = BlockDemographics()
    assert d.block_geoid == ""
    assert d.total_population == 0
    assert d.voting_age_population == 0
    assert d.white == 0
    assert d.black == 0
    assert d.hispanic == 0
    assert d.asian == 0
    assert d.other_race == 0
    assert d.housing_total == 0
    assert d.housing_occupied == 0
    assert d.housing_vacant == 0


# --- abstract provider (line 94) --------------------------------------------

def test_provider_without_get_demographics_cannot_instantiate():
    class _Incomplete(BlockDemographicsProvider):
        pass

    with pytest.raises(TypeError):
        _Incomplete()


# --- missing-demographics block: continue, not break (line 155) -------------

def test_missing_block_is_skipped_not_break():
    """A block with no demographics must be skipped while later blocks are still
    processed. A ``break`` would stop at the first missing block, dropping the
    present one -> weighted_blocks would be 0."""
    counts = {"missing": 5, "present": 3}  # missing is first
    demographics = {
        "present": BlockDemographics(
            block_geoid="present", total_population=100, white=50,
        )
    }
    sig = compute_demographic_signature(counts, demographics)
    assert sig.weighted_blocks == 1  # the present block was reached (break -> 0)
    assert sig.total_block_population == 100


# --- pop>0 / housing_total>0 inclusion thresholds (lines 171, 174) ----------

def test_one_person_block_contributes_to_voting_age():
    """pop == 1 must count toward the voting-age rate. The ``pop > 1`` mutant
    would drop it, giving pct_voting_age 0 instead of 1."""
    counts = {"g": 1}
    demographics = {"g": BlockDemographics(
        block_geoid="g", total_population=1, voting_age_population=1,
    )}
    sig = compute_demographic_signature(counts, demographics)
    assert sig.pct_voting_age == 1.0


def test_one_unit_housing_block_contributes_to_housing_rate():
    """housing_total == 1 must count toward the housing rate. The
    ``housing_total > 1`` mutant would drop it, giving pct_housing_occupied 0."""
    counts = {"g": 1}
    demographics = {"g": BlockDemographics(
        block_geoid="g", total_population=0, housing_total=1, housing_occupied=1,
    )}
    sig = compute_demographic_signature(counts, demographics)
    assert sig.pct_housing_occupied == 1.0
    assert sig.pct_housing_vacant == 0.0


# --- final rate divisions for asian/other (lines 188, 189) ------------------

def test_asian_and_other_rates_are_address_weighted_divisions():
    """pct_asian / pct_other are (address-weighted share) / total_addresses.
    Chosen so / differs from *, ** and % (total_addresses = 8 > 1; nonzero
    weighted shares)."""
    counts = {"g1": 3, "g2": 5}
    demographics = {
        "g1": BlockDemographics(block_geoid="g1", total_population=100,
                                asian=10, other_race=20),
        "g2": BlockDemographics(block_geoid="g2", total_population=100,
                                asian=30, other_race=40),
    }
    sig = compute_demographic_signature(counts, demographics)
    # weighted_asian = 3*(10/100) + 5*(30/100) = 1.8 ; / 8 = 0.225
    assert sig.pct_asian == pytest.approx(0.225)
    # weighted_other = 3*(20/100) + 5*(40/100) = 2.6 ; / 8 = 0.325
    assert sig.pct_other == pytest.approx(0.325)
