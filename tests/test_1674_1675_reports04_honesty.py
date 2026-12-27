"""Honesty guards for reports/04 survey showcase (#1674, #1675).

Two defects in `notebooks/reports/04_survey_full_showcase.ipynb`:

- #1674: the longitudinal narrative and the PDF executive summary stated "Dem
  share down ~6pp, Independent up, Republican flat", but the realized three-wave
  sample shows Dem -2.5pp, Independent -2.2pp (also down), Republican +4.7pp.
  The deliverable was also titled "Q1" while covering March-September. The
  narrative is now computed from the realized table, and the labels say
  Mar-Sep.
- #1675: the notebook claimed all seven TableTypes but never built CROSS_TAB
  (cell text rationalised it as "implicit in the banner" — BANNER is a distinct
  enum), and the PDF omitted the banner table. It now builds an explicit
  CROSS_TAB chain, asserts the exercised set equals every TableType, and places
  both the cross-tab and banner tables into the PDF section manifest.

A behavioural red-first check pins the realized deltas (proving the old 6pp/up
story false), and static decay guards (mirroring test_2567_* / test_1666_* /
test_1668_* / test_1670_*) pin the notebook's new assertions.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import nbformat
import pytest

from siege_utilities.survey import Wave, WaveSet, chain_to_argument

NOTEBOOK = (
    Path(__file__).resolve().parents[1]
    / "notebooks/reports/04_survey_full_showcase.ipynb"
)


# --------------------------------------------------------------------------- #
# Behavioural red-first: the realized sample contradicts the old 6pp/up claim
# --------------------------------------------------------------------------- #
def _make_wave(seed, dem_share, econ_focus):
    rng = np.random.default_rng(seed)
    n = 600
    return pd.DataFrame({
        'respondent_id': range(n),
        'county': rng.choice(['Travis', 'Harris', 'Dallas'], size=n),
        'party': rng.choice(['D', 'R', 'I'], size=n,
                            p=[dem_share, 1 - dem_share - 0.12, 0.12]),
    })


def test_realized_party_deltas_contradict_the_old_claim():
    ws = WaveSet(
        name='t',
        waves=[
            Wave(id='Mar', date=date(2026, 3, 1), df=_make_wave(1, 0.50, 0.30)),
            Wave(id='Jun', date=date(2026, 6, 1), df=_make_wave(2, 0.47, 0.34)),
            Wave(id='Sep', date=date(2026, 9, 1), df=_make_wave(3, 0.44, 0.40)),
        ],
        client_id='E',
    )
    chain = ws.compare_chain(row_var='party')
    table = chain_to_argument(chain, headline='_', narrative='_').table
    dc = chain.delta_column

    d, i, r = table.loc['D', dc], table.loc['I', dc], table.loc['R', dc]
    # The computed truth.
    assert round(d, 1) == -2.5 and round(i, 1) == -2.2 and round(r, 1) == 4.7, (d, i, r)
    # The old narrative is false: Dem is not down ~6pp, and Independent is DOWN,
    # not up.
    assert abs(d) < 4.0, d
    assert i < 0, i


# --------------------------------------------------------------------------- #
# Static decay guards over the notebook
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def code() -> str:
    if not NOTEBOOK.exists():
        pytest.skip(f"{NOTEBOOK} not present")
    nb = nbformat.read(NOTEBOOK, as_version=4)
    nbformat.validate(nb)
    return "\n".join(c.source for c in nb.cells if c.cell_type == "code")


@pytest.fixture(scope="module")
def markdown() -> str:
    nb = nbformat.read(NOTEBOOK, as_version=4)
    return "\n".join(c.source for c in nb.cells if c.cell_type == "markdown")


def test_narrative_is_computed_and_deltas_asserted(code: str) -> None:
    assert "party_trend_narrative = (" in code
    assert "realized sample" in code
    assert "round(_table.loc['D', delta_col], 1) == -2.5" in code
    assert "round(_table.loc['R', delta_col], 1) == 4.7" in code


def test_old_six_pp_claim_is_gone(code: str, markdown: str) -> None:
    whole = code + "\n" + markdown
    # The old ACTIVE claims (narrative string + PDF executive summary). The new
    # code may reference "D down 6pp" in a comment explaining what it replaced,
    # so match the exact old phrasings rather than the bare substring.
    assert "drifts down 6pp" not in whole
    assert "down ~6pp over the cycle" not in whole
    assert "Independent share drifts up" not in whole


def test_crosstab_built_and_all_seven_asserted(code: str) -> None:
    assert "TableType.CROSS_TAB" in code
    assert "arg_crosstab.table_type.value == 'cross_tab'" in code
    assert "exercised == {t.value for t in TableType}" in code


def test_pdf_includes_crosstab_and_banner(code: str) -> None:
    assert "'Party ID × county (cross-tab)' in section_titles" in code
    assert "'Party ID banner (county × top issue)' in section_titles" in code


def test_markdown_no_longer_calls_crosstab_implicit_in_banner(markdown: str) -> None:
    assert "implicit in the banner" not in markdown
    # And the deliverable is no longer mislabelled "Q1".
    assert "full Q1 survey deliverable" not in markdown
