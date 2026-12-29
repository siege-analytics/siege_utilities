"""Pandas-only regressions for crosswalk weights and normalization (#1409)."""

from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from siege_utilities.geo.crosswalk.crosswalk_processor import (
    CrosswalkProcessor,
    normalize_to_year,
)
from siege_utilities.geo.crosswalk.relationship_types import WeightMethod


def processor(crosswalk):
    return CrosswalkProcessor(pd.DataFrame(crosswalk), 2010, 2020, "tract")


# A partially missing target: 'sum' is an extensive total, so one missing
# contributor makes it missing (#1945); 'weighted_mean' averages the values
# that are present.
@pytest.mark.parametrize("aggregation_func, partial_value", [("sum", None), ("weighted_mean", 5.0)])
def test_extensive_missing_contributors_by_aggregation(aggregation_func, partial_value):
    proc = processor({
        "source_geoid": ["S1", "S2", "S3", "S4", "S5"],
        "target_geoid": ["missing", "missing", "partial", "partial", "zero"],
        "area_weight": [1.0] * 5,
    })
    data = pd.DataFrame({
        "GEOID": ["S1", "S2", "S3", "S4", "S5"],
        "count": [float("nan"), float("nan"), 5.0, float("nan"), 0.0],
        "other_count": [2.0, 3.0, float("nan"), float("nan"), 0.0],
    })

    result = proc.transform(data, aggregation_func=aggregation_func).set_index("GEOID")

    assert pd.isna(result.loc["missing", "count"])
    if partial_value is None:
        assert pd.isna(result.loc["partial", "count"])
    else:
        assert result.loc["partial", "count"] == partial_value
    assert result.loc["partial", "count_coverage"] == pytest.approx(0.5)
    assert result.loc["zero", "count"] == 0.0
    assert result.loc["missing", "other_count"] == (5.0 if aggregation_func == "sum" else 2.5)
    assert pd.isna(result.loc["partial", "other_count"])


@pytest.mark.parametrize("method", [WeightMethod.POPULATION, WeightMethod.HOUSING])
def test_requested_weight_column_is_required(method):
    proc = processor({
        "source_geoid": ["S1", "S1"],
        "target_geoid": ["T1", "T2"],
        "area_weight": [0.5, 0.5],
    })
    data = pd.DataFrame({"GEOID": ["S1"], "count": [100.0]})

    with pytest.raises(ValueError, match=f"{method.value}_weight"):
        proc.transform(data, weight_method=method)


@pytest.mark.parametrize("method, expected", [
    (WeightMethod.POPULATION, {"T1": 20.0, "T2": 120.0, "unmatched": 7.0}),
    (WeightMethod.HOUSING, {"T1": 75.0, "T2": 65.0, "unmatched": 7.0}),
])
def test_requested_weights_drive_split_and_merge_without_column_collisions(method, expected):
    proc = processor({
        "source_geoid": ["S1", "S1", "S2"],
        "target_geoid": ["T1", "T2", "T2"],
        "area_weight": [0.5, 0.5, 1.0],
        "population_weight": [0.2, 0.8, 1.0],
        "housing_weight": [0.75, 0.25, 1.0],
    })
    weight_column = f"{method.value}_weight"
    data = pd.DataFrame({
        "GEOID": ["S1", "S2", "unmatched"],
        "count": [100.0, 40.0, 7.0],
        # An ordinary value column must not collide with crosswalk metadata.
        weight_column: [10.0, 4.0, 0.7],
    })

    result = proc.transform(data, weight_method=method).set_index("GEOID")
    area_result = proc.transform(data, weight_method=WeightMethod.AREA).set_index("GEOID")

    assert result["count"].to_dict() == pytest.approx(expected)
    assert result[weight_column].to_dict() == pytest.approx({k: v / 10 for k, v in expected.items()})
    assert result["count"].sum() == pytest.approx(data["count"].sum())
    assert result.loc["T1", "count"] != area_result.loc["T1", "count"]
    assert result.loc["T2", "count"] != area_result.loc["T2", "count"]
    assert set(result.columns) == {"count", weight_column, "count_coverage", f"{weight_column}_coverage"}


