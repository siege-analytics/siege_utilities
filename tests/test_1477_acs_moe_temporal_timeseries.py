"""ACS margins of error in the temporal and timeseries paths (#1477).

1. TemporalTimeseriesBuilder.build finds an estimate's MOE: snapshots keep the
   Census API names, so the MOE of ``B01001_001E`` is stored as ``B01001_001M``.
2. Boundary normalization never sums MOEs as counts. A paired ACS MOE column
   (``..._NNNM`` next to its ``..._NNNE`` estimate) is combined by
   root-sum-of-squares of ``w * MOE``, following the Census Bureau's
   "Understanding and Using American Community Survey Data" (2020), chapter 8,
   formula (1) for sums and formula (9) with a fixed share ``w``. Where that
   formula does not apply (means, intensive estimates, percent MOEs, areal
   interpolation) the MOE is excluded with a warning.
"""
import logging
import math

import numpy as np
import pandas as pd
import pytest

from siege_utilities.geo.crosswalk import crosswalk_processor
from siege_utilities.geo.crosswalk.crosswalk_client import CrosswalkUnavailable
from siege_utilities.geo.crosswalk.crosswalk_processor import CrosswalkProcessor
from siege_utilities.geo.temporal.services import (
    TemporalDemographicService,
    TemporalTimeseriesBuilder,
)
from siege_utilities.geo.timeseries import longitudinal_data
from siege_utilities.geo.timeseries.longitudinal_data import LongitudinalAligner

E, M = "B01001_001E", "B01001_001M"
PROC_LOG = "siege_utilities.geo.crosswalk.crosswalk_processor"
LONG_LOG = "siege_utilities.geo.timeseries.longitudinal_data"


def _transform(xwalk_rows, data, **kwargs):
    xwalk = pd.DataFrame(xwalk_rows, columns=["source_geoid", "target_geoid", "area_weight"])
    processor = CrosswalkProcessor(xwalk, 2010, 2020, "tract")
    return processor.transform(data, **kwargs).set_index("GEOID")


# --- 1. temporal builder ---------------------------------------------------------

def _snapshot_frame(estimates_and_moes, estimate=E, moe=M):
    svc = TemporalDemographicService()
    rows = []
    for year, (est, err) in estimates_and_moes.items():
        frame = pd.DataFrame({"GEOID": ["48201000100"], estimate: [est], moe: [err]})
        snap = svc.build_snapshots(frame, "tract", year)[0]
        rows.append({"boundary_id": snap.boundary_id, "year": year,
                     "values": snap.values, "moe_values": snap.moe_values})
    return pd.DataFrame(rows)


def test_builder_finds_the_moe_stored_under_its_api_m_code():
    # The issue's probe: on develop this was [None, None, None].
    snaps = _snapshot_frame({2018: (100, 10), 2019: (110, 11), 2020: (120, 12)})
    series = TemporalTimeseriesBuilder().build(
        [E], [2018, 2019, 2020], "tract", snapshots_df=snaps,
    )[0].series[0]
    assert series.values == [100, 110, 120]
    assert series.moe_values == [10, 11, 12]


def test_builder_leaves_a_year_without_an_moe_as_none():
    snaps = _snapshot_frame({2018: (100, 10), 2019: (110, 11)})
    snaps.at[1, "moe_values"] = {}
    series = TemporalTimeseriesBuilder().build(
        [E], [2018, 2019], "tract", snapshots_df=snaps,
    )[0].series[0]
    assert series.moe_values == [10, None]


def test_builder_keeps_the_same_key_for_a_variable_that_is_not_an_acs_estimate():
    # Only an ACS estimate code maps E -> M; any other name keeps its own key.
    snaps = pd.DataFrame({
        "boundary_id": ["X", "X"], "year": [2018, 2019],
        "values": [{"pop": 1}, {"pop": 2}], "moe_values": [{"pop": 0.5}, {"pop": 0.6}],
    })
    series = TemporalTimeseriesBuilder().build(
        ["pop"], [2018, 2019], "tract", snapshots_df=snaps,
    )[0].series[0]
    assert series.moe_values == [0.5, 0.6]


SERVICES_LOG = "siege_utilities.geo.temporal.services"
E2, M2 = "B01001_002E", "B01001_002M"


def _unusable_moe_warnings(caplog):
    return [r for r in caplog.records
            if r.name == SERVICES_LOG and r.levelno == logging.WARNING and "MOE" in r.getMessage()]


