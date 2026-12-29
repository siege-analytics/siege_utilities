"""#1795: the full Connecticut 2020->2022 planning-region crosswalk.

Connecticut replaced its eight legacy counties with nine planning regions as
county-equivalents for the 2022+ vintage. These tests exercise the authoritative
transition (derived from real Census Bureau files; see
``siege_utilities/geo/crosswalk/data/ct_planning_region_2022/`` and its
PROVENANCE.md) through both integration points -- ``place_history`` and
``longitudinal_data._normalize_boundaries_multi_year`` -- covering 1:1 renames,
forward/reverse lineage, composition with a decennial transition, the gated
many-to-many county apportionment, allocation conservation, and unsupported
coverage.

All GEOIDs here are real Connecticut identifiers taken from the vendored tables.
"""

import csv
from pathlib import Path

import pandas as pd
import pytest

import siege_utilities.geo.crosswalk.ct_planning_region as ct
from siege_utilities.geo.crosswalk.ct_planning_region import (
    CTCrosswalkUnavailable,
    ct_map_geoid,
    recode_geoid_values,
)
from siege_utilities.geo.place_history import DictCrosswalkProvider, place_history
from siege_utilities.geo.timeseries.longitudinal_data import (
    _normalize_boundaries_multi_year,
)

DATA_DIR = (
    Path(ct.__file__).resolve().parent / "data" / "ct_planning_region_2022"
)

CT_CROSSWALK_ERROR = r"Connecticut.*2020->2022 crosswalk"

# Real 1:1 RENAMED land GEOIDs (old <-> new), from the vendored tables.
TRACT_FWD = ("09001010101", "09190010101")        # Fairfield -> Western CT
TRACT_MERGED_COUNTY = ("09007541100", "09130541100")  # Middlesex -> Lower CT River
COUSUB_FWD = ("0900108070", "0912008070")          # Bridgeport town
BG_FWD = ("090010101011", "091900101011")          # tract 09001010101 + BG 1
BLOCK_FWD = ("090010101011000", "091900101011000")  # + block 000
WATER_TRACT = "09001990000"                         # all-water, unsupported


# ---------------------------------------------------------------------------
# Vendored data integrity (authoritative, policy-agnostic)
# ---------------------------------------------------------------------------


def _rows(name):
    with (DATA_DIR / name).open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


@pytest.mark.parametrize("measure", ["area", "population", "housing"])
def test_county_weights_conserve_forward_and_reverse(measure):
    """Allocation conservation: county->region shares sum to 1.0 each way, for
    every candidate weight measure (land-area, population, housing units)."""
    fwd, rev = {}, {}
    for r in _rows("county.csv"):
        fwd[r["source_geoid"]] = fwd.get(r["source_geoid"], 0.0) + float(r[f"{measure}_weight"])
        rev[r["target_geoid"]] = rev.get(r["target_geoid"], 0.0) + float(r[f"{measure}_reverse_weight"])
    assert fwd and rev
    for county, total in fwd.items():
        assert total == pytest.approx(1.0), f"{measure} forward {county} sums to {total}"
    for region, total in rev.items():
        assert total == pytest.approx(1.0), f"{measure} reverse {region} sums to {total}"


def test_tract_rows_preserve_suffix_and_recode_prefix():
    rows = _rows("tract.csv")
    assert rows
    for r in rows:
        assert r["relationship"] == "RENAMED"
        assert r["source_geoid"][5:] == r["target_geoid"][5:]  # suffix preserved
        assert r["source_geoid"][:5] != r["target_geoid"][:5]  # prefix recoded
        assert r["source_geoid"][:5] in _OLD_COUNTIES
        assert r["target_geoid"][:5] in _NEW_REGIONS


def test_cousub_rows_are_one_to_one_renames():
    rows = _rows("cousub.csv")
    assert rows
    sources = {r["source_geoid"] for r in rows}
    targets = {r["target_geoid"] for r in rows}
    assert len(sources) == len(rows)  # unique sources
    assert len(targets) == len(rows)  # unique targets (bijection)
    for r in rows:
        assert r["source_geoid"][5:] == r["target_geoid"][5:]


def test_water_tracts_recorded_unsupported():
    rows = _rows("unsupported_tract.csv")
    assert rows
    assert all(r["source_geoid"][5:] in ("990000", "990100") for r in rows)