@pytest.mark.parametrize("method", [WeightMethod.POPULATION, WeightMethod.HOUSING])
def test_requested_weights_preserve_zero_and_reject_missing_allocations(method):
    proc = processor({
        "source_geoid": ["S1", "S1"],
        "target_geoid": ["T1", "T2"],
        "area_weight": [0.5, 0.5],
        f"{method.value}_weight": [0.0, 1.0],
    })
    data = pd.DataFrame({"GEOID": ["S1"], "count": [100.0]})

    result = proc.transform(data, weight_method=method).set_index("GEOID")

    assert result.loc["T1", "count"] == 0.0
    assert result.loc["T2", "count"] == 100.0

    proc.crosswalk_df.loc[1, f"{method.value}_weight"] = np.nan
    with pytest.raises(ValueError, match=f"{method.value}_weight.*S1.*T2"):
        proc.transform(data, weight_method=method)


@pytest.mark.parametrize("source_values", [[90.0], [30.0, 60.0]])
def test_equal_conserves_totals_on_pure_split_and_pure_merge(source_values):
    split = processor({
        "source_geoid": ["S1", "S1", "S1"],
        "target_geoid": ["T1", "T2", "T3"],
        "area_weight": [0.2, 0.3, 0.5],
    })
    data = pd.DataFrame({"GEOID": ["S1"] * len(source_values), "count": source_values})

    result = split.transform(data, weight_method=WeightMethod.EQUAL).set_index("GEOID")

    assert result["count"].to_dict() == pytest.approx({"T1": 30.0, "T2": 30.0, "T3": 30.0})
    assert result["count"].sum() == pytest.approx(90.0)

    merge = processor({
        "source_geoid": ["S1", "S2", "S3"],
        "target_geoid": ["T1", "T1", "T1"],
        "area_weight": [1.0, 1.0, 1.0],
    })
    data = pd.DataFrame({"GEOID": ["S1", "S2", "S3"], "count": [10.0, 20.0, 60.0]})
    total = merge.transform(data, weight_method=WeightMethod.EQUAL).set_index("GEOID")
    mean = merge.transform(
        data, weight_method=WeightMethod.EQUAL, aggregation_func="weighted_mean",
    ).set_index("GEOID")

    assert total["count"].to_dict() == {"T1": 90.0}
    assert mean["count"].to_dict() == {"T1": 30.0}


@pytest.mark.parametrize("method, expected_counts", [
    (None, {"T1": 25.0, "T2": 115.0}),
    (WeightMethod.EQUAL, {"T1": 50.0, "T2": 90.0}),
    (WeightMethod.POPULATION, {"T1": 20.0, "T2": 120.0}),
    (WeightMethod.HOUSING, {"T1": 75.0, "T2": 65.0}),
])
def test_normalize_to_year_averages_rates_and_allocates_counts(method, expected_counts):
    crosswalk = pd.DataFrame({
        "source_geoid": ["S1", "S1", "S2"],
        "target_geoid": ["T1", "T2", "T2"],
        "area_weight": [0.25, 0.75, 1.0],
        "population_weight": [0.2, 0.8, 1.0],
        "housing_weight": [0.75, 0.25, 1.0],
        "overlap_area": [1.0, 3.0, 9.0],
    })
    data = pd.DataFrame({"GEOID": ["S1", "S2"], "count": [100.0, 40.0], "rate": [0.2, 0.8]})
    kwargs = {} if method is None else {"weight_method": method}

    with patch(
        "siege_utilities.geo.crosswalk.crosswalk_processor.get_crosswalk",
        return_value=crosswalk,
    ) as get_crosswalk:
        result = normalize_to_year(
            data, data_year=2010, target_year=2020,
            intensive_variables=["rate"], **kwargs,
        ).set_index("GEOID")

    assert result["rate"].to_dict() == pytest.approx({"T1": 0.2, "T2": 0.65})
    assert result["count"].to_dict() == pytest.approx(expected_counts)
    assert result["count"].sum() == pytest.approx(140.0)
    get_crosswalk.assert_called_once_with(
        source_year=2010, target_year=2020, geography_level="tract", state_fips=None,
    )


