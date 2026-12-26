"""Regression tests for #1514.

`crosswalk_analytics` read a `weight` column, but the library's own
`get_crosswalk()` emits `area_weight`, so the analytics functions were
incompatible with their intended input: `compute_boundary_stability` /
`build_reallocation_chain` raised `KeyError`, and `compute_allocation_efficiency`
*silently* returned an all-zero `n_relationships=0`.
"""

from unittest.mock import patch

import pandas as pd
import pytest

from siege_utilities.geo.crosswalk.crosswalk_client import CrosswalkClient, get_crosswalk
from siege_utilities.geo.timeseries.crosswalk_analytics import (
    build_reallocation_chain,
    compute_allocation_efficiency,
    compute_boundary_stability,
)

# Raw download shape (before the client computes area_weight from it).
_RAW = pd.DataFrame(
    {
        "source_geoid": ["A", "A", "B"],
        "target_geoid": ["X", "Y", "Y"],
        "source_area": [100.0, 100.0, 50.0],
        "overlap_area": [60.0, 40.0, 50.0],
    }
)


def _real_crosswalk():
    with patch.object(CrosswalkClient, "_download_crosswalk", return_value=_RAW.copy()):
        xw = get_crosswalk(2010, 2020, "tract", force_refresh=True)
    assert "area_weight" in xw.columns  # the real schema this issue is about
    return xw


def test_allocation_efficiency_consumes_real_crosswalk():
    metrics = compute_allocation_efficiency(_real_crosswalk())
    assert metrics.n_relationships == 3  # not the silent 0


def test_boundary_stability_consumes_real_crosswalk():
    result = compute_boundary_stability(_real_crosswalk(), 2010, 2020, "tract")
    assert result.total_source >= 1  # no KeyError on 'weight'


def test_reallocation_chain_consumes_real_crosswalk():
    chain = build_reallocation_chain([(2010, 2020, _real_crosswalk())], "A")
    # `assert chain is not None` (#2538) stayed green on an empty/degenerate
    # chain. Source "A" splits 60/40 into X and Y (area_weight =
    # overlap_area / source_area), so pin the real reallocation outcome.
    assert chain.origin_geoid == "A"
    assert chain.origin_year == 2010
    weights = {link.target_geoid: round(link.weight, 4) for link in chain.links}
    assert weights == {"X": 0.6, "Y": 0.4}
    for link in chain.links:
        assert (link.source_geoid, link.source_year, link.target_year) == (
            "A", 2010, 2020,
        )
    assert sorted(chain.terminal_geoids) == ["X", "Y"]


def test_missing_weight_column_raises_not_silent_zero():
    populated_but_wrong = pd.DataFrame(
        {"source_geoid": ["A"], "target_geoid": ["X"]}
    )
    with pytest.raises(ValueError):
        compute_allocation_efficiency(populated_but_wrong)
