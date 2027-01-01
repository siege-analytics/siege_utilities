"""Mutation-kill coverage for ``siege_utilities.geo.precinct_vtd`` (#2674, part
of #2655).

Precinct↔VTD reconciliation blends spatial overlap, name similarity and
official crosswalks into a confidence-scored mapping. A wrong threshold, a
wrong merge precedence, or a wrong combined-confidence weight silently mismaps a
precinct or mis-rates its confidence. These tests pin the spatial/name/official
builders, the merge precedence + suppression, and the exact combined-confidence
formula (0.7·spatial + 0.3·name).
"""

import pytest

from siege_utilities.geo.precinct_vtd import (
    MIN_NAME_SIMILARITY,
    MIN_OVERLAP_PCT,
    NAME_ONLY_MAX_CONFIDENCE,
    NAME_WEIGHT,
    SPATIAL_WEIGHT,
    ConfidenceLevel,
    OfficialCrosswalkEntry,
    PrecinctVTDMapping,
    ReconciliationMethod,
    SpatialOverlap,
    _confidence_level,
    _merge_mappings,
    reconcile_names,
    reconcile_official,
    reconcile_spatial,
)


# --- confidence thresholds (lines 77-81) ------------------------------------

@pytest.mark.parametrize("score, level", [
    (0.85, ConfidenceLevel.HIGH), (0.84, ConfidenceLevel.MEDIUM),
    (0.60, ConfidenceLevel.MEDIUM), (0.59, ConfidenceLevel.LOW), (0.0, ConfidenceLevel.LOW),
])
def test_confidence_level_thresholds(score, level):
    assert _confidence_level(score) == level


def test_weight_constants_are_exact():
    assert (SPATIAL_WEIGHT, NAME_WEIGHT) == (0.7, 0.3)
    assert MIN_OVERLAP_PCT == 0.01
    assert MIN_NAME_SIMILARITY == 0.50
    assert NAME_ONLY_MAX_CONFIDENCE == 0.84


# --- dataclass defaults + to_dict rounding (lines 101, 112-118, 191-194) ----

def test_spatial_overlap_defaults_zero():
    o = SpatialOverlap()
    assert (o.overlap_area, o.precinct_area, o.vtd_area, o.overlap_pct) == (0.0, 0.0, 0.0, 0.0)


def test_mapping_to_dict_rounds_to_4_places():
    m = PrecinctVTDMapping(precinct_id="p", vtd_geoid="v",
                           overlap_pct=0.123456789, confidence=0.987654321,
                           name_similarity=0.555555)
    d = m.to_dict()
    assert d["overlap_pct"] == 0.1235        # round(...,4), not 3/5 places
    assert d["confidence"] == 0.9877
    assert d["name_similarity"] == 0.5556


# --- reconcile_spatial: MIN_OVERLAP filter (lines 373-383) ------------------

def test_reconcile_spatial_filters_below_min_overlap():
    below = SpatialOverlap(precinct_id="p1", vtd_geoid="v1", overlap_pct=0.005)
    ok = SpatialOverlap(precinct_id="p2", vtd_geoid="v2", overlap_pct=0.80)
    out = reconcile_spatial([below, ok])
    assert [m.precinct_id for m in out] == ["p2"]       # below-min skipped (continue)
    assert out[0].confidence == 0.80                     # confidence == overlap_pct
    assert out[0].method == ReconciliationMethod.SPATIAL


def test_reconcile_spatial_keeps_exactly_min_overlap():
    # overlap == MIN_OVERLAP_PCT (0.01) is KEPT, not dropped — kills the
    # `overlap_pct < MIN` -> `<= MIN` boundary mutant (line 373)
    out = reconcile_spatial([SpatialOverlap(precinct_id="p", vtd_geoid="v",
                                            overlap_pct=MIN_OVERLAP_PCT)])
    assert [m.precinct_id for m in out] == ["p"]


# --- reconcile_names: county-gating, best match, cap (lines 418-441) --------

def test_reconcile_names_best_match_capped_and_county_gated():
    # precinct p1 in county 37001; VTDs in that county
    pnames = {"p1": "Downtown Precinct"}
    vnames = {"37001000100": "Downtown Precinct", "37001000200": "Uptown"}
    county = {"p1": "37001"}
    out = reconcile_names(pnames, vnames, county)
    assert len(out) == 1
    m = out[0]
    assert m.vtd_geoid == "37001000100"                 # best (identical) name wins
    assert m.name_similarity == pytest.approx(1.0)       # raw similarity retained
    assert m.confidence == NAME_ONLY_MAX_CONFIDENCE      # capped below HIGH (0.84)
    assert m.method == ReconciliationMethod.NAME_MATCH


