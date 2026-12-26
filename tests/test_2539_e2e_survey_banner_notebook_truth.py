"""Pin the real assertions in the survey-to-banner-book E2E notebook (#2539 B4/P5)."""

from __future__ import annotations

from pathlib import Path

import nbformat
import pytest


NOTEBOOK = (
    Path(__file__).resolve().parents[1]
    / "notebooks/e2e/05_survey_to_banner_book.ipynb"
)


@pytest.fixture(scope="module")
def code() -> dict[str, str]:
    if not NOTEBOOK.exists():
        pytest.skip(f"{NOTEBOOK} not present")
    nb = nbformat.read(NOTEBOOK, as_version=4)
    nbformat.validate(nb)
    return {cell.id: cell.source for cell in nb.cells if cell.cell_type == "code"}


def test_weighting_invariant(code: dict[str, str]) -> None:
    src = code["weighting"]
    assert "build_chain(" in src
    assert "weighted_view.base == views[0].base * 10000" in src
    assert "weighted_view.effective_n == views[0].effective_n" in src


def test_longitudinal_order_and_delta(code: dict[str, str]) -> None:
    src = code["longitudinal"]
    assert "waveset.compare_chain(row_var=" in src
    assert 'columns[:3] == ["W1 (Mar)", "W2 (Jun)", "W3 (Sep)"]' in src
    assert 'round(dem["W3 (Sep)"] - dem["W1 (Mar)"], 1) == round(dem[delta_col], 1)' in src
    assert "dem[delta_col] < 0" in src
    assert "except WavesError" in src


def test_banner_pdf_rendered(code: dict[str, str]) -> None:
    src = code["banner"]
    assert "chain_to_argument(" in src
    assert "generator.generate_pdf_report(" in src
    assert "pdf_path.exists() and pdf_path.stat().st_size > 0" in src