@pytest.mark.parametrize("method, expected_coverage", [
    (WeightMethod.AREA, 0.25),
    (WeightMethod.POPULATION, 0.8),
    (WeightMethod.HOUSING, 0.6),
    (WeightMethod.EQUAL, 0.5),
])
def test_coverage_uses_each_columns_contribution_weights(method, expected_coverage):
    proc = processor({
        "source_geoid": ["A", "B", "C", "D"],
        "target_geoid": ["partial", "partial", "missing", "zero"],
        "area_weight": [0.25, 0.75, 1.0, 0.0],
        "population_weight": [0.8, 0.2, 1.0, 0.0],
        "housing_weight": [0.6, 0.4, 1.0, 0.0],
        "overlap_area": [1.0, 3.0, 2.0, 0.0],
    })
    data = pd.DataFrame({
        "GEOID": ["A", "B", "C", "D", "unmatched"],
        "count": [10.0, np.nan, np.nan, 0.0, 0.0],
        "rate": [np.nan, 0.8, np.nan, 0.4, 0.2],
    })

    result = proc.transform(
        data, weight_method=method, intensive_variables=["rate"],
    ).set_index("GEOID")

    assert result.loc["partial", "count_coverage"] == pytest.approx(expected_coverage)
    assert result.loc["partial", "rate_coverage"] == pytest.approx(0.75)
    assert result.loc["partial", "rate"] == pytest.approx(0.8)
    for col in ["count", "rate"]:
        assert pd.isna(result.loc["missing", col])
        assert result.loc["missing", f"{col}_coverage"] == 0.0
        assert result.loc["unmatched", f"{col}_coverage"] == 1.0
    assert result.loc["zero", "count_coverage"] == float(method == WeightMethod.EQUAL)
    assert result.loc["zero", "rate_coverage"] == 0.0


@pytest.mark.parametrize("method, error", [
    ("bogus", ValueError), (None, TypeError), (123, TypeError), ([], TypeError),
])
def test_invalid_weight_method_is_rejected(method, error):
    proc = processor({
        "source_geoid": ["A"], "target_geoid": ["X"], "area_weight": [1.0],
    })
    with pytest.raises(error):
        proc.transform(pd.DataFrame({"GEOID": ["A"], "count": [1.0]}), weight_method=method)


@pytest.mark.parametrize("intensive_columns, should_warn", [(None, True), ([], False), (["rate"], False)])
def test_longitudinal_intensive_warning(monkeypatch, caplog, intensive_columns, should_warn):
    from siege_utilities.geo import census_api_client
    from siege_utilities.geo.crosswalk import crosswalk_processor
    from siege_utilities.geo.timeseries import longitudinal_data as ld

    # Django's test logging configuration can disable already imported loggers.
    monkeypatch.setattr(ld.log, "disabled", False)
    caplog.set_level("WARNING", logger=ld.__name__)

    class FakeClient:
        def fetch_data(self, **_):
            return pd.DataFrame({"GEOID": ["A"], "NAME": ["a"], "rate": [0.5]})

    crosswalk = pd.DataFrame({
        "source_geoid": ["A"], "target_geoid": ["A"], "area_weight": [1.0],
    })
    monkeypatch.setattr(census_api_client, "CensusAPIClient", FakeClient)
    monkeypatch.setattr(crosswalk_processor, "get_crosswalk", lambda **_: crosswalk)
    out = ld.get_longitudinal_data("rate", [2015, 2020], intensive_columns=intensive_columns)

    assert out.loc[0, "rate_2015"] == 0.5
    assert ("without intensive_columns" in caplog.text) is should_warn


def _proc(rows):
    return CrosswalkProcessor(pd.DataFrame(rows), 2010, 2020, "tract")


def test_partial_coverage_is_reported_per_target():
    proc = _proc({"source_geoid": ["A", "B", "C"], "target_geoid": ["X", "Y", "Y"],
                  "area_weight": [1.0, 1.0, 1.0]})
    data = pd.DataFrame({"GEOID": ["A", "B", "C"], "count": [np.nan, 5.0, np.nan]})
    out = proc.transform(data, value_columns=["count"]).set_index("GEOID")
    coverage = [c for c in out.columns if "coverage" in str(c)]
    assert coverage, f"no per-target coverage column in {list(out.columns)}"
    assert out.loc["Y", coverage[0]] == pytest.approx(0.5)
    assert out.loc["X", coverage[0]] == pytest.approx(0.0)


@pytest.mark.parametrize("method", ["population", "equal", "housing"])
def test_string_weight_method_is_not_silently_area(method):
    proc = _proc({"source_geoid": ["A", "A"], "target_geoid": ["X", "Y"],
                  "area_weight": [0.9, 0.1], "population_weight": [0.5, 0.5],
                  "housing_weight": [0.5, 0.5]})
    data = pd.DataFrame({"GEOID": ["A"], "count": [100.0]})
    try:
        out = proc.transform(data, value_columns=["count"], weight_method=method)
    except (TypeError, ValueError):
        return  # rejecting a non-enum value is acceptable
    assert out.set_index("GEOID")["count"].to_dict() == pytest.approx({"X": 50.0, "Y": 50.0})


