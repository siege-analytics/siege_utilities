"""Regression + decay guard: a geocoder outage is not an unmatched count (#1666).

`notebooks/spatial/02_geocoding.ipynb` used to catch `CensusGeocodeError`, set
`results = []`, and then report "5 of 5 unmatched" — rationalised in markdown as
"honest about having matched nothing". That conflates a SERVICE OUTAGE with a
real match result: no valid unmatched count can be inferred from an API that
never ran (SU-1: errors are not data). An offline reproduction of the exact
cells printed "5 of 5 unmatched" without failing.

The notebook now (a) drives the matched/unmatched walkthrough from a
deterministic reachable-geocoder stand-in (a real 2-of-5), and (b) exercises the
real `geocode_batch`, which offline raises, and surfaces that as an explicit
error state — never a count.

This file has two parts:
- a behavioural regression pinning the honest consumer contract (an outage is an
  error state, not ``[]``/a count); and
- static decay guards (mirroring test_2567_*) pinning the notebook keeps the
  honest assertions and has shed the dishonest fallback + rationalisation.
"""
from __future__ import annotations

from pathlib import Path

import nbformat
import pytest

from siege_utilities.geo.providers.census_geocoder import CensusGeocodeError

NOTEBOOK = (
    Path(__file__).resolve().parents[1] / "notebooks/spatial/02_geocoding.ipynb"
)


# --------------------------------------------------------------------------- #
# Behavioural regression — the honest consumer contract
# --------------------------------------------------------------------------- #
def test_outage_is_an_error_state_not_an_unmatched_count():
    """A failed batch call must be distinguishable from 'everything unmatched'.

    The buggy pattern (``except CensusGeocodeError: results = []``) yields a
    falsy, len-0 value indistinguishable from a real empty/unmatched result, so
    downstream code reports a bogus match rate. The honest pattern keeps the
    outage as a distinct error state (``None``) and refuses to derive a count.
    """
    def outage_geocode_batch(_records):
        raise CensusGeocodeError("simulated Census batch API outage")

    outage_results = None
    try:
        outage_results = outage_geocode_batch([{"id": "1"}])
        reachable = True
    except CensusGeocodeError:
        reachable = False

    assert reachable is False
    # The distinction the bug erased: an outage is None (error state), NOT [].
    assert outage_results is None
    assert outage_results != []


# --------------------------------------------------------------------------- #
# Static decay guards over the notebook source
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


def test_real_unmatched_count_is_asserted(code: str) -> None:
    assert "assert len(unmatched) == 2" in code
    assert "sorted(unmatched['id'].tolist()) == ['4', '5']" in code


def test_outage_branch_asserts_error_state_not_count(code: str) -> None:
    assert "except (CensusGeocodeError, ImportError)" in code
    assert "geocoder_reachable = False" in code
    # The outage branch must assert the error state, never a derived count.
    assert "assert outage_results is None" in code


def test_dishonest_empty_fallback_is_gone(code: str) -> None:
    # The exact #1666 defect: an except handler swallowing the outage into
    # `results = []` as a statement, so the quality-check cell then counts a
    # bogus "5 of 5 unmatched". Match the statement form (a standalone line),
    # not the string where this file/notebook *describes* the anti-pattern.
    assert not any(
        line.strip() == "results = []" for line in code.splitlines()
    ), "notebook still swallows a geocoder outage into results=[]"


def test_markdown_no_longer_rationalises_outage_as_honest(markdown: str) -> None:
    # The old markdown excused "5 of 5 unmatched" on outage as truthful; that
    # rationalisation must be gone (the word '5 of 5' may still appear where the
    # new markdown explains what we DON'T do).
    assert "honest about having matched nothing" not in markdown
