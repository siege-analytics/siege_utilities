"""Pin the real assertions in the identifiers fuzzy-seam E2E notebook (#2539 B5/P7)."""

from __future__ import annotations

from pathlib import Path

import nbformat
import pytest


NOTEBOOK = (
    Path(__file__).resolve().parents[1]
    / "notebooks/e2e/07_identifiers_fuzzy_seam.ipynb"
)


@pytest.fixture(scope="module")
def code() -> dict[str, str]:
    if not NOTEBOOK.exists():
        pytest.skip(f"{NOTEBOOK} not present")
    nb = nbformat.read(NOTEBOOK, as_version=4)
    nbformat.validate(nb)
    return {cell.id: cell.source for cell in nb.cells if cell.cell_type == "code"}


def test_canonicalization_collapses_vendors(code: dict[str, str]) -> None:
    src = code["canon"]
    assert "normalize_name_v1(name)" in src
    assert "len(forms) == 1" in src
    assert 'collapsed == ["precinct 1 downtown", "precinct 2 riverside", "precinct 3 hotel district"]' in src


def test_deterministic_identity(code: dict[str, str]) -> None:
    src = code["identity"]
    assert "derive_root(" in src and "derive_sub_namespace(" in src
    assert "uuid5_from_seed(" in src
    assert "len(ids) == 1" in src
    assert "len(set(precinct_ids)) == 3" in src


def test_fuzzy_score_winner_and_negative(code: dict[str, str]) -> None:
    src = code["fuzzy"]
    assert "fuzzy_match_naics(near, candidates=registry" in src
    assert 'near_hits[0][0] == "precinct-1"' in src
    assert "near_hits[0][2] >= 0.5" in src
    # Unrelated string must match nothing above threshold.
    assert 'fuzzy_match_naics(unrelated, candidates=registry, threshold=0.4) == []' in src
