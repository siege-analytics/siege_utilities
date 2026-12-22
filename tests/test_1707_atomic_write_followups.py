"""#1707: atomic-write follow-ups from the #1509 review.

Covers the residual items: the opt-in orphaned-temp sweeper (item 3) and the
atomic ``export_pyspark_df_to_excel`` (item 1). Item 2 (staging backup
retention) already shipped as ``keep_backup`` (#2059); item 4 is a CHANGELOG
edit.
"""

import os
import time
from pathlib import Path

import pytest

from siege_utilities.files.operations import sweep_orphaned_atomic_temps


def _age(path: Path, seconds: float) -> None:
    old = time.time() - seconds
    os.utime(path, (old, old))


class TestSweepOrphanedAtomicTemps:
    def test_removes_old_atomic_temp(self, tmp_path):
        dead = tmp_path / "atomic_deadbeef.csv"
        dead.write_text("partial")
        _age(dead, 100_000)
        removed = sweep_orphaned_atomic_temps(tmp_path, older_than_seconds=86400)
        assert removed == [dead]
        assert not dead.exists()

    def test_keeps_recent_temp_in_flight(self, tmp_path):
        fresh = tmp_path / "atomic_inflight.csv"
        fresh.write_text("being written")
        removed = sweep_orphaned_atomic_temps(tmp_path, older_than_seconds=86400)
        assert removed == []
        assert fresh.exists()

    def test_leaves_unrelated_files(self, tmp_path):
        keep = tmp_path / "real_output.csv"
        keep.write_text("data")
        _age(keep, 100_000)
        removed = sweep_orphaned_atomic_temps(tmp_path, older_than_seconds=86400)
        assert removed == []
        assert keep.exists()

    def test_dry_run_reports_without_removing(self, tmp_path):
        dead = tmp_path / "atomic_x.csv"
        dead.write_text("partial")
        _age(dead, 100_000)
        removed = sweep_orphaned_atomic_temps(
            tmp_path, older_than_seconds=86400, dry_run=True
        )
        assert removed == [dead]
        assert dead.exists()  # dry run must not unlink

    def test_skips_directories(self, tmp_path):
        d = tmp_path / "atomic_shp_dir"
        d.mkdir()
        _age(d, 100_000)
        removed = sweep_orphaned_atomic_temps(tmp_path, older_than_seconds=86400)
        assert removed == []
        assert d.is_dir()

    def test_custom_prefix(self, tmp_path):
        t = tmp_path / "tmpABCD"
        t.write_text("x")
        _age(t, 100_000)
        removed = sweep_orphaned_atomic_temps(
            tmp_path, prefixes=("atomic_", "tmp"), older_than_seconds=86400
        )
        assert removed == [t]

    def test_missing_directory_returns_empty(self, tmp_path):
        assert sweep_orphaned_atomic_temps(tmp_path / "nope") == []


class TestExportExcelIsAtomic:
    def test_export_uses_atomic_write_path(self, tmp_path, monkeypatch):
        """The Excel export must route through atomic_write_path so an
        interrupted write cannot leave a truncated final file."""
        pytest.importorskip("pandas")
        import pandas as pd
        import siege_utilities.distributed.spark_utils as su

        calls = []
        # atomic_write_path is imported lazily inside the function; patch it on
        # the operations module where the function imports it from.
        import siege_utilities.files.operations as operations
        real_awp = operations.atomic_write_path

        def spy(target, **kwargs):
            calls.append(Path(target))
            return real_awp(target, **kwargs)

        monkeypatch.setattr(operations, "atomic_write_path", spy)

        class FakeSparkDF:
            def toPandas(self):
                return pd.DataFrame({"a": [1, 2], "b": ["x", "y"]})

        out = tmp_path / "out.xlsx"
        su.export_pyspark_df_to_excel(FakeSparkDF(), file_name=str(out))

        assert calls == [out]
        assert out.exists()
        back = pd.read_excel(out)
        assert list(back["a"]) == [1, 2]
