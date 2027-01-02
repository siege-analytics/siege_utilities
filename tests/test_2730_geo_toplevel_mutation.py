"""#2730 — mutation-kill tests for geo top-level modules (group B).

Targeted assertions that kill specific surviving mutants found by the cosmic-ray
audit. Each test is tamper-proven: it goes RED on the named mutant and GREEN on
clean source. Grouped by module.
"""

from __future__ import annotations

import sys
import types
from types import SimpleNamespace

import numpy as np
import pytest


# ---------------------------------------------------------------------------
# vector_files.py
# ---------------------------------------------------------------------------
class TestVectorFilesFirstMatch:
    """Kills NumberReplacer on ``return matches[0]`` (line 47): the contract is
    'returns the FIRST match found' (alphabetically, via sorted()). A mutant
    returning ``matches[1]`` would yield the second file."""

    def test_returns_alphabetically_first_of_multiple_same_ext(self, tmp_path):
        from siege_utilities.geo.vector_files import (
            find_vector_dataset_file_in_directory,
        )

        # Two shapefiles in the same dir; sorted() -> "a_first.shp" precedes
        # "z_last.shp". matches[0] must be a_first; matches[1] would be z_last.
        (tmp_path / "z_last.shp").write_text("")
        (tmp_path / "a_first.shp").write_text("")

        result = find_vector_dataset_file_in_directory(tmp_path)
        assert result == tmp_path / "a_first.shp"

    def test_single_match_is_returned_not_index_error(self, tmp_path):
        # Complements the above: with exactly one file, matches[1] would raise
        # IndexError, so this pins that the first (index 0) element is used.
        from siege_utilities.geo.vector_files import (
            find_vector_dataset_file_in_directory,
        )

        (tmp_path / "only.geojson").write_text("")
        result = find_vector_dataset_file_in_directory(tmp_path)
        assert result == tmp_path / "only.geojson"


# ---------------------------------------------------------------------------
# codification.py
# ---------------------------------------------------------------------------


def _fake_gr(block_geoid="", tract_geoid="", county_geoid="", state_geoid=""):
    return SimpleNamespace(
        block_geoid=block_geoid,
        tract_geoid=tract_geoid,
        county_geoid=county_geoid,
        state_geoid=state_geoid,
    )


class TestCodificationResultDefaults:
    """Kills NumberReplacer on CodificationResult field defaults (lines 75-77)."""

    def test_empty_result_numeric_defaults(self):
        from siege_utilities.geo.codification import CodificationResult

        r = CodificationResult()
        assert r.total_addresses == 0
        assert r.matched_addresses == 0
        assert r.match_rate == 0.0


class TestTopBlocksDefaultN:
    """Kills NumberReplacer on ``top_blocks(n=10)`` default (line 99): with more
    than 10 blocks the default must cap the result at exactly 10."""

    def test_default_caps_at_ten(self):
        from siege_utilities.geo.codification import BlockProfile, CodificationResult

        r = CodificationResult(
            blocks=[BlockProfile(block_geoid=f"B{i}", address_count=i) for i in range(12)]
        )
        assert len(r.top_blocks()) == 10


class TestBuildBlockProfilesFallbackKey:
    """Kills ReplaceOrWithAnd on the grouping key
    ``geoid = gr.block_geoid or gr.tract_geoid or gr.county_geoid or "unknown"``
    (line 184). The key drives how results GROUP into blocks; the pre-existing
    test only checked the stored meta, not the key, so the mutant survived."""

    def test_tract_fallback_key_keeps_distinct_tracts_distinct(self):
        # block_geoid empty, distinct tracts, SAME county. Correct key = tract, so
        # two blocks. Mutant ``tract and county`` collapses both to county → 1.
        from siege_utilities.geo.codification import _build_block_profiles

        profiles = _build_block_profiles([
            _fake_gr(block_geoid="", tract_geoid="T1", county_geoid="C1"),
            _fake_gr(block_geoid="", tract_geoid="T2", county_geoid="C1"),
        ])
        assert len(profiles) == 2

    def test_county_fallback_key_keeps_distinct_counties_distinct(self):
        # block + tract empty, distinct counties. Correct key = county → two blocks.
        # Mutant ``county and "unknown"`` collapses both to "unknown" → 1.
        from siege_utilities.geo.codification import _build_block_profiles

        profiles = _build_block_profiles([
            _fake_gr(block_geoid="", tract_geoid="", county_geoid="C1"),
            _fake_gr(block_geoid="", tract_geoid="", county_geoid="C2"),
        ])
        assert len(profiles) == 2


