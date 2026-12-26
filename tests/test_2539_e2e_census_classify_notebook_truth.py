"""Pin the real assertions in the census/education classify E2E notebook (#2539 B3/P4).

Guards against decay into an "it ran" demo: the journey must keep exercising the
real NCESFiles loader (offline via cache), the pure classify_urbanicity decision
tree with its four canonical outcomes, and the address-weighted distribution
asserted against a hand-derived oracle.
"""

from __future__ import annotations

from pathlib import Path

import nbformat
import pytest


NOTEBOOK = (
    Path(__file__).resolve().parents[1]
    / "notebooks/e2e/04_census_classify.ipynb"
)


@pytest.fixture(scope="module")
def code() -> dict[str, str]:
    if not NOTEBOOK.exists():
        pytest.skip(f"{NOTEBOOK} not present")
    nb = nbformat.read(NOTEBOOK, as_version=4)
    nbformat.validate(nb)
    return {cell.id: cell.source for cell in nb.cells if cell.cell_type == "code"}


def test_ingest_uses_real_nces_loader_offline(code: dict[str, str]) -> None:
    src = code["ingest"]
    assert "files.load_ccd_directory(" in src
    # Leading-zero-preserving identifier contract.
    assert 'districts.LEAID.iloc[0] == "0100005"' in src
    assert '"ULOCALE" in districts.columns' in src


def test_classify_decision_tree_outcomes(code: dict[str, str]) -> None:
    src = code["classify"]
    assert "classify_urbanicity(**kwargs)" in src
    for subcat in ("city_large", "suburb_small", "town_fringe", "rural_remote"):
        assert subcat in src
    assert 'numeric == {"city_large": 11, "suburb_small": 23, "town_fringe": 31, "rural_remote": 43}' in src


def test_distribution_asserts_hand_oracle(code: dict[str, str]) -> None:
    src = code["distribution"]
    assert "compute_urbanicity_distribution(address_counts, locales)" in src
    assert "dist.total_classified == 1000" in src
    assert 'dist.dominant_category == "city"' in src
    assert 'dist.category_distribution["city"] == 0.5' in src
    assert 'dist.category_distribution["suburban"] == 0.3' in src
