"""Regression test for #1617 — MigrationRunner.status() hides orphans.

status()'s docstring promises it surfaces applied migrations that are no
longer on disk (orphans) as drift, but it reported them as plain
MigrationStatus.APPLIED, indistinguishable from a healthy applied migration —
so the drift was invisible.

status() only calls discover_migrations() + applied_migrations(), so the
runner is built via __new__ (no DB / psycopg needed) with both stubbed.
"""
from datetime import datetime
from pathlib import Path

from siege_utilities.schema.migration_runner import (
    MigrationRunner,
    MigrationStatus,
    MigrationFile,
    AppliedMigration,
)


def _runner(on_disk, applied):
    runner = MigrationRunner.__new__(MigrationRunner)
    runner.discover_migrations = lambda: on_disk
    runner.applied_migrations = lambda: applied
    return runner


def _disk(version):
    return MigrationFile(
        version=version, description="d", path=Path(f"V{version}__d.sql"),
        sql_text="SELECT 1;", checksum="c",
    )


def _applied(version):
    return AppliedMigration(
        version=version, description="d", checksum="c",
        applied_at=datetime(2026, 1, 1),
    )


def test_orphan_reported_as_orphaned_not_applied():
    # 0001 applied + on disk (healthy), 0002 applied but deleted from disk
    # (orphan), 0003 on disk but not applied (pending).
    runner = _runner(
        on_disk=[_disk("0001"), _disk("0003")],
        applied=[_applied("0001"), _applied("0002")],
    )
    status = dict(runner.status())
    assert status["0001"] == MigrationStatus.APPLIED
    assert status["0003"] == MigrationStatus.PENDING
    # The orphan must be distinguishable from a healthy applied migration.
    assert status["0002"] == MigrationStatus.ORPHANED
    assert status["0002"] != MigrationStatus.APPLIED


def test_orphaned_enum_value():
    assert MigrationStatus.ORPHANED.value == "orphaned"
