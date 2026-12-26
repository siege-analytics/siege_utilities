"""Pin the real assertions in the connector-to-report E2E notebook (#2539 B2/P3).

Guards against decay into an "it ran" demo: the journey must keep asserting the
connector->DataFrame schema, the stage-rollup totals against a hand-derived
oracle, and that the rendered report artifacts actually carry the computed
figures (not static boilerplate).
"""

from __future__ import annotations

from pathlib import Path

import nbformat
import pytest


NOTEBOOK = (
    Path(__file__).resolve().parents[1]
    / "notebooks/e2e/03_connector_to_report.ipynb"
)


@pytest.fixture(scope="module")
def code() -> dict[str, str]:
    if not NOTEBOOK.exists():
        pytest.skip(f"{NOTEBOOK} not present")
    nb = nbformat.read(NOTEBOOK, as_version=4)
    nbformat.validate(nb)
    return {cell.id: cell.source for cell in nb.cells if cell.cell_type == "code"}


def test_connector_entities_become_dataframe(code: dict[str, str]) -> None:
    src = code["connector-df"]
    assert "CRMOpportunity(" in src
    assert "CRMOpportunity.to_dataframe(opportunities)" in src
    assert "assert len(opps_df) == 3" in src


def test_analysis_asserts_against_hand_oracle(code: dict[str, str]) -> None:
    src = code["analysis"]
    assert "pipeline_adapter(opps_df" in src
    assert 'by_stage.loc["Proposal", "total_value"] == 220000.0' in src
    assert 'int(pipeline["total_value"].sum()) == 440000' in src


def test_report_reflects_the_analysis(code: dict[str, str]) -> None:
    src = code["report"]
    assert "ReportSpec(" in src
    # Author-once -> many: all three formats rendered.
    assert "spec.to_pdf(" in src and "spec.to_html()" in src and 'spec.to_tabular("csv"' in src
    # Artifacts must carry the computed figures, not just be non-empty.
    assert 'b"Proposal" in csv_bytes and b"220000" in csv_bytes' in src
    assert "str(grand_total) in rendered_html" in src
