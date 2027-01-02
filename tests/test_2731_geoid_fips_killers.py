"""Mutation-kill coverage for geoid_utils FIPS/GEOID construction & parsing (#2731).

These are the correctness-critical seams: a wrong pad length, slice bound, or
component index produces a WRONG GEOID / wrong FIPS component — a silent
data-corruption defect. The existing suite left pad lengths, slice bounds, the
slug component indices, and the per-level branch comparisons unasserted. These
tests pin exact values at every geography level (padding inputs force the zfill
widths; known GEOIDs pin the slice bounds; exact slugs + round trips pin the
slug encode/decode indices).
"""
from __future__ import annotations

import pytest

from siege_utilities.geo.geoid_utils import (
    construct_geoid,
    extract_parent_geoid,
    geoid_to_slug,
    parse_geoid,
    slug_to_geoid,
)


# ---- construct_geoid: padding widths + concatenation order -------------------
@pytest.mark.parametrize("kwargs,expected", [
    (dict(geography="state", state="6"), "06"),
    (dict(geography="county", state="6", county="37"), "06037"),
    (dict(geography="tract", state="6", county="37", tract="101100"), "06037101100"),
    (dict(geography="block_group", state="06", county="037", tract="101100", block_group="1"), "060371011001"),
    (dict(geography="block", state="06", county="037", tract="101100", block="1001"), "060371011001001"),
    (dict(geography="place", state="6", place="64000"), "0664000"),
])
def test_construct_geoid_exact(kwargs, expected) -> None:
    assert construct_geoid(**kwargs) == expected


@pytest.mark.parametrize("kwargs,expected", [
    # Short inputs force the zfill widths on EACH geography branch, so a
    # pad(...,N) reduction on any branch changes the length/value.
    (dict(geography="county", state="6", county="7"), "06" "007"),
    (dict(geography="tract", state="6", county="7", tract="1"), "06" "007" "000001"),
    (dict(geography="block_group", state="6", county="7", tract="1", block_group="2"), "06" "007" "000001" "2"),
    (dict(geography="block", state="6", county="7", tract="1", block="2"), "06" "007" "000001" "0002"),
    (dict(geography="place", state="6", place="8"), "06" "00008"),
])
def test_construct_geoid_component_widths(kwargs, expected) -> None:
    assert construct_geoid(**kwargs) == expected


# ---- parse_geoid: slice bounds ----------------------------------------------
@pytest.mark.parametrize("geoid,level,expected", [
    ("06", "state", {"state": "06"}),
    ("06037", "county", {"state": "06", "county": "037"}),
    ("06037101100", "tract", {"state": "06", "county": "037", "tract": "101100"}),
    ("060371011001", "block_group", {"state": "06", "county": "037", "tract": "101100", "block_group": "1"}),
    ("060371011001001", "block", {"state": "06", "county": "037", "tract": "101100", "block": "1001"}),
    ("0664000", "place", {"state": "06", "place": "64000"}),
])
def test_parse_geoid_exact(geoid, level, expected) -> None:
    assert parse_geoid(geoid, level) == expected


# ---- extract_parent_geoid ---------------------------------------------------
@pytest.mark.parametrize("geoid,child,parent,expected", [
    ("06037101100", "tract", "state", "06"),
    ("06037101100", "tract", "county", "06037"),
    ("060371011001001", "block", "tract", "06037101100"),
    ("060371011001001", "block", "block_group", "060371011001"),
])
def test_extract_parent_geoid_exact(geoid, child, parent, expected) -> None:
    assert extract_parent_geoid(geoid, child, parent) == expected


# ---- geoid_to_slug: exact encoding ------------------------------------------
@pytest.mark.parametrize("geoid,level,expected", [
    ("06", "state", "ca"),
    ("06037", "county", "ca-county-037"),
    ("06037101100", "tract", "ca-037-tract-101100"),
    ("060371011001", "block_group", "ca-037-101100-bg-1"),
    ("060371011001001", "block", "ca-037-101100-block-1001"),
    ("0664000", "place", "ca-place-64000"),
])
def test_geoid_to_slug_exact(geoid, level, expected) -> None:
    assert geoid_to_slug(geoid, level) == expected


# ---- slug_to_geoid: exact decode + round trip -------------------------------
@pytest.mark.parametrize("slug,expected", [
    ("ca", "06"),
    ("ca-county-037", "06037"),
    ("ca-037-tract-101100", "06037101100"),
    ("ca-037-101100-bg-1", "060371011001"),
    ("ca-037-101100-block-1001", "060371011001001"),
    ("ca-place-64000", "0664000"),
])
def test_slug_to_geoid_exact(slug, expected) -> None:
    assert slug_to_geoid(slug) == expected


@pytest.mark.parametrize("geoid,level", [
    ("06", "state"), ("06037", "county"), ("06037101100", "tract"),
    ("060371011001", "block_group"), ("060371011001001", "block"), ("0664000", "place"),
])
def test_slug_geoid_round_trip(geoid, level) -> None:
    assert slug_to_geoid(geoid_to_slug(geoid, level)) == geoid
