"""Regression tests for #1508.

Census relationship files list a row for every pair of units that touch,
including pairs whose land overlap is zero (water-only or boundary-sliver
overlaps). Those rows carry ``area_weight == 0`` and allocate nothing, so the
relationship classifiers must ignore them. Before the fix:

* ``CrosswalkProcessor.get_relationship_type`` counted rows, so a tract with one
  real target plus a zero-overlap row was reported ``SPLIT``, a source that
  merged into a larger target was reported ``MERGED`` *and* counted as
  "unchanged", a GEOID absent from the crosswalk was reported ``ONE_TO_ONE``,
  and ``PARTIAL_OVERLAP`` was never returned.
* ``CrosswalkClient.get_crosswalk_metadata`` counted zero-weight rows as splits,
  called every single-target source (including merged ones) one-to-one, and
  mixed source-split and target-merge counts in ``change_rate``.
* ``compute_boundary_stability`` counted targets with ``nunique`` regardless of
  weight, inflating its split and merged counts the same way.

The expected classifications below are computed by hand from the overlap
geometry, not read back from the code under test.
"""

import pandas as pd
import pytest

from siege_utilities.geo.crosswalk import (
    CrosswalkClient,
    CrosswalkProcessor,
    RelationshipType,
)
from siege_utilities.geo.timeseries.crosswalk_analytics import (
    compute_boundary_stability,
)


def _coastline_fixture() -> pd.DataFrame:
    """The issue fixture.

    A lies entirely in T1 (overlap 1000 of 1000) with only a zero-area touch on
    T2. B is the only *material* source of T2 (overlap 500 of 500). C maps
    cleanly to T3. Every source therefore has exactly one material target whose
    only material source is itself -> all three are one-to-one.
    """
    return pd.DataFrame(
        {
            "source_geoid": ["A", "A", "B", "C"],
            "target_geoid": ["T1", "T2", "T2", "T3"],
            "area_weight": [1.0, 0.0, 1.0, 1.0],
        }
    )


def _proc(df: pd.DataFrame) -> CrosswalkProcessor:
    return CrosswalkProcessor(
        crosswalk_df=df, source_year=2010, target_year=2020, geography_level="tract"
    )


def test_zero_overlap_row_does_not_make_a_split():
    # A -> T1 is a full overlap; A -> T2 is a zero-area touch. A is unchanged.
    proc = _proc(_coastline_fixture())
    assert proc.get_relationship_type("A") == RelationshipType.ONE_TO_ONE


def test_only_material_source_of_a_target_is_not_reported_merged():
    # B is the only source that contributes land to T2 (A's T2 row is zero),
    # so B is unchanged, not merged.
    proc = _proc(_coastline_fixture())
    assert proc.get_relationship_type("B") == RelationshipType.ONE_TO_ONE


def test_absent_geoid_is_unknown_not_one_to_one():
    proc = _proc(_coastline_fixture())
    assert proc.get_relationship_type("Z") == RelationshipType.UNKNOWN


def test_source_with_only_zero_overlap_rows_is_unknown():
    df = pd.DataFrame(
        {
            "source_geoid": ["W", "W"],
            "target_geoid": ["T1", "T2"],
            "area_weight": [0.0, 0.0],
        }
    )
    assert _proc(df).get_relationship_type("W") == RelationshipType.UNKNOWN


def test_many_to_many_is_partial_overlap_not_split():
    # P splits across X and Y; Y also draws material area from Q. So P is a
    # many-to-many (partial overlap), and Q -- whose single target Y is shared
    # -- is a merge.
    df = pd.DataFrame(
        {
            "source_geoid": ["P", "P", "Q"],
            "target_geoid": ["X", "Y", "Y"],
            "area_weight": [0.5, 0.5, 0.7],
        }
    )
    proc = _proc(df)
    assert proc.get_relationship_type("P") == RelationshipType.PARTIAL_OVERLAP
    assert proc.get_relationship_type("Q") == RelationshipType.MERGED


def test_clean_split_without_sharing_stays_split():
    df = pd.DataFrame(
        {
            "source_geoid": ["S", "S"],
            "target_geoid": ["X", "Y"],
            "area_weight": [0.6, 0.4],
        }
    )
    assert _proc(df).get_relationship_type("S") == RelationshipType.SPLIT


def test_true_merge_is_reported_merged():
    # Both A and B contribute material land to the same target T.
    df = pd.DataFrame(
        {
            "source_geoid": ["A", "B"],
            "target_geoid": ["T", "T"],
            "area_weight": [0.5, 0.5],
        }
    )
    proc = _proc(df)
    assert proc.get_relationship_type("A") == RelationshipType.MERGED
    assert proc.get_relationship_type("B") == RelationshipType.MERGED


def test_metadata_counts_only_material_relationships(tmp_path, monkeypatch):
    client = CrosswalkClient(cache_dir=tmp_path)
    monkeypatch.setattr(client, "get_crosswalk", lambda *a, **k: _coastline_fixture())

    meta = client.get_crosswalk_metadata(2010, 2020, "tract")

    # All three source units are unchanged; no churn.
    assert meta.total_source_units == 3
    assert meta.total_target_units == 3
    assert meta.one_to_one_count == 3
    assert meta.split_count == 0
    assert meta.merged_count == 0
    assert meta.partial_overlap_count == 0
    assert meta.change_rate == 0.0
    assert meta.summary()["change_rate"] == "0.0%"


def test_metadata_change_rate_single_denominator(tmp_path, monkeypatch):
    # P (partial overlap) and Q (merge) change; R is unchanged. 2 of 3 source
    # units changed -> change_rate is exactly 2/3, counted on source units only.
    df = pd.DataFrame(
        {
            "source_geoid": ["P", "P", "Q", "R"],
            "target_geoid": ["X", "Y", "Y", "Z"],
            "area_weight": [0.5, 0.5, 0.7, 1.0],
        }
    )
    client = CrosswalkClient(cache_dir=tmp_path)
    monkeypatch.setattr(client, "get_crosswalk", lambda *a, **k: df)

    meta = client.get_crosswalk_metadata(2010, 2020, "tract")
    assert meta.total_source_units == 3
    assert meta.one_to_one_count == 1  # R
    assert meta.partial_overlap_count == 1  # P
    assert meta.merged_count == 1  # Q
    assert meta.split_count == 0
    assert meta.change_rate == pytest.approx(2 / 3)


def test_boundary_stability_ignores_zero_weight_rows():
    # A maps fully to T1 (weight 1) with a zero-weight touch on T2. Without the
    # fix A is counted as a split and T2 as a merge; with the fix A is unchanged
    # and there is no merge.
    df = pd.DataFrame(
        {
            "source_geoid": ["A", "A", "B", "C"],
            "target_geoid": ["T1", "T2", "T2", "T3"],
            "weight": [1.0, 0.0, 1.0, 1.0],
        }
    )
    result = compute_boundary_stability(df, 2010, 2020, "tract")
    assert result.split == 0
    assert result.merged == 0
    assert result.unchanged == 3
    assert result.pct_unchanged == pytest.approx(1.0)
