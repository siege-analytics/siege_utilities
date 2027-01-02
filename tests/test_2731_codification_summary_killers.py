"""Mutation-kill coverage for codification_summary headline rounding + top_n default (#2731).

The existing suite pins ``concentration``/``pct_white``/``new_construction_pct``
rounding and exercises ``build_portrait`` only with an explicit ``top_n``. That
left the ``round(..., 3)`` precision on pct_black / pct_hispanic / pct_voting_age
and the ``top_n: int = 10`` default unasserted, so NumberReplacer mutants on
those literals survived. These tests pin the exact contract.
"""
from __future__ import annotations

from siege_utilities.geo.codification import BlockProfile, CodificationResult
from siege_utilities.geo.codification_demographics import DemographicSignature
from siege_utilities.geo.codification_summary import AreaPortrait, build_portrait


def test_demographic_rounding_is_three_places_for_all_percentages() -> None:
    # Values chosen with a 4th decimal that differs under round(,2)/round(,4),
    # so a precision mutated to 2 or 4 produces a different number.
    demo = DemographicSignature(
        total_block_population=5000,
        weighted_blocks=5,
        pct_white=0.55555,
        pct_black=0.22222,
        pct_hispanic=0.15559,
        pct_asian=0.05,
        pct_other=0.05,
        pct_voting_age=0.72349,
        pct_housing_occupied=0.90,
        pct_housing_vacant=0.10,
    )
    m = AreaPortrait(demographics=demo).headline_metrics()
    assert m["pct_black"] == 0.222      # round(.,2)=0.22, round(.,4)=0.2222
    assert m["pct_hispanic"] == 0.156   # round(.,2)=0.16, round(.,4)=0.1556
    assert m["pct_voting_age"] == 0.723  # round(.,2)=0.72, round(.,4)=0.7235


def _cr(n_blocks: int) -> CodificationResult:
    blocks = [
        BlockProfile(
            block_geoid=f"48045300{i:02d}001{i:03d}",
            tract_geoid=f"48045300{i:02d}00",
            county_geoid=f"4804{i}",
            state_geoid="48",
            address_count=(n_blocks - i) * 10,
        )
        for i in range(n_blocks)
    ]
    return CodificationResult(
        total_addresses=sum(b.address_count for b in blocks),
        matched_addresses=sum(b.address_count for b in blocks),
        match_rate=1.0,
        blocks=blocks,
        geocoding_backend="test",
        census_year=2020,
    )


def test_build_portrait_default_top_n_is_ten() -> None:
    # 12 candidate blocks with the DEFAULT top_n; the default literal 10 mutated
    # to 9 or 11 yields a different count.
    p = build_portrait(_cr(12))
    assert len(p.top_blocks) == 10