@pytest.mark.parametrize("method", [WeightMethod.POPULATION, WeightMethod.HOUSING])
def test_missing_row_weight_on_merge_is_an_error_not_a_dropped_source(method):
    proc = _proc({"source_geoid": ["A", "B"], "target_geoid": ["X", "X"],
                  "area_weight": [1.0, 1.0], f"{method.value}_weight": [np.nan, 1.0]})
    data = pd.DataFrame({"GEOID": ["A", "B"], "count": [100.0, 5.0]})
    with pytest.raises(ValueError, match="weight"):
        proc.transform(data, value_columns=["count"], weight_method=method)


def test_area_missing_row_weight_is_an_error_naming_source_and_target():
    proc = _proc({"source_geoid": ["A", "A", "B"], "target_geoid": ["X", "Y", "Y"],
                  "area_weight": [0.5, np.nan, 1.0]})
    data = pd.DataFrame({"GEOID": ["A", "B"], "count": [100.0, 5.0]})
    with pytest.raises(ValueError, match="area_weight.*'source_geoid': 'A'.*'target_geoid': 'Y'"):
        proc.transform(data, value_columns=["count"], weight_method=WeightMethod.AREA)
    # AREA is the default method, so the default call is held to the same rule.
    with pytest.raises(ValueError, match="area_weight"):
        proc.transform(data, value_columns=["count"])


def test_area_unmatched_sources_keep_their_values_and_zero_weights_are_valid():
    proc = _proc({"source_geoid": ["A", "A"], "target_geoid": ["X", "Y"],
                  "area_weight": [0.0, 1.0]})
    data = pd.DataFrame({"GEOID": ["A", "unmatched"], "count": [100.0, 7.0]})
    out = proc.transform(data, value_columns=["count"]).set_index("GEOID")
    assert out["count"].to_dict() == pytest.approx({"X": 0.0, "Y": 100.0, "unmatched": 7.0})


def test_weighted_mean_excludes_missing_values_from_the_denominator():
    # Weights 0.25 / 0.75: the missing value must leave the denominator too,
    # so the mean of the one present value is that value, not a diluted 2.0.
    proc = _proc({"source_geoid": ["A", "B", "C", "D"], "target_geoid": ["X", "X", "Y", "Y"],
                  "area_weight": [0.25, 0.75, 0.5, 0.5]})
    data = pd.DataFrame({"GEOID": ["A", "B", "C", "D"],
                         "count": [8.0, np.nan, 4.0, 6.0]})
    out = proc.transform(data, value_columns=["count"],
                         aggregation_func="weighted_mean").set_index("GEOID")
    assert out.loc["X", "count"] == pytest.approx(8.0)
    assert out.loc["X", "count_coverage"] == pytest.approx(0.25)
    assert out.loc["Y", "count"] == pytest.approx(5.0)
    assert out.loc["Y", "count_coverage"] == pytest.approx(1.0)


def test_weighted_mean_all_missing_target_is_nan_with_zero_coverage():
    proc = _proc({"source_geoid": ["A", "B", "C"], "target_geoid": ["X", "X", "Y"],
                  "area_weight": [0.5, 0.5, 1.0]})
    data = pd.DataFrame({"GEOID": ["A", "B", "C"], "count": [np.nan, np.nan, 3.0]})
    out = proc.transform(data, value_columns=["count"],
                         aggregation_func="weighted_mean").set_index("GEOID")
    assert pd.isna(out.loc["X", "count"])
    assert out.loc["X", "count_coverage"] == 0.0
    assert out.loc["Y", "count"] == pytest.approx(3.0)


def test_get_longitudinal_data_forwards_intensive_columns(monkeypatch):
    from siege_utilities.geo import census_api_client
    from siege_utilities.geo.crosswalk import crosswalk_processor
    from siege_utilities.geo.timeseries import longitudinal_data as ld

    class FakeClient:
        def fetch_data(self, *, year, **_):
            if year == 2015:
                return pd.DataFrame({"GEOID": ["A", "B"], "NAME": ["a", "b"], "B19013_001E": [50000.0, 70000.0]})
            return pd.DataFrame({"GEOID": ["X"], "NAME": ["x"], "B19013_001E": [61000.0]})

    xwalk = pd.DataFrame({"source_geoid": ["A", "B"], "target_geoid": ["X", "X"],
                          "area_weight": [1.0, 1.0], "overlap_area": [1.0, 1.0],
                          "source_area": [1.0, 1.0]})
    monkeypatch.setattr(census_api_client, "CensusAPIClient", FakeClient)
    monkeypatch.setattr(crosswalk_processor, "get_crosswalk", lambda **_: xwalk)
    out = ld.get_longitudinal_data("B19013_001E", [2015, 2020], state="06",
                                   intensive_columns=["B19013_001E"])
    assert out.set_index("GEOID").loc["X", "B19013_001E_2015"] == pytest.approx(60000.0)