class TestDefaultGeocoderErrorContract:
    """Kills ExceptionReplacer on ``_get_default_geocoder`` handlers (223, 228).
    The contract: a missing provider raises ImportError with an install hint;
    an initialisation failure is re-raised as SiegeGeoError (provider-contract
    consistency). Mutated handlers let the raw exception escape instead."""

    def _inject_census_batch(self, monkeypatch, ctor):
        mod = types.ModuleType("siege_utilities.geo.providers.census_batch")
        if ctor is not None:
            mod.CensusBatchGeocoder = ctor
        monkeypatch.setitem(
            sys.modules, "siege_utilities.geo.providers.census_batch", mod
        )

    def test_missing_geocoder_raises_importerror_with_install_hint(self, monkeypatch):
        from siege_utilities.geo import codification

        # Module present but WITHOUT CensusBatchGeocoder → `from ... import
        # CensusBatchGeocoder` raises ImportError.
        self._inject_census_batch(monkeypatch, ctor=None)
        with pytest.raises(ImportError, match="install with"):
            codification._get_default_geocoder()

    @pytest.mark.parametrize(
        "exc_type", [RuntimeError, ValueError, TypeError, AttributeError, OSError]
    )
    def test_init_failure_reraised_as_siege_geo_error(self, monkeypatch, exc_type):
        from siege_utilities.geo import codification
        from siege_utilities.exceptions import SiegeGeoError

        def _boom(*a, **k):
            raise exc_type("init blew up")

        self._inject_census_batch(monkeypatch, ctor=_boom)
        with pytest.raises(SiegeGeoError, match="Failed to initialise"):
            codification._get_default_geocoder()


# ---------------------------------------------------------------------------
# codification_recency.py
# ---------------------------------------------------------------------------
class TestCodificationRecency:
    def test_tiger_vintages_exact_contract(self):
        # Kills the 14 NumberReplacer mutants on the public TIGER_VINTAGES list
        # (line 26): the exact even-year set is a documented data contract.
        from siege_utilities.geo.codification_recency import TIGER_VINTAGES

        assert TIGER_VINTAGES == [2010, 2012, 2014, 2016, 2018, 2020, 2022, 2024]

    def test_is_new_construction_requires_exact_latest_vintage(self):
        # Kills ReplaceComparisonOperator_Eq_GtE (line 51): a year AFTER the
        # latest known vintage is NOT "first appeared in the latest vintage".
        from siege_utilities.geo.codification_recency import AddressVintage

        assert AddressVintage(present_in=[2024], first_vintage=2024).is_new_construction is True
        assert AddressVintage(present_in=[2022], first_vintage=2022).is_new_construction is False
        # >= would wrongly return True here; == returns False.
        assert AddressVintage(present_in=[2026], first_vintage=2026).is_new_construction is False
        # empty present_in short-circuits to False
        assert AddressVintage(present_in=[], first_vintage=2024).is_new_construction is False

    def test_provider_base_is_abstract(self):
        # Kills RemoveDecorator on @abc.abstractmethod (line 78): without it the
        # base class would be directly instantiable.
        from siege_utilities.geo.codification_recency import AddressVintageProvider

        with pytest.raises(TypeError):
            AddressVintageProvider()

    def test_vintage_pct_is_true_fraction_not_floordiv(self):
        # Kills ReplaceBinaryOperator_Div_FloorDiv (line 120): floordiv would
        # zero every percentage.
        from siege_utilities.geo.codification_recency import (
            AddressVintage,
            compute_recency,
        )

        vintages = [
            AddressVintage(input_id="a", first_vintage=2010),
            AddressVintage(input_id="b", first_vintage=2010),
            AddressVintage(input_id="c", first_vintage=2012),
            AddressVintage(input_id="d", first_vintage=2014),
        ]
        result = compute_recency(vintages)
        assert result.vintage_pct[2010] == 0.5
        assert result.vintage_pct[2012] == 0.25

    def test_even_count_median_is_lower_central(self):
        # Kills ReplaceBinaryOperator_Sub_RShift (line 132) and pins the even-count
        # LOWER-median rule. 6 sorted years → mid=3, lower central = index 2.
        # mid>>1 would give index 1 (wrong).
        from siege_utilities.geo.codification_recency import (
            AddressVintage,
            compute_recency,
        )

        years = [2010, 2012, 2014, 2016, 2018, 2020]
        vintages = [AddressVintage(input_id=str(y), first_vintage=y) for y in years]
        result = compute_recency(vintages)
        assert result.median_vintage == 2014  # sorted[2], the lower of 2014/2016


# ---------------------------------------------------------------------------
# s2_utils.py
# ---------------------------------------------------------------------------
s2sphere = pytest.importorskip("s2sphere")


def _cell_at(lat, lon, level):
    import s2sphere as s2
    return s2.CellId.from_lat_lng(s2.LatLng.from_degrees(lat, lon)).parent(level)


class TestS2AreaTables:
    def test_level_area_table_quarters_each_level(self):
        # Kills NumberReplacer on S2_LEVEL_0_AREA_KM2 (126) and the `4` in the
        # /4**level derivation (127): public area-table data contract (#1487).
        from siege_utilities.geo.s2_utils import S2_LEVEL_AREA_KM2

        assert S2_LEVEL_AREA_KM2[0] == 85_011_012.19
        assert S2_LEVEL_AREA_KM2[1] == 85_011_012.19 / 4
        assert S2_LEVEL_AREA_KM2[2] == 85_011_012.19 / 16

    def test_bbox_estimate_uses_earth_radius_and_area(self):
        # Kills NumberReplacer on _EARTH_RADIUS_KM (125) and the Mul/Sub/Div math
        # in _bbox_level_cell_estimate (851-853) by pinning a known estimate.
        from siege_utilities.geo import s2_utils

        # 1°x1° box at the equator, level 12. area = R^2 * |sin1°-sin0°| * 1° rad.
        import math
        R = 6371.0088
        expected_area = (R ** 2) * abs(math.sin(math.radians(1.0)) - 0.0) * math.radians(1.0)
        expected = expected_area / s2_utils.S2_LEVEL_AREA_KM2[12]
        got = s2_utils._bbox_level_cell_estimate((0.0, 0.0, 1.0, 1.0), 12)
        assert got == pytest.approx(expected, rel=1e-9)
        assert got > 0