def test_a_text_moe_is_none_and_the_build_warns_once(caplog):
    # "***" is allowed by the snapshot schema and kept by build_snapshots; on
    # develop the series came back with the MOE as None. It must not fail the
    # build, change any estimate, or hide the other years' MOEs.
    snaps = pd.DataFrame([
        {"boundary_id": "1", "year": 2018, "values": {E: 100, E2: 50}, "moe_values": {M: "***", M2: "***"}},
        {"boundary_id": "1", "year": 2019, "values": {E: 110, E2: 55}, "moe_values": {M: 11, M2: 6}},
        {"boundary_id": "2", "year": 2018, "values": {E: 200, E2: 90}, "moe_values": {M: 20, M2: 9}},
        {"boundary_id": "2", "year": 2019, "values": {E: 210, E2: 95}, "moe_values": {M: 21, M2: 10}},
    ])
    with caplog.at_level(logging.WARNING, logger=SERVICES_LOG):
        results = TemporalTimeseriesBuilder().build([E, E2], [2018, 2019], "tract", snapshots_df=snaps)
    by_variable = {r.variable_code: {s.boundary_id: s for s in r.series} for r in results}
    assert by_variable[E]["1"].values == [100, 110]
    assert by_variable[E]["1"].moe_values == [None, 11]
    assert by_variable[E2]["1"].values == [50, 55]
    assert by_variable[E2]["1"].moe_values == [None, 6]
    assert by_variable[E]["2"].moe_values == [20, 21]
    assert by_variable[E2]["2"].moe_values == [9, 10]
    warnings = _unusable_moe_warnings(caplog)
    assert len(warnings) == 1
    message = warnings[0].getMessage()
    assert "2 MOE values" in message
    assert E in message and E2 in message


def test_a_text_moe_through_build_snapshots_is_none():
    snaps = _snapshot_frame({2018: (100, "***"), 2019: (110, "11")})
    series = TemporalTimeseriesBuilder().build(
        [E], [2018, 2019], "tract", snapshots_df=snaps,
    )[0].series[0]
    assert series.values == [100, 110]
    assert series.moe_values == [None, 11.0]


def test_numeric_string_moes_are_coerced_without_a_warning(caplog):
    snaps = pd.DataFrame([
        {"boundary_id": "1", "year": 2018, "values": {E: 100}, "moe_values": {M: "10"}},
        {"boundary_id": "1", "year": 2019, "values": {E: 110}, "moe_values": {M: "11"}},
    ])
    with caplog.at_level(logging.WARNING, logger=SERVICES_LOG):
        series = TemporalTimeseriesBuilder().build(
            [E], [2018, 2019], "tract", snapshots_df=snaps,
        )[0].series[0]
    assert series.moe_values == [10.0, 11.0]
    assert _unusable_moe_warnings(caplog) == []


def test_a_build_with_only_usable_moes_does_not_warn(caplog):
    snaps = _snapshot_frame({2018: (100, 10), 2019: (110, 11)})
    with caplog.at_level(logging.WARNING, logger=SERVICES_LOG):
        TemporalTimeseriesBuilder().build([E], [2018, 2019], "tract", snapshots_df=snaps)
    assert _unusable_moe_warnings(caplog) == []


def test_jam_moes_in_a_raw_frame_are_none_in_the_series(caplog):
    snaps = _snapshot_frame({2018: (100, -555555555), 2019: (110, 11), 2020: (120, -222222222)})
    with caplog.at_level(logging.WARNING, logger=SERVICES_LOG):
        series = TemporalTimeseriesBuilder().build(
            [E], [2018, 2019, 2020], "tract", snapshots_df=snaps,
        )[0].series[0]
    assert series.values == [100, 110, 120]
    assert series.moe_values == [None, 11, None]
    assert len(_unusable_moe_warnings(caplog)) == 1


