"""#1527: DataFrameEngine.apportion keeps every overlapping target.

Target attributes are pass-through labels: a null attribute must not drop a
target's weight, and a column name shared with the source (GEOID, or the
weight column itself) must not break the aggregation.
"""

import logging

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import box

from siege_utilities.engines.dataframe_engine import PandasEngine

CRS = "EPSG:5070"


def _source(**columns):
    return gpd.GeoDataFrame({"pop": [100.0], **columns}, geometry=[box(0, 0, 2, 1)], crs=CRS)


def _halves(**columns):
    return gpd.GeoDataFrame(columns, geometry=[box(0, 0, 1, 1), box(1, 0, 2, 1)], crs=CRS)


def test_shared_geoid_column_does_not_raise():
    # Issue probe 1: TIGER tracts and districts both carry GEOID.
    result = PandasEngine().apportion(_source(GEOID=["s1"]), _halves(GEOID=["t1", "t2"]), "pop")

    assert list(result.columns) == ["GEOID", "apportioned_pop"]
    assert result["GEOID"].tolist() == ["t1", "t2"]
    assert result["apportioned_pop"].tolist() == pytest.approx([50.0, 50.0])


def test_null_target_attribute_keeps_its_weight():
    # Issue probe 2 (and its falsifier): t2 has a null name.
    result = PandasEngine().apportion(
        _source(tract=["s1"]), _halves(district=["t1", "t2"], name=["A", None]), "pop",
    )

    assert result["district"].tolist() == ["t1", "t2"]
    assert result["name"].iloc[0] == "A"
    assert pd.isna(result["name"].iloc[1])
    assert result["apportioned_pop"].sum() == pytest.approx(100.0)


def test_target_with_the_weight_column_keeps_it_as_a_label():
    result = PandasEngine().apportion(_source(), _halves(tid=[1, 2], pop=[7.0, 9.0]), "pop")

    assert list(result.columns) == ["tid", "pop", "apportioned_pop"]
    assert result["pop"].tolist() == [7.0, 9.0]
    assert result["apportioned_pop"].tolist() == pytest.approx([50.0, 50.0])


def test_targets_with_identical_attributes_stay_separate():
    result = PandasEngine().apportion(_source(), _halves(name=["same", "same"]), "pop")

    assert result["name"].tolist() == ["same", "same"]
    assert result["apportioned_pop"].tolist() == pytest.approx([50.0, 50.0])


def test_target_without_attributes_gets_a_row_per_overlap():
    result = PandasEngine().apportion(_source(), _halves(), "pop")

    assert list(result.columns) == ["apportioned_pop"]
    assert result["apportioned_pop"].tolist() == pytest.approx([50.0, 50.0])


def test_rows_stay_sorted_by_target_attributes_and_non_overlapping_targets_are_omitted():
    targets = gpd.GeoDataFrame(
        {"tid": ["c", "far", "a"], "share": [2.0, 0.0, 1.0]},
        geometry=[box(1, 0, 2, 1), box(10, 10, 11, 11), box(0, 0, 1, 1)],
        crs=CRS,
    )
    result = PandasEngine().apportion(_source(), targets, "pop")

    # Unchanged behaviour: rows are sorted by the target attributes, as the
    # groupby sorted them, and "far" does not overlap the source, so it has no row.
    assert result["tid"].tolist() == ["a", "c"]
    assert result["share"].tolist() == [1.0, 2.0]
    assert result["apportioned_pop"].tolist() == pytest.approx([50.0, 50.0])
    assert list(result.index) == [0, 1]


def test_null_labels_keep_their_weight_and_sort_last():
    targets = gpd.GeoDataFrame(
        {"name": [None, "b", "a", "b"]},
        geometry=[box(0, 0, 0.5, 1), box(0.5, 0, 1, 1), box(1, 0, 1.5, 1), box(1.5, 0, 2, 1)],
        crs=CRS,
    )
    result = PandasEngine().apportion(_source(), targets, "pop")

    assert result["name"].tolist()[:3] == ["a", "b", "b"]
    assert pd.isna(result["name"].iloc[3])
    assert result["apportioned_pop"].tolist() == pytest.approx([25.0, 25.0, 25.0, 25.0])


def test_partial_coverage_apportions_only_the_covered_weight():
    # Only the left half of the source is covered by a target.
    targets = gpd.GeoDataFrame({"tid": [1]}, geometry=[box(0, 0, 1, 1)], crs=CRS)
    result = PandasEngine().apportion(_source(), targets, "pop")

    assert result["apportioned_pop"].tolist() == pytest.approx([50.0])


