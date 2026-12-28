"""
Packaging and PostgreSQL syntax checks for political migrations.
"""

from pathlib import Path

import pytest

from siege_utilities.political import schema_migrations_dir
from siege_utilities.schema.migration_runner import MigrationFile


def test_schema_migrations_dir_returns_existing_path():
    path = schema_migrations_dir()
    assert isinstance(path, Path)
    assert path.exists()
    assert path.is_dir()


def test_schema_migrations_dir_has_expected_files():
    path = schema_migrations_dir()
    files = sorted(path.glob("V*.sql"))
    versions = [MigrationFile.from_path(f).version for f in files]
    # Every migration filename parses and versions are unique.
    assert versions == sorted(set(versions))
    # We shipped at least V0001-V0004 in this series.
    assert "0001" in versions
    assert len(versions) >= 4


def test_all_migration_filenames_parse_and_checksum():
    path = schema_migrations_dir()
    for f in path.glob("V*.sql"):
        m = MigrationFile.from_path(f)
        assert m.version
        assert m.description
        assert m.checksum
        assert m.sql_text


@pytest.mark.parametrize(
    "path",
    sorted(schema_migrations_dir().glob("V*.sql")),
    ids=lambda path: path.name,
)
def test_all_migrations_parse_as_postgresql(path: Path) -> None:
    pglast = pytest.importorskip("pglast")
    assert pglast.parse_sql(path.read_text(encoding="utf-8"))


def test_v0001_creates_political_schema():
    path = schema_migrations_dir() / "V0001__create_political_schema.sql"
    content = path.read_text(encoding="utf-8")
    assert "CREATE SCHEMA IF NOT EXISTS political" in content
    assert "CREATE OR REPLACE FUNCTION political._touch_updated_at" in content


def test_next_term_delete_clears_only_forward_link() -> None:
    path = schema_migrations_dir() / "V0002__create_seats_and_office_terms.sql"
    sql = " ".join(path.read_text(encoding="utf-8").split())
    assert (
        "ADD CONSTRAINT fk_office_terms_next_same_seat "
        "FOREIGN KEY (next_term_id, seat_id) "
        "REFERENCES political.office_terms (id, seat_id) "
        "ON DELETE SET NULL (next_term_id);"
    ) in sql


def test_congressional_terms_allow_same_congress_successors() -> None:
    path = schema_migrations_dir() / "V0002__create_seats_and_office_terms.sql"
    sql = " ".join(path.read_text(encoding="utf-8").split())
    assert (
        "CREATE UNIQUE INDEX uq_congressional_terms_congress_seat "
        "ON political.congressional_terms "
        "(congress_number, seat_id, office_term_id);"
    ) in sql


def test_v0005_aligns_president_singleton_with_django() -> None:
    """#1910: the SQL schema must enforce the same single-PRESIDENT rule as the
    Django ``seat_president_singleton`` constraint (0020_seat_uniqueness).

    V0002's ``uq_seats_natural_key`` keys on
    ``(office_code, COALESCE(state_code, ''), district_label,
    COALESCE(senate_class, -1))``, which admits several PRESIDENT rows that
    differ only by ``district_label`` or ``senate_class``. V0005 closes that
    gap with a matching partial unique index keyed WHERE the office is
    PRESIDENT. Dropping or broadening this index (e.g. removing the WHERE
    clause, or keying on more than ``office_code``) must turn this red."""
    path = schema_migrations_dir() / "V0005__president_singleton_uniqueness.sql"
    assert path.exists(), "V0005 PRESIDENT-singleton alignment migration is missing"
    sql = " ".join(path.read_text(encoding="utf-8").split())
    assert (
        "CREATE UNIQUE INDEX uq_seats_president_singleton "
        "ON political.seats (office_code) "
        "WHERE office_code = 'PRESIDENT';"
    ) in sql


def test_v0005_does_not_touch_senate_class() -> None:
    """The #1910 alignment is PRESIDENT-only; the senate_class SEMANTICS are
    held for a separate decision. V0005 must not add or alter any senate_class
    constraint."""
    path = schema_migrations_dir() / "V0005__president_singleton_uniqueness.sql"
    sql = path.read_text(encoding="utf-8")
    # A comment may mention senate_class for context, but no DDL statement may
    # reference it. Strip comment lines, then assert senate_class is absent.
    ddl = "\n".join(
        line for line in sql.splitlines() if not line.lstrip().startswith("--")
    )
    assert "senate_class" not in ddl, (
        "V0005 must not touch senate_class DDL (held for Dheeraj, #1910)"
    )


def test_v0006_ties_senate_class_to_us_senate() -> None:
    """#1910 (held half): the SQL schema must enforce the same senate_class
    rule as the Django ``seat_senate_class_matches_office`` constraint
    (0024_seat_senate_class_matches_office) — every US_SENATE seat carries a
    class in 1..3 and no other office carries a class at all.

    V0002 only bounded ``senate_class`` to ``IS NULL OR IN (1, 2, 3)`` without
    tying it to the office. Dropping or broadening this CHECK (removing either
    branch, or relaxing the office test) must turn this red."""
    path = schema_migrations_dir() / "V0006__seat_senate_class_matches_office.sql"
    assert path.exists(), "V0006 senate_class/office alignment migration is missing"
    sql = " ".join(path.read_text(encoding="utf-8").split())
    assert (
        "ALTER TABLE political.seats "
        "ADD CONSTRAINT seat_senate_class_matches_office "
        "CHECK ( "
        "(office_code = 'US_SENATE' AND senate_class IS NOT NULL "
        "AND senate_class IN (1, 2, 3)) "
        "OR (office_code <> 'US_SENATE' AND senate_class IS NULL) );"
    ) in sql
