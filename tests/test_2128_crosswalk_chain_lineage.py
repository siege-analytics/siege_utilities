"""Regression tests for #2128.

Chaining ``apply_crosswalk`` manually understates ACS margins of error: the
second call sees the two pieces of a source split by the first call as two
*independent* sources and combines them by root-sum-of-squares, when pieces of
one original estimate are perfectly correlated and must add linearly. For a
tract with MOE 10 split 50/50 and rejoined, the naive chain gives 7.071 instead
of 10.

``apply_crosswalk_chain`` applies the whole chain and recomputes every ACS MOE
column once over the composed lineage (per original source linear, across
original sources RSS). The expected MOEs below are computed by hand from that
rule; one test also proves the result matches ``LongitudinalAligner``'s own
year-driven chain recompute on the same crosswalks.
"""

import math

import pandas as pd
import pytest

from siege_utilities.geo.crosswalk import apply_crosswalk_chain
from siege_utilities.geo.crosswalk.crosswalk_processor import CrosswalkProcessor


def _cw(rows):
    """rows: list of (source_geoid, target_geoid, area_weight)."""
    return pd.DataFrame(rows, columns=["source_geoid", "target_geoid", "area_weight"])


# A -> {X, Y} 50/50, then {X, Y} -> Z (rejoined). One original source (A)
# reaches Z with composed coefficient 0.5*1 + 0.5*1 = 1.0.
_CW_SPLIT = _cw([("A", "X", 0.5), ("A", "Y", 0.5)])
_CW_REJOIN = _cw([("X", "Z", 1.0), ("Y", "Z", 1.0)])


def _source_frame():
    # ACS estimate B01001_001E and its MOE B01001_001M.
    return pd.DataFrame(
        {"GEOID": ["A"], "B01001_001E": [100.0], "B01001_001M": [10.0]}
    )


def test_split_rejoined_keeps_the_moe():
    out = apply_crosswalk_chain(
        _source_frame(), [_CW_SPLIT, _CW_REJOIN], geoid_column="GEOID"
    ).set_index("GEOID")
    # Estimate is conserved; the chain-correct MOE is 10 (one original source,
    # composed coefficient 1.0), NOT sqrt(5**2 + 5**2) = 7.071.
    assert out.loc["Z", "B01001_001E"] == pytest.approx(100.0)
    assert out.loc["Z", "B01001_001M"] == pytest.approx(10.0)


def test_naive_manual_chain_understates_but_chain_fixes_it():
    df = _source_frame()
    # The naive two-step path (what manual apply_crosswalk chaining does):
    step1 = CrosswalkProcessor(_CW_SPLIT, 0, 0, "chain").transform(
        df, geoid_column="GEOID"
    )
    carried = [c for c in step1.columns if c.endswith("_coverage")]
    naive = CrosswalkProcessor(_CW_REJOIN, 0, 0, "chain").transform(
        step1, geoid_column="GEOID", carried_coverage=carried or None
    ).set_index("GEOID")
    # Naive treats X and Y as independent -> sqrt(5^2 + 5^2) = 7.071 (the bug).
    assert naive.loc["Z", "B01001_001M"] == pytest.approx(math.sqrt(2) * 5)

    fixed = apply_crosswalk_chain(df, [_CW_SPLIT, _CW_REJOIN], geoid_column="GEOID").set_index("GEOID")
    assert fixed.loc["Z", "B01001_001M"] == pytest.approx(10.0)
    # The fix strictly raises the understated margin.
    assert fixed.loc["Z", "B01001_001M"] > naive.loc["Z", "B01001_001M"]


def test_unequal_split_rejoined_keeps_the_moe():
    # 0.7/0.3 split rejoined: composed coef 0.7 + 0.3 = 1.0 -> MOE 10 again.
    cw_split = _cw([("A", "X", 0.7), ("A", "Y", 0.3)])
    out = apply_crosswalk_chain(
        _source_frame(), [cw_split, _CW_REJOIN], geoid_column="GEOID"
    ).set_index("GEOID")
    assert out.loc["Z", "B01001_001M"] == pytest.approx(10.0)


def test_distinct_sources_still_combine_by_rss():
    # Two DIFFERENT original sources A, B each MOE 10, both fully into Z with no
    # split: correct combined MOE is sqrt(10^2 + 10^2) (independent sources).
    df = pd.DataFrame(
        {"GEOID": ["A", "B"], "B01001_001E": [100.0, 100.0], "B01001_001M": [10.0, 10.0]}
    )
    cw1 = _cw([("A", "A", 1.0), ("B", "B", 1.0)])
    cw2 = _cw([("A", "Z", 1.0), ("B", "Z", 1.0)])
    out = apply_crosswalk_chain(df, [cw1, cw2], geoid_column="GEOID").set_index("GEOID")
    assert out.loc["Z", "B01001_001M"] == pytest.approx(math.sqrt(2) * 10)


def test_single_crosswalk_is_a_plain_transform():
    df = _source_frame()
    chain = apply_crosswalk_chain(df, [_CW_SPLIT], geoid_column="GEOID").set_index("GEOID")
    direct = CrosswalkProcessor(_CW_SPLIT, 0, 0, "chain").transform(
        df, geoid_column="GEOID"
    ).set_index("GEOID")
    # One step cannot rejoin, so no recompute: identical to a single transform.
    assert chain["B01001_001M"].to_dict() == pytest.approx(direct["B01001_001M"].to_dict())


def test_empty_crosswalks_raises():
    with pytest.raises(ValueError, match="non-empty"):
        apply_crosswalk_chain(_source_frame(), [], geoid_column="GEOID")


def test_parity_with_longitudinal_aligner_recompute(monkeypatch):
    """apply_crosswalk_chain's MOE must equal the aligner's chain recompute.

    The aligner recomputes chain MOE by fetching crosswalks per year pair; feed
    it the same crosswalks (via a patched get_crosswalk) and compare its result
    to apply_crosswalk_chain on the explicit DataFrames.
    """
    from siege_utilities.geo.crosswalk import crosswalk_processor as cp
    from siege_utilities.geo.timeseries.longitudinal_data import LongitudinalAligner

    df = _source_frame()
    chain_years = [(2000, 2010), (2010, 2020)]
    by_pair = {(2000, 2010): _CW_SPLIT, (2010, 2020): _CW_REJOIN}

    def fake_get_crosswalk(source_year, target_year, geography_level=None, state_fips=None, **_):
        return by_pair[(source_year, target_year)].copy()

    monkeypatch.setattr(cp, "get_crosswalk", fake_get_crosswalk)

    # Build the per-step-transformed frame the aligner would recompute over.
    step1 = CrosswalkProcessor(_CW_SPLIT, 0, 0, "chain").transform(df, geoid_column="GEOID")
    carried = [c for c in step1.columns if c.endswith("_coverage")]
    aligned = CrosswalkProcessor(_CW_REJOIN, 0, 0, "chain").transform(
        step1, geoid_column="GEOID", carried_coverage=carried or None
    )
    aligner_out = LongitudinalAligner._recompute_chain_moes(
        df, aligned, chain_years, "tract", None, "GEOID",
    ).set_index("GEOID")

    chain_out = apply_crosswalk_chain(df, [_CW_SPLIT, _CW_REJOIN], geoid_column="GEOID").set_index("GEOID")

    assert chain_out.loc["Z", "B01001_001M"] == pytest.approx(
        aligner_out.loc["Z", "B01001_001M"]
    )
    # And both equal the hand-computed 10.
    assert chain_out.loc["Z", "B01001_001M"] == pytest.approx(10.0)