def test_reconcile_names_skips_without_county():
    # no county evidence -> no name matching (never guess)
    out = reconcile_names({"p1": "Downtown"}, {"37001000100": "Downtown"}, {})
    assert out == []


def test_reconcile_names_below_min_similarity_no_mapping():
    out = reconcile_names({"p1": "Zzzzz"}, {"37001000100": "Downtown Precinct"}, {"p1": "37001"})
    assert out == []                                     # similarity < 0.5 -> no mapping


# --- reconcile_official (lines 449-460) -------------------------------------

def test_reconcile_official_is_high_confidence():
    out = reconcile_official([OfficialCrosswalkEntry(
        precinct_id="p1", vtd_geoid="v1", source="NC SBE 2022")])
    assert out[0].confidence == 1.0
    assert out[0].overlap_pct == 1.0
    assert out[0].confidence_level == ConfidenceLevel.HIGH
    assert out[0].method == ReconciliationMethod.OFFICIAL_CROSSWALK


# --- _merge_mappings: precedence, suppression, combined confidence ----------

def test_merge_official_suppresses_name_alternative():
    official = reconcile_official([OfficialCrosswalkEntry(precinct_id="p1", vtd_geoid="vA")])
    names = [PrecinctVTDMapping(precinct_id="p1", vtd_geoid="vB", confidence=0.84,
                                method=ReconciliationMethod.NAME_MATCH, name_similarity=0.84)]
    out = _merge_mappings([], names, official)
    assert {m.vtd_geoid for m in out} == {"vA"}          # name alt vB suppressed


def test_merge_high_spatial_suppresses_name_alternative():
    spatial = [PrecinctVTDMapping(precinct_id="p1", vtd_geoid="vA", overlap_pct=0.96,
                                  confidence=0.96, method=ReconciliationMethod.SPATIAL)]
    names = [PrecinctVTDMapping(precinct_id="p1", vtd_geoid="vB", confidence=0.80,
                                method=ReconciliationMethod.NAME_MATCH, name_similarity=0.80)]
    out = _merge_mappings(spatial, names, [])
    assert {m.vtd_geoid for m in out} == {"vA"}          # >=0.95 spatial suppresses name


def test_merge_combined_confidence_formula():
    spatial = [PrecinctVTDMapping(precinct_id="p1", vtd_geoid="vA", overlap_pct=0.90,
                                  confidence=0.90, method=ReconciliationMethod.SPATIAL)]
    names = [PrecinctVTDMapping(precinct_id="p1", vtd_geoid="vA", confidence=0.60,
                                method=ReconciliationMethod.NAME_MATCH, name_similarity=0.60)]
    out = _merge_mappings(spatial, names, [])
    assert len(out) == 1
    m = out[0]
    assert m.method == ReconciliationMethod.COMBINED
    # 0.7*0.90 + 0.3*0.60 = 0.81  (pins SPATIAL_WEIGHT/NAME_WEIGHT and the * / +)
    assert m.confidence == pytest.approx(0.81)
    assert m.confidence_level == ConfidenceLevel.MEDIUM


def test_merge_high_spatial_suppresses_at_exactly_95():
    # overlap == SPATIAL_NAME_SUPPRESSION_PCT (0.95) still suppresses a name
    # alternative — kills the `>= 0.95` -> `> 0.95` boundary mutant (line 496)
    spatial = [PrecinctVTDMapping(precinct_id="p1", vtd_geoid="vA", overlap_pct=0.95,
                                  confidence=0.95, method=ReconciliationMethod.SPATIAL)]
    names = [PrecinctVTDMapping(precinct_id="p1", vtd_geoid="vB", confidence=0.80,
                                method=ReconciliationMethod.NAME_MATCH, name_similarity=0.80)]
    out = _merge_mappings(spatial, names, [])
    assert {m.vtd_geoid for m in out} == {"vA"}