class TestS2ValidateLevel:
    def test_bounds(self):
        # Kills NumberReplacer on the 0 / 30 bounds of _validate_level (749).
        from siege_utilities.geo.s2_utils import _validate_level

        _validate_level(0)
        _validate_level(30)
        with pytest.raises(ValueError):
            _validate_level(31)
        with pytest.raises(ValueError):
            _validate_level(-1)


class TestS2Defaults:
    def test_index_points_default_level_is_12(self):
        # Kills NumberReplacer on s2_index_points level=12 default (177).
        import pandas as pd
        from siege_utilities.geo.s2_utils import s2_index_points, s2_token_to_cell_id
        import s2sphere as s2

        df = pd.DataFrame({"lat": [41.8781], "lon": [-87.6298]})
        tok = s2_index_points(df, "lat", "lon")  # no level -> 12
        cid = s2.CellId(s2_token_to_cell_id(tok.iloc[0]))
        assert cid.level() == 12

    def test_kring_default_k_is_one(self):
        # Kills NumberReplacer on s2_kring k=1 default (543): default ring is the
        # cell plus its same-level neighbors (>1 cell, small).
        from siege_utilities.geo.s2_utils import s2_kring

        cid = _cell_at(41.8781, -87.6298, 10).id()
        ring = s2_kring(cid)  # default k=1
        assert len(ring) >= 2  # self + neighbors; k=0 would be just {self}
        assert cid in ring

    def test_bbox_to_cells_respects_default_cell_budget(self):
        # Kills NumberReplacer on s2_bbox_to_cells max_cells=64 default (721).
        from siege_utilities.geo.s2_utils import s2_bbox_to_cells

        cells = s2_bbox_to_cells(40.0, -75.0, 41.0, -74.0)  # defaults
        assert 1 <= len(cells) <= 64


class TestS2CoordinateValidation:
    def test_out_of_range_lon_lat_rejected(self):
        # Kills NumberReplacer on the 180/90 coordinate bounds (223, 224). Use
        # BOUNDARY values so both mutation directions die: the exact limit must
        # be ACCEPTED (kills 180->179 / 90->89) and limit+0.5 REJECTED (kills
        # 180->181 / 90->91). A far value like 200 would be rejected under both.
        import pandas as pd
        from siege_utilities.geo.s2_utils import s2_index_points

        # exact limits are valid (antimeridian / pole) -> no raise
        ok = s2_index_points(
            pd.DataFrame({"lat": [90.0, -90.0], "lon": [180.0, -180.0]}), "lat", "lon"
        )
        assert len(ok) == 2
        # just past the longitude limit -> raise
        with pytest.raises(ValueError):
            s2_index_points(pd.DataFrame({"lat": [10.0], "lon": [180.5]}), "lat", "lon")
        # just past the latitude limit -> raise
        with pytest.raises(ValueError):
            s2_index_points(pd.DataFrame({"lat": [90.5], "lon": [10.0]}), "lat", "lon")
        # far out-of-range still rejected
        with pytest.raises(ValueError):
            s2_index_points(pd.DataFrame({"lat": [10.0], "lon": [200.0]}), "lat", "lon")


class TestS2RegionCoverValidation:
    def test_equal_min_max_level_allowed(self):
        # Kills ReplaceComparisonOperator_Gt_GtE on `if min_level > max_level`
        # (373): equal levels are VALID and must not raise.
        from shapely.geometry import box
        from siege_utilities.geo.s2_utils import s2_region_cover

        cells = s2_region_cover(box(-75.0, 40.0, -74.0, 41.0), min_level=6, max_level=6, max_cells=20)
        assert len(cells) >= 1

    @pytest.mark.parametrize("fn_kwargs", [
        ("region", dict(min_level=0, max_level=30, max_cells=0)),
        ("bbox", dict(max_level=18, max_cells=0)),
    ])
    def test_max_cells_one_ok_zero_raises(self, fn_kwargs):
        # Kills NumberReplacer + Lt_LtE on `if max_cells < 1` (377, 731):
        # max_cells=1 is valid, 0 raises.
        from shapely.geometry import box
        from siege_utilities.geo.s2_utils import s2_region_cover, s2_bbox_to_cells

        kind, kw = fn_kwargs
        if kind == "region":
            ok = s2_region_cover(box(-75.0, 40.0, -74.0, 41.0), min_level=0, max_level=30, max_cells=1)
            assert len(ok) >= 1
            with pytest.raises(ValueError):
                s2_region_cover(box(-75.0, 40.0, -74.0, 41.0), **kw)
        else:
            ok = s2_bbox_to_cells(40.0, -75.0, 41.0, -74.0, max_level=18, max_cells=1)
            assert len(ok) >= 1
            with pytest.raises(ValueError):
                s2_bbox_to_cells(40.0, -75.0, 41.0, -74.0, **kw)


