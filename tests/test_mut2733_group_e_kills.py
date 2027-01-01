"""Mutation-kill tests for geo top-level modules (Group E, #2733 / epic #2655).

Each test here exists to KILL a specific surviving mutant found by cosmic-ray
on ``siege_utilities/geo/*.py`` top-level modules. Tests are grouped by module
and name the mutation they discriminate. They must pass on clean source and
fail (RED) on the named mutant — that is the tamper-proof the audit requires.

Scope: only mutants implying a plausible WRONG runtime result (backend/tier
selection, urbanicity distribution, geometry/codec, boundary routing, plan
resolution). Documented-equivalent mutants are NOT chased here; see the
per-module triage doc.
"""

from __future__ import annotations

import pytest

try:
    import shapely  # noqa: F401

    _HAS_SHAPELY = True
except ImportError:
    _HAS_SHAPELY = False

try:
    import sedona  # noqa: F401

    _HAS_SEDONA = True
except ImportError:
    _HAS_SEDONA = False

needs_shapely = pytest.mark.skipif(not _HAS_SHAPELY, reason="shapely not installed")
needs_sedona = pytest.mark.skipif(not _HAS_SEDONA, reason="sedona not installed")


# ===========================================================================
# geocoding_core.py — public-nominatim detection + address normalization
# ===========================================================================

class TestGeocodingCore:
    def test_is_public_nominatim_accepts_scheme_less_host(self):
        # A bare hostname (no "//") takes the `"//" + server_url` else-branch.
        # Kills all 11 ReplaceBinaryOperator mutants on line 310 (any arithmetic
        # op on str+str raises TypeError instead of concatenating).
        from siege_utilities.geo.geocoding_core import is_public_nominatim

        assert is_public_nominatim("nominatim.openstreetmap.org") is True
        assert is_public_nominatim("nominatim.nominatim.svc.cluster.local") is False

    def test_normalize_value_is_keyword_passable(self):
        # `value` sits before the `*` keyword-only marker, so it is passable by
        # keyword. Kills the Mul_Div mutant on line 366 (`*,` -> `/,` makes
        # value positional-only, so value= raises TypeError).
        from siege_utilities.geo.geocoding_core import _normalize_address_field

        assert _normalize_address_field(value="5") == "5"

    def test_normalize_default_does_not_zip_pad_numbers(self):
        # Default zipcode=False: a bare number is stringified, NOT zip-padded.
        # Kills ReplaceFalseWithTrue on line 366 (default -> True would pad to
        # "00005").
        from siege_utilities.geo.geocoding_core import _normalize_address_field

        assert _normalize_address_field(5) == "5"

    def test_normalize_rejects_negative_fractional_zip(self):
        # -0.5 truncates to int 0, so `integer < 0` does NOT catch it; the
        # `value != integer` clause must reject it. Kills NotEq_Gt on line 388
        # (`value > integer` lets -0.5 through -> "00000").
        from siege_utilities.geo.geocoding_core import _normalize_address_field

        assert _normalize_address_field(-0.5, zipcode=True) == ""

    def test_normalize_rejects_negative_one_zip(self):
        # integer == -1 must be rejected by `integer < 0`. Kills NumberReplacer
        # on line 388 (`integer < -1` lets -1 through -> "-0001").
        from siege_utilities.geo.geocoding_core import _normalize_address_field

        assert _normalize_address_field(-1, zipcode=True) == ""

    def test_concatenate_zip_pads_only_postal_field(self):
        # Only index 3 (postal_code) is zip-normalized; a numeric city must be
        # stringified as-is. Kills Eq_LtE on line 417 (`index <= 3` would
        # zip-pad the city 1 into "00001").
        from siege_utilities.geo.geocoding_core import concatenate_addresses

        assert concatenate_addresses(city=1, country="US") == "1, US"


# ===========================================================================
# capabilities.py — tier SELECTION branching (backend selection is CORE)
# ===========================================================================

