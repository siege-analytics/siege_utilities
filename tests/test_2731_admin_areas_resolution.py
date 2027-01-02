"""Mutation-kill coverage for _admin_areas constants via their consumers (#2731).

``_admin_areas.ADMIN_LEVEL_AVG_AREA_KM2`` drives H3/S2 resolution selection.
No test pinned the resolution each admin level maps to, so a NumberReplacer
mutant that moved an area value across a resolution bucket survived — most
notably ``block_group: 1.0`` mutated to ``2.0`` shifts the H3 resolution 8 -> 7.
These tests pin the admin-level -> resolution contract end to end.

NB: for the large/coarse levels (state/county/zcta/tract) a +/-1 km^2 change does
NOT cross a log-space resolution bucket, so those NumberReplacer mutants are
genuinely equivalent and are documented as such in the triage doc, not here.
"""
from __future__ import annotations

import pytest

from siege_utilities.geo.h3_utils import h3_resolution_for_admin_level
from siege_utilities.geo.s2_utils import s2_level_for_admin_level

# (admin level, expected H3 resolution, expected S2 level) on the shipped
# ADMIN_LEVEL_AVG_AREA_KM2 midpoints.
_EXPECTED = [
    ("state", 2, 4),
    ("county", 4, 7),
    ("zcta", 5, 10),
    ("tract", 7, 12),
    ("block_group", 8, 13),
    ("block", 9, 15),
]


@pytest.mark.parametrize("level,h3_res,s2_res", _EXPECTED)
def test_admin_level_resolution_contract(level: str, h3_res: int, s2_res: int) -> None:
    assert h3_resolution_for_admin_level(level) == h3_res
    assert s2_level_for_admin_level(level) == s2_res


def test_block_group_distinct_from_coarser_and_finer_levels() -> None:
    # Pins the boundary that the surviving block_group mutant (1.0 -> 2.0)
    # crossed: block_group must stay one step finer than tract and one coarser
    # than block.
    assert (
        h3_resolution_for_admin_level("tract")
        < h3_resolution_for_admin_level("block_group")
        < h3_resolution_for_admin_level("block")
    )