def test_jam_moes_of_a_profile_table_through_the_api_conversion_are_none():
    # The API conversion masks jam values only in detailed B and C tables, so a
    # profile table's jam values reach build_snapshots as numbers.
    from siege_utilities.geo.census.api import CensusAPI

    estimate, moe = "DP05_0001E", "DP05_0001M"
    svc = TemporalDemographicService()
    rows = []
    for year, est, err in ((2018, "100", "-555555555"), (2019, "110", "11"), (2020, "120", "-666666666")):
        raw = pd.DataFrame({"GEOID": ["48201000100"], "NAME": ["Tract 1"], estimate: [est], moe: [err]})
        snap = svc.build_snapshots(CensusAPI._convert_numeric_columns(raw), "tract", year)[0]
        rows.append({"boundary_id": snap.boundary_id, "year": year,
                     "values": snap.values, "moe_values": snap.moe_values})
    series = TemporalTimeseriesBuilder().build(
        [estimate], [2018, 2019, 2020], "tract", snapshots_df=pd.DataFrame(rows),
    )[0].series[0]
    assert series.values == [100, 110, 120]
    assert series.moe_values == [None, 11, None]


def test_the_builder_and_the_crosswalk_use_one_usable_moe_rule():
    # One shared rule, so the two paths cannot drift apart.
    from siege_utilities.geo import _acs_moe

    assert crosswalk_processor._usable_moe is _acs_moe.usable_moe
    got = _acs_moe.usable_moe(pd.Series(["***", "10", -555555555, None, 0, 7.5], dtype=object))
    assert got.isna().tolist() == [True, False, True, True, False, False]
    assert got.dropna().tolist() == [10.0, 0.0, 7.5]


# --- 2. crosswalk processor ------------------------------------------------------

def test_two_to_one_merge_combines_moes_by_root_sum_of_squares():
    out = _transform(
        [("A", "T", 1.0), ("B", "T", 1.0)],
        pd.DataFrame({"GEOID": ["A", "B"], E: [10.0, 20.0], M: [3.0, 4.0]}),
    )
    assert out.loc["T", E] == 30.0
    assert out.loc["T", M] == pytest.approx(5.0)  # sqrt(3**2 + 4**2), not 7
    assert out.loc["T", f"{M}_coverage"] == pytest.approx(1.0)


def test_split_scales_each_piece_moe_by_its_share():
    out = _transform(
        [("A", "T1", 0.25), ("A", "T2", 0.75)],
        pd.DataFrame({"GEOID": ["A"], E: [100.0], M: [8.0]}),
    )
    assert out.loc["T1", M] == pytest.approx(2.0)
    assert out.loc["T2", M] == pytest.approx(6.0)


def test_split_and_merge_combine_weighted_moes_by_root_sum_of_squares():
    out = _transform(
        [("A", "T1", 0.75), ("A", "T2", 0.25), ("B", "T1", 1.0)],
        pd.DataFrame({"GEOID": ["A", "B"], E: [40.0, 10.0], M: [4.0, 3.0]}),
    )
    assert out.loc["T1", E] == pytest.approx(40.0)
    assert out.loc["T1", M] == pytest.approx(math.sqrt((0.75 * 4.0) ** 2 + 3.0 ** 2))
    assert out.loc["T2", M] == pytest.approx(1.0)


def test_a_missing_contributing_moe_is_unknown_and_a_zero_share_does_not_count():
    out = _transform(
        [("A", "T1", 1.0), ("B", "T1", 1.0),
         ("C", "T2", 1.0), ("D", "T2", 0.0), ("F", "T2", 1.0)],
        pd.DataFrame({
            "GEOID": ["A", "B", "C", "D", "F"],
            E: [1.0, 2.0, 3.0, 4.0, 5.0],
            M: [np.nan, 2.0, 3.0, np.nan, 4.0],
        }),
    )
    assert np.isnan(out.loc["T1", M])
    assert out.loc["T1", f"{M}_coverage"] == pytest.approx(0.5)
    assert out.loc["T2", M] == pytest.approx(5.0)


def test_large_integer_moes_do_not_overflow():
    out = _transform(
        [("A", "T", 1.0), ("B", "T", 1.0)],
        pd.DataFrame({"GEOID": ["A", "B"], E: [1, 2],
                      M: np.array([4_000_000_000, 3_000_000_000], dtype="int64")}),
    )
    assert out.loc["T", M] == pytest.approx(5_000_000_000.0)


def test_explicitly_listed_moe_column_is_combined_by_root_sum_of_squares():
    out = _transform(
        [("A", "T", 1.0), ("B", "T", 1.0)],
        pd.DataFrame({"GEOID": ["A", "B"], E: [10.0, 20.0], M: [3.0, 4.0]}),
        value_columns=[E, M],
    )
    assert out.loc["T", M] == pytest.approx(5.0)