class TestCapabilitiesTierSelection:
    """Kill the and/or mutants in geo_capabilities()'s tier if/elif chain.

    geo_capabilities() probes optional packages via ``_probe(name)`` and then
    picks a tier. We monkeypatch ``_probe`` to return a controlled present-set
    so each boolean operator in the chain is exercised discriminatingly.
    """

    @staticmethod
    def _patch_probe(monkeypatch, present: set[str]):
        from siege_utilities.geo import capabilities

        monkeypatch.setattr(capabilities, "_probe", lambda name: name in present)
        return capabilities

    def test_geodjango_requires_both_django_gis_and_geopandas(self, monkeypatch):
        # django_gis AND geopandas both present -> geodjango.
        # Kills AddNot on line 61 (`not django_gis and geopandas` -> not geodjango).
        caps = self._patch_probe(
            monkeypatch, {"django.contrib.gis", "geopandas", "fiona"}
        )
        assert caps.geo_capabilities()["tier"] == "geodjango"

    def test_django_gis_alone_is_not_geodjango(self, monkeypatch):
        # Only django_gis present (geopandas absent) -> must NOT be geodjango.
        # Kills ReplaceAndWithOr on line 61 (`django_gis or geopandas`).
        caps = self._patch_probe(monkeypatch, {"django.contrib.gis"})
        assert caps.geo_capabilities()["tier"] == "none"

    def test_geopandas_alone_is_not_geo(self, monkeypatch):
        # geopandas present but fiona absent, no django_gis/shapely/pyproj -> none.
        # Kills ReplaceAndWithOr on line 63 (`geopandas or fiona`).
        caps = self._patch_probe(monkeypatch, {"geopandas"})
        assert caps.geo_capabilities()["tier"] == "none"

    def test_geo_requires_geopandas_and_fiona(self, monkeypatch):
        # Sanity + guards the positive geo branch.
        caps = self._patch_probe(monkeypatch, {"geopandas", "fiona"})
        assert caps.geo_capabilities()["tier"] == "geo"

    def test_shapely_alone_is_geolite(self, monkeypatch):
        # Only shapely present -> geo-lite (shapely OR pyproj).
        # Kills ReplaceOrWithAnd on line 65 (`shapely and pyproj`).
        caps = self._patch_probe(monkeypatch, {"shapely"})
        assert caps.geo_capabilities()["tier"] == "geo-lite"

    def test_pyproj_alone_is_geolite(self, monkeypatch):
        # Only pyproj present -> geo-lite (the other arm of shapely OR pyproj).
        caps = self._patch_probe(monkeypatch, {"pyproj"})
        assert caps.geo_capabilities()["tier"] == "geo-lite"

    def test_nothing_present_is_none(self, monkeypatch):
        caps = self._patch_probe(monkeypatch, set())
        assert caps.geo_capabilities()["tier"] == "none"


# ===========================================================================
# codification_urbanicity.py — address-weighted distribution correctness
# ===========================================================================

