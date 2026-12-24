"""Tests for precinct-VTD reconciliation (SU#635)."""

from __future__ import annotations

import pytest

from siege_utilities.geo.precinct_vtd import (
    ConfidenceLevel,
    DictNameMatchProvider,
    DictSpatialOverlapProvider,
    NAME_ONLY_MAX_CONFIDENCE,
    NameMatchProvider,
    OfficialCrosswalkEntry,
    PrecinctVTDMapping,
    PrecinctVTDReconciler,
    ReconciliationError,
    ReconciliationMethod,
    ReconciliationResult,
    SpatialOverlap,
    SpatialOverlapProvider,
    _confidence_level,
    _name_similarity,
    _normalize_name,
    reconcile_names,
    reconcile_official,
    reconcile_spatial,
)


class TestConfidenceLevel:
    def test_high(self):
        assert _confidence_level(0.95) == ConfidenceLevel.HIGH
        assert _confidence_level(0.85) == ConfidenceLevel.HIGH

    def test_medium(self):
        assert _confidence_level(0.70) == ConfidenceLevel.MEDIUM
        assert _confidence_level(0.60) == ConfidenceLevel.MEDIUM

    def test_low(self):
        assert _confidence_level(0.50) == ConfidenceLevel.LOW
        assert _confidence_level(0.0) == ConfidenceLevel.LOW


class TestNormalizeName:
    def test_basic(self):
        assert _normalize_name("Precinct 1A") == "precinct 1a"

    def test_strips_punctuation(self):
        assert _normalize_name("Dist. #5 (North)") == "dist 5 north"

    def test_empty(self):
        assert _normalize_name("") == ""


class TestNameSimilarity:
    def test_identical(self):
        assert _name_similarity("Precinct 1", "Precinct 1") == pytest.approx(1.0)

    def test_similar(self):
        sim = _name_similarity("Precinct 001", "Precinct 1")
        assert sim > 0.7

    def test_different(self):
        sim = _name_similarity("North Ward", "South District")
        assert sim < 0.5

    def test_empty(self):
        assert _name_similarity("", "test") == 0.0
        assert _name_similarity("test", "") == 0.0


class TestPrecinctVTDMapping:
    def test_defaults(self):
        m = PrecinctVTDMapping()
        assert m.confidence == 0.0
        assert m.method == ReconciliationMethod.SPATIAL

    def test_to_dict(self):
        m = PrecinctVTDMapping(
            precinct_id="P1", vtd_geoid="V1",
            overlap_pct=0.95, confidence=0.95,
            confidence_level=ConfidenceLevel.HIGH,
            method=ReconciliationMethod.SPATIAL,
        )
        d = m.to_dict()
        assert d["precinct_id"] == "P1"
        assert d["confidence_level"] == "high"
        assert "name_similarity" not in d

    def test_to_dict_with_name(self):
        m = PrecinctVTDMapping(name_similarity=0.85, notes="matched")
        d = m.to_dict()
        assert d["name_similarity"] == 0.85
        assert d["notes"] == "matched"


class TestReconciliationResult:
    def test_empty(self):
        r = ReconciliationResult()
        assert r.match_rate == 0.0
        assert r.high_confidence_count == 0

    def test_match_rate(self):
        r = ReconciliationResult(total_precincts=10, matched_precincts=8)
        assert r.match_rate == pytest.approx(0.8)

    def test_high_confidence_count(self):
        r = ReconciliationResult(mappings=[
            PrecinctVTDMapping(confidence_level=ConfidenceLevel.HIGH),
            PrecinctVTDMapping(confidence_level=ConfidenceLevel.LOW),
            PrecinctVTDMapping(confidence_level=ConfidenceLevel.HIGH),
        ])
        assert r.high_confidence_count == 2

    def test_for_precinct(self):
        r = ReconciliationResult(mappings=[
            PrecinctVTDMapping(precinct_id="P1", vtd_geoid="V1"),
            PrecinctVTDMapping(precinct_id="P1", vtd_geoid="V2"),
            PrecinctVTDMapping(precinct_id="P2", vtd_geoid="V3"),
        ])
        assert len(r.for_precinct("P1")) == 2
        assert len(r.for_precinct("P2")) == 1

    def test_to_dict(self):
        r = ReconciliationResult(
            total_precincts=5, matched_precincts=4,
            unmatched_precincts=["P5"],
            method_counts={"spatial": 3, "name_match": 1},
        )
        d = r.to_dict()
        assert d["match_rate"] == 0.8
        assert d["unmatched_precincts"] == ["P5"]