_OLD_COUNTIES = {"09001", "09003", "09005", "09007", "09009", "09011", "09013", "09015"}
_NEW_REGIONS = {"09110", "09120", "09130", "09140", "09150", "09160", "09170", "09180", "09190"}


# ---------------------------------------------------------------------------
# Mechanism: ct_map_geoid / recode_geoid_values
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("old,new", [TRACT_FWD, TRACT_MERGED_COUNTY, COUSUB_FWD, BG_FWD, BLOCK_FWD])
def test_map_geoid_round_trips_one_to_one(old, new):
    level = {11: "tract", 10: "cousub", 12: "block_group", 15: "block"}[len(old)]
    fwd = ct_map_geoid(old, level, "forward")
    assert [m.target_geoid for m in fwd] == [new]
    assert fwd[0].weight == 1.0 and fwd[0].reverse_weight == 1.0
    rev = ct_map_geoid(new, level, "reverse")
    assert [m.target_geoid for m in rev] == [old]


def test_map_geoid_water_tract_unsupported():
    with pytest.raises(CTCrosswalkUnavailable, match=CT_CROSSWALK_ERROR):
        ct_map_geoid(WATER_TRACT, "tract", "forward")


def test_county_default_is_population_with_land_area_fallback():
    # #1795 ruling (Dheeraj): population default, land-area fallback, housing
    # excluded. Encoded in the module constants.
    assert ct.CT_COUNTY_DEFAULT_WEIGHT_TYPE == "population"
    assert ct.CT_COUNTY_FALLBACK_WEIGHT_TYPE == "land_area"


def test_map_geoid_county_population_weighted_split():
    # County now crosswalks under the default population weighting (not gated).
    fwd = ct_map_geoid("09001", "county", "forward")
    assert {m.target_geoid for m in fwd} == {"09120", "09140", "09190"}
    assert all(m.relationship == "SPLIT" for m in fwd)
    assert sum(m.weight for m in fwd) == pytest.approx(1.0)
    # Weights are the population shares from the vendored table.
    pop = {r["target_geoid"]: float(r["population_weight"])
           for r in _rows("county.csv") if r["source_geoid"] == "09001"}
    assert {m.target_geoid: m.weight for m in fwd} == pytest.approx(pop)


def test_map_geoid_county_housing_not_selectable(monkeypatch):
    # Housing is excluded by the ruling: selecting it is an error, not a default.
    monkeypatch.setattr(ct, "CT_COUNTY_DEFAULT_WEIGHT_TYPE", "housing")
    with pytest.raises(CTCrosswalkUnavailable, match="housing is excluded"):
        ct_map_geoid("09001", "county", "forward")


def test_recode_values_passes_through_non_ct_and_relabels_ct():
    out = recode_geoid_values(["17031010100", TRACT_FWD[0]], "tract", "forward")
    assert out == ["17031010100", TRACT_FWD[1]]


def test_recode_values_none_when_no_ct_present():
    assert recode_geoid_values(["17031010100"], "tract", "forward") is None


# ---------------------------------------------------------------------------
# place_history: supported crossings crosswalk
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("old,new,level", [
    (*TRACT_FWD, "tract"), (*COUSUB_FWD, "cousub"),
    (*BG_FWD, "bg"), (*BLOCK_FWD, "block"),
])
def test_place_history_forward_crosswalks_one_to_one(old, new, level):
    result = place_history(old, 2021, 2023, provider=DictCrosswalkProvider())
    assert not result.errors
    assert result.lineage.terminal_geoids == [new]
    assert result.lineage.terminal_weights == {new: pytest.approx(1.0)}
    assert not result.lineage.is_unchanged
    assert any(s.relationship == "RENAMED" for s in result.lineage.steps)


def test_place_history_reverse_crosswalks_one_to_one():
    old, new = TRACT_FWD
    result = place_history(new, 2023, 2021, provider=DictCrosswalkProvider())
    assert not result.errors
    assert result.lineage.terminal_geoids == [old]
    assert result.lineage.direction == "reverse"