# --- #1945: a missing contributor makes an extensive total missing ----------

def test_merge_with_one_missing_contributor_is_nan_not_a_partial_sum():
    # #1945's shape: B and C merge into Y and C has no value.
    proc = _proc({"source_geoid": ["A", "B", "C"], "target_geoid": ["X", "Y", "Y"],
                  "area_weight": [1.0, 1.0, 1.0]})
    data = pd.DataFrame({"GEOID": ["A", "B", "C"], "pop": [10.0, 100.0, np.nan]})
    out = proc.transform(data).set_index("GEOID")
    assert out.loc["X", "pop"] == 10.0
    assert pd.isna(out.loc["Y", "pop"])
    assert out.loc["Y", "pop_coverage"] == pytest.approx(0.5)


def test_split_of_a_missing_source_is_nan_in_every_target():
    proc = _proc({"source_geoid": ["A", "A"], "target_geoid": ["X", "Y"],
                  "area_weight": [0.25, 0.75]})
    data = pd.DataFrame({"GEOID": ["A"], "pop": [np.nan]})
    out = proc.transform(data).set_index("GEOID")
    assert out["pop"].isna().all()
    assert (out["pop_coverage"] == 0.0).all()


def test_zero_weight_row_with_a_missing_value_is_not_a_contributor():
    # B overlaps Y with an explicit zero allocation, so its missing value
    # contributes nothing and Y stays the sum of A's share.
    proc = _proc({"source_geoid": ["A", "B"], "target_geoid": ["Y", "Y"],
                  "area_weight": [1.0, 0.0]})
    data = pd.DataFrame({"GEOID": ["A", "B"], "pop": [10.0, np.nan]})
    out = proc.transform(data).set_index("GEOID")
    assert out.loc["Y", "pop"] == 10.0
    assert out.loc["Y", "pop_coverage"] == pytest.approx(1.0)


def test_intensive_columns_still_average_the_values_present():
    proc = _proc({"source_geoid": ["A", "B"], "target_geoid": ["Y", "Y"],
                  "area_weight": [1.0, 1.0], "overlap_area": [1.0, 3.0]})
    data = pd.DataFrame({"GEOID": ["A", "B"], "rate": [0.2, np.nan]})
    out = proc.transform(data, intensive_variables=["rate"]).set_index("GEOID")
    assert out.loc["Y", "rate"] == pytest.approx(0.2)
    assert out.loc["Y", "rate_coverage"] == pytest.approx(0.25)


# --- <col>_coverage names are reserved ---------------------------------------

def test_caller_column_named_like_a_coverage_output_is_refused():
    proc = _proc({"source_geoid": ["S1", "S1", "S2", "S3"],
                  "target_geoid": ["T1", "T2", "T2", "T3"],
                  "area_weight": [0.25, 0.75, 1.0, 1.0]})
    data = pd.DataFrame({"GEOID": ["S1", "S2", "S3"],
                         "insured": [100.0, 40.0, 8.0],
                         "insured_coverage": [1000.0, 400.0, 80.0]})
    with pytest.raises(ValueError, match="insured_coverage"):
        proc.transform(data)
    with pytest.raises(ValueError, match="insured_coverage"):
        proc.transform(data[["insured_coverage", "GEOID", "insured"]])


def test_coverage_named_column_is_a_plain_value_without_its_base_column():
    # Without an "insured" value column there is nothing to clash with.
    proc = _proc({"source_geoid": ["S1", "S1"], "target_geoid": ["T1", "T2"],
                  "area_weight": [0.25, 0.75]})
    data = pd.DataFrame({"GEOID": ["S1"], "insured_coverage": [1000.0]})
    out = proc.transform(data).set_index("GEOID")
    assert out.loc["T1", "insured_coverage"] == pytest.approx(250.0)
    assert out.loc["T2", "insured_coverage"] == pytest.approx(750.0)