class TestUrbanicityDistribution:
    @staticmethod
    def _bl(geoid, code, category):
        from siege_utilities.geo.codification_urbanicity import BlockLocale

        return BlockLocale(
            block_geoid=geoid, locale_code=code, locale_label=code, category=category
        )

    def test_unmatched_block_is_skipped_not_break(self):
        # A block with no locale appears BEFORE a matched block in iteration
        # order. `continue` must skip it and still count the later block;
        # `break` would stop and drop everything after it.
        # Kills ReplaceContinueWithBreak on line 111.
        from siege_utilities.geo.codification_urbanicity import (
            compute_urbanicity_distribution,
        )

        counts = {"A_nomatch": 5, "B_match": 10}  # insertion order: A first
        locales = {"B_match": self._bl("B_match", "11", "city")}
        result = compute_urbanicity_distribution(counts, locales)
        assert result.total_classified == 10
        assert result.distribution == {"11": 1.0}

    def test_matched_block_with_zero_addresses_returns_empty_not_raise(self):
        # A matched block with addr_count 0 => total stays 0 while locale_counts
        # is non-empty. The `total == 0` guard must return an empty distribution;
        # a mutated guard (`total < 0` / `total == -1`) would fall through to
        # `count / total` and raise ZeroDivisionError.
        # Kills ReplaceComparisonOperator_Eq_Lt and NumberReplacer(0->-1) on 116.
        from siege_utilities.geo.codification_urbanicity import (
            compute_urbanicity_distribution,
        )

        counts = {"A": 0}
        locales = {"A": self._bl("A", "11", "city")}
        result = compute_urbanicity_distribution(counts, locales)
        assert result.total_classified == 0
        assert result.distribution == {}
        assert result.dominant_locale == ""

    def test_total_one_is_not_treated_as_empty(self):
        # total == 1 must NOT trigger the empty-guard.
        # Kills NumberReplacer(0->1) on line 116 (`total == 1`).
        from siege_utilities.geo.codification_urbanicity import (
            compute_urbanicity_distribution,
        )

        counts = {"A": 1}
        locales = {"A": self._bl("A", "21", "suburb")}
        result = compute_urbanicity_distribution(counts, locales)
        assert result.total_classified == 1
        assert result.distribution == {"21": 1.0}
        assert result.dominant_locale == "21"
        assert result.dominant_category == "suburb"

    def test_dominant_is_the_most_common_code_and_category(self):
        # Two locales, A strictly dominant by address weight. dominant_locale
        # must be A's CODE (a string), from most_common(1)[0][0].
        # Kills the index NumberReplacers on 122/123 ([0][0] -> [1][0] picks the
        # runner-up; [0][0] -> [0][1] picks the count int instead of the code).
        from siege_utilities.geo.codification_urbanicity import (
            compute_urbanicity_distribution,
        )

        counts = {"A": 90, "B": 10}
        locales = {
            "A": self._bl("A", "41", "town"),
            "B": self._bl("B", "11", "city"),
        }
        result = compute_urbanicity_distribution(counts, locales)
        assert result.dominant_locale == "41"
        assert result.dominant_category == "town"
        assert result.distribution["41"] == pytest.approx(0.9)
        assert result.distribution["11"] == pytest.approx(0.1)

    def test_provider_abc_cannot_be_instantiated(self):
        # BlockLocaleProvider.classify_blocks is @abc.abstractmethod; the ABC
        # must be non-instantiable. Kills RemoveDecorator on line 65.
        from siege_utilities.geo.codification_urbanicity import BlockLocaleProvider

        with pytest.raises(TypeError):
            BlockLocaleProvider()


# ===========================================================================
# boundary_result.py — raise_on_error stage routing
# ===========================================================================

class TestBoundaryResult:
    def test_unknown_stage_raises_with_unknown_label(self):
        # error_stage not in exc_map -> falls to BoundaryRetrievalError with
        # stage = (self.error_stage or "unknown"). With error_stage=None the
        # label must be "unknown". Kills ReplaceOrWithAnd on line 157
        # (`None and "unknown"` -> None).
        from siege_utilities.geo.boundary_result import (
            BoundaryFetchResult,
            BoundaryRetrievalError,
        )

        result = BoundaryFetchResult(
            success=False, error_stage=None, message="boom"
        )
        with pytest.raises(BoundaryRetrievalError) as ei:
            result.raise_on_error()
        assert ei.value.stage == "unknown"


# ===========================================================================
# swmaps_reader.py — path-safety + geometry construction
# ===========================================================================

import sqlite3  # noqa: E402


def _build_swmaps(db_path, features):
    """Minimal SWMaps sqlite builder.

    features: list of (fid, layer_id, geom_type, [(seq, lat, lon, elv), ...]).
    """
    conn = sqlite3.connect(db_path, timeout=5.0)
    conn.executescript(
        """
        CREATE TABLE features (uuid TEXT, name TEXT, layer_id TEXT);
        CREATE TABLE points (fid TEXT, seq INTEGER, lat REAL, lon REAL, elv REAL);
        CREATE TABLE feature_layers (uuid TEXT, name TEXT, group_name TEXT, geom_type TEXT);
        """
    )
    seen = set()
    for fid, layer_id, geom_type, coords in features:
        conn.execute("INSERT INTO features VALUES (?,?,?)", (fid, fid, layer_id))
        if layer_id not in seen:
            conn.execute(
                "INSERT INTO feature_layers VALUES (?,?,?,?)",
                (layer_id, "layer", "grp", geom_type),
            )
            seen.add(layer_id)
        for seq, lat, lon, elv in coords:
            conn.execute(
                "INSERT INTO points VALUES (?,?,?,?,?)", (fid, seq, lat, lon, elv)
            )
    conn.commit()
    conn.close()


