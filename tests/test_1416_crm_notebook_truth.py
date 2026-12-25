"""Keep the CRM pipeline notebook's deduplication claims true (#1416)."""

from pathlib import Path

import nbformat


NOTEBOOK = Path(__file__).resolve().parents[1] / "notebooks" / "analytics" / "04_crm_pipeline.ipynb"


def _run_dedup_cells() -> dict:
    notebook = nbformat.read(NOTEBOOK, as_version=4)
    cells = {cell.id: cell for cell in notebook.cells}
    namespace = {"display": lambda *args, **kwargs: None}
    for cell_id in ("e80eb60a", "5321b34a"):
        exec(compile(cells[cell_id].source, f"{NOTEBOOK.name}:{cell_id}", "exec"), namespace)
    return namespace


def test_notebook_merges_only_identifier_corroborated_contacts() -> None:
    namespace = _run_dedup_cells()

    assert sorted(namespace["merged"]["normalized_name"].unique()) == ["ada lovelace"]
    assert sorted(namespace["candidates"]["normalized_name"].unique()) == ["grace hopper"]
    grace = namespace["merge_table"].query("normalized_name == 'grace hopper'")
    assert grace["canonical_id"].nunique() == 2
    assert grace["name_candidate_id"].nunique() == 1
    # No email conflict between them, so both are review candidates.
    assert grace["match_confidence"].eq(0.75).all()
    ada = namespace["merge_table"].query("normalized_name == 'ada lovelace'")
    assert ada["match_confidence"].eq(1.0).all()


def test_notebook_markdown_describes_review_gated_name_matches() -> None:
    notebook = nbformat.read(NOTEBOOK, as_version=4)
    section = next(cell.source for cell in notebook.cells if cell.id == "04541929")

    assert "never merged" in section
    assert "name_candidate_id" in section
    assert "from normalized names." not in section


def test_notebook_opportunity_probability_is_on_0_100_scale() -> None:
    # #1859 (SU-4a): CRMOpportunity.probability is a documented 0-100 percentage
    # scale (#1426: "80 means 80%"). The notebook must render it on that scale,
    # never a raw 0-1 fraction (which is what HubSpot sends before the connector
    # multiplies by 100). A fraction would be <= 1.0; the demo values are 45/70/50.
    namespace = _run_dedup_cells()
    probabilities = [
        opp.probability
        for opp in namespace["opportunities"]
        if opp.probability is not None
    ]
    assert probabilities, "expected opportunities carrying a probability"
    assert all(1.0 < p <= 100.0 for p in probabilities), (
        "notebook opportunity probabilities must be on the 0-100 scale, not raw "
        f"0-1 fractions (CRMOpportunity.probability contract, #1426/#1859); got {probabilities}"
    )