def test_carried_coverage_is_folded_into_the_next_steps_coverage():
    # Step-1 output: Y is missing with coverage 0.5, X is complete.
    proc = _proc({"source_geoid": ["X", "Y", "Y"], "target_geoid": ["P", "Q1", "Q2"],
                  "area_weight": [1.0, 0.5, 0.5]})
    step1 = pd.DataFrame({"GEOID": ["X", "Y"], "pop": [10.0, np.nan],
                          "pop_coverage": [1.0, 0.5]})
    out = proc.transform(step1, carried_coverage=["pop_coverage"]).set_index("GEOID")
    assert "pop_coverage_coverage" not in out.columns
    assert out.loc["P", "pop"] == 10.0
    assert out.loc["P", "pop_coverage"] == pytest.approx(1.0)
    assert out[["pop"]].loc[["Q1", "Q2"]].isna().all().all()
    assert out.loc["Q1", "pop_coverage"] == pytest.approx(0.5)
    assert out.loc["Q2", "pop_coverage"] == pytest.approx(0.5)


@pytest.mark.parametrize("kwargs", [
    pytest.param({"carried_coverage": ["other_coverage"]}, id="not-a-value-columns-coverage"),
    pytest.param({"carried_coverage": ["pop_coverage"], "value_columns": ["pop", "pop_coverage"]},
                 id="also-listed-as-a-value"),
])
def test_carried_coverage_must_name_the_coverage_of_a_value_column(kwargs):
    proc = _proc({"source_geoid": ["X"], "target_geoid": ["P"], "area_weight": [1.0]})
    step1 = pd.DataFrame({"GEOID": ["X"], "pop": [10.0], "pop_coverage": [1.0],
                          "other_coverage": [1.0]})
    with pytest.raises(ValueError):
        proc.transform(step1, **kwargs)


# ---------------------------------------------------------------------------
# #2673 mutation-hardening: pin the two apportionment-math helpers whose
# arithmetic survived mutation (EQUAL weight = 1/N; MOE combine = RSS).
# ---------------------------------------------------------------------------


def test_equal_weight_is_one_over_n_targets():
    from siege_utilities.geo.crosswalk.crosswalk_processor import (
        _step_allocation_weight,
    )
    df = pd.DataFrame({
        "source_geoid": ["S1", "S1", "S2"],
        "target_geoid": ["T1", "T2", "T3"],
    })
    w = _step_allocation_weight(df, WeightMethod.EQUAL)
    # S1 splits equally across its 2 targets (0.5 each); S2 maps 1:1 (1.0).
    assert list(w) == [0.5, 0.5, 1.0]


def test_rss_over_sources_is_root_sum_of_squares():
    from siege_utilities.geo.crosswalk.crosswalk_processor import (
        _rss_over_sources,
    )
    # Two distinct sources contributing MOEs 3 and 4 to one target combine by
    # root-sum-of-squares to exactly 5 (the ACS handbook formula).
    frame = pd.DataFrame({
        "tgt": ["T", "T"],
        "src": ["A", "B"],
        "moe": [3.0, 4.0],
    })
    out = _rss_over_sources(frame, "moe", "tgt", "src")
    assert out.loc["T"] == pytest.approx(5.0)


def test_get_crosswalk_metadata_classification_counts(tmp_path, monkeypatch):
    # Pin the source-unit relationship classification (one_to_one / merged /
    # split / partial) and the material-weight filter against a crafted
    # crosswalk hitting every category plus a non-material (zero-weight) row.
    from siege_utilities.geo.crosswalk.crosswalk_client import CrosswalkClient

    client = CrosswalkClient(cache_dir=tmp_path)
    df = pd.DataFrame({
        "source_geoid": ["S1", "S2", "S3", "S4", "S4", "S5", "S5", "S6", "S7"],
        "target_geoid": ["T1", "T2", "T2", "T4", "T5", "T6", "T7", "T6", "T8"],
        # S7->T8 is a zero-area (water/sliver) row: must be dropped.
        "area_weight":  [1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 0.0],
    })
    monkeypatch.setattr(client, "get_crosswalk", lambda *a, **k: df)

    md = client.get_crosswalk_metadata(2010, 2020, "tract")
    assert md.one_to_one_count == 1        # S1 (its sole target T1 is unshared)
    assert md.merged_count == 3            # S2, S3, S6 (single target, shared)
    assert md.partial_overlap_count == 1   # S5 (multi target, one shared)
    assert md.split_count == 1             # S4 (multi target, none shared)
    assert md.total_source_units == 6      # S1..S6; S7 dropped as non-material
    assert md.total_target_units == 6      # T1,T2,T4,T5,T6,T7; T8 dropped
