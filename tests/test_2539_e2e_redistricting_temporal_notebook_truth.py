"""Pin the real assertions in the redistricting-temporal E2E notebook (#2539 B4/P6)."""

from __future__ import annotations

from pathlib import Path

import nbformat
import pytest


NOTEBOOK = (
    Path(__file__).resolve().parents[1]
    / "notebooks/e2e/06_redistricting_temporal.ipynb"
)


@pytest.fixture(scope="module")
def code() -> dict[str, str]:
    if not NOTEBOOK.exists():
        pytest.skip(f"{NOTEBOOK} not present")
    nb = nbformat.read(NOTEBOOK, as_version=4)
    nbformat.validate(nb)
    return {cell.id: cell.source for cell in nb.cells if cell.cell_type == "code"}


def test_vintage_mapping(code: dict[str, str]) -> None:
    src = code["vintage"]
    assert "select_vintage_for_cycle(" in src
    assert "cycle_to_vintage[2020] == CensusVintage.CENSUS_2010" in src
    assert "cycle_to_vintage[2022] == CensusVintage.CURRENT" in src


def test_plan_resolution_by_date(code: dict[str, str]) -> None:
    src = code["lifecycle"]
    assert "resolve_plan_at(provider," in src
    assert 'in_2021.plan_id == "tx-2021-leg"' in src
    assert 'in_2022.plan_id == "tx-2022-court"' in src
    assert "before_any is None" in src
    assert "not legislative.was_active_at(date(2022, 9, 15))" in src


def test_pl1944_refold(code: dict[str, str]) -> None:
    src = code["pl-1944"]
    assert "get_pl_data(" in src
    assert 'patch.object(PLFileDownloader, "_archive_once"' in src
    assert 'pl_data["GEOID"].tolist() == ["48453000100", "48201000200"]' in src
    for corrected in ("CHARITER", "AIANHH", "AIHHTLI"):
        assert corrected in src
    assert 'any("#1944" in m for m in deprecation_messages)' in src