class TestDictSpatialOverlapProvider:
    def test_empty(self):
        p = DictSpatialOverlapProvider()
        assert p.compute_overlaps(["P1"]) == []

    def test_filters_by_id(self):
        p = DictSpatialOverlapProvider()
        p.add(SpatialOverlap(precinct_id="P1", vtd_geoid="V1", overlap_pct=0.9))
        p.add(SpatialOverlap(precinct_id="P2", vtd_geoid="V2", overlap_pct=0.8))
        result = p.compute_overlaps(["P1"])
        assert len(result) == 1
        assert result[0].precinct_id == "P1"


class TestDictNameMatchProvider:
    def test_empty(self):
        p = DictNameMatchProvider()
        assert p.get_precinct_names(["P1"]) == {}
        assert p.get_vtd_names() == {}

    def test_add_and_get(self):
        p = DictNameMatchProvider()
        p.add_precinct("P1", "Ward 1")
        p.add_vtd("V1", "Ward One")
        assert p.get_precinct_names(["P1"]) == {"P1": "Ward 1"}
        assert "V1" in p.get_vtd_names()


class TestReconcileSpatial:
    def test_basic(self):
        overlaps = [
            SpatialOverlap(precinct_id="P1", vtd_geoid="V1", overlap_pct=0.95),
        ]
        mappings = reconcile_spatial(overlaps)
        assert len(mappings) == 1
        assert mappings[0].confidence == 0.95
        assert mappings[0].confidence_level == ConfidenceLevel.HIGH

    def test_filters_low_overlap(self):
        overlaps = [
            SpatialOverlap(precinct_id="P1", vtd_geoid="V1", overlap_pct=0.005),
        ]
        assert reconcile_spatial(overlaps) == []

    def test_split_precinct(self):
        overlaps = [
            SpatialOverlap(precinct_id="P1", vtd_geoid="V1", overlap_pct=0.60),
            SpatialOverlap(precinct_id="P1", vtd_geoid="V2", overlap_pct=0.40),
        ]
        mappings = reconcile_spatial(overlaps)
        assert len(mappings) == 2


class TestReconcileNames:
    def test_exact_match(self):
        mappings = reconcile_names(
            {"P1": "Precinct 1"}, {"37001000001": "Precinct 1"},
            precinct_county={"P1": "37001"},
        )
        assert len(mappings) == 1
        assert mappings[0].name_similarity == pytest.approx(1.0)
        assert mappings[0].confidence == NAME_ONLY_MAX_CONFIDENCE
        assert mappings[0].confidence_level == ConfidenceLevel.MEDIUM

    def test_fuzzy_match(self):
        mappings = reconcile_names(
            {"P1": "Precinct 001"}, {"37001000001": "Precinct 1", "37001000002": "District 99"},
            precinct_county={"P1": "37001"},
        )
        assert len(mappings) == 1
        assert mappings[0].vtd_geoid == "37001000001"

    def test_no_match(self):
        mappings = reconcile_names(
            {"P1": "Alpha"}, {"37001000001": "Zulu"},
            precinct_county={"P1": "37001"},
        )
        assert len(mappings) == 0

    def test_best_match_selected(self):
        mappings = reconcile_names(
            {"P1": "North Ward 5"},
            {"37001000001": "North Ward 5", "37001000002": "North Ward 6"},
            precinct_county={"P1": "37001"},
        )
        assert mappings[0].vtd_geoid == "37001000001"


class TestReconcileOfficial:
    def test_basic(self):
        entries = [
            OfficialCrosswalkEntry(precinct_id="P1", vtd_geoid="V1", source="NC SBE 2022"),
        ]
        mappings = reconcile_official(entries)
        assert len(mappings) == 1
        assert mappings[0].confidence == 1.0
        assert mappings[0].method == ReconciliationMethod.OFFICIAL_CROSSWALK
        assert "NC SBE 2022" in mappings[0].notes

    def test_empty(self):
        assert reconcile_official([]) == []