def test_subject_profile_and_comparison_table_moe_codes_are_recognized():
    s_e, s_m = "S0101_C01_001E", "S0101_C01_001M"
    dp_e, dp_m = "DP05_0001E", "DP05_0001M"
    cp_e, cp_m = "CP02_2020_001E", "CP02_2020_001M"
    race_e, race_m = "B19013A_001E", "B19013A_001M"
    out = _transform(
        [("A", "T", 1.0), ("B", "T", 1.0)],
        pd.DataFrame({"GEOID": ["A", "B"], s_e: [1.0, 1.0], s_m: [3.0, 4.0],
                      dp_e: [1.0, 1.0], dp_m: [6.0, 8.0],
                      cp_e: [1.0, 1.0], cp_m: [5.0, 12.0],
                      race_e: [1.0, 1.0], race_m: [8.0, 15.0]}),
    )
    assert out.loc["T", s_m] == pytest.approx(5.0)
    assert out.loc["T", dp_m] == pytest.approx(10.0)
    assert out.loc["T", cp_m] == pytest.approx(13.0)
    assert out.loc["T", race_m] == pytest.approx(17.0)


def test_an_acs_moe_without_its_estimate_is_still_an_moe():
    # The Census code names it a margin of error, so it is never summed as a
    # count even when the caller dropped the estimate column.
    out = _transform(
        [("A", "T", 1.0), ("B", "T", 1.0)],
        pd.DataFrame({"GEOID": ["A", "B"], "B02001_002M": [3.0, 4.0]}),
    )
    assert out.loc["T", "B02001_002M"] == pytest.approx(5.0)


def test_non_acs_columns_ending_in_m_keep_count_behavior():
    # Not an ACS table/cell code (or an annotation column): summed as before.
    out = _transform(
        [("A", "T", 1.0), ("B", "T", 1.0)],
        pd.DataFrame({"GEOID": ["A", "B"], "ITEM": [1.0, 2.0], "SUM": [3.0, 4.0],
                      "B01001_001MA": [1.0, 1.0]}),
    )
    assert out.loc["T", "ITEM"] == 3.0
    assert out.loc["T", "SUM"] == 7.0
    assert out.loc["T", "B01001_001MA"] == 2.0