class TestS2ParentChildren:
    def test_parent_at_same_level_returns_self(self):
        # Kills ReplaceComparisonOperator_Gt_GtE on `if level > cid.level()` (606):
        # requesting the cell's own level is valid (returns itself), not an error.
        from siege_utilities.geo.s2_utils import s2_parent

        cid = _cell_at(41.0, -87.0, 10)
        assert s2_parent(cid.id(), 10) == cid.id()
        with pytest.raises(ValueError):
            s2_parent(cid.id(), 12)  # finer than current -> error

    def test_children_leaf_raises_nonleaf_returns_four(self):
        # Kills NumberReplacer on `if cid.level() >= 30` (621).
        from siege_utilities.geo.s2_utils import s2_children

        nonleaf = _cell_at(41.0, -87.0, 10)
        assert len(s2_children(nonleaf.id())) == 4
        leaf = _cell_at(41.0, -87.0, 30)
        with pytest.raises(ValueError):
            s2_children(leaf.id())


class TestS2Distance:
    def test_same_cell_is_zero_adjacent_is_one_difflevel_raises(self):
        # Kills survivors in s2_distance: range start=1 (587), target match (591),
        # level-match check (577).
        from siege_utilities.geo.s2_utils import s2_distance

        cid = _cell_at(41.0, -87.0, 10)
        assert s2_distance(cid.id(), cid.id()) == 0
        neighbors = list(cid.get_all_neighbors(cid.level()))
        adj = neighbors[0].id()
        assert s2_distance(cid.id(), adj) == 1
        other_level = _cell_at(41.0, -87.0, 11)
        with pytest.raises(ValueError):
            s2_distance(cid.id(), other_level.id())


class TestS2ExpandToLevel:
    def test_expand_same_coarser_finer(self):
        # Kills the _expand_to_level base/loop mutants (858, 861, 867, 869) by
        # driving the real function directly.
        from siege_utilities.geo.s2_utils import _expand_to_level

        coarse = _cell_at(41.0, -87.0, 8)
        # same level -> yields itself
        assert list(_expand_to_level(coarse, 8)) == [coarse.id()]
        # caller asked for a COARSER target -> yields the parent at that level
        assert list(_expand_to_level(coarse, 6)) == [coarse.parent(6).id()]
        # finer target -> yields the 4**(Δlevel) descendants at target level
        fine = list(_expand_to_level(coarse, 10))
        assert len(fine) == 16
        import s2sphere as s2
        assert all(s2.CellId(c).level() == 10 for c in fine)


class TestS2ConversionRoundTrip:
    def test_face45_uint64_int64_roundtrip(self):
        # Kills survivors around the signed/unsigned conversion (658) and pins
        # that face-4/5 IDs (>= 2**63) map to negative int64 and back.
        from siege_utilities.geo.s2_utils import (
            s2_cell_id_to_int64,
            s2_cell_id_to_uint64,
        )

        # A face-5 cell id exceeds 2**63.
        uid = _cell_at(0.0, 179.0, 10).id()
        signed = s2_cell_id_to_int64(uid)
        assert s2_cell_id_to_uint64(signed) == uid
        if uid >= (1 << 63):
            assert signed < 0

    def test_float_cell_id_rejected(self):
        # Kills AddNot on `if not isinstance(cid, str)` (443) region: a float is
        # rejected (cannot hold a 64-bit id exactly), not silently truncated.
        from siege_utilities.geo.s2_utils import s2_cells_to_ranges

        with pytest.raises(TypeError):
            s2_cells_to_ranges([123456789.0])


class TestS2IterPolygonParts:
    def test_multipolygon_yields_each_part(self):
        # Kills ReplaceComparisonOperator on `== "MultiPolygon"` (835) by covering
        # both geom types through the public s2_index_polygon path.
        from shapely.geometry import box, MultiPolygon
        from siege_utilities.geo.s2_utils import _iter_polygon_parts

        mp = MultiPolygon([box(0, 0, 1, 1), box(10, 10, 11, 11)])
        assert len(list(_iter_polygon_parts(mp))) == 2
        assert len(list(_iter_polygon_parts(box(0, 0, 1, 1)))) == 1


# ---------------------------------------------------------------------------
# classification.py  — direct numpy-scheme unit tests (drive the real code even
# with mapclassify installed, which otherwise shadows these on the public path).
# ---------------------------------------------------------------------------


