"""Mutation-kill coverage for ``siege_utilities.geo.place_history`` (#2674,
part of #2655).

place_history chains GEOID crosswalks across census decades (plus the
Connecticut 2020->2022 planning-region recode), combining per-step weights into
terminal allocations. A wrong decade chain, a wrong weight combination/prune, a
wrong terminal-weight rule, or a mis-placed CT recode silently mislineages a
place or mis-allocates its weight. These tests pin the decade-transition chain,
the lineage weight/prune/terminal rules, the CT recode placement, the
dataclass defaults/properties, and the abstract provider contract.
"""

import pytest

from siege_utilities.geo.place_history import (
    CrosswalkProvider,
    CrosswalkRecord,
    DictCrosswalkProvider,
    Lineage,
    PlaceHistoryResult,
    _build_lineage,
    _decade_transitions,
    place_history,
)


# --- _decade_transitions chain (lines 348-376 + CENSUS_DECADE_YEARS @52) -----

def test_decade_transitions_forward_chain():
    assert _decade_transitions(2000, 2020) == [(2000, 2010), (2010, 2020)]


def test_decade_transitions_reverse_chain():
    assert _decade_transitions(2020, 2000) == [(2020, 2010), (2010, 2000)]


def test_decade_transitions_same_decade_empty():
    assert _decade_transitions(2005, 2008) == []
    assert _decade_transitions(2010, 2010) == []


def test_decade_years_spacing_is_exact():
    # a single transition spans exactly one decade — kills a mutated decade
    # constant (e.g. 2010 -> 2011) which would split/shift the chain
    assert _decade_transitions(2010, 2020) == [(2010, 2020)]
    assert _decade_transitions(1990, 2000) == [(1990, 2000)]


# --- Lineage.is_unchanged (lines 183-184) -----------------------------------

def test_is_unchanged_true_only_for_single_identical_terminal():
    lin = Lineage(origin_geoid="A", origin_year=2000, direction="forward")
    lin.terminal_geoids = ["A"]
    assert lin.is_unchanged is True


def test_is_unchanged_false_when_terminal_differs():
    lin = Lineage(origin_geoid="A", origin_year=2000, direction="forward")
    lin.terminal_geoids = ["B"]
    assert lin.is_unchanged is False


def test_is_unchanged_false_when_split_into_two():
    lin = Lineage(origin_geoid="A", origin_year=2000, direction="forward")
    lin.terminal_geoids = ["A", "B"]          # len 2 -> not unchanged
    assert lin.is_unchanged is False


def test_is_unchanged_false_when_no_terminals():
    # empty terminals -> not unchanged; the `len == 1` -> `len <= 1` mutant would
    # pass the guard and index [0] on an empty list (IndexError) -> killed
    lin = Lineage(origin_geoid="A", origin_year=2000, direction="forward")
    lin.terminal_geoids = []
    assert lin.is_unchanged is False


# --- PlaceHistoryResult.has_lineage / direction (lines 210, 214) ------------

def test_has_lineage_requires_steps():
    r = PlaceHistoryResult(geoid="A", from_year=2000, to_year=2020)
    assert r.has_lineage is False                      # lineage None
    lin = Lineage(origin_geoid="A", origin_year=2000, direction="forward")
    r.lineage = lin
    assert r.has_lineage is False                      # lineage present but 0 steps
    lin.steps.append(object())
    assert r.has_lineage is True


@pytest.mark.parametrize("fy, ty, expected", [
    (2000, 2020, "forward"), (2020, 2000, "reverse"), (2010, 2010, "forward"),
])
def test_direction(fy, ty, expected):
    # from==to -> forward (kills `<=` -> `<` at line 214)
    assert PlaceHistoryResult(geoid="A", from_year=fy, to_year=ty).direction == expected


# --- CrosswalkRecord defaults (line 235) ------------------------------------

def test_crosswalk_record_defaults():
    rec = CrosswalkRecord(source_geoid="A", target_geoid="B")
    assert rec.weight == 1.0
    assert rec.relationship == "IDENTICAL"
    assert rec.reverse_weight is None


# --- abstract provider contract (lines 248, 258) ----------------------------

def test_provider_requires_forward_mappings():
    class _OnlyReverse(CrosswalkProvider):
        def get_reverse_mappings(self, geoid, source_year, target_year, state_fips=None):
            return []
    with pytest.raises(TypeError):
        _OnlyReverse()


def test_provider_requires_reverse_mappings():
    class _OnlyForward(CrosswalkProvider):
        def get_forward_mappings(self, geoid, source_year, target_year, state_fips=None):
            return []
    with pytest.raises(TypeError):
        _OnlyForward()


# --- _build_lineage: chain, weight product, prune, terminal rule ------------

def _prov(*edges):
    p = DictCrosswalkProvider()
    for (sy, ty, s, t, *rest) in edges:
        w = rest[0] if rest else 1.0
        p.add(sy, ty, s, t, weight=w)
    return p


def test_build_lineage_forward_chain_weights_multiply():
    prov = _prov((2000, 2010, "A", "B", 0.5), (2010, 2020, "B", "C", 0.5))
    lin = _build_lineage("A", 2000, 2020, prov)
    assert lin.terminal_geoids == ["C"]
    assert lin.terminal_weights == {"C": pytest.approx(0.25)}   # 1*0.5*0.5 (kills cum*weight)
    assert len(lin.steps) == 2


def test_build_lineage_prunes_below_min_weight():
    prov = _prov((2000, 2010, "A", "B", 0.005))      # 0.005 < default min_weight 0.01
    lin = _build_lineage("A", 2000, 2010, prov)
    assert "B" not in lin.terminal_weights            # pruned (kills the prune compare)


def test_build_lineage_keeps_exactly_min_weight():
    prov = _prov((2000, 2010, "A", "B", 0.01))       # == min_weight -> kept
    lin = _build_lineage("A", 2000, 2010, prov, min_weight=0.01)
    assert lin.terminal_weights == {"B": pytest.approx(0.01)}


def test_build_lineage_unknown_reverse_weight_empties_terminal_weights():
    # reverse step with no reverse_weight and not a 1:1 IDENTICAL -> unknown
    # cumulative share -> terminal_weights cleared (the missing-share contract)
    prov = DictCrosswalkProvider()
    prov.add(2000, 2010, "A", "B", weight=0.4, relationship="SPLIT")  # reverse of 2010->2000
    lin = _build_lineage("B", 2010, 2000, prov)       # reverse query
    assert lin.terminal_geoids == ["A"]
    assert lin.terminal_weights == {}                  # unknown share -> empty


# --- CT 2020<->2022 recode placement (lines 405, 409) -----------------------

def test_ct_recode_appended_forward_across_2022():
    # A CT tract forward 2020->2022 must route through the ct recode step.
    # Use a CT tract GEOID (state 09) that the shared recode maps 1:1.
    prov = DictCrosswalkProvider()
    res = place_history("09001010101", 2020, 2022, provider=prov, allow_partial=True)
    # the lineage must include a step whose years are the 2020->2022 recode
    assert res.lineage is not None
    assert any(s.source_year == 2020 and s.target_year == 2022 for s in res.lineage.steps)


# --- place_history fail-closed + overlay continue (lines 596, 620) ----------

def test_place_history_fail_closed_without_provider():
    with pytest.raises(Exception):
        place_history("A", 2000, 2020, provider=None)   # no Django -> no provider -> raise


def test_place_history_allow_partial_returns_errors():
    res = place_history("A", 2000, 2020, provider=None, allow_partial=True)
    assert res.errors                                    # collected, not raised