def test_place_history_composes_decennial_then_ct():
    # 2010 tract renamed by a decennial crosswalk, then recoded by the CT step.
    provider = DictCrosswalkProvider()
    provider.add(2010, 2020, "09001010100", "09001010101",
                 weight=1.0, relationship="RENAMED", reverse_weight=1.0)
    result = place_history("09001010100", 2010, 2023, provider=provider)
    assert not result.errors
    assert result.lineage.terminal_geoids == ["09190010101"]
    # Both the decennial and the CT recode step are present.
    years = {(s.source_year, s.target_year) for s in result.lineage.steps}
    assert (2010, 2020) in years and (2020, 2022) in years


def test_place_history_reverse_composes_ct_then_decennial():
    provider = DictCrosswalkProvider()
    provider.add(2010, 2020, "09001010100", "09001010101",
                 weight=1.0, relationship="RENAMED", reverse_weight=1.0)
    result = place_history("09190010101", 2023, 2010, provider=provider)
    assert not result.errors
    assert result.lineage.terminal_geoids == ["09001010100"]


def test_place_history_water_tract_raises():
    with pytest.raises(ValueError, match=CT_CROSSWALK_ERROR):
        place_history(WATER_TRACT, 2021, 2023, provider=DictCrosswalkProvider())


# ---------------------------------------------------------------------------
# place_history: county split/merge + conservation. Under the #1795 ruling the
# default is population; the two SELECTABLE weight types (population, land-area)
# are exercised to prove conservation holds for both. Housing is excluded.
# ---------------------------------------------------------------------------


@pytest.fixture(params=["population", "land_area"])
def county_weighting(request, monkeypatch):
    monkeypatch.setattr(ct, "CT_COUNTY_DEFAULT_WEIGHT_TYPE", request.param)
    return request.param


def test_place_history_county_split_crosswalks_and_conserves(county_weighting):
    # County now crosswalks (not raises): Fairfield 09001 splits across 3 regions.
    result = place_history("09001", 2021, 2023, provider=DictCrosswalkProvider())
    assert not result.errors
    assert set(result.lineage.terminal_geoids) == {"09120", "09140", "09190"}
    assert sum(result.lineage.terminal_weights.values()) == pytest.approx(1.0)
    assert all(s.relationship == "SPLIT" for s in result.lineage.steps)


def test_place_history_county_reverse_merge_conserves(county_weighting):
    result = place_history("09190", 2023, 2021, provider=DictCrosswalkProvider())
    assert not result.errors
    assert set(result.lineage.terminal_geoids) == {"09001", "09005"}
    assert sum(result.lineage.terminal_weights.values()) == pytest.approx(1.0)


def test_place_history_county_uses_population_by_default():
    # With no override, the default weighting is population (the ruling).
    result = place_history("09001", 2021, 2023, provider=DictCrosswalkProvider())
    assert not result.errors
    pop = {r["target_geoid"]: float(r["population_weight"])
           for r in _rows("county.csv") if r["source_geoid"] == "09001"}
    assert result.lineage.terminal_weights == pytest.approx(pop)


# ---------------------------------------------------------------------------
# longitudinal_data: normalize onto a common vintage before the wide merge
# ---------------------------------------------------------------------------


def _frame(geoids):
    return pd.DataFrame({"GEOID": geoids, "B01001_001E": list(range(len(geoids)))})


def test_longitudinal_forward_relabels_to_target_vintage():
    old, new = TRACT_FWD
    yearly = {2021: _frame([old]), 2023: _frame([new])}
    out = _normalize_boundaries_multi_year(yearly, 2023, "tract", "09")
    # The 2021 frame is relabeled onto the 2022+ vintage; values preserved.
    assert list(out[2021]["GEOID"]) == [new]
    assert list(out[2021]["B01001_001E"]) == list(yearly[2021]["B01001_001E"])
    assert list(out[2023]["GEOID"]) == [new]  # target year untouched


def test_longitudinal_reverse_relabels_to_old_vintage():
    old, new = COUSUB_FWD
    yearly = {2021: _frame([old]), 2023: _frame([new])}
    out = _normalize_boundaries_multi_year(yearly, 2021, "cousub", "09")
    assert list(out[2023]["GEOID"]) == [old]