class TestSwmapsSafeMember:
    @pytest.mark.parametrize("name", ["", "/etc/passwd", "\\windows\\abs", "../evil/x.sqlite"])
    def test_unsafe_member_names_rejected(self, name):
        # Kills L73 ReplaceOrWithAnd (empty/backslash-abs must reject), L74/L78
        # ReplaceFalseWithTrue (rejection returns False, not True).
        from siege_utilities.geo.swmaps_reader import _is_safe_member

        assert _is_safe_member(name) is False

    def test_safe_member_accepted(self):
        from siege_utilities.geo.swmaps_reader import _is_safe_member

        assert _is_safe_member("data/field.sqlite") is True


class TestSwmapsOpen:
    def test_unrecognized_extension_message_lists_known_exts(self, tmp_path):
        # Kills L181 BitOr_Sub/_BitAnd: the error message must list the UNION of
        # sqlite + archive extensions (".swmz" present). Intersection/difference
        # would drop it.
        from siege_utilities.geo.swmaps_reader import open_swmaps

        bad = tmp_path / "x.bogus"
        bad.write_text("nope")
        with pytest.raises(ValueError) as ei:
            open_swmaps(str(bad))
        assert ".swmz" in str(ei.value) and ".sqlite" in str(ei.value)

    def test_member_count_cap_is_exclusive(self, tmp_path, monkeypatch):
        # len(infos) > cap must be EXCLUSIVE: an archive with exactly `cap`
        # members is accepted. Kills L191 Gt_GtE (`>=` would reject at ==).
        import zipfile
        from siege_utilities.geo import swmaps_reader

        dbf = tmp_path / "f.sqlite"
        _build_swmaps(str(dbf), [("a", "L", "point", [(0, 1.0, 2.0, None)])])
        swmz = tmp_path / "a.swmz"
        with zipfile.ZipFile(swmz, "w") as zf:
            zf.write(dbf, "f.sqlite")
        with zipfile.ZipFile(swmz) as zf:
            n = len(zf.infolist())
        monkeypatch.setattr(swmaps_reader, "_MAX_ARCHIVE_MEMBERS", n)
        with swmaps_reader.open_swmaps(str(swmz)) as arch:
            assert arch.db_path  # opened, not rejected

    def test_uncompressed_cap_is_exclusive(self, tmp_path, monkeypatch):
        # total_uncompressed > cap must be EXCLUSIVE. Kills L197 Gt_GtE.
        import zipfile
        from siege_utilities.geo import swmaps_reader

        dbf = tmp_path / "f.sqlite"
        _build_swmaps(str(dbf), [("a", "L", "point", [(0, 1.0, 2.0, None)])])
        swmz = tmp_path / "a.swmz"
        with zipfile.ZipFile(swmz, "w") as zf:
            zf.write(dbf, "f.sqlite")
        with zipfile.ZipFile(swmz) as zf:
            total = sum(i.file_size for i in zf.infolist())
        monkeypatch.setattr(swmaps_reader, "_MAX_UNCOMPRESSED_BYTES", total)
        with swmaps_reader.open_swmaps(str(swmz)) as arch:
            assert arch.db_path