def test_multiple_sources_reconcile_with_the_source_total():
    sources = gpd.GeoDataFrame(
        {"GEOID": ["s1", "s2"], "pop": [100.0, 40.0], "name": ["x", None]},
        geometry=[box(0, 0, 2, 1), box(0, 1, 2, 2)],
        crs=CRS,
    )
    targets = gpd.GeoDataFrame(
        {"GEOID": ["left", "right"], "name": [None, "R"]},
        geometry=[box(0, 0, 1, 2), box(1, 0, 2, 2)],
        crs=CRS,
    )
    result = PandasEngine().apportion(sources, targets, "pop")

    assert result["GEOID"].tolist() == ["left", "right"]
    assert result["apportioned_pop"].tolist() == pytest.approx([70.0, 70.0])
    assert result["apportioned_pop"].sum() == pytest.approx(140.0)


ENGINE_LOGGER = "siege_utilities.engines.dataframe_engine"


def _warnings(caplog):
    return [r.getMessage() for r in caplog.records
            if r.name == ENGINE_LOGGER and r.levelno >= logging.WARNING]


@pytest.mark.parametrize("targets", [
    _halves(tid=[1, 2]),
    gpd.GeoDataFrame({"tid": [1]}, geometry=[box(0, 0, 1, 1)], crs=CRS),
    gpd.GeoDataFrame({"tid": [1, 2]}, geometry=[box(0, 0, 1, 2), box(1, 0, 2, 2)], crs=CRS),
    # Overlapping targets apportion the shared area once each (150 of 100);
    # that is the apportioning formula, which the integrity check does not judge.
    gpd.GeoDataFrame({"tid": [1, 2]}, geometry=[box(0, 0, 2, 1), box(0, 0, 1, 1)], crs=CRS),
], ids=["partition", "partial-coverage", "taller-targets", "overlapping-targets"])
def test_unmodified_apportion_never_warns(caplog, targets):
    sources = gpd.GeoDataFrame(
        {"pop": [100.0, 40.0]}, geometry=[box(0, 0, 2, 1), box(0, 1, 2, 2)], crs=CRS,
    )
    with caplog.at_level(logging.WARNING, logger=ENGINE_LOGGER):
        PandasEngine().apportion(sources, targets, "pop")

    assert _warnings(caplog) == []


def test_weight_lost_while_reattaching_labels_is_reported(caplog, monkeypatch):
    from siege_utilities.engines import dataframe_engine

    real_reattach = dataframe_engine._reattach_target_labels

    def drop_last_row(labels, totals, out_col):
        return real_reattach(labels, totals, out_col).iloc[:-1]

    monkeypatch.setattr(dataframe_engine, "_reattach_target_labels", drop_last_row)
    with caplog.at_level(logging.WARNING, logger=ENGINE_LOGGER):
        result = PandasEngine().apportion(_source(), _halves(tid=[1, 2]), "pop")

    assert result["apportioned_pop"].sum() == pytest.approx(50.0)
    integrity = [w for w in _warnings(caplog) if "overlay pieces" in w]
    assert len(integrity) == 1
    assert "50.0" in integrity[0] and "100.0" in integrity[0]
    assert "apportioned_pop" in integrity[0]


def test_mixed_int_and_str_labels_match_develop_output():
    # Develop b81b876c's groupby returned these exact rows for this input
    # (numbers before strings); the positional key must not make it raise.
    targets = gpd.GeoDataFrame(
        {"tid": ["b", 2, "a", 1]}, geometry=[box(i, 0, i + 1, 1) for i in range(4)], crs=CRS,
    )
    source = gpd.GeoDataFrame({"pop": [100.0]}, geometry=[box(0, 0, 4, 1)], crs=CRS)

    result = PandasEngine().apportion(source, targets, "pop")

    assert result.to_dict("list") == {"tid": [1, 2, "a", "b"], "apportioned_pop": [25.0, 25.0, 25.0, 25.0]}


def test_categorical_labels_give_no_phantom_combinations():
    # Develop's groupby returned one zero-valued row per unused category
    # combination (6 rows here); only the two real targets are returned now.
    targets = gpd.GeoDataFrame(
        {"party": pd.Categorical(["D", "R"], categories=["D", "R", "I"]),
         "region": pd.Categorical(["north", "south"], categories=["north", "south"])},
        geometry=[box(0, 0, 1, 1), box(1, 0, 2, 1)], crs=CRS,
    )

    result = PandasEngine().apportion(_source(), targets, "pop")

    assert result["party"].astype(str).tolist() == ["D", "R"]
    assert result["region"].astype(str).tolist() == ["north", "south"]
    assert result["apportioned_pop"].tolist() == pytest.approx([50.0, 50.0])
    assert isinstance(result["party"].dtype, pd.CategoricalDtype)


def test_target_column_named_like_the_output_raises():
    with pytest.raises(ValueError, match="apportioned_pop"):
        PandasEngine().apportion(_source(), _halves(apportioned_pop=[1.0, 2.0]), "pop")
