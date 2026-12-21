"""#2059: opt-in removal of the destination backup after verified promotion.

``atomic_write_with_staging`` renames a non-empty destination aside to
``<name>_backup_<uuid>`` and, by default, keeps it. ``keep_backup=False`` removes
that backup only after the new output has been promoted and verified; a failed
promotion still restores it, and a removal failure keeps the published output and
reports the retained backup path. Exercised against the fake Hadoop filesystem
harness, no real Spark.
"""
import logging

import pytest

from siege_utilities.distributed import spark_utils
from tests.hadoop_fs_support import HadoopFileSystem, dataframe

LOGGER = "siege_utilities"


def _seed_existing(fs, final):
    d = fs.local(final)
    d.mkdir(parents=True)
    (d / "old.csv").write_text("old complete data")


def _backups(fs, final):
    local_final = fs.local(final)
    return sorted(local_final.parent.glob(local_final.name + "_backup_*"))


def test_default_keeps_the_backup(tmp_path):
    fs = HadoopFileSystem("hdfs://namenode", tmp_path)
    final, staging = "/output/final", "/staging"
    _seed_existing(fs, final)

    spark_utils.atomic_write_with_staging(dataframe(fs), final, staging)

    backups = _backups(fs, final)
    assert len(backups) == 1
    assert (backups[0] / "old.csv").read_text() == "old complete data"
    assert (fs.local(final) / "part-00000.csv").read_text() == "id,name\n1,Ada\n"


def test_keep_backup_false_removes_backup_after_verified_promotion(tmp_path):
    fs = HadoopFileSystem("hdfs://namenode", tmp_path)
    final, staging = "/output/final", "/staging"
    _seed_existing(fs, final)

    spark_utils.atomic_write_with_staging(dataframe(fs), final, staging, keep_backup=False)

    assert _backups(fs, final) == []
    assert (fs.local(final) / "part-00000.csv").read_text() == "id,name\n1,Ada\n"


def test_keep_backup_false_removal_failure_keeps_output_and_reports(tmp_path, monkeypatch, caplog):
    fs = HadoopFileSystem("hdfs://namenode", tmp_path)
    final, staging = "/output/final", "/staging"
    _seed_existing(fs, final)

    real_delete = fs.delete

    def delete(path, recursive):
        # Fail only the backup removal; a False return becomes an OSError in
        # _hadoop_delete_if_exists, which the success-path cleanup must catch.
        if "_backup_" in path.toString():
            return False
        return real_delete(path, recursive)

    monkeypatch.setattr(fs, "delete", delete)

    caplog.set_level(logging.WARNING, logger=LOGGER)
    # Must not raise: the output is already promoted and verified.
    spark_utils.atomic_write_with_staging(dataframe(fs), final, staging, keep_backup=False)

    # Published output present, backup retained, and the retained path reported.
    assert (fs.local(final) / "part-00000.csv").read_text() == "id,name\n1,Ada\n"
    backups = _backups(fs, final)
    assert len(backups) == 1
    assert (backups[0] / "old.csv").read_text() == "old complete data"
    messages = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert any("could not be removed" in m and backups[0].name in m for m in messages), messages


def test_keep_backup_false_restores_backup_when_promotion_fails(tmp_path, monkeypatch):
    fs = HadoopFileSystem("hdfs://namenode", tmp_path)
    final, staging = "/output/final", "/staging"
    _seed_existing(fs, final)

    real_rename = fs.rename

    def rename(source, destination):
        # Fail the publish of this call's staged child to the destination.
        if source.getName().startswith("staging_"):
            raise OSError("promotion boom")
        return real_rename(source, destination)

    monkeypatch.setattr(fs, "rename", rename)

    with pytest.raises(OSError):
        spark_utils.atomic_write_with_staging(dataframe(fs), final, staging, keep_backup=False)

    # Falsifier (#2059): keep_backup=False must NOT leave the destination missing
    # on a failed promotion — the previous data is restored, not removed.
    assert (fs.local(final) / "old.csv").read_text() == "old complete data"
    assert _backups(fs, final) == []