class TestClassificationNumpySchemes:
    def test_quantiles_breaks_match_numpy_percentile(self):
        from siege_utilities.geo.classification import _classify_quantiles

        data = np.array([0.0, 1, 2, 3, 4, 5, 6, 7, 8, 9], dtype=float)
        breaks, k = _classify_quantiles(data, 4)
        expected = np.unique(np.percentile(data, np.linspace(0, 100, 5)))
        np.testing.assert_allclose(breaks, expected)
        assert k == len(expected) - 1

    def test_equal_interval_breaks_are_linspace(self):
        from siege_utilities.geo.classification import _classify_equal_interval

        data = np.array([0.0, 10, 20, 30, 40], dtype=float)
        breaks, k = _classify_equal_interval(data, 4)
        np.testing.assert_allclose(breaks, np.linspace(0, 40, 5))
        assert k == 4

    def test_natural_break_edges_prepends_distinct_lower(self):
        from siege_utilities.geo.classification import _natural_break_edges

        # minimum equal to first upper bound -> lower edge must be the next float
        # BELOW it (keeps edges distinct); otherwise the minimum itself.
        eq = _natural_break_edges(5.0, np.array([5.0, 9.0]))
        assert eq[0] == np.nextafter(5.0, -np.inf)
        assert list(eq[1:]) == [5.0, 9.0]
        ne = _natural_break_edges(1.0, np.array([5.0, 9.0]))
        assert ne[0] == 1.0

    def test_natural_breaks_partitions_clear_clusters(self):
        from siege_utilities.geo.classification import _classify_natural_breaks

        data = np.array([1.0, 2, 3, 100, 101, 102, 1000, 1001], dtype=float)
        breaks, k = _classify_natural_breaks(data, 3)
        # three clean clusters -> class maxima 3,102,1001; lower edge = min (1).
        np.testing.assert_allclose(breaks, [1.0, 3.0, 102.0, 1001.0])
        assert k == 3

    def test_percentiles_fixed_breakpoints(self):
        from siege_utilities.geo.classification import _classify_percentiles

        data = np.arange(0.0, 101.0)
        breaks, k = _classify_percentiles(data, 5)
        expected = np.unique(np.percentile(data, [0, 1, 10, 50, 90, 99, 100]))
        np.testing.assert_allclose(breaks, expected)
        assert k == len(expected) - 1

    def test_std_mean_breaks_around_mean(self):
        from siege_utilities.geo.classification import _classify_std_mean

        data = np.array([0.0, 2, 4, 6, 8, 10, 12, 14, 16, 18, 20], dtype=float)
        breaks, k = _classify_std_mean(data, 4)
        mean, std = data.mean(), data.std()
        half = 4 // 2
        lower = [mean - i * std for i in range(half, 0, -1)]
        upper = [mean + i * std for i in range(1, half + 1)]
        expected = np.clip(
            np.array([data.min()] + lower + [mean] + upper + [data.max()]),
            data.min(), data.max(),
        )
        np.testing.assert_allclose(breaks, np.unique(expected))
        assert k == len(np.unique(expected)) - 1

    def test_std_mean_constant_data_single_class(self):
        from siege_utilities.geo.classification import _classify_std_mean

        breaks, k = _classify_std_mean(np.array([5.0, 5.0, 5.0]), 4)
        np.testing.assert_allclose(breaks, [5.0, 5.0])
        assert k == 1

    def test_boxplot_whisker_breaks(self):
        from siege_utilities.geo.classification import _classify_boxplot

        data = np.arange(0.0, 21.0)
        breaks, k = _classify_boxplot(data, 6)
        q1, q2, q3 = np.percentile(data, [25, 50, 75])
        iqr = q3 - q1
        lw = max(data.min(), q1 - 1.5 * iqr)
        uw = min(data.max(), q3 + 1.5 * iqr)
        expected = np.unique(np.array([data.min(), lw, q1, q2, q3, uw, data.max()]))
        np.testing.assert_allclose(breaks, expected)
        assert k == len(expected) - 1

    def test_headtailbreaks_threshold_stops_split(self):
        from siege_utilities.geo.classification import _classify_headtailbreaks

        # 9 lows + 1 high: head fraction 1/10 < 0.40, so one split then the
        # single-element remaining stops. breaks = [min, mean, max].
        data = np.array([1.0] * 9 + [100.0])
        breaks, k = _classify_headtailbreaks(data, 10)
        expected = np.unique([1.0, data.mean(), 100.0])
        np.testing.assert_allclose(breaks, expected)
        assert k == len(expected) - 1

    def test_std_mean_interior_bands_exact(self):
        # range(100) spreads the mean±i·std bands INTERIOR (not clamped to
        # min/max), so sign/operator mutants on `mean - i*std` / `mean + i*std`
        # and `k//2` diverge instead of being unique'd away.
        from siege_utilities.geo.classification import _classify_std_mean

        data = np.arange(0.0, 100.0)
        breaks, k = _classify_std_mean(data, 4)
        mean, std = data.mean(), data.std()
        half = 4 // 2
        lower = [mean - i * std for i in range(half, 0, -1)]
        upper = [mean + i * std for i in range(1, half + 1)]
        expected = np.unique(np.clip(
            np.array([data.min()] + lower + [mean] + upper + [data.max()]),
            data.min(), data.max(),
        ))
        np.testing.assert_allclose(breaks, expected)
        # the inner bands must be strictly interior (guards against clamping)
        assert data.min() < expected[1] < expected[-2] < data.max()

    def test_boxplot_interior_whiskers_exact(self):
        # An outlier pushes q3+1.5·iqr BELOW the max, so the upper whisker is
        # interior and mutants on the whisker arithmetic (q1-1.5iqr / q3+1.5iqr)
        # change the break set instead of being clamped to min/max.
        from siege_utilities.geo.classification import _classify_boxplot

        data = np.array(list(range(20)) + [1000.0])
        breaks, k = _classify_boxplot(data, 6)
        q1, q2, q3 = np.percentile(data, [25, 50, 75])
        iqr = q3 - q1
        lw = max(data.min(), q1 - 1.5 * iqr)
        uw = min(data.max(), q3 + 1.5 * iqr)
        expected = np.unique(np.array([data.min(), lw, q1, q2, q3, uw, data.max()]))
        np.testing.assert_allclose(breaks, expected)
        assert uw < data.max()  # whisker is genuinely interior

    def test_headtailbreaks_40pct_boundary_is_inclusive(self):
        # Exactly 40% above the mean must STOP (>= 0.40), pinning the threshold
        # constant and the >= operator. mean of [1,1,1,10,10] = 4.6; values>mean
        # = {10,10} -> 2/5 = 0.40 -> break immediately after first append.
        from siege_utilities.geo.classification import _classify_headtailbreaks

        data = np.array([1.0, 1.0, 1.0, 10.0, 10.0])
        breaks, k = _classify_headtailbreaks(data, 10)
        expected = np.unique([1.0, data.mean(), 10.0])
        np.testing.assert_allclose(breaks, expected)