class TestPrecinctVTDReconciler:
    def test_empty_input(self):
        rec = PrecinctVTDReconciler()
        result = rec.reconcile([])
        assert result.total_precincts == 0

    def test_spatial_only(self):
        sp = DictSpatialOverlapProvider()
        sp.add(SpatialOverlap(precinct_id="P1", vtd_geoid="V1", overlap_pct=0.90))
        sp.add(SpatialOverlap(precinct_id="P2", vtd_geoid="V2", overlap_pct=0.85))

        rec = PrecinctVTDReconciler(spatial_provider=sp)
        result = rec.reconcile(["P1", "P2"])
        assert result.total_precincts == 2
        assert result.matched_precincts == 2
        assert result.method_counts["spatial"] == 2

    def test_name_only(self):
        np = DictNameMatchProvider()
        np.add_precinct("P1", "Ward 1", county="37001")
        np.add_vtd("37001000001", "Ward 1")

        rec = PrecinctVTDReconciler(name_provider=np)
        result = rec.reconcile(["P1"])
        assert result.matched_precincts == 1
        assert result.method_counts["name_match"] == 1

    def test_official_crosswalk(self):
        xw = [OfficialCrosswalkEntry(precinct_id="P1", vtd_geoid="V1")]
        rec = PrecinctVTDReconciler(official_crosswalk=xw)
        result = rec.reconcile(["P1"])
        assert result.matched_precincts == 1
        assert result.method_counts["official_crosswalk"] == 1

    def test_official_overrides_spatial(self):
        sp = DictSpatialOverlapProvider()
        sp.add(SpatialOverlap(precinct_id="P1", vtd_geoid="V_WRONG", overlap_pct=0.95))

        xw = [OfficialCrosswalkEntry(precinct_id="P1", vtd_geoid="V_RIGHT")]

        rec = PrecinctVTDReconciler(spatial_provider=sp, official_crosswalk=xw)
        result = rec.reconcile(["P1"])
        official = [m for m in result.mappings if m.method == ReconciliationMethod.OFFICIAL_CROSSWALK]
        assert len(official) == 1
        assert official[0].vtd_geoid == "V_RIGHT"

    def test_combined_boost(self):
        sp = DictSpatialOverlapProvider()
        sp.add(SpatialOverlap(precinct_id="P1", vtd_geoid="37001000001", overlap_pct=0.80))

        np = DictNameMatchProvider()
        np.add_precinct("P1", "Ward 1")
        np.add_vtd("37001000001", "Ward 1")

        rec = PrecinctVTDReconciler(spatial_provider=sp, name_provider=np)
        result = rec.reconcile(["P1"])
        assert result.matched_precincts == 1
        combined = [m for m in result.mappings if m.method == ReconciliationMethod.COMBINED]
        assert len(combined) == 1
        assert combined[0].confidence == pytest.approx(0.86)
        assert combined[0].name_similarity == 1.0

    def test_unmatched_tracked(self):
        sp = DictSpatialOverlapProvider()
        sp.add(SpatialOverlap(precinct_id="P1", vtd_geoid="V1", overlap_pct=0.90))

        rec = PrecinctVTDReconciler(spatial_provider=sp)
        result = rec.reconcile(["P1", "P2", "P3"])
        assert result.matched_precincts == 1
        assert set(result.unmatched_precincts) == {"P2", "P3"}

    def test_split_precinct(self):
        sp = DictSpatialOverlapProvider()
        sp.add(SpatialOverlap(precinct_id="P1", vtd_geoid="V1", overlap_pct=0.60))
        sp.add(SpatialOverlap(precinct_id="P1", vtd_geoid="V2", overlap_pct=0.40))

        rec = PrecinctVTDReconciler(spatial_provider=sp)
        result = rec.reconcile(["P1"])
        assert result.matched_precincts == 1
        assert len(result.for_precinct("P1")) == 2

    def test_irrelevant_crosswalk_ignored(self):
        xw = [OfficialCrosswalkEntry(precinct_id="OTHER", vtd_geoid="V1")]
        rec = PrecinctVTDReconciler(official_crosswalk=xw)
        result = rec.reconcile(["P1"])
        assert result.matched_precincts == 0
        assert result.unmatched_precincts == ["P1"]


