"""#2404 / #2405 — survey LONGITUDINAL delta unit + render selection fixes.

#2404: the LONGITUDINAL Δ column carried a raw-count delta with pct=None while
period columns render as percentages, so the Δ cell was on a different scale.
It now carries the percentage-point delta in View.pct (matching the rendered
unit) and keeps the raw-count delta in View.count.

#2405: CROSS_TAB heatmap switch is on ROW categories, not break columns; the
choropleth aggregates across all break columns instead of using only the first.
"""
import pandas as pd
import pytest

from siege_utilities.survey import render as render_mod
from siege_utilities.survey.crosstab import build_chain
from siege_utilities.survey.models import Chain, View
from siege_utilities.survey.render import _build_map, _select_chart_type
from siege_utilities.reporting.pages.page_models import TableType


# --------------------------------------------------------------------------
# #2404 — LONGITUDINAL delta is on the same (percentage) unit as the periods
# --------------------------------------------------------------------------

def _longitudinal_chain():
    # 2020: D=3, R=1 (D 75% / R 25%);  2022: D=1, R=3 (D 25% / R 75%).
    df = pd.DataFrame({
        "party": ["D", "D", "D", "R", "D", "R", "R", "R"],
        "year":  [2020, 2020, 2020, 2020, 2022, 2022, 2022, 2022],
        "value": [1, 1, 1, 1, 1, 1, 1, 1],
    })
    return build_chain(df, "party", ["year"], metric="value",
                       table_type=TableType.LONGITUDINAL)


def test_delta_cell_matches_rendered_percentage_unit():
    """Rendered Δ cell == last% − first% (same unit as the period columns)."""
    chain = _longitudinal_chain()
    df = chain.to_dataframe()
    first_key, last_key = "2020", "2022"
    for cat in ("D", "R"):
        rendered_delta = df.loc[cat, chain.delta_column]
        rendered_change = df.loc[cat, last_key] - df.loc[cat, first_key]
        assert rendered_delta == pytest.approx(rendered_change)
    # Concretely: D went 75.0 -> 25.0, so the Δ cell is -50.0, not a count.
    assert df.loc["D", chain.delta_column] == pytest.approx(-50.0)


def test_delta_view_keeps_raw_count_delta_in_count():
    """The other side: View.count still holds the raw-count delta."""
    chain = _longitudinal_chain()
    delta_views = {v.metric: v for v in chain.views[chain.delta_column]}
    # D: last count 1 − first count 3 = −2 (count), pct −0.5 (proportion).
    assert delta_views["D"].count == pytest.approx(-2.0)
    assert delta_views["D"].pct == pytest.approx(-0.5)
    assert delta_views["R"].count == pytest.approx(2.0)
    assert delta_views["R"].pct == pytest.approx(0.5)


# --------------------------------------------------------------------------
# #2405(1) — heatmap switch counts ROW categories, not break columns
# --------------------------------------------------------------------------

def test_many_rows_few_columns_selects_heatmap():
    df = pd.DataFrame({
        "cat": [f"c{i}" for i in range(6) for _ in range(2)],
        "g":   ["x", "y"] * 6,
        "value": [1] * 12,
    })
    chain = build_chain(df, "cat", ["g"], metric="value",
                        table_type=TableType.CROSS_TAB)
    assert len({v.metric for vs in chain.views.values() for v in vs}) == 6
    assert len(chain.views) == 2  # only two break columns
    assert _select_chart_type(chain) == "heatmap"


def test_few_rows_many_columns_stays_grouped_bar():
    df = pd.DataFrame({
        "cat": ["c1", "c2"] * 6,
        "g":   [f"g{i}" for i in range(6) for _ in range(2)],
        "value": [1] * 12,
    })
    chain = build_chain(df, "cat", ["g"], metric="value",
                        table_type=TableType.CROSS_TAB)
    assert len({v.metric for vs in chain.views.values() for v in vs}) == 2
    assert len(chain.views) == 6  # six break columns — the old (wrong) trigger
    assert _select_chart_type(chain) == "grouped_bar"


# --------------------------------------------------------------------------
# #2405(2) — choropleth aggregates across ALL break columns
# --------------------------------------------------------------------------

class _RecordingMapGen:
    def __init__(self):
        self.df = None

    def create_choropleth_map(self, df, geo_column, value_column):
        self.df = df.copy()
        return "MAP"


def test_choropleth_aggregates_all_break_columns():
    df = pd.DataFrame({
        "state": ["TX", "TX", "CA", "CA"],
        "g":     ["a", "b", "a", "b"],
        "value": [1, 1, 1, 1],
    })
    chain = build_chain(df, "state", ["g"], metric="value",
                        geo_column="state", table_type=TableType.CROSS_TAB)
    wide = chain.to_dataframe()
    assert wide.shape[1] == 2  # two break columns

    gen = _RecordingMapGen()
    assert _build_map(chain, map_generator=gen) == "MAP"

    got = gen.df.set_index("state")["value"]
    expected = wide.sum(axis=1)
    for geo in wide.index:
        assert got[geo] == pytest.approx(expected[geo])
    # And it is the SUM, not just the first column (50.0).
    assert got["TX"] == pytest.approx(100.0)