@needs_shapely
class TestSwmapsGeometry:
    def _one(self, tmp_path, geom_type, coords):
        from siege_utilities.geo.swmaps_reader import open_swmaps, read_features

        dbf = tmp_path / "f.sqlite"
        _build_swmaps(str(dbf), [("a", "L", geom_type, coords)])
        with open_swmaps(str(dbf)) as arch:
            recs = list(read_features(arch))
        return recs

    def test_coordrow_needs_both_lat_and_lon(self, tmp_path):
        # A lone row with lat set but lon NULL must be dropped (empty feature),
        # not kept. Kills L342 ReplaceAndWithOr (`or` keeps it -> float(None)).
        recs = self._one(tmp_path, "point", [(0, 1.0, None, None)])
        assert recs == []

    def test_polygon_three_vertices_is_polygon(self, tmp_path):
        # len(coords) < 3 degrades; exactly 3 must build a Polygon.
        # Kills L367 Lt_Eq / Lt_LtE / NumberReplacer(<4).
        recs = self._one(
            tmp_path, "polygon", [(0, 0.0, 0.0, None), (1, 0.0, 1.0, None), (2, 1.0, 1.0, None)]
        )
        assert recs[0]["geometry_wkt"].startswith("POLYGON")

    def test_polygon_two_vertices_degrades_to_line(self, tmp_path):
        # 2 vertices on a polygon layer degrades to a LineString (not a Polygon).
        # Kills L367 NumberReplacer(<2) and L375 degrade-branch mutants.
        recs = self._one(tmp_path, "polygon", [(0, 0.0, 0.0, None), (1, 1.0, 1.0, None)])
        assert recs[0]["geometry_wkt"].startswith("LINESTRING")

    def test_polygon_one_vertex_degrades_to_point(self, tmp_path):
        # 1 vertex on a polygon layer degrades to a Point.
        # Kills L375 Eq-variants + NumberReplacer(coords[1] IndexError).
        recs = self._one(tmp_path, "polygon", [(0, 5.0, 6.0, None)])
        assert recs[0]["geometry_wkt"].startswith("POINT")

    def test_polygon_open_ring_area_is_closed_correctly(self, tmp_path):
        # Open 4-vertex unit square must close to area 1.0. Kills L379
        # NumberReplacer(ring[1]) which appends the wrong closing vertex.
        from shapely import wkt as _wkt

        recs = self._one(
            tmp_path,
            "polygon",
            [(0, 0.0, 0.0, None), (1, 0.0, 1.0, None), (2, 1.0, 1.0, None), (3, 1.0, 0.0, None)],
        )
        geom = _wkt.loads(recs[0]["geometry_wkt"])
        assert geom.area == pytest.approx(1.0)

    def test_point_layer_two_coords_is_line(self, tmp_path):
        # point layer, 2 coords -> LineString (len==1 is False). Kills L384 Eq_GtE.
        recs = self._one(tmp_path, "point", [(0, 0.0, 0.0, None), (1, 1.0, 1.0, None)])
        assert recs[0]["geometry_wkt"].startswith("LINESTRING")

    def test_no_geomtype_one_coord_is_point(self, tmp_path):
        # Unrecognized geom_type, 1 coord -> Point (legacy count rule).
        # Kills L385 NotEq/Lt/==0 and L386 coords[1].
        recs = self._one(tmp_path, "", [(0, 3.0, 4.0, None)])
        assert recs[0]["geometry_wkt"].startswith("POINT")

    def test_no_geomtype_two_coords_is_line(self, tmp_path):
        # Unrecognized geom_type, 2 coords -> LineString. Kills L385 ==2/Gt/GtE.
        recs = self._one(tmp_path, "", [(0, 0.0, 0.0, None), (1, 1.0, 1.0, None)])
        assert recs[0]["geometry_wkt"].startswith("LINESTRING")


# ===========================================================================
# plan_lifecycle.py — temporal resolution + provider filtering
# ===========================================================================