@pytest.mark.parametrize("aggregation", ["mean", "weighted_mean", "max"])
def test_moe_is_excluded_with_a_warning_for_non_sum_aggregation(caplog, aggregation):
    with caplog.at_level(logging.WARNING, logger=PROC_LOG):
        out = _transform(
            [("A", "T", 1.0), ("B", "T", 1.0)],
            pd.DataFrame({"GEOID": ["A", "B"], E: [10.0, 20.0], M: [3.0, 4.0]}),
            aggregation_func=aggregation,
        )
    assert E in out.columns
    assert M not in out.columns and f"{M}_coverage" not in out.columns
    assert any(M in r.getMessage() and "margin" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("intensive", [[E], [M]])
def test_moe_of_an_intensive_estimate_is_excluded_with_a_warning(caplog, intensive):
    with caplog.at_level(logging.WARNING, logger=PROC_LOG):
        out = _transform(
            [("A", "T1", 0.5), ("A", "T2", 0.5)],
            pd.DataFrame({"GEOID": ["A"], E: [50_000.0], M: [2_000.0]}),
            intensive_variables=intensive,
        )
    assert M not in out.columns
    assert any(M in r.getMessage() and "margin" in r.getMessage() for r in caplog.records)


def test_percent_moe_is_excluded_with_a_warning(caplog):
    pe, pm = "DP05_0002PE", "DP05_0002PM"
    with caplog.at_level(logging.WARNING, logger=PROC_LOG):
        # A split: an intensive merge without area columns is refused (#1408).
        out = _transform(
            [("A", "T1", 0.5), ("A", "T2", 0.5)],
            pd.DataFrame({"GEOID": ["A"], pe: [40.0], pm: [3.0]}),
            intensive_variables=[pe],
        )
    assert out.loc["T1", pe] == pytest.approx(40.0)
    assert pm not in out.columns
    assert any(pm in r.getMessage() for r in caplog.records)


def test_percent_moe_is_excluded_even_when_its_estimate_is_not_intensive(caplog):
    # Pins the percent rule on its own: nothing is listed as intensive, so only
    # the "...PM" rule can exclude the MOE.
    pe, pm = "DP05_0002PE", "DP05_0002PM"
    with caplog.at_level(logging.WARNING, logger=PROC_LOG):
        out = _transform(
            [("A", "T", 1.0), ("B", "T", 1.0)],
            pd.DataFrame({"GEOID": ["A", "B"], pe: [40.0, 60.0], pm: [3.0, 4.0]}),
        )
    assert pe in out.columns
    assert pm not in out.columns and f"{pm}_coverage" not in out.columns
    assert any(pm in r.getMessage() and "percent" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("moe", [
    "B05001PR_001M",       # detailed, Puerto Rico
    "B06004APR_001M",      # detailed, race iteration, Puerto Rico
    "S0601PR_C01_001M",    # subject, Puerto Rico
    "DP02PR_0001M",        # profile, Puerto Rico
    "K200501PR_001M",      # supplemental, Puerto Rico
])
def test_puerto_rico_moe_codes_are_combined_by_root_sum_of_squares(moe):
    out = _transform(
        [("A", "T", 1.0), ("B", "T", 1.0)],
        pd.DataFrame({"GEOID": ["A", "B"], moe[:-1] + "E": [1.0, 1.0], moe: [3.0, 4.0]}),
    )
    assert out.loc["T", moe] == pytest.approx(5.0)  # not 7


@pytest.mark.parametrize("name", ["TOTPR", "POP_PR", "PRM", "AREAPR_M", "B01001PR_001MA"])
def test_non_acs_names_ending_in_pr_or_m_keep_count_behavior(name):
    out = _transform(
        [("A", "T", 1.0), ("B", "T", 1.0)],
        pd.DataFrame({"GEOID": ["A", "B"], name: [3.0, 4.0]}),
    )
    assert out.loc["T", name] == 7.0


def test_a_non_numeric_moe_is_missing_with_reduced_coverage_and_a_warning(caplog):
    # "***" is the Census annotation for an MOE that could not be computed.
    data = pd.DataFrame({"GEOID": ["A", "B", "C"], E: [1.0, 2.0, 3.0],
                         M: pd.Series(["***", 4.0, 5.0], dtype=object)})
    with caplog.at_level(logging.WARNING, logger=PROC_LOG):
        out = _transform(
            [("A", "T", 1.0), ("B", "T", 1.0), ("C", "U", 1.0)],
            data, value_columns=[E, M],
        )
    assert np.isnan(out.loc["T", M])
    assert out.loc["T", f"{M}_coverage"] == pytest.approx(0.5)
    assert out.loc["U", M] == pytest.approx(5.0)
    assert any(M in r.getMessage() and "non-numeric or negative" in r.getMessage()
               for r in caplog.records)


@pytest.mark.parametrize("jam", [-555555555, -666666666, -222222222])
def test_a_census_jam_moe_never_becomes_a_positive_margin(caplog, jam):
    data = pd.DataFrame({"GEOID": ["A", "B", "C"], E: [1.0, 2.0, 3.0],
                         M: [float(jam), 4.0, float(jam)]})
    with caplog.at_level(logging.WARNING, logger=PROC_LOG):
        out = _transform(
            # T: a merge with a jam contributor; U: an unchanged tract.
            [("A", "T", 1.0), ("B", "T", 1.0), ("C", "U", 1.0)],
            data,
        )
    assert np.isnan(out.loc["T", M])
    assert np.isnan(out.loc["U", M])
    assert out.loc["U", f"{M}_coverage"] == pytest.approx(0.0)
    assert any("non-numeric or negative" in r.getMessage() for r in caplog.records)


def test_pieces_of_one_source_in_one_target_add_linearly_within_a_transform():
    # One source reaching one target through two rows is one estimate split and
    # rejoined: its pieces are perfectly correlated, so the MOE is 10, not 7.071.
    out = _transform(
        [("A", "T", 0.5), ("A", "T", 0.5), ("B", "U", 1.0)],
        pd.DataFrame({"GEOID": ["A", "B"], E: [100.0, 50.0], M: [10.0, 3.0]}),
    )
    assert out.loc["T", E] == pytest.approx(100.0)
    assert out.loc["T", M] == pytest.approx(10.0)
    assert out.loc["U", M] == pytest.approx(3.0)


# --- S3-2: chained alignment where pieces of one source meet again ------------------

def _steps(step1, step2):
    tables = {
        (2000, 2010): pd.DataFrame(step1, columns=["source_geoid", "target_geoid", "area_weight"]),
        (2010, 2020): pd.DataFrame(step2, columns=["source_geoid", "target_geoid", "area_weight"]),
    }

    def get_crosswalk(source_year, target_year, geography_level="tract", state_fips=None):
        return tables[(source_year, target_year)].copy()
    return get_crosswalk


def _align_chain(monkeypatch, step1, step2, data):
    monkeypatch.setattr(crosswalk_processor, "get_crosswalk", _steps(step1, step2))
    result = LongitudinalAligner(target_vintage=2020).align(data, source_vintage=2000)
    assert result.method == "crosswalk"
    return result.data.set_index("GEOID")


def test_a_split_rejoined_by_a_later_step_keeps_its_moe(monkeypatch):
    # 2000 tract A (MOE 10) splits 50/50 in 2010 and is one tract again in
    # 2020: the exact MOE is 10. Step by step it would be sqrt(5**2 + 5**2).
    out = _align_chain(
        monkeypatch,
        [("A", "X1", 0.5), ("A", "X2", 0.5)],
        [("X1", "P", 1.0), ("X2", "P", 1.0)],
        pd.DataFrame({"GEOID": ["A"], E: [100.0], M: [10.0]}),
    )
    assert out.loc["P", E] == pytest.approx(100.0)
    assert out.loc["P", M] == pytest.approx(10.0)


def test_independent_sources_merged_over_two_steps_use_root_sum_of_squares(monkeypatch):
    out = _align_chain(
        monkeypatch,
        [("A", "X", 1.0), ("B", "Y", 1.0)],
        [("X", "P", 1.0), ("Y", "P", 1.0)],
        pd.DataFrame({"GEOID": ["A", "B"], E: [10.0, 20.0], M: [3.0, 4.0]}),
    )
    assert out.loc["P", M] == pytest.approx(5.0)


def test_a_rejoined_source_and_an_independent_source_in_one_target(monkeypatch):
    # P = (A split and rejoined) + B: sqrt(10**2 + 4**2), not sqrt(5**2 + 5**2 + 4**2).
    out = _align_chain(
        monkeypatch,
        [("A", "X1", 0.5), ("A", "X2", 0.5), ("B", "Y", 1.0)],
        [("X1", "P", 1.0), ("X2", "P", 1.0), ("Y", "P", 1.0)],
        pd.DataFrame({"GEOID": ["A", "B"], E: [100.0, 20.0], M: [10.0, 4.0]}),
    )
    assert out.loc["P", M] == pytest.approx(math.sqrt(10.0 ** 2 + 4.0 ** 2))


def test_an_unusable_piece_in_a_chain_makes_only_its_target_missing(monkeypatch):
    # B's MOE is a Census jam value: P, which B reaches, has no MOE; Q does.
    out = _align_chain(
        monkeypatch,
        [("A", "X1", 0.5), ("A", "X2", 0.5), ("B", "Y", 1.0), ("C", "Z", 1.0)],
        [("X1", "P", 1.0), ("X2", "P", 1.0), ("Y", "P", 1.0), ("Z", "Q", 1.0)],
        pd.DataFrame({"GEOID": ["A", "B", "C"], E: [100.0, 20.0, 7.0],
                      M: [10.0, -555555555.0, 2.0]}),
    )
    assert np.isnan(out.loc["P", M])
    assert out.loc["Q", M] == pytest.approx(2.0)


# --- 2. longitudinal paths -------------------------------------------------------

STEP_2010_2020 = pd.DataFrame({
    "source_geoid": ["A", "B", "C"], "target_geoid": ["T", "T", "U"],
    "area_weight": [1.0, 1.0, 1.0],
})


def _fixed_crosswalk(table):
    def get_crosswalk(source_year, target_year, geography_level="tract", state_fips=None):
        return table.copy()
    return get_crosswalk


def test_get_longitudinal_normalization_combines_moes_by_root_sum_of_squares(monkeypatch):
    monkeypatch.setattr(crosswalk_processor, "get_crosswalk", _fixed_crosswalk(STEP_2010_2020))
    data = pd.DataFrame({"GEOID": ["A", "B", "C"], E: [10.0, 20.0, 5.0], M: [3.0, 4.0, 2.0]})
    out = longitudinal_data._normalize_boundaries_multi_year(
        {2015: data}, target_year=2020, geography_level="tract", state_fips=None,
    )[2015].set_index("GEOID")
    assert out.loc["T", E] == 30.0
    assert out.loc["T", M] == pytest.approx(5.0)
    assert out.loc["U", M] == pytest.approx(2.0)


def test_aligner_combines_moes_by_root_sum_of_squares(monkeypatch, caplog):
    monkeypatch.setattr(crosswalk_processor, "get_crosswalk", _fixed_crosswalk(STEP_2010_2020))
    data = pd.DataFrame({"GEOID": ["A", "B", "C"], E: [10.0, 20.0, 5.0], M: [3.0, 4.0, 2.0]})
    with caplog.at_level(logging.WARNING, logger=LONG_LOG):
        result = LongitudinalAligner(target_vintage=2020).align(data, source_vintage=2010)
    out = result.data.set_index("GEOID")
    assert result.method == "crosswalk"
    assert out.loc["T", M] == pytest.approx(5.0)
    # The MOE is no longer among the columns reported as summed counts.
    extensive_warnings = [r.getMessage() for r in caplog.records if "EXTENSIVE" in r.getMessage()]
    assert extensive_warnings and all(M not in msg for msg in extensive_warnings)


STEP1 = pd.DataFrame({"source_geoid": ["A", "B", "C"], "target_geoid": ["X", "Y", "Y"],
                      "area_weight": [1.0, 1.0, 1.0]})
STEP2 = pd.DataFrame({"source_geoid": ["X", "Y", "Y"], "target_geoid": ["P", "Q1", "Q2"],
                      "area_weight": [1.0, 0.5, 0.5]})
CHAIN_DATA = pd.DataFrame({"GEOID": ["A", "B", "C"], E: [10.0, 5.0, 7.0], M: [3.0, 3.0, 4.0]})


def _chain(both_steps):
    def get_crosswalk(source_year, target_year, geography_level="tract", state_fips=None):
        if (source_year, target_year) == (2000, 2010):
            return STEP1.copy()
        if both_steps and (source_year, target_year) == (2010, 2020):
            return STEP2.copy()
        raise CrosswalkUnavailable(f"no crosswalk {source_year}->{target_year}")
    return get_crosswalk


def test_chained_crosswalk_steps_compose_root_sum_of_squares(monkeypatch):
    monkeypatch.setattr(crosswalk_processor, "get_crosswalk", _chain(True))
    result = LongitudinalAligner(target_vintage=2020).align(CHAIN_DATA, source_vintage=2000)
    out = result.data.set_index("GEOID")
    # Step 1: Y = B + C, MOE sqrt(3**2 + 4**2) = 5. Step 2: Y splits in half.
    assert out.loc["P", M] == pytest.approx(3.0)
    assert out.loc["Q1", M] == pytest.approx(2.5)
    assert out.loc["Q2", M] == pytest.approx(2.5)
    assert out.loc["Q1", f"{M}_coverage"] == pytest.approx(1.0)


def test_areal_fallback_excludes_the_moe_and_its_coverage_with_a_warning(monkeypatch, caplog):
    gpd = pytest.importorskip("geopandas")
    box = pytest.importorskip("shapely.geometry").box
    from siege_utilities.geo import spatial_data

    k = 1000.0
    bounds = {
        2000: (["A", "B", "C"], [box(0, 0, k, k), box(k, 0, 2 * k, k), box(2 * k, 0, 3 * k, k)]),
        2010: (["X", "Y"], [box(0, 0, k, k), box(k, 0, 3 * k, k)]),
        2020: (["P", "Q1", "Q2"], [box(0, 0, k, k), box(k, 0, 2 * k, k), box(2 * k, 0, 3 * k, k)]),
    }

    def boundaries(year, geographic_level="tract", state_fips=None, **_):
        geoids, geoms = bounds[year]
        return gpd.GeoDataFrame({"GEOID": geoids}, geometry=geoms, crs="EPSG:5070")

    monkeypatch.setattr(crosswalk_processor, "get_crosswalk", _chain(False))
    monkeypatch.setattr(spatial_data, "get_census_boundaries", boundaries)
    with caplog.at_level(logging.WARNING, logger=LONG_LOG):
        result = LongitudinalAligner(target_vintage=2020).align(CHAIN_DATA, source_vintage=2000)
    assert result.method == "areal"
    out = result.data.set_index("GEOID")
    assert sorted(out.columns) == [E, f"{E}_coverage"]
    assert out.loc["Q1", E] == pytest.approx(6.0)
    assert any(
        M in r.getMessage() and "areal interpolation" in r.getMessage()
        for r in caplog.records
    )