def test_longitudinal_no_duplicate_old_new_rows_after_merge():
    # The same place in both vintages normalizes to one identifier, so a wide
    # merge on GEOID yields a single row, not separate old/new rows.
    old, new = TRACT_FWD
    yearly = {2021: _frame([old]), 2023: _frame([new])}
    out = _normalize_boundaries_multi_year(yearly, 2023, "tract", "09")
    merged = out[2021].merge(out[2023], on="GEOID", how="outer", suffixes=("_21", "_23"))
    assert len(merged) == 1
    assert merged.iloc[0]["GEOID"] == new


def test_longitudinal_county_apportionment_raises():
    # County-equivalent recode is many-to-many apportionment, not a 1:1 relabel,
    # so longitudinal normalization of a county frame raises (even after the
    # ruling enabled county lineage in place_history).
    yearly = {2021: _frame(["09001"]), 2023: _frame(["09190"])}
    with pytest.raises(ValueError, match=CT_CROSSWALK_ERROR):
        _normalize_boundaries_multi_year(yearly, 2023, "county", "09")


def test_longitudinal_water_tract_raises():
    yearly = {2021: _frame([WATER_TRACT]), 2023: _frame([WATER_TRACT])}
    with pytest.raises(ValueError, match=CT_CROSSWALK_ERROR):
        _normalize_boundaries_multi_year(yearly, 2023, "tract", "09")


def test_longitudinal_non_ct_unchanged():
    yearly = {2021: _frame(["17031010100"]), 2023: _frame(["17031010100"])}
    out = _normalize_boundaries_multi_year(yearly, 2023, "tract", "17")
    for year in yearly:
        pd.testing.assert_frame_equal(out[year], yearly[year])


def test_longitudinal_single_ct_vintage_unchanged():
    # Both years within the 2022+ vintage: no recode, frames untouched.
    yearly = {2022: _frame(["09190010101"]), 2023: _frame(["09190010101"])}
    out = _normalize_boundaries_multi_year(yearly, 2023, "tract", "09")
    for year in yearly:
        pd.testing.assert_frame_equal(out[year], yearly[year])


# ---------------------------------------------------------------------------
# #2673 mutation-hardening: direction/crossing detection + GEOID-shape guard.
# These pin correctness-critical branches the prior suite exercised but did
# not assert (mutation survivors: ct_recode_direction year-order, crossing
# boundary, _looks_like_ct_recoded length-set + prefix).
# ---------------------------------------------------------------------------


def test_ct_recode_direction_is_year_ordered():
    # forward span (old->new) and reverse span (new->old) must map to the
    # right direction string; a flipped comparison silently reverses the map.
    assert ct.ct_recode_direction(2020, 2022) == "forward"
    assert ct.ct_recode_direction(2022, 2020) == "reverse"
    # spans that do not straddle the 2022 recode have no direction.
    assert ct.ct_recode_direction(2010, 2020) is None
    assert ct.ct_recode_direction(2022, 2024) is None


def test_ct_recode_crossed_boundary():
    assert ct.ct_recode_crossed(2020, 2022) is True
    assert ct.ct_recode_crossed(2022, 2020) is True
    assert ct.ct_recode_crossed(2010, 2020) is False
    # both years at/after the recode: no crossing (pins the < vs != boundary).
    assert ct.ct_recode_crossed(2022, 2024) is False
    assert ct.ct_recode_crossed(2023, 2024) is False


def test_looks_like_ct_recoded_length_and_prefix():
    # Every valid CT GEOID length with a real CT county-equivalent prefix is
    # accepted (pins each member of the (5,10,11,12,15) length set).
    for g in ("09001", "0900108070", "09001010101",
              "090010101011", "090010101011000"):
        assert ct._looks_like_ct_recoded(g) is True, g
    # Lengths outside the set are rejected (kills NumberReplacer on the set).
    for bad in ("090010",            # 6
                "09001010",          # 8
                "0900101010111"):    # 13
        assert ct._looks_like_ct_recoded(bad) is False, bad
    # Valid length but non-CT prefix is rejected (kills and->or and [:5]->[:6]).
    assert ct._looks_like_ct_recoded("17031010100") is False  # IL tract, len 11
    # Non-digit is rejected even with a CT prefix (kills the isdigit and->or).
    assert ct._looks_like_ct_recoded("0900108X70") is False