class TestPlanLifecycle:
    def test_latest_event_falls_back_to_last_undated_event(self):
        # With NO dated events, latest_event returns events[-1] (last inserted).
        # Kills L153 USub/NumberReplacer mutants (events[+1]/[0]/[-2]/... pick the
        # wrong element; needs >=3 events so [-1] != [1] != [0]).
        from siege_utilities.geo.plan_lifecycle import (
            PlanLifecycleEvent, PlanLifecycleStatus, RedistrictingPlan,
        )

        e1 = PlanLifecycleEvent(status=PlanLifecycleStatus.PROPOSED)
        e2 = PlanLifecycleEvent(status=PlanLifecycleStatus.ADOPTED)
        e3 = PlanLifecycleEvent(status=PlanLifecycleStatus.ENACTED)
        plan = RedistrictingPlan(plan_id="p", events=[e1, e2, e3])
        assert plan.latest_event is e3

    def test_is_terminal_false_for_active_status(self):
        # is_terminal must be `status is not None AND status in TERMINAL`.
        # Kills L162 ReplaceAndWithOr (`or` -> any non-None status is terminal).
        from siege_utilities.geo.plan_lifecycle import (
            PlanLifecycleEvent, PlanLifecycleStatus, RedistrictingPlan,
        )
        from datetime import date

        plan = RedistrictingPlan(
            plan_id="p",
            events=[PlanLifecycleEvent(status=PlanLifecycleStatus.ENACTED,
                                       effective_date=date(2023, 1, 1))],
        )
        assert plan.is_terminal is False

    def test_to_dict_serializes_event_effective_date(self):
        # A dated event serializes to its isoformat string.
        # Kills L199 AddNot (`if not e.effective_date` -> None / AttributeError).
        from siege_utilities.geo.plan_lifecycle import (
            PlanLifecycleEvent, PlanLifecycleStatus, RedistrictingPlan,
        )
        from datetime import date

        plan = RedistrictingPlan(
            plan_id="p",
            events=[PlanLifecycleEvent(status=PlanLifecycleStatus.ENACTED,
                                       effective_date=date(2023, 3, 15))],
        )
        assert plan.to_dict()["events"][0]["effective_date"] == "2023-03-15"

    def test_current_plan_is_latest_active(self):
        # current_plan returns active[-1] (most recent active plan).
        # Kills L227 USub_Not / NumberReplacer(-0) (active[0] picks the oldest).
        from siege_utilities.geo.plan_lifecycle import (
            PlanLifecycleEvent, PlanLifecycleStatus, PlanLineage, RedistrictingPlan,
        )
        from datetime import date

        def _active(pid, d):
            return RedistrictingPlan(
                plan_id=pid, state="TX",
                events=[PlanLifecycleEvent(status=PlanLifecycleStatus.ENACTED,
                                           effective_date=d)],
            )

        p1 = _active("old", date(2011, 1, 1))
        p2 = _active("new", date(2021, 1, 1))
        lineage = PlanLineage(plans=[p1, p2])
        assert lineage.current_plan is p2

    def test_get_plans_filters_by_state_exactly(self):
        # Kills L269 Eq_LtE/Eq_GtE/Eq_IsNot — only the matching state is returned.
        from siege_utilities.geo.plan_lifecycle import (
            DictPlanLifecycleProvider, RedistrictingPlan,
        )

        prov = DictPlanLifecycleProvider()
        prov.add(RedistrictingPlan(plan_id="ca", state="CA"))
        prov.add(RedistrictingPlan(plan_id="tx", state="TX"))
        assert {p.plan_id for p in prov.get_plans("TX")} == {"tx"}
        assert {p.plan_id for p in prov.get_plans("CA")} == {"ca"}

    def test_get_plans_filters_by_plan_type_exactly(self):
        # Kills L272 Eq_LtE — only the requested plan_type is returned.
        from siege_utilities.geo.plan_lifecycle import (
            DictPlanLifecycleProvider, PlanType, RedistrictingPlan,
        )

        prov = DictPlanLifecycleProvider()
        prov.add(RedistrictingPlan(plan_id="cong", state="TX",
                                   plan_type=PlanType.CONGRESSIONAL))
        prov.add(RedistrictingPlan(plan_id="sen", state="TX",
                                   plan_type=PlanType.STATE_SENATE))
        got = {p.plan_id for p in prov.get_plans("TX", plan_type=PlanType.STATE_SENATE)}
        assert got == {"sen"}


# ===========================================================================
# spatial_runtime.py — frozen plan, version gate, sedona detection
# ===========================================================================