class TestClassifySeriesDispatch:
    def test_empty_and_all_nonfinite_raise(self):
        from siege_utilities.geo.classification import classify_series

        with pytest.raises(ValueError):
            classify_series([])
        with pytest.raises(ValueError):
            classify_series([np.nan, np.inf, -np.inf])

    def test_k_below_one_raises(self):
        from siege_utilities.geo.classification import classify_series

        with pytest.raises(ValueError):
            classify_series([1.0, 2.0, 3.0], k=0)

    def test_constant_data_single_bin(self):
        from siege_utilities.geo.classification import classify_series

        res = classify_series([5.0, 5.0, 5.0], scheme="quantiles", k=5)
        assert res.k == 1
        np.testing.assert_allclose(res.breaks, [5.0, 5.0])
        assert list(res.bins) == [0, 0, 0]

    def test_nonfinite_values_get_bin_minus_one(self):
        from siege_utilities.geo.classification import classify_series

        res = classify_series([1.0, np.nan, 2.0, np.inf, 3.0], scheme="equal_interval", k=2)
        bins = list(res.bins)
        assert bins[1] == -1 and bins[3] == -1
        assert bins[0] >= 0 and bins[2] >= 0 and bins[4] >= 0


class TestClassifyChoropleth:
    def test_bin_and_break_columns(self):
        import numpy as np
        import pandas as pd
        from siege_utilities.geo.classification import classify_choropleth, classify_series

        df = pd.DataFrame({"v": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0]})
        out = classify_choropleth(df, "v", scheme="equal_interval", k=4)
        assert "_bin" in out.columns
        assert "_break_low" in out.columns
        assert "_break_high" in out.columns

        # EXACT break columns pin the clip-index arithmetic (breaks[clip(bin,0,k-1)]
        # and breaks[clip(bin+1,1,k)]): recompute from classify_series directly.
        res = classify_series(df["v"], scheme="equal_interval", k=4)
        for i, (_, row) in enumerate(out.iterrows()):
            b = int(res.bins[i])
            assert row["_bin"] == b
            np.testing.assert_allclose(row["_break_low"], res.breaks[min(b, res.k - 1)])
            np.testing.assert_allclose(row["_break_high"], res.breaks[max(min(b + 1, res.k), 1)])

    def test_color_is_exact_colormap_value(self):
        # Pins `colormap(b / max(k-1, 1))` (the color arithmetic): recompute the
        # expected hex independently for a mid bin.
        import pandas as pd
        from siege_utilities.geo import classification as cl
        from siege_utilities.geo.classification import classify_choropleth, classify_series

        if not cl._MATPLOTLIB_AVAILABLE:
            pytest.skip("matplotlib not available")
        df = pd.DataFrame({"v": [float(i) for i in range(12)]})
        out = classify_choropleth(df, "v", scheme="equal_interval", k=4)
        res = classify_series(df["v"], scheme="equal_interval", k=4)
        cmap = cl._plt.get_cmap("YlOrRd", res.k)
        for i, (_, row) in enumerate(out.iterrows()):
            b = int(res.bins[i])
            expected = cl._mcolors.to_hex(cmap(b / max(res.k - 1, 1)))
            assert row["_color"] == expected

    def test_nonfinite_row_has_nan_breaks_and_empty_color(self):
        import pandas as pd
        from siege_utilities.geo.classification import classify_choropleth

        df = pd.DataFrame({"v": [1.0, np.nan, 3.0, 5.0]})
        out = classify_choropleth(df, "v", scheme="equal_interval", k=2)
        nan_row = out.iloc[1]
        assert nan_row["_bin"] == -1
        assert np.isnan(nan_row["_break_low"])
        if "_color" in out.columns:
            assert nan_row["_color"] == ""

    def test_missing_column_raises(self):
        import pandas as pd
        from siege_utilities.geo.classification import classify_choropleth

        with pytest.raises(ValueError):
            classify_choropleth(pd.DataFrame({"v": [1.0, 2.0]}), "absent")