# ── Error-path tests ──────────────────────────────────────────────────


class TestReconcileEmptyPrecinctIds:
    """reconcile() with empty precinct_ids returns an empty result."""

    def test_empty_list_returns_empty_result(self):
        rec = PrecinctVTDReconciler()
        result = rec.reconcile([])
        assert result.total_precincts == 0
        assert result.matched_precincts == 0
        assert result.mappings == []
        assert result.unmatched_precincts == []
        assert result.errors == []


class TestReconcileSpatialProviderError:
    """reconcile() records error when spatial_provider raises."""

    def test_spatial_provider_error_captured(self):

        class BrokenSpatialProvider(SpatialOverlapProvider):
            def compute_overlaps(self, precinct_ids):
                raise RuntimeError("spatial backend unavailable")

        rec = PrecinctVTDReconciler(spatial_provider=BrokenSpatialProvider())
        # #1708: error collection is now the opt-in (allow_partial) path.
        result = rec.reconcile(["P1"], allow_partial=True)
        assert result.total_precincts == 1
        assert result.matched_precincts == 0
        assert len(result.errors) == 1
        assert "Spatial reconciliation error" in result.errors[0]
        assert "spatial backend unavailable" in result.errors[0]

    def test_spatial_provider_error_raises_by_default(self):
        # #1708: without allow_partial, a provider error must raise rather than
        # return a partial reconciliation.
        class BrokenSpatialProvider(SpatialOverlapProvider):
            def compute_overlaps(self, precinct_ids):
                raise RuntimeError("spatial backend unavailable")

        rec = PrecinctVTDReconciler(spatial_provider=BrokenSpatialProvider())
        with pytest.raises(ReconciliationError, match="spatial backend unavailable"):
            rec.reconcile(["P1"])


class TestReconcileNameProviderError:
    """reconcile() records error when name_provider raises."""

    def test_name_provider_error_captured(self):

        class BrokenNameProvider(NameMatchProvider):
            def get_precinct_names(self, precinct_ids):
                raise ValueError("name DB connection lost")

            def get_vtd_names(self):
                return {}

        rec = PrecinctVTDReconciler(name_provider=BrokenNameProvider())
        # #1708: error collection is now the opt-in (allow_partial) path.
        result = rec.reconcile(["P1"], allow_partial=True)
        assert result.total_precincts == 1
        assert result.matched_precincts == 0
        assert len(result.errors) == 1
        assert "Name matching error" in result.errors[0]
        assert "name DB connection lost" in result.errors[0]

    def test_name_provider_error_raises_by_default(self):
        # #1708: without allow_partial, a provider error must raise.
        class BrokenNameProvider(NameMatchProvider):
            def get_precinct_names(self, precinct_ids):
                raise ValueError("name DB connection lost")

            def get_vtd_names(self):
                return {}

        rec = PrecinctVTDReconciler(name_provider=BrokenNameProvider())
        with pytest.raises(ReconciliationError, match="name DB connection lost"):
            rec.reconcile(["P1"])


class TestReconcileSpatialZeroOverlap:
    """reconcile_spatial() with all overlaps below threshold returns empty."""

    def test_zero_overlap_returns_empty(self):
        overlaps = [
            SpatialOverlap(precinct_id="P1", vtd_geoid="V1", overlap_pct=0.0),
            SpatialOverlap(precinct_id="P1", vtd_geoid="V2", overlap_pct=0.005),
        ]
        mappings = reconcile_spatial(overlaps)
        assert mappings == []


class TestNameSimilarityEmptyStrings:
    """_name_similarity() with empty or whitespace-only strings returns 0."""

    def test_both_empty(self):
        assert _name_similarity("", "") == 0.0

    def test_first_empty(self):
        assert _name_similarity("", "Precinct 1") == 0.0

    def test_second_empty(self):
        assert _name_similarity("Ward 5", "") == 0.0

    def test_whitespace_only(self):
        # after normalization, whitespace-only strings become empty
        assert _name_similarity("   ", "Precinct 1") == 0.0


class TestNormalizeNameInvalidInput:
    """_normalize_name() raises on None input (no guard for non-str)."""

    def test_none_raises(self):
        with pytest.raises(AttributeError):
            _normalize_name(None)