class TestSpatialRuntime:
    def test_plan_is_frozen(self):
        # SpatialRuntimePlan is @dataclass(frozen=True). Kills L41
        # ReplaceTrueWithFalse (frozen=False would allow mutation).
        import dataclasses
        from siege_utilities.geo.spatial_runtime import SpatialRuntimePlan

        plan = SpatialRuntimePlan(
            runtime="python", native_spatial_available=False,
            sedona_available=False, loader_order=["python"], reason="r",
        )
        with pytest.raises(dataclasses.FrozenInstanceError):
            plan.runtime = "sedona"

    def test_unparseable_runtime_version_is_not_native(self):
        # parsed is None -> return False. Kills L75 ReplaceFalseWithTrue.
        from siege_utilities.geo.spatial_runtime import _infer_native_spatial_support

        assert _infer_native_spatial_support(None) is False
        assert _infer_native_spatial_support("garbage") is False

    def test_native_spatial_version_gate_is_17_1(self):
        # Native support starts at (17, 1). Kills L77 GtE_Eq (==) via 18.0->True,
        # and NumberReplacer(16,1)/(17,0) via 17.0->False.
        from siege_utilities.geo.spatial_runtime import _infer_native_spatial_support

        assert _infer_native_spatial_support("17.1.x-scala2.12") is True
        assert _infer_native_spatial_support("18.0") is True
        assert _infer_native_spatial_support("17.0") is False
        assert _infer_native_spatial_support("16.5") is False

    @needs_sedona
    def test_sedona_detection_true_when_importable(self):
        # When sedona is installed, the import-success path returns True.
        # Kills L92 ReplaceTrueWithFalse. (Skipped where sedona is absent.)
        from siege_utilities.geo.spatial_runtime import _detect_sedona_available

        assert _detect_sedona_available() is True

    def test_sedona_absent_returns_false(self, monkeypatch):
        # Simulate the common Databricks-without-sedona deployment: `import
        # sedona` raises ImportError. _detect_sedona_available must return False
        # (a wrong True would mis-select the sedona backend). Kills L94
        # ReplaceFalseWithTrue and L93 ExceptionReplacer (the mutated except no
        # longer catches ImportError, so it propagates instead of returning).
        import sys
        from siege_utilities.geo.spatial_runtime import _detect_sedona_available

        monkeypatch.setitem(sys.modules, "sedona", None)  # -> ImportError on import
        assert _detect_sedona_available() is False

    def test_sedona_runtime_error_during_import_returns_false(self, monkeypatch):
        # A non-ImportError failure while importing sedona (RuntimeError/OSError)
        # must be swallowed to False, not propagated. Kills L95 ExceptionReplacer
        # (mutated except tuple no longer catches RuntimeError) and L97
        # ReplaceFalseWithTrue.
        import sys
        from siege_utilities.geo.spatial_runtime import _detect_sedona_available

        class _RaisingFinder:
            def find_spec(self, name, path, target=None):
                if name == "sedona":
                    raise RuntimeError("boom importing sedona")
                return None

        monkeypatch.delitem(sys.modules, "sedona", raising=False)
        finder = _RaisingFinder()
        sys.meta_path.insert(0, finder)
        try:
            assert _detect_sedona_available() is False
        finally:
            sys.meta_path.remove(finder)


# ===========================================================================
# databricks_fallback.py — frozen loader plan
# ===========================================================================

class TestDatabricksFallback:
    def test_loader_plan_is_frozen(self):
        # SpatialLoaderPlan is @dataclass(frozen=True). Kills L16
        # ReplaceTrueWithFalse (frozen=False would allow mutation).
        import dataclasses
        from siege_utilities.geo.databricks_fallback import (
            SpatialLoaderPlan, select_spatial_loader,
        )

        plan = select_spatial_loader(
            ogr2ogr_available=False, sedona_available=False,
        )
        assert isinstance(plan, SpatialLoaderPlan)
        with pytest.raises(dataclasses.FrozenInstanceError):
            plan.primary_loader = "x"