# ---------------------------------------------------------------------------
# locale.py
# ---------------------------------------------------------------------------
class TestLocaleCodeFromCode:
    def test_category_and_label_from_tens_digit(self):
        from siege_utilities.geo.locale import LocaleCode

        assert LocaleCode.from_code(11).category == "city"
        assert LocaleCode.from_code(11).label == "City-Large"
        assert LocaleCode.from_code(13).category == "city"
        assert LocaleCode.from_code(21).category == "suburban"
        assert LocaleCode.from_code(21).label == "Suburb-Large"
        assert LocaleCode.from_code(32).category == "town"
        assert LocaleCode.from_code(32).label == "Town-Distant"
        assert LocaleCode.from_code(43).category == "rural"
        assert LocaleCode.from_code(43).label == "Rural-Remote"

    def test_invalid_code_raises(self):
        from siege_utilities.geo.locale import LocaleCode

        with pytest.raises(ValueError):
            LocaleCode.from_code(99)

    def test_locale_label_static(self):
        from siege_utilities.geo.locale import NCESLocaleClassifier

        assert NCESLocaleClassifier.locale_label(11) == "City-Large"
        assert NCESLocaleClassifier.locale_label(43) == "Rural-Remote"


class TestLocaleSubtypeCodes:
    def test_city_code_population_thresholds(self):
        from siege_utilities.geo import locale
        from siege_utilities.geo.locale import NCESLocaleClassifier as C

        large = locale.POPULATION_THRESHOLDS["large_city"]
        mid = locale.POPULATION_THRESHOLDS["midsize_city"]
        assert C._city_code(large) == 11           # >= large_city
        assert C._city_code(large - 1) == 12        # below large, >= mid
        assert C._city_code(mid) == 12              # boundary: >= mid
        assert C._city_code(mid - 1) == 13
        assert C._city_code(0) == 13

    def test_suburb_code_population_thresholds(self):
        from siege_utilities.geo import locale
        from siege_utilities.geo.locale import NCESLocaleClassifier as C

        large = locale.POPULATION_THRESHOLDS["large_city"]
        mid = locale.POPULATION_THRESHOLDS["midsize_city"]
        assert C._suburb_code(large) == 21
        assert C._suburb_code(large - 1) == 22
        assert C._suburb_code(mid) == 22
        assert C._suburb_code(mid - 1) == 23
        assert C._suburb_code(0) == 23


def _bare_classifier():
    from siege_utilities.geo.locale import NCESLocaleClassifier
    # all-None layers: __init__ / _align_input_crs tolerate None; we drive the
    # distance-threshold logic directly by stubbing the distance helpers.
    return NCESLocaleClassifier(
        urbanized_areas=None, urban_clusters=None,
        principal_cities=None, place_populations={},
    )


class TestLocaleDistanceClassification:
    def test_town_subtype_distance_bands(self):
        from siege_utilities.geo.locale import TOWN_FRINGE, TOWN_DISTANT, TOWN_REMOTE

        clf = _bare_classifier()
        def setd(v): clf._distance_to_nearest_ua = lambda p: v
        setd(5.0);   assert clf._classify_town(None) == TOWN_FRINGE
        setd(10.0);  assert clf._classify_town(None) == TOWN_FRINGE    # <= 10 boundary
        setd(10.5);  assert clf._classify_town(None) == TOWN_DISTANT
        setd(35.0);  assert clf._classify_town(None) == TOWN_DISTANT   # <= 35 boundary
        setd(35.5);  assert clf._classify_town(None) == TOWN_REMOTE

    def test_rural_subtype_distance_bands(self):
        from siege_utilities.geo import locale
        from siege_utilities.geo.locale import RURAL_FRINGE, RURAL_DISTANT, RURAL_REMOTE

        fringe = locale.DISTANCE_THRESHOLDS["fringe_max"]
        distant = locale.DISTANCE_THRESHOLDS["distant_max"]
        clf = _bare_classifier()

        def setd(dua, duc):
            clf._distance_to_nearest_ua = lambda p: dua
            clf._distance_to_nearest_uc = lambda p: duc

        # fringe by UA distance
        setd(fringe, distant + 100);      assert clf._classify_rural(None) == RURAL_FRINGE
        # fringe by UC distance <= 2.5 even when UA far
        setd(distant + 100, 2.5);         assert clf._classify_rural(None) == RURAL_FRINGE
        # distant by UA distance
        setd(distant, distant + 100);     assert clf._classify_rural(None) == RURAL_DISTANT
        # distant by UC distance <= 10.0
        setd(distant + 100, 10.0);        assert clf._classify_rural(None) == RURAL_DISTANT
        # remote: beyond all bands
        setd(distant + 100, 100.0);       assert clf._classify_rural(None) == RURAL_REMOTE