def test_merge_combines_at_exactly_min_similarity():
    # name_similarity == MIN_NAME_SIMILARITY (0.50) still boosts to COMBINED —
    # kills the combine-gate `>= MIN` -> `> MIN` boundary mutant (line 515)
    spatial = [PrecinctVTDMapping(precinct_id="p1", vtd_geoid="vA", overlap_pct=0.90,
                                  confidence=0.90, method=ReconciliationMethod.SPATIAL)]
    names = [PrecinctVTDMapping(precinct_id="p1", vtd_geoid="vA", confidence=0.50,
                                method=ReconciliationMethod.NAME_MATCH,
                                name_similarity=MIN_NAME_SIMILARITY)]
    out = _merge_mappings(spatial, names, [])
    assert out[0].method == ReconciliationMethod.COMBINED
    assert out[0].confidence == pytest.approx(0.7 * 0.90 + 0.3 * 0.50)  # 0.78


def test_merge_duplicate_spatial_keeps_higher_confidence():
    # two spatial mappings for the same (precinct, vtd): the higher-confidence
    # one wins. Kills the dedup guard `existing.method != OFFICIAL` (485) and the
    # `m.confidence > existing.confidence` comparison (486) — a wrong operator
    # would keep the lower-confidence mapping.
    lo = PrecinctVTDMapping(precinct_id="p1", vtd_geoid="vA", overlap_pct=0.50,
                            confidence=0.50, method=ReconciliationMethod.SPATIAL)
    hi = PrecinctVTDMapping(precinct_id="p1", vtd_geoid="vA", overlap_pct=0.90,
                            confidence=0.90, method=ReconciliationMethod.SPATIAL)
    out = _merge_mappings([lo, hi], [], [])
    assert len(out) == 1
    assert out[0].confidence == 0.90


def test_merge_official_not_overwritten_by_spatial():
    official = reconcile_official([OfficialCrosswalkEntry(precinct_id="p1", vtd_geoid="vA")])
    spatial = [PrecinctVTDMapping(precinct_id="p1", vtd_geoid="vA", overlap_pct=0.50,
                                  confidence=0.50, method=ReconciliationMethod.SPATIAL)]
    out = _merge_mappings(spatial, [], official)
    assert len(out) == 1
    assert out[0].method == ReconciliationMethod.OFFICIAL_CROSSWALK
    assert out[0].confidence == 1.0


def test_name_mapping_overlap_pct_is_zero():
    out = reconcile_names({"p1": "Downtown"}, {"37001000100": "Downtown"}, {"p1": "37001"})
    assert out[0].overlap_pct == 0.0     # name-only mapping has no spatial overlap (line 436)


def test_reconciliation_result_to_dict_rounds_match_rate():
    from siege_utilities.geo.precinct_vtd import ReconciliationResult
    r = ReconciliationResult(total_precincts=3, matched_precincts=1)  # 1/3 = 0.3333...
    assert r.to_dict()["match_rate"] == 0.3333


def test_mapping_defaults_zero():
    m = PrecinctVTDMapping()
    assert (m.overlap_pct, m.confidence) == (0.0, 0.0)
    assert m.confidence_level == ConfidenceLevel.LOW


def test_merge_name_below_min_similarity_not_combined():
    spatial = [PrecinctVTDMapping(precinct_id="p1", vtd_geoid="vA", overlap_pct=0.90,
                                  confidence=0.90, method=ReconciliationMethod.SPATIAL)]
    names = [PrecinctVTDMapping(precinct_id="p1", vtd_geoid="vA", confidence=0.40,
                                method=ReconciliationMethod.NAME_MATCH, name_similarity=0.40)]
    out = _merge_mappings(spatial, names, [])
    # name_similarity 0.40 < MIN 0.50 -> no boost, stays plain SPATIAL at 0.90
    assert out[0].method == ReconciliationMethod.SPATIAL
    assert out[0].confidence == 0.90


# --- abstract provider contracts (lines 220, 245, 249) ----------------------

from siege_utilities.geo.precinct_vtd import SpatialOverlapProvider, NameMatchProvider


def test_spatial_overlap_provider_is_abstract():
    class _Incomplete(SpatialOverlapProvider):
        pass
    with pytest.raises(TypeError):
        _Incomplete()                                   # kills RemoveDecorator @ 220


def test_name_match_provider_requires_get_precinct_names():
    class _OnlyVtd(NameMatchProvider):
        def get_vtd_names(self):
            return {}
    with pytest.raises(TypeError):
        _OnlyVtd()                                      # kills RemoveDecorator @ 245


def test_name_match_provider_requires_get_vtd_names():
    class _OnlyPrecinct(NameMatchProvider):
        def get_precinct_names(self, precinct_ids):
            return {}
    with pytest.raises(TypeError):
        _OnlyPrecinct()                                 # kills RemoveDecorator @ 249
