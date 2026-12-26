"""Structural hygiene checks for canonical notebooks.

Enforces the contract each rewritten notebook in ELE-2456 must follow:

- Opens with a ``# Title`` markdown cell
- Has a ``## What this shows`` cell in the first two cells
- Has exactly one ``## Related`` cell, at the end
- Contains no stale ``NB0\\d`` / ``NB1\\d`` / ``NB2\\d`` cross-references
- Has no ``try: import X; HAS_X = True`` guards at cell top level
- Has no ``if HAS_[A-Z_]+:`` guards wrapping main content

Notebooks that have been rewritten against the ELE-2456 template are listed
in :data:`RE_WRITTEN`. Everything else is skipped until its rewrite PR lands
— we don't want to fail CI on notebooks we haven't gotten to yet.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parent.parent
NOTEBOOK_ROOT = REPO_ROOT / "notebooks"


RE_WRITTEN: list[str] = [
    "e2e/01_geo_composition_chain.ipynb",
    "e2e/02_engine_parity_pipeline.ipynb",
    "e2e/03_connector_to_report.ipynb",
    "e2e/04_census_classify.ipynb",
    "e2e/05_survey_to_banner_book.ipynb",
    "e2e/06_redistricting_temporal.ipynb",
    "e2e/07_identifiers_fuzzy_seam.ipynb",
    "e2e/08_political_schema_fixture.ipynb",
    "acceptance/release_seams.ipynb",
    "foundations/01_configuration.ipynb",
    "foundations/02_profiles_branding.ipynb",
    "foundations/entity_identification.ipynb",
    "foundations/file_operations_and_security.ipynb",
    "config/credential_management.ipynb",
    "git/repo_analysis.ipynb",
    "economic/economic_data_irs_bls.ipynb",
    "analytics/03_social_media_analytics.ipynb",
    "analytics/04_crm_pipeline.ipynb",
    "analytics/05_crm_sales_reports.ipynb",
    "spatial/07_natural_language_to_geometry.ipynb",
    "spatial/01_boundaries.ipynb",
    "spatial/02_geocoding.ipynb",
    "spatial/03_choropleth_maps.ipynb",
    "spatial/04_redistricting.ipynb",
    "spatial/05_multi_source_joins.ipynb",
    "spatial/06_geodjango.ipynb",
    "analytics/01_connectors.ipynb",
    "analytics/02_ga_end_to_end.ipynb",
    "analytics/06_forecast_accuracy.ipynb",
    "distributed/01_hdfs_operations.ipynb",
    "trino/01_federation_views.ipynb",
    "engines/01_multi_engine_dataframes.ipynb",
    "engines/02_distributed_spark.ipynb",
    "engines/03_databricks_geo.ipynb",
    "engines/04_statistics_primitives.ipynb",
    "reports/01_charts_and_pdf.ipynb",
    "reports/02_slides_pptx_and_google.ipynb",
    "reports/03_polling_survey_analysis.ipynb",
    "reports/04_survey_full_showcase.ipynb",
    "playground/00_public_api_contracts.ipynb",
    "playground/01_geocoding_data_quality.ipynb",
]


def _load(rel: str):
    path = NOTEBOOK_ROOT / rel
    if not path.exists():
        pytest.skip(f"{rel} not present")
    return json.loads(path.read_text())


def _markdown(cell):
    return "".join(cell.get("source", [])) if cell["cell_type"] == "markdown" else ""


def _code(cell):
    return "".join(cell.get("source", [])) if cell["cell_type"] == "code" else ""


@pytest.mark.parametrize("rel", RE_WRITTEN)
class TestCanonicalHygiene:
    """Per-notebook structural checks."""

    def test_opens_with_title(self, rel):
        nb = _load(rel)
        assert nb["cells"], f"{rel}: notebook is empty"
        first = _markdown(nb["cells"][0]).lstrip()
        assert first.startswith("# "), (
            f"{rel}: first cell must be a markdown `# Title`, got: {first[:60]!r}"
        )

    def test_has_what_this_shows_near_top(self, rel):
        nb = _load(rel)
        head = "\n".join(_markdown(c) for c in nb["cells"][:2])
        assert "## What this shows" in head, (
            f"{rel}: must contain `## What this shows` in one of the first two cells"
        )

    def test_exactly_one_related_at_end(self, rel):
        nb = _load(rel)
        related_positions = [
            i
            for i, c in enumerate(nb["cells"])
            if _markdown(c).lstrip().startswith("## Related")
        ]
        assert len(related_positions) == 1, (
            f"{rel}: expected exactly one `## Related` cell, got {len(related_positions)}"
        )
        n = len(nb["cells"])
        assert related_positions[0] >= n - 2, (
            f"{rel}: `## Related` must be at (or very near) the end; "
            f"found at index {related_positions[0]} of {n}"
        )

    def test_no_stale_nb_refs(self, rel):
        nb = _load(rel)
        pat = re.compile(r"\bNB0\d\b|\bNB1\d\b|\bNB2\d\b")
        offenders = []
        for i, c in enumerate(nb["cells"]):
            if c["cell_type"] != "markdown":
                continue
            if pat.search(_markdown(c)):
                offenders.append(i)
        assert not offenders, (
            f"{rel}: cells {offenders} still contain stale NB## refs"
        )

    def test_no_top_level_try_import_guards(self, rel):
        nb = _load(rel)
        offenders = []
        for i, c in enumerate(nb["cells"]):
            src = _code(c).lstrip()
            if src.startswith("try:") and "import" in src[: src.find("except") or len(src)]:
                offenders.append(i)
        assert not offenders, (
            f"{rel}: cells {offenders} open with `try: import X` guards; "
            "assume extras are installed and let it error loudly if not"
        )

    def test_no_has_x_guards_wrapping_main_content(self, rel):
        """Blocks `if HAS_SOMETHING:` around a notebook's main capability cell."""
        nb = _load(rel)
        pat = re.compile(r"^\s*if\s+HAS_[A-Z_]+\b")
        offenders = []
        for i, c in enumerate(nb["cells"]):
            src = _code(c)
            if not src:
                continue
            first_line = src.lstrip().split("\n", 1)[0]
            if pat.match(first_line):
                offenders.append(i)
        assert not offenders, (
            f"{rel}: cells {offenders} use `if HAS_X:` guards — "
            "inline the capability and let missing extras raise at import"
        )

    def test_no_saved_execution_state(self, rel):
        nb = _load(rel)
        offenders = []
        for i, c in enumerate(nb["cells"]):
            if c["cell_type"] != "code":
                continue
            has_count = c.get("execution_count") is not None
            has_outputs = bool(c.get("outputs"))
            if has_count or has_outputs:
                offenders.append(
                    f"cell {i}: execution_count={c.get('execution_count')!r}, "
                    f"outputs={len(c.get('outputs', []))}"
                )
        assert not offenders, (
            f"{rel}: governed notebooks must be committed source-clean; "
            f"clear execution counts/outputs: {offenders}"
        )

    def test_all_cells_have_ids(self, rel):
        nb = _load(rel)
        pat = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
        offenders = []
        seen = set()
        for i, c in enumerate(nb["cells"]):
            cell_id = c.get("id")
            if not isinstance(cell_id, str) or not cell_id or not pat.match(cell_id):
                offenders.append(f"cell {i}: missing/invalid id {cell_id!r}")
            elif cell_id in seen:
                offenders.append(f"cell {i}: duplicate id {cell_id!r}")
            seen.add(cell_id)
        assert not offenders, (
            f"{rel}: governed notebooks must have stable nbformat cell ids; "
            f"normalize missing/invalid/duplicate ids: {offenders}"
        )