class TestLocaleIndexFromDataframe:
    def test_validates_codes_and_strips_float_suffix(self):
        import pandas as pd
        from siege_utilities.geo.locale import LocaleIndex

        df = pd.DataFrame(
            {"geoid": ["06037", "06", "12345"], "locale_code": [11, 21, 99]}
        )
        idx = LocaleIndex.from_dataframe(df)  # geography_level=None
        assert idx.get("06037").code == 11
        assert idx.get("06").code == 21
        assert "12345" not in idx  # locale_code 99 is invalid -> row skipped

    def test_integral_float_geoid_has_no_dot_zero(self):
        import pandas as pd
        from siege_utilities.geo.locale import LocaleIndex

        df = pd.DataFrame({"geoid": [6037101100.0], "locale_code": [11]})
        idx = LocaleIndex.from_dataframe(df)
        assert "6037101100" in idx
        assert "6037101100.0" not in idx


class TestLocaleFromCensusYearGuards:
    def test_unsupported_year_raises(self):
        from siege_utilities.geo.locale import NCESLocaleClassifier

        with pytest.raises(ValueError, match="2020"):
            NCESLocaleClassifier.from_census_year(year=2019, state_fips="06")

    def test_missing_state_fips_raises(self):
        from siege_utilities.geo.locale import NCESLocaleClassifier

        with pytest.raises(ValueError, match="state_fips"):
            NCESLocaleClassifier.from_census_year(year=2020, state_fips=None)


class TestS2SpatialJoin:
    def test_join_output_columns_clean(self):
        # Kills survivors in the output plumbing: geometry excluded (503,511),
        # temp columns dropped (513), index reset with drop=True (521).
        gpd = pytest.importorskip("geopandas")
        import pandas as pd
        from shapely.geometry import box
        from siege_utilities.geo.s2_utils import s2_spatial_join

        polys = gpd.GeoDataFrame(
            {"region": ["west", "east"], "geometry": [box(-1, -1, 0, 1), box(0, -1, 1, 1)]},
            crs="EPSG:4326",
        )
        pts = pd.DataFrame({"lat": [0.5, 0.5], "lon": [-0.5, 0.5]})
        out = s2_spatial_join(pts, polys, "lat", "lon", level=12, polygon_id_col="region")

        assert "region" in out.columns
        assert "geometry" not in out.columns
        assert "_s2_index" not in out.columns
        assert "_poly_id" not in out.columns
        # index reset (drop=True): no stray 'index' column reintroduced
        assert "index" not in out.columns
        assert list(out.index) == list(range(len(out)))

    def test_no_match_returns_clean_empty_frame(self):
        # Kills the empty-branch temp-column drop (513) with inplace=True: a frame
        # with no cell matches still must not leak _s2_index / _poly_id.
        gpd = pytest.importorskip("geopandas")
        import pandas as pd
        from shapely.geometry import box
        from siege_utilities.geo.s2_utils import s2_spatial_join

        polys = gpd.GeoDataFrame(
            {"region": ["far"], "geometry": [box(40, 40, 41, 41)]}, crs="EPSG:4326"
        )
        pts = pd.DataFrame({"lat": [-10.0], "lon": [-10.0]})  # nowhere near
        out = s2_spatial_join(pts, polys, "lat", "lon", level=12, polygon_id_col="region")
        assert "_s2_index" not in out.columns
        assert "_poly_id" not in out.columns


class TestS2MoreDefaults:
    def test_region_cover_default_cell_budget(self):
        # Kills NumberReplacer on s2_region_cover max_cells=100 default (344).
        from shapely.geometry import box
        from siege_utilities.geo.s2_utils import s2_region_cover

        cells = s2_region_cover(box(-80.0, 30.0, -70.0, 40.0))  # all defaults
        assert 1 <= len(cells) <= 100

    def test_bbox_default_max_level_caps_resolution(self):
        # Kills NumberReplacer on s2_bbox_to_cells max_level=18 default (720): no
        # returned cell may be finer than level 18.
        import s2sphere as s2
        from siege_utilities.geo.s2_utils import s2_bbox_to_cells

        cells = s2_bbox_to_cells(40.0, -75.0, 40.1, -74.9)  # tiny bbox, defaults
        assert cells
        assert all(s2.CellId(c).level() <= 18 for c in cells)

    def test_index_polygon_refine_default_trims_bbox_cover(self):
        # Kills ReplaceTrueWithFalse on s2_index_polygon refine=True default (251):
        # for an L-shaped (concave) polygon, the default refine=True must return
        # strictly fewer cells than the unrefined bbox cover.
        from shapely.geometry import Polygon
        from siege_utilities.geo.s2_utils import s2_index_polygon

        # concave L-shape within a 2x2 bbox
        lshape = Polygon([(0, 0), (2, 0), (2, 1), (1, 1), (1, 2), (0, 2)])
        refined = s2_index_polygon(lshape, level=8)          # default refine=True
        unrefined = s2_index_polygon(lshape, level=8, refine=False)
        assert len(refined) < len(unrefined)
