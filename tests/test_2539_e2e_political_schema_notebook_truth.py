"""Pin the real assertions in the political schema/readers E2E notebook (#2539 B3/P8).

Guards against decay into an "it ran" demo: the journey must keep asserting the
ordered schema migrations and their DDL tables, that the readers build
parameterized (non-interpolated) SQL against the qualified political tables, the
identifier injection guard, and that the read path passes the fixture frame
through.
"""

from __future__ import annotations

from pathlib import Path

import nbformat
import pytest


NOTEBOOK = (
    Path(__file__).resolve().parents[1]
    / "notebooks/e2e/08_political_schema_fixture.ipynb"
)


@pytest.fixture(scope="module")
def code() -> dict[str, str]:
    if not NOTEBOOK.exists():
        pytest.skip(f"{NOTEBOOK} not present")
    nb = nbformat.read(NOTEBOOK, as_version=4)
    nbformat.validate(nb)
    return {cell.id: cell.source for cell in nb.cells if cell.cell_type == "code"}


def test_schema_migrations_shape(code: dict[str, str]) -> None:
    src = code["schema"]
    assert "schema_migrations_dir()" in src
    assert "V0001__create_political_schema.sql" in src
    assert 'CREATE SCHEMA (IF NOT EXISTS )?political' in src
    for table in ("seats", "office_terms", "redistricting_plans",
                  "plan_district_assignments", "state_election_calendars"):
        assert table in src


def test_readers_build_parameterized_sql(code: dict[str, str]) -> None:
    src = code["readers"]
    assert "readers.seats(engine, office_code=" in src
    assert 'political."seats"' in src
    assert '"office_code = %s AND state_code = %s" in seats_sql' in src
    # Values must never be interpolated into the SQL text.
    assert '"US_SEN" not in seats_sql and "TX" not in seats_sql' in src
    assert 'seats_params == ["US_SEN", "TX"]' in src
    # Temporal reader predicate + injection guard.
    assert "readers.office_terms(terms_engine, current_only=True" in src
    assert "readers._quote_ident(" in src


def test_read_path_passes_fixture_through(code: dict[str, str]) -> None:
    src = code["passthrough"]
    assert "result.equals(seats_fixture)" in src
