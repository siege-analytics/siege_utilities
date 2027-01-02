"""Mutation-kill coverage for codification_blocks correctness survivors (#2731).

The existing suite uses inputs that happen not to discriminate several mutants:
 * centroids of 40/42 give mean 41.0, but 82 // 2 also == 41.0 (FloorDiv survives);
 * bbox of 40/42 gives 2.0, but 42 % 40 also == 2.0 (Sub->Mod survives);
 * every spread test has total >= 2, so `if total > 0` mutated to `> 1` survives;
 * the match/coord skip guard is only hit with fully-unmatched results, so the
   `or` chain mutated to `and` survives;
 * the fallback grouping key `block or tract or county` is never exercised with a
   discriminating shape.
These tests pin the contracts with discriminating inputs.
"""
from __future__ import annotations

import pytest

from siege_utilities.geo.providers.batch_geocoder import GeocodingResult, MatchQuality
from siege_utilities.geo.codification_blocks import (
    BlockAssignment,
    BlockGroup,
    assign_blocks,
    compute_spread,
    group_by_block,
)


def _ba(block="B1", tract="T1", county="C1", state="S1", lat=41.0, lon=-87.0, input_id="0"):
    return BlockAssignment(
        block_geoid=block, tract_geoid=tract, county_geoid=county,
        state_geoid=state, lat=lat, lon=lon, input_id=input_id,
    )


def _gr(block="B1", tract="T1", county="C1", state="S1", lat=41.0, lon=-87.0,
        matched=True, input_id="0"):
    return GeocodingResult(
        input_address="addr", input_id=input_id,
        lat=lat if matched else None, lon=lon if matched else None,
        match_quality=MatchQuality.EXACT.value if matched else MatchQuality.NO_MATCH.value,
        block_geoid=block if matched else "", tract_geoid=tract if matched else "",
        county_geoid=county if matched else "", state_geoid=state if matched else "",
        backend="test",
    )


def test_block_group_address_count_defaults_to_zero() -> None:
    # Kills NumberReplacer on the `address_count: int = 0` field default.
    assert BlockGroup().address_count == 0


def test_centroid_is_true_mean_not_floor_division() -> None:
    # 40.0 & 41.0 -> mean 40.5; floor division 81 // 2 == 40, lon -86/-87 -> -86.5.
    groups = group_by_block([
        _ba(block="B1", lat=40.0, lon=-86.0),
        _ba(block="B1", lat=41.0, lon=-87.0),
    ])
    assert groups[0].centroid_lat == pytest.approx(40.5)
    assert groups[0].centroid_lon == pytest.approx(-86.5)


def test_assign_skips_matched_result_missing_coordinates() -> None:
    # A result flagged matched but lacking coordinates must be skipped: the guard
    # is an OR chain; mutated to AND it would let this through.
    gr = _gr(matched=True, block="B1", input_id="nocoord")
    gr.lat = None
    assert assign_blocks([gr]) == []


def test_assign_continue_does_not_break_remaining() -> None:
    # Unmatched FIRST: `continue` keeps the two good ones; `break` would drop them.
    results = [
        _gr(matched=False, input_id="bad"),
        _gr(matched=True, block="A", input_id="a"),
        _gr(matched=True, block="B", input_id="b"),
    ]
    assert len(assign_blocks(results)) == 2


def test_group_fallback_key_uses_or_not_and() -> None:
    # Two assignments with empty block, DIFFERENT tracts, SAME county. With the
    # `block or tract or county` key they group by tract -> 2 groups. Any `or`->`and`
    # in the chain collapses the key to the county -> 1 group.
    groups = group_by_block([
        _ba(block="", tract="T1", county="C1"),
        _ba(block="", tract="T2", county="C1"),
    ])
    assert len(groups) == 2


def test_single_address_concentration_is_one() -> None:
    # total == 1 exercises the `if total > 0` boundary; mutated to `> 1` skips the
    # loop and yields 0.0 instead of full concentration.
    m = compute_spread([_ba(block="B1")])
    assert m.concentration == pytest.approx(1.0)
    assert m.max_block_pct == pytest.approx(1.0)


def test_group_fallback_to_county_uses_or_not_and() -> None:
    # block and tract both empty -> the key falls back to county. The LAST `or`
    # (`county or "unknown"`) mutated to `and` collapses every county-only row to
    # the literal "unknown", merging distinct counties into one group.
    groups = group_by_block([
        _ba(block="", tract="", county="C1"),
        _ba(block="", tract="", county="C2"),
    ])
    assert len(groups) == 2


def test_bbox_ranges_are_zero_when_no_coordinates() -> None:
    # Assignments with no coordinates hit the `else 0.0` range branch; mutated to
    # 1.0/-1.0 it would report a spurious non-zero bbox.
    m = compute_spread([
        _ba(block="B1", lat=None, lon=None),
        _ba(block="B1", lat=None, lon=None),
    ])
    assert m.bbox_lat_range == 0.0
    assert m.bbox_lon_range == 0.0


def test_bbox_range_is_subtraction_not_modulo() -> None:
    # 85 - 40 == 45 but 85 % 40 == 5; lon -10 - -88 == 78 but -10 % -88 == -10.
    m = compute_spread([
        _ba(block="A", lat=85.0, lon=-10.0),
        _ba(block="B", lat=40.0, lon=-88.0),
    ])
    assert m.bbox_lat_range == pytest.approx(45.0)
    assert m.bbox_lon_range == pytest.approx(78.0)
