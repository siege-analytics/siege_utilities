"""Regression coverage for Spark output living outside the driver's disk."""

import errno
import logging
import os
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from siege_utilities.distributed import spark_utils
from tests.hadoop_fs_support import (
    HadoopFileSystem, HadoopPath, HadoopWriter, dataframe,
)


@pytest.mark.parametrize("uri", ["hdfs://namenode", "s3a://bucket", "abfss://container@account", "dbfs://"])
@pytest.mark.parametrize("qualified", [False, True])
def test_promotes_output_on_spark_filesystem(tmp_path, monkeypatch, uri, qualified):
    fs = HadoopFileSystem(uri, tmp_path / "remote")
    # The same scheme-less strings resolve to a different root in Spark.
    staging = str(tmp_path / "driver" / "staging")
    final = str(tmp_path / "driver" / "final")
    if qualified:
        staging, final = uri + staging, uri + final

    # Check for an accidental local "s3a:" tree under tmp_path, not the pytest
    # process's cwd: a leftover directory there from an earlier run must not
    # decide this test's result (#2082).
    monkeypatch.chdir(tmp_path)
    spark_utils.atomic_write_with_staging(dataframe(fs), final, staging)

    assert (fs.local(final) / "part-00000.csv").read_text() == "id,name\n1,Ada\n"
    assert not fs.local(staging).exists()
    assert not (tmp_path / "driver").exists()
    assert not (tmp_path / "s3a:").exists()
    assert len(fs.renames) == 1


def test_file_uri_promotes_to_local_disk(tmp_path, monkeypatch):
    fs = HadoopFileSystem("file://")
    final, staging = tmp_path / "final", tmp_path / "staging"

    monkeypatch.chdir(tmp_path)
    spark_utils.atomic_write_with_staging(dataframe(fs), final.as_uri(), staging.as_uri())

    assert (final / "part-00000.csv").read_text() == "id,name\n1,Ada\n"
    assert not staging.exists()
    # Isolated from the process cwd: no accidental local "file:" tree here.
    assert not (tmp_path / "file:").exists()


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize("failure", ["false", "raise", "partial", "empty", "incomplete", "noop", "interrupt"])
def test_promotion_failure_restores_destination(tmp_path, monkeypatch, existing, failure):
    fs = HadoopFileSystem("hdfs://namenode", tmp_path)
    final, staging = "/output/final", "/staging"
    if existing:
        fs.local(final).mkdir(parents=True)
        (fs.local(final) / "old.csv").write_text("old complete data")
    rename = fs.rename
    files = {"part-00000.csv": "first", "part-00001.csv": "second", "_SUCCESS": ""}

    def fail_promotion(source, destination):
        # The promoted directory is this call's own child of the staging path.
        if not source.getName().startswith("staging_"):
            return rename(source, destination)
        if failure == "partial":
            fs.local(destination).mkdir()
            (fs.local(destination) / "partial.csv").write_text("partial")
        if failure in {"empty", "incomplete"}:
            rename(source, destination)
            (fs.local(destination) / "part-00000.csv").unlink()
            if failure == "empty":
                (fs.local(destination) / "part-00001.csv").unlink()
            return True
        if failure == "noop":
            return True
        if failure == "interrupt":
            raise KeyboardInterrupt()
        if failure == "false":
            return False
        raise OSError("promotion failed")

    monkeypatch.setattr(fs, "rename", fail_promotion)
    expected = KeyboardInterrupt if failure == "interrupt" else OSError
    with pytest.raises(expected):
        spark_utils.atomic_write_with_staging(
            dataframe(fs, HadoopWriter(fs, files)), final, staging,
        )

    if existing:
        assert [p.name for p in fs.local(final).iterdir()] == ["old.csv"]
        assert (fs.local(final) / "old.csv").read_text() == "old complete data"
    else:
        assert not fs.local(final).exists()
    assert not fs.local(staging).exists()
    assert not list(tmp_path.rglob("*_backup_*"))


@pytest.mark.parametrize("files", [{}, {"_SUCCESS": ""}, {"nested/_SUCCESS": ""}])
def test_empty_output_raises_without_touching_destination(tmp_path, monkeypatch, files):
    fs = HadoopFileSystem("hdfs://namenode", tmp_path)
    final = fs.local("/final")
    final.mkdir()
    (final / "old.csv").write_text("old")
    logs = []
    monkeypatch.setattr(spark_utils, "log_info", logs.append)

    with pytest.raises(OSError, match="no data files"):
        spark_utils.atomic_write_with_staging(
            dataframe(fs, HadoopWriter(fs, files)), "/final", "/staging",
        )

    assert (final / "old.csv").read_text() == "old"
    assert fs.renames == []
    assert not fs.local("/staging").exists()
    assert not any("completed successfully" in line for line in logs)


@pytest.mark.parametrize("other_uri", ["s3a://bucket", "hdfs://other-namenode", "file://"])
def test_rejects_different_filesystems_before_writing(tmp_path, other_uri):
    fs = HadoopFileSystem("hdfs://namenode", tmp_path / "hdfs")
    other = HadoopFileSystem(other_uri, tmp_path / "other")
    writer = HadoopWriter(fs)

    with pytest.raises(ValueError, match="same filesystem"):
        spark_utils.atomic_write_with_staging(
            dataframe(fs, writer, other), other_uri + "/final", "/staging",
        )

    assert writer.calls == []
    assert not list(tmp_path.iterdir())


def test_missing_jvm_raises_without_local_fallback(tmp_path):
    with pytest.raises(RuntimeError, match="JVM-backed"):
        spark_utils.atomic_write_with_staging(
            SimpleNamespace(), str(tmp_path / "final"), str(tmp_path / "staging"),
        )
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("final,staging", [
    ("/same", "/same"), ("/final", "/final/staging"),
    ("/", "/staging"),
    ("hdfs://namenode/same", "/same"),
    # Compared fully qualified: a trailing slash or '..' cannot hide it.
    ("/same/", "/same"), ("/same", "hdfs://namenode/same/"),
    ("/other/../same", "/same"), ("hdfs://namenode/x/../final", "/final/staging"),
])
def test_rejects_overlapping_paths_before_cleanup(tmp_path, final, staging):
    fs = HadoopFileSystem("hdfs://namenode", tmp_path)
    fs.local(staging).mkdir(parents=True)
    (fs.local(staging) / "sentinel").write_text("keep")
    writer = HadoopWriter(fs)

    with pytest.raises(ValueError, match="overlap"):
        spark_utils.atomic_write_with_staging(dataframe(fs, writer), final, staging)

    assert (fs.local(staging) / "sentinel").read_text() == "keep"
    assert writer.calls == []


@pytest.mark.parametrize("final,staging", [
    ("s3a://bucket/x/", "s3a://bucket/x"),
    ("s3a://bucket/y/../x", "s3a://bucket/x"),
])
def test_rejects_overlap_spelled_differently_on_an_object_store(tmp_path, final, staging):
    fs = HadoopFileSystem("s3a://bucket", tmp_path)
    writer = HadoopWriter(fs)

    with pytest.raises(ValueError, match="overlap"):
        spark_utils.atomic_write_with_staging(dataframe(fs, writer), final, staging)

    assert writer.calls == []
    assert list(tmp_path.iterdir()) == []


def test_destination_inside_staging_beside_the_child_is_allowed(tmp_path):
    """Only this call's child is promoted and removed, so a destination that
    sits inside the caller's staging directory, beside the child, is safe."""
    fs = HadoopFileSystem("hdfs://namenode", tmp_path)
    fs.local("/staging").mkdir()
    (fs.local("/staging") / "sentinel").write_text("keep")

    spark_utils.atomic_write_with_staging(dataframe(fs), "/staging/final", "/staging")

    assert (fs.local("/staging/final") / "part-00000.csv").read_text() == "id,name\n1,Ada\n"
    assert (fs.local("/staging") / "sentinel").read_text() == "keep"
    assert sorted(p.name for p in fs.local("/staging").iterdir()) == ["final", "sentinel"]


@pytest.mark.parametrize("existing", ["absent", "empty", "nonempty", "file"])
@pytest.mark.parametrize("partition", ["country=us", "_country=us"])
def test_success_publishes_partitions_and_keeps_a_nonempty_backup(tmp_path, existing, partition):
    """As before #1574: a non-empty destination's backup is kept, an empty
    one is replaced without a backup, and a file destination raises and is
    left untouched."""
    fs = HadoopFileSystem("hdfs://namenode", tmp_path)
    final = fs.local("/final")
    if existing in {"empty", "nonempty"}:
        final.mkdir()
    if existing == "nonempty":
        (final / "old").write_text("old")
    if existing == "file":
        final.write_text("old")
    files = {f"{partition}/part-0.parquet": "new", "_SUCCESS": ""}

    if existing == "file":
        with pytest.raises(NotADirectoryError, match="left untouched"):
            spark_utils.atomic_write_with_staging(
                dataframe(fs, HadoopWriter(fs, files)), "/final", "/staging", file_format="parquet",
            )
        assert final.read_text() == "old"
        assert sorted(tmp_path.iterdir()) == [final]
        return

    spark_utils.atomic_write_with_staging(
        dataframe(fs, HadoopWriter(fs, files)), "/final", "/staging", file_format="parquet",
    )

    assert (final / partition / "part-0.parquet").read_text() == "new"
    backups = list(tmp_path.glob("final_backup_*"))
    if existing == "nonempty":
        assert len(backups) == 1 and (backups[0] / "old").read_text() == "old"
    else:
        assert backups == []
    assert sorted(tmp_path.iterdir()) == sorted([final, *backups])


def test_failed_restore_retains_backup_and_reports_location(tmp_path, monkeypatch):
    fs = HadoopFileSystem("hdfs://namenode", tmp_path)
    fs.local("/final").mkdir()
    (fs.local("/final") / "old").write_text("recover me")
    rename = fs.rename

    def fail_after_backup(source, destination):
        if source.getName() == "final":
            return rename(source, destination)
        return False

    monkeypatch.setattr(fs, "rename", fail_after_backup)
    with pytest.raises(RuntimeError, match="backup.*final_backup_"):
        spark_utils.atomic_write_with_staging(dataframe(fs), "/final", "/staging")

    backups = list(tmp_path.glob("final_backup_*"))
    assert len(backups) == 1
    assert (backups[0] / "old").read_text() == "recover me"


@pytest.mark.parametrize("moved", [False, True])
def test_backup_rename_failure_preserves_old_data(tmp_path, monkeypatch, moved):
    fs = HadoopFileSystem("hdfs://namenode", tmp_path)
    fs.local("/final").mkdir()
    (fs.local("/final") / "old").write_text("old")
    rename = fs.rename

    def fail_backup(source, destination):
        if source.getName() == "final":
            if moved:
                rename(source, destination)
            return False
        return rename(source, destination)

    monkeypatch.setattr(fs, "rename", fail_backup)
    with pytest.raises(OSError, match="rename"):
        spark_utils.atomic_write_with_staging(dataframe(fs), "/final", "/staging")

    assert (fs.local("/final") / "old").read_text() == "old"
    assert not fs.local("/staging").exists()


def test_backup_rename_stopped_part_way_names_both_paths(tmp_path, monkeypatch):
    """From the independent triage of #2082: on a store that renames by
    copying and deleting, the move of the old destination to its backup can
    stop after some objects moved. Nothing is deleted, and the error names
    both paths, since the previous data may be split between them."""
    fs = HadoopFileSystem("s3a://bucket", tmp_path)
    fs.local("/out/final").mkdir(parents=True)
    (fs.local("/out/final") / "a.csv").write_text("a")
    (fs.local("/out/final") / "b.csv").write_text("b")
    rename = fs.rename

    def move_one_then_fail(source, destination):
        if source.getName() == "final":
            fs.local(destination).mkdir()
            (fs.local(source) / "a.csv").rename(fs.local(destination) / "a.csv")
            raise OSError("store error while moving b.csv")
        return rename(source, destination)

    monkeypatch.setattr(fs, "rename", move_one_then_fail)
    with pytest.raises(RuntimeError) as caught:
        spark_utils.atomic_write_with_staging(dataframe(fs), "/out/final", "/out/staging")

    [backup] = fs.local("/out").glob("final_backup_*")
    assert str(caught.value).endswith(
        "recovery failed for s3a://bucket/out/final; "
        f"backup retained at s3a://bucket/out/{backup.name}")
    cause = caught.value.__cause__
    assert isinstance(cause, OSError)
    assert str(cause).endswith(
        "may be split between s3a://bucket/out/final and "
        f"s3a://bucket/out/{backup.name}")
    assert sorted(p.name for p in fs.local("/out/final").iterdir()) == ["b.csv"]
    assert sorted(p.name for p in backup.iterdir()) == ["a.csv"]


def test_cleanup_failure_does_not_mask_write_error(tmp_path, monkeypatch):
    fs = HadoopFileSystem("hdfs://namenode", tmp_path)
    writer = HadoopWriter(fs)

    def fail_write(destination):
        fs.mkdirs(HadoopPath(destination))
        raise ValueError("write failed")

    monkeypatch.setattr(writer, "save", fail_write)
    monkeypatch.setattr(fs, "delete", lambda *args: False)
    with pytest.raises(ValueError, match="write failed"):
        spark_utils.atomic_write_with_staging(dataframe(fs, writer), "/final", "/staging")


def test_replaced_nonempty_destination_backup_is_kept(tmp_path, monkeypatch):
    """The previous output is never deleted: its backup stays after success."""
    fs = HadoopFileSystem("hdfs://namenode", tmp_path)
    fs.local("/final").mkdir()
    (fs.local("/final") / "old").write_text("old")
    delete = fs.delete
    deleted = []

    def record(path, recursive):
        deleted.append(path.toString())
        return delete(path, recursive)

    monkeypatch.setattr(fs, "delete", record)
    spark_utils.atomic_write_with_staging(dataframe(fs), "/final", "/staging")

    assert (fs.local("/final") / "part-00000.csv").read_text() == "id,name\n1,Ada\n"
    [backup] = tmp_path.glob("final_backup_*")
    assert (backup / "old").read_text() == "old"
    assert not any("_backup_" in path for path in deleted)


def test_publish_failure_puts_back_a_removed_empty_destination(tmp_path, monkeypatch):
    fs = HadoopFileSystem("hdfs://namenode", tmp_path)
    fs.local("/final").mkdir()
    rename = fs.rename

    def fail_publish(source, destination):
        if source.getName().startswith("staging_"):
            raise OSError("publication failed")
        return rename(source, destination)

    monkeypatch.setattr(fs, "rename", fail_publish)
    with pytest.raises(OSError, match="publication failed"):
        spark_utils.atomic_write_with_staging(dataframe(fs), "/final", "/staging")

    assert fs.local("/final").is_dir() and list(fs.local("/final").iterdir()) == []
    assert not list(tmp_path.glob("final_backup_*"))


@pytest.mark.parametrize("mode", ["overwrite", "append", "ignore", "errorifexists"])
def test_mode_is_honoured_at_the_destination_and_staging_contents_are_kept(tmp_path, mode):
    """#1840's contract on a Hadoop filesystem: the save mode governs the
    destination, and the caller's staging contents are never deleted."""
    fs = HadoopFileSystem("hdfs://namenode", tmp_path)
    for name in ("/final", "/staging"):
        fs.local(name).mkdir()
        (fs.local(name) / "old").write_text("old")
    writer = HadoopWriter(fs)

    if mode == "errorifexists":
        with pytest.raises(FileExistsError, match="already exists"):
            spark_utils.atomic_write_with_staging(dataframe(fs, writer), "/final", "/staging", mode=mode)
    else:
        spark_utils.atomic_write_with_staging(dataframe(fs, writer), "/final", "/staging", mode=mode)

    if mode in ("overwrite", "append"):
        assert not (fs.local("/final") / "old").exists()
        assert (fs.local("/final") / "part-00000.csv").read_text() == "id,name\n1,Ada\n"
        assert ("mode", mode) in writer.calls
    else:
        assert sorted(p.name for p in fs.local("/final").iterdir()) == ["old"]
        assert writer.calls == []
    assert sorted(p.name for p in fs.local("/staging").iterdir()) == ["old"]
    assert (fs.local("/staging") / "old").read_text() == "old"


# --- #1840 ownership on a Hadoop filesystem ----------------------------------


class NeighbourWriter(HadoopWriter):
    """Also drops another writer's file into the staging directory."""

    def save(self, destination):
        super().save(destination)
        other = self.fs.local(destination).parent / "other_writer.txt"
        other.write_text("not ours")


@pytest.mark.parametrize("non_empty_delete", ["raise", "false"])
def test_created_staging_root_with_other_content_is_left_in_place(tmp_path, non_empty_delete):
    """A non-recursive delete refuses a non-empty directory, by raising (as
    PathIsNotEmptyDirectoryException) or by returning False; either way the
    other writer's file stays and the upload still succeeds."""
    fs = HadoopFileSystem("hdfs://namenode", tmp_path, non_empty_delete=non_empty_delete)

    spark_utils.atomic_write_with_staging(dataframe(fs, NeighbourWriter(fs)), "/final", "/staging")

    assert (fs.local("/final") / "part-00000.csv").read_text() == "id,name\n1,Ada\n"
    assert [p.name for p in fs.local("/staging").iterdir()] == ["other_writer.txt"]
    assert (fs.local("/staging") / "other_writer.txt").read_text() == "not ours"


@pytest.mark.parametrize("non_empty_delete", ["raise", "false"])
def test_existing_caller_staging_contents_are_never_deleted(tmp_path, non_empty_delete):
    fs = HadoopFileSystem("hdfs://namenode", tmp_path, non_empty_delete=non_empty_delete)
    fs.local("/staging").mkdir()
    (fs.local("/staging") / "caller_sentinel.txt").write_text("caller data")
    writer = HadoopWriter(fs)

    spark_utils.atomic_write_with_staging(dataframe(fs, writer), "/final", "/staging")

    assert [p.name for p in fs.local("/staging").iterdir()] == ["caller_sentinel.txt"]
    saves = [call[1] for call in writer.calls if call[0] == "save"]
    assert len(saves) == 1 and saves[0].startswith("/staging/staging_")


def test_other_root_removal_errors_propagate_after_success(tmp_path, monkeypatch):
    fs = HadoopFileSystem("hdfs://namenode", tmp_path)
    delete = fs.delete

    def deny_root(path, recursive):
        if not recursive and path.getName() == "staging":
            raise PermissionError("Permission denied: /staging")
        return delete(path, recursive)

    monkeypatch.setattr(fs, "delete", deny_root)
    with pytest.raises(PermissionError, match="Permission denied"):
        spark_utils.atomic_write_with_staging(dataframe(fs), "/final", "/staging")

    assert (fs.local("/final") / "part-00000.csv").read_text() == "id,name\n1,Ada\n"


def test_root_removal_error_does_not_mask_the_primary_failure(tmp_path, monkeypatch):
    fs = HadoopFileSystem("hdfs://namenode", tmp_path)
    writer = HadoopWriter(fs)
    delete = fs.delete

    def deny_root(path, recursive):
        if not recursive and path.getName() == "staging":
            raise PermissionError("Permission denied: /staging")
        return delete(path, recursive)

    def fail_write(destination):
        HadoopWriter.save(writer, destination)
        raise ValueError("write failed")

    monkeypatch.setattr(fs, "delete", deny_root)
    monkeypatch.setattr(writer, "save", fail_write)
    with pytest.raises(ValueError, match="write failed"):
        spark_utils.atomic_write_with_staging(dataframe(fs, writer), "/final", "/staging")


@pytest.mark.e2e
def test_real_spark_created_staging_root_with_other_content_is_left_in_place(
    real_spark_session, tmp_path, monkeypatch
):
    """Real Hadoop LocalFileSystem: the non-recursive delete of a staging
    directory this call created refuses it once another writer's file is
    there, and the upload still succeeds."""
    staging = tmp_path / "fresh_staging"
    final = tmp_path / "final"
    inventory = spark_utils._hadoop_data_files

    def neighbour_arrives(fs, directory):
        (staging / "other_writer.txt").write_text("not ours")
        return inventory(fs, directory)

    monkeypatch.setattr(spark_utils, "_hadoop_data_files", neighbour_arrives)
    df = real_spark_session.createDataFrame([(1, "a"), (2, "b")], ["id", "name"])

    spark_utils.atomic_write_with_staging(df, str(final), str(staging), file_format="parquet")

    assert real_spark_session.read.parquet(str(final)).count() == 2
    assert [p.name for p in staging.iterdir()] == ["other_writer.txt"]


@pytest.mark.e2e
def test_real_spark_overwrite_keeps_a_backup_of_a_nonempty_destination(real_spark_session, tmp_path):
    final = tmp_path / "final"
    real_spark_session.range(3).write.parquet(str(final))
    df = real_spark_session.range(5)

    spark_utils.atomic_write_with_staging(df, str(final), str(tmp_path / "staging"),
                                          file_format="parquet")

    assert real_spark_session.read.parquet(str(final)).count() == 5
    [backup] = tmp_path.glob("final_backup_*")
    assert real_spark_session.read.parquet(str(backup)).count() == 3


@pytest.mark.e2e
def test_real_spark_paths_resolve_with_the_session_configuration(real_spark_session, tmp_path):
    """From the independent triage of #2082: df.write.save resolves paths
    with the session's Hadoop configuration (the context's plus settings made
    on that session), so a default filesystem set only on the session must
    be the one the staged write is published on."""
    name = f"t{uuid.uuid4().hex[:8]}"
    inside, elsewhere = tmp_path / "in", tmp_path / "elsewhere"
    elsewhere.mkdir()
    session = real_spark_session.newSession()
    session.conf.set("fs.defaultFS", f"viewfs://{name}/")
    session.conf.set(f"fs.viewfs.mounttable.{name}.link.{inside}", f"file://{elsewhere}")

    spark_utils.atomic_write_with_staging(session.range(3), f"{inside}/final", f"{inside}/stg")

    assert list((elsewhere / "final").glob("part-*"))
    assert not list((elsewhere / "stg").glob("staging_*"))


# --- local publication is a rename beside the destination (#1509) -------------


def test_local_copy_fallback_never_shows_a_partial_destination(tmp_path):
    """Hadoop's local rename copies file by file when rename(2) fails, as it
    does across mounts. That copy must land in a hidden sibling, so a reader
    of the destination sees the old data, nothing, or the complete output."""
    fs = HadoopFileSystem("file://", rename_between_directories="copy")
    final = tmp_path / "data" / "final"
    final.mkdir(parents=True)
    (final / "old.csv").write_text("old")
    files = {f"part-{index:05d}.csv": f"id\n{index}\n" for index in range(5)}
    files["_SUCCESS"] = ""
    complete = sorted(files)
    fs.watch = final

    spark_utils.atomic_write_with_staging(
        dataframe(fs, HadoopWriter(fs, files)), str(final), str(tmp_path / "scratch" / "stg"),
    )

    assert fs.observations, "the double recorded no reader views"
    for view in fs.observations:
        assert view in (None, ["old.csv"], complete), view
    assert sorted(p.name for p in final.iterdir()) == complete
    assert not list((tmp_path / "data").glob(".final_staging_*"))


def test_local_copy_fallback_leaves_the_old_destination_in_place_while_copying(tmp_path):
    """From the independent review of #1739: the copy into the hidden sibling
    finishes before the old destination is moved aside, so a reader sees the
    old data throughout the copy, then nothing briefly, then the new output.
    Moving the destination first would show it absent while files copy."""
    fs = HadoopFileSystem("file://", rename_between_directories="copy")
    final = tmp_path / "data" / "final"
    final.mkdir(parents=True)
    (final / "old.csv").write_text("old")
    files = {f"part-{index:05d}.csv": f"id\n{index}\n" for index in range(5)}
    files["_SUCCESS"] = ""
    fs.watch = final

    spark_utils.atomic_write_with_staging(
        dataframe(fs, HadoopWriter(fs, files)), str(final), str(tmp_path / "scratch" / "stg"),
    )

    copying = len(files) + 1
    assert fs.observations[:copying] == [["old.csv"]] * copying
    assert fs.observations[copying:] == [None, sorted(files)]


def _restore_modes(path):
    for root, dirs, _files in os.walk(path):
        for name in dirs:
            os.chmod(os.path.join(root, name), 0o755)
    if os.path.isdir(path):
        os.chmod(path, 0o755)


class _UnrenamableAfterSave:
    """Delegates to Spark's writer, then makes the staged directory 0555, so
    rename(2) to another parent fails and Hadoop falls back to copying."""

    def __init__(self, writer, seen):
        self._writer, self._seen = writer, seen

    def mode(self, value):
        return _UnrenamableAfterSave(self._writer.mode(value), self._seen)

    def format(self, value):
        return _UnrenamableAfterSave(self._writer.format(value), self._seen)

    def option(self, key, value):
        return _UnrenamableAfterSave(self._writer.option(key, value), self._seen)

    def save(self, path):
        self._writer.save(path)
        local = path[5:] if path.startswith("file:") else path
        self._seen.append(local)
        os.chmod(local, 0o555)


@pytest.mark.e2e
def test_real_spark_copy_fallback_never_shows_a_partial_destination(real_spark_session, tmp_path):
    """The reviewer's reproducer: with the rename forced onto Hadoop's copy
    path, a reader listing the destination never sees partial output.

    The copy fallback is only reached if the environment actually enforces the
    0o555 restriction that defeats the native rename. Where it does not (e.g.
    a privileged process, or a filesystem that ignores mode bits), this test
    would otherwise pass vacuously or accept an unrelated OSError, so skip it
    there and, when it runs, require that the staged write ran before failing
    (#2082)."""
    parts = 40
    probe = tmp_path / "probe"
    probe.mkdir()
    os.chmod(probe, 0o555)
    try:
        (probe / "child").write_text("x")
        enforces_readonly_dirs = False
    except OSError:
        enforces_readonly_dirs = True
    finally:
        os.chmod(probe, 0o755)
    if not enforces_readonly_dirs:
        pytest.skip("filesystem does not enforce read-only directory permissions here")
    final = tmp_path / "data" / "final"
    final.mkdir(parents=True)
    (final / "old.csv").write_text("old complete data\n")
    staging = tmp_path / "scratch" / "stg"
    real = real_spark_session.range(0, parts * 10, 1, parts).selectExpr("cast(id as int) as id")
    seen = []
    df = SimpleNamespace(write=_UnrenamableAfterSave(real.write, seen), sparkSession=real.sparkSession)
    views = []
    stop = threading.Event()

    def reader():
        while not stop.is_set():
            try:
                names = os.listdir(final)
            except FileNotFoundError:
                views.append("absent")
                continue
            parts_seen = sum(1 for name in names if name.startswith("part-"))
            views.append("old" if "old.csv" in names else
                          "complete" if parts_seen == parts else f"partial:{parts_seen}")

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    try:
        with pytest.raises(OSError):
            spark_utils.atomic_write_with_staging(df, str(final), str(staging))
    finally:
        stop.set()
        thread.join()
        for path in seen:
            _restore_modes(path)
        _restore_modes(str(staging))

    # Prove the failure reached the copy fallback rather than failing earlier:
    # the staged write must have run (and been chmod'd 0o555) so the native
    # rename failed and Hadoop fell back to copying into the hidden sibling.
    assert seen, "the staged write never ran, so the copy fallback was not reached"
    assert views and not [view for view in views if view.startswith("partial")]
    assert sorted(p.name for p in final.iterdir()) == ["old.csv"]
    assert not list((tmp_path / "data").glob(".final_staging_*"))


# --- ownership is decided and removed on the same qualified path (F2) ---------


@pytest.mark.parametrize("pre_existing", [True, False])
def test_relative_staging_path_uses_the_filesystem_working_directory(tmp_path, monkeypatch, pre_existing):
    """Python's cwd and the JVM's can differ; both the ownership decision and
    the removal must use the path Hadoop resolves."""
    jvm_cwd, python_cwd = tmp_path / "jvm", tmp_path / "python"
    jvm_cwd.mkdir()
    python_cwd.mkdir()
    if pre_existing:
        (jvm_cwd / "stg").mkdir()
    monkeypatch.chdir(python_cwd)
    fs = HadoopFileSystem("file://", working_dir=str(jvm_cwd))

    spark_utils.atomic_write_with_staging(dataframe(fs), str(tmp_path / "final"), "stg")

    assert (tmp_path / "final" / "part-00000.csv").exists()
    assert (jvm_cwd / "stg").is_dir() == pre_existing
    assert not (python_cwd / "stg").exists()


@pytest.mark.parametrize("char", ["#", "?"])
def test_file_uri_with_hash_or_question_mark_keeps_caller_staging(tmp_path, char):
    base = tmp_path / f"run{char}1"
    (base / "stg").mkdir(parents=True)
    fs = HadoopFileSystem("file://")

    spark_utils.atomic_write_with_staging(
        dataframe(fs), "file://" + str(tmp_path / "final"), "file://" + str(base / "stg"),
    )

    assert (tmp_path / "final" / "part-00000.csv").exists()
    assert (base / "stg").is_dir() and list((base / "stg").iterdir()) == []
    assert not (tmp_path / "run").exists()


@pytest.mark.e2e
@pytest.mark.parametrize("char", ["#", "?"])
def test_real_spark_file_uri_with_hash_or_question_mark_keeps_caller_staging(
    real_spark_session, tmp_path, char
):
    base = tmp_path / f"run{char}1"
    (base / "stg").mkdir(parents=True)
    df = real_spark_session.range(3)

    spark_utils.atomic_write_with_staging(
        df, "file://" + str(tmp_path / "final"), "file://" + str(base / "stg"), file_format="parquet",
    )

    assert real_spark_session.read.parquet(str(tmp_path / "final")).count() == 3
    assert (base / "stg").is_dir() and list((base / "stg").iterdir()) == []
    assert not (tmp_path / "run").exists()


@pytest.mark.parametrize("char", ["#", "?"])
def test_refusing_mode_reads_a_file_uri_destination_with_hash_or_question_mark(tmp_path, char):
    """The refusing modes' driver-side existence check reads '#' and '?' as
    part of a file: path, as Hadoop does, not as a fragment or query; a
    fragment reading would see the existing 'run' and refuse."""
    (tmp_path / "run").mkdir()
    final = tmp_path / f"run{char}1" / "out"
    fs = HadoopFileSystem("file://")

    spark_utils.atomic_write_with_staging(
        dataframe(fs), "file://" + str(final), "file://" + str(tmp_path / "stg"),
        mode="errorifexists",
    )

    assert (final / "part-00000.csv").exists()
    assert list((tmp_path / "run").iterdir()) == []


@pytest.mark.parametrize("mode", ["error", "errorifexists", "ignore"])
def test_refusing_modes_see_a_dangling_link_reached_through_dotdot(tmp_path, mode):
    """From the independent review of #1739: the first of the three driver
    readings (os.path.lexists on the spelling as given) is the only one that
    sees a dangling link reached through 'link/..'; normpath names another
    path and realpath follows the dangling link."""
    (tmp_path / "elsewhere" / "dir").mkdir(parents=True)
    (tmp_path / "base").mkdir()
    (tmp_path / "base" / "link").symlink_to(tmp_path / "elsewhere" / "dir")
    (tmp_path / "elsewhere" / "x").symlink_to(tmp_path / "nowhere")
    spelled = f"{tmp_path}/base/link/../x"
    assert os.path.lexists(spelled)
    assert not os.path.lexists(os.path.normpath(spelled))
    assert not os.path.lexists(os.path.realpath(spelled))
    fs = HadoopFileSystem("file://")

    if mode == "ignore":
        spark_utils.atomic_write_with_staging(
            dataframe(fs), spelled, str(tmp_path / "stg"), mode=mode)
    else:
        with pytest.raises(FileExistsError):
            spark_utils.atomic_write_with_staging(
                dataframe(fs), spelled, str(tmp_path / "stg"), mode=mode)

    assert not (tmp_path / "base" / "x").exists()
    assert not (tmp_path / "stg").exists()
    assert os.path.islink(tmp_path / "elsewhere" / "x")


# --- destination names Hadoop must not read as a URI ---------------------------


@pytest.mark.e2e
@pytest.mark.parametrize("existing", ["absent", "empty", "nonempty"])
def test_real_spark_destination_name_with_a_colon_is_published(real_spark_session, tmp_path, existing):
    """From the independent review of #1739: Hadoop's Path(parent, child)
    parses the child for a URI scheme, so the hidden sibling and the backup
    are built from strings; a colon in the destination's name must publish."""
    final = tmp_path / "run_2026-01-01T10:00:00"
    if existing != "absent":
        final.mkdir()
    if existing == "nonempty":
        (final / "old.csv").write_text("old")

    spark_utils.atomic_write_with_staging(
        real_spark_session.range(5), str(final), str(tmp_path / "staging"), file_format="parquet")

    assert real_spark_session.read.parquet(str(final)).count() == 5
    backups = list(tmp_path.glob("run_2026-01-01T10:00:00_backup_*"))
    assert len(backups) == (1 if existing == "nonempty" else 0)
    assert not list(tmp_path.glob(".run_*"))


_DESTINATION_NAMES = [
    "run_2026-01-01T10:00:00", "a:b", ":lead", "plain", "hash#tag", "q?mark",
    "pct%20x", "with space", "dt=2026-01-01", "br[a]ce", "café",
]


@pytest.mark.e2e
@pytest.mark.parametrize("existing", ["absent", "empty", "nonempty"])
@pytest.mark.parametrize("name", _DESTINATION_NAMES)
def test_real_spark_destination_names_are_published(real_spark_session, tmp_path, name, existing):
    """From the independent review of #1739: the eleven destination names it
    checked, in each destination state. Files are counted on disk, because
    Spark's reader would read '[a]' and '?' in a path as glob patterns."""
    import pyarrow.parquet as pq

    final = tmp_path / name
    if existing != "absent":
        final.mkdir()
    if existing == "nonempty":
        (final / "old.csv").write_text("old")

    spark_utils.atomic_write_with_staging(
        real_spark_session.range(5), str(final), str(tmp_path / "staging"), file_format="parquet")

    parts = sorted(final.glob("part-*"))
    assert sum(pq.read_metadata(part).num_rows for part in parts) == 5
    siblings = [entry.name for entry in tmp_path.iterdir()]
    backups = [entry for entry in siblings if entry.startswith(f"{name}_backup_")]
    assert len(backups) == (1 if existing == "nonempty" else 0)
    if backups:
        assert (tmp_path / backups[0] / "old.csv").read_text() == "old"
    assert not [entry for entry in siblings if entry.startswith(f".{name}_staging_")]


# --- symbolic-link destinations behave as before #1574 (F3) -------------------


@pytest.mark.parametrize("target", ["empty_dir", "dangling", "file"])
def test_symlink_destination_that_is_not_a_nonempty_directory_raises(tmp_path, target):
    fs = HadoopFileSystem("file://")
    final = tmp_path / "final"
    pointed = tmp_path / "target"
    if target == "empty_dir":
        pointed.mkdir()
    elif target == "file":
        pointed.write_text("a file")
    final.symlink_to(pointed)

    with pytest.raises(NotADirectoryError, match="left untouched"):
        spark_utils.atomic_write_with_staging(dataframe(fs), str(final), str(tmp_path / "staging"))

    assert final.is_symlink() and os.readlink(final) == str(pointed)
    if target == "empty_dir":
        assert pointed.is_dir() and list(pointed.iterdir()) == []
    assert not (tmp_path / "staging").exists()


def test_symlink_to_a_nonempty_directory_is_moved_aside_as_the_backup(tmp_path):
    fs = HadoopFileSystem("file://")
    final = tmp_path / "final"
    pointed = tmp_path / "target"
    pointed.mkdir()
    (pointed / "old.csv").write_text("old")
    final.symlink_to(pointed)

    spark_utils.atomic_write_with_staging(dataframe(fs), str(final), str(tmp_path / "staging"))

    assert not final.is_symlink() and (final / "part-00000.csv").exists()
    [backup] = tmp_path.glob("final_backup_*")
    assert backup.is_symlink() and (backup / "old.csv").read_text() == "old"


def test_publish_failure_restores_an_empty_destination_with_its_mode(tmp_path, monkeypatch):
    fs = HadoopFileSystem("file://")
    final = tmp_path / "final"
    final.mkdir()
    os.chmod(final, 0o700)
    rename = fs.rename

    def fail_publish(source, destination):
        if source.getName().startswith(".final_staging_"):
            raise OSError("publication failed")
        return rename(source, destination)

    monkeypatch.setattr(fs, "rename", fail_publish)
    with pytest.raises(OSError, match="publication failed"):
        spark_utils.atomic_write_with_staging(dataframe(fs), str(final), str(tmp_path / "staging"))

    assert final.is_dir() and list(final.iterdir()) == []
    assert os.stat(final).st_mode & 0o7777 == 0o700


# --- guards the earlier tests left unpinned (F4) ------------------------------


def test_existing_empty_caller_staging_is_kept_on_a_hadoop_filesystem(tmp_path):
    fs = HadoopFileSystem("hdfs://namenode", tmp_path)
    fs.local("/staging").mkdir()

    spark_utils.atomic_write_with_staging(dataframe(fs), "/final", "/staging")

    assert fs.local("/staging").is_dir() and list(fs.local("/staging").iterdir()) == []


def test_staging_path_that_is_a_file_raises_on_a_hadoop_filesystem(tmp_path):
    fs = HadoopFileSystem("hdfs://namenode", tmp_path)
    fs.local("/staging").write_text("not a directory")
    writer = HadoopWriter(fs)

    with pytest.raises(FileExistsError, match="not a directory"):
        spark_utils.atomic_write_with_staging(dataframe(fs, writer), "/final", "/staging")

    assert writer.calls == []
    assert fs.local("/staging").read_text() == "not a directory"


def test_destination_inside_this_calls_child_raises(tmp_path, monkeypatch):
    fs = HadoopFileSystem("hdfs://namenode", tmp_path)
    monkeypatch.setattr(spark_utils.uuid, "uuid4", lambda: SimpleNamespace(hex="fixedchild"))
    writer = HadoopWriter(fs)

    with pytest.raises(ValueError, match="overlap"):
        spark_utils.atomic_write_with_staging(
            dataframe(fs, writer), "/staging/staging_fixedchild/out", "/staging",
        )

    assert writer.calls == []


def test_driver_path_is_ignored_for_a_hadoop_destination(tmp_path):
    """A refusing mode reads the destination's own filesystem; a driver-local
    path with the same spelling does not count on HDFS."""
    fs = HadoopFileSystem("hdfs://namenode", tmp_path / "remote")
    driver_final = tmp_path / "final"
    driver_final.mkdir()

    spark_utils.atomic_write_with_staging(
        dataframe(fs), str(driver_final), str(tmp_path / "staging"), mode="errorifexists",
    )

    assert (fs.local(str(driver_final)) / "part-00000.csv").exists()
    assert list(driver_final.iterdir()) == []


def test_writer_that_creates_nothing_gets_file_not_found(tmp_path):
    fs = HadoopFileSystem("hdfs://namenode", tmp_path)

    class NothingWriter(HadoopWriter):
        def save(self, destination):
            self.calls.append(("save", destination))

    with pytest.raises(FileNotFoundError, match="did not create"):
        spark_utils.atomic_write_with_staging(dataframe(fs, NothingWriter(fs)), "/final", "/staging")

    assert not fs.local("/final").exists()


def test_rename_refuses_an_existing_destination(tmp_path):
    fs = HadoopFileSystem("hdfs://namenode", tmp_path)
    fs.local("/a").mkdir()
    fs.local("/b").mkdir()

    with pytest.raises(FileExistsError, match="already exists"):
        spark_utils._hadoop_rename(fs, HadoopPath("/a"), HadoopPath("/b"))

    assert fs.renames == []


def test_rename_checks_its_postcondition(tmp_path, monkeypatch):
    fs = HadoopFileSystem("hdfs://namenode", tmp_path)
    fs.local("/a").mkdir()
    monkeypatch.setattr(fs, "rename", lambda source, destination: True)

    with pytest.raises(OSError, match="Incomplete rename"):
        spark_utils._hadoop_rename(fs, HadoopPath("/a"), HadoopPath("/b"))


def test_destination_parent_is_created(tmp_path):
    fs = HadoopFileSystem("hdfs://namenode", tmp_path)

    spark_utils.atomic_write_with_staging(dataframe(fs), "/deep/er/final", "/staging")

    assert (fs.local("/deep/er/final") / "part-00000.csv").exists()


def test_not_empty_detection_is_narrow():
    from tests.hadoop_fs_support import PathIsNotEmptyDirectoryException

    class JavaClass:
        def getName(self):
            return "org.apache.hadoop.fs.PathIsNotEmptyDirectoryException"

    class JavaException:
        def getClass(self):
            return JavaClass()

        def getMessage(self):
            return "`/staging is non empty': Directory is not empty"

    class FakePy4JError(Exception):
        java_exception = JavaException()

    assert spark_utils._is_not_empty_directory_error(PathIsNotEmptyDirectoryException("x"))
    assert spark_utils._is_not_empty_directory_error(OSError(66, "Directory not empty"))
    assert spark_utils._is_not_empty_directory_error(FakePy4JError("An error occurred"))
    assert not spark_utils._is_not_empty_directory_error(PermissionError("Permission denied"))
    assert not spark_utils._is_not_empty_directory_error(OSError("Input/output error"))
    # From the triage of #2082: a permission failure whose pathname contains
    # the words 'not empty' must not be read as a benign non-empty refusal,
    # which would turn a post-publication cleanup error into a silent success.
    assert not spark_utils._is_not_empty_directory_error(
        PermissionError("Permission denied: /tmp/not empty/staging"))
    assert not spark_utils._is_not_empty_directory_error(
        PermissionError(13, "Permission denied: /tmp/not empty/staging"))
    # A genuine not-empty refusal is still recognised by errno even when the
    # directory is literally named to look like a permission denial.
    assert spark_utils._is_not_empty_directory_error(
        OSError(errno.ENOTEMPTY, "/srv/permission denied/out"))
    # A JVM access error whose message carries a 'not empty' pathname is a
    # permission failure, not a non-empty refusal.
    class _AccessJavaClass:
        def getName(self):
            return "org.apache.hadoop.security.AccessControlException"

    class _AccessJavaException:
        def getClass(self):
            return _AccessJavaClass()

        def getMessage(self):
            return "Permission denied: `/data/not empty/out'"

    class _AccessPy4JError(Exception):
        java_exception = _AccessJavaException()

    assert not spark_utils._is_not_empty_directory_error(_AccessPy4JError("error"))


def test_unique_staging_directory_never_creates_a_local_tree_for_a_uri(tmp_path, monkeypatch):
    """A URI base_path must not materialise a literal local ``s3a:/`` tree;
    the path string is returned preserving ``scheme://authority`` without a
    driver-side mkdir (sibling-path fix for #1574)."""
    monkeypatch.chdir(tmp_path)
    # A supported S3A URI must RETURN a staging path, not raise: letting a
    # ValueError pass here would hide a regression that rejected it (#2082).
    path = spark_utils.create_unique_staging_directory("s3a://bucket/_staging", "x")
    assert path.startswith("s3a://bucket/_staging/staging_x_")
    assert not (tmp_path / "s3a:").exists()


@pytest.mark.parametrize("base", ["dbfs:/mnt/_staging", "hdfs:/warehouse/_staging", "file:/tmp/_staging"])
def test_unique_staging_directory_authority_less_uri_creates_no_local_tree(tmp_path, monkeypatch, base):
    monkeypatch.chdir(tmp_path)
    scheme = base.split(":", 1)[0]
    path = spark_utils.create_unique_staging_directory(base, "x")
    assert not (tmp_path / f"{scheme}:").exists()
    assert path.startswith(base + "/staging_x_")


@pytest.mark.parametrize("base", ["s3a://", "dbfs:", "hdfs:/", "file:///"])
def test_unique_staging_directory_rejects_uri_without_authority_or_path(tmp_path, monkeypatch, base):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError, match="no authority or non-root path"):
        spark_utils.create_unique_staging_directory(base, "x")
    assert list(tmp_path.iterdir()) == []


def test_unique_staging_directory_rejects_a_uri_held_in_a_path(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError, match="pass the URI as a str"):
        spark_utils.create_unique_staging_directory(Path("s3a://bucket/_staging"), "x")
    assert list(tmp_path.iterdir()) == []


def test_unique_staging_directory_keeps_single_letter_drive_paths_local(monkeypatch):
    # A one-letter "scheme" is a Windows drive, not a URI: it is created locally.
    made = []
    monkeypatch.setattr(spark_utils.Path, "mkdir", lambda self, **kwargs: made.append(str(self)))
    path = spark_utils.create_unique_staging_directory("C:/staging", "x")
    assert made == [path]


# --- #2082 triage: local-FS hardening ----------------------------------------


@pytest.mark.parametrize("populated", [False, True])
def test_remove_dir_if_empty_uses_os_rmdir_on_a_local_path(tmp_path, monkeypatch, populated):
    """From the triage of #2082: on the local filesystem the empty-directory
    removal must use ``os.rmdir``, never Hadoop's non-recursive ``fs.delete``.
    Hadoop's local non-recursive delete lists the directory and, if empty,
    recurses through ``FileUtil.fullyDelete`` -- removing a child another
    writer creates between the two steps. ``os.rmdir`` can never recurse."""
    fs = HadoopFileSystem("file://", root=tmp_path)
    target = tmp_path / "stg"
    target.mkdir()
    if populated:
        (target / "other_writers_file").write_text("keep me")

    def forbidden_delete(path, recursive):
        raise AssertionError("fs.delete must not be used to remove a local directory")

    monkeypatch.setattr(fs, "delete", forbidden_delete)
    removed = spark_utils._hadoop_remove_dir_if_empty(
        fs, HadoopPath("/stg"), local_path=str(target))

    assert removed is (not populated)
    if populated:
        # A child is never recursed into: it and its parent are left in place.
        assert target.is_dir()
        assert (target / "other_writers_file").read_text() == "keep me"
    else:
        assert not target.exists()


def test_refusing_mode_relative_destination_uses_hadoop_working_directory(tmp_path, monkeypatch):
    """From the triage of #2082: a refusing mode's driver-side existence check
    for a relative destination must resolve it against Hadoop's working
    directory (the JVM cwd), not Python's. A stray path under a different
    Python cwd must neither make 'error' refuse nor 'ignore' skip the write."""
    jvm_cwd, python_cwd = tmp_path / "jvm", tmp_path / "python"
    jvm_cwd.mkdir()
    python_cwd.mkdir()
    # A stray 'out' under Python's cwd must be ignored; Hadoop's target is absent.
    (python_cwd / "out").mkdir()
    monkeypatch.chdir(python_cwd)
    fs = HadoopFileSystem("file://", working_dir=str(jvm_cwd))

    spark_utils.atomic_write_with_staging(
        dataframe(fs), "out", "file://" + str(tmp_path / "stg"), mode="error")

    assert (jvm_cwd / "out" / "part-00000.csv").exists()
    assert list((python_cwd / "out").iterdir()) == []


def test_rejects_staging_reached_through_a_local_symlink_into_the_destination(tmp_path):
    """From the triage of #2082: a directory symlink can route the staging
    tree inside the destination without a lexical overlap. Resolving aliases
    must reject it before the backup rename moves the caller's files aside."""
    real = tmp_path / "real"
    real.mkdir()
    (real / "sentinel").write_text("caller data")
    alias = tmp_path / "alias"
    alias.symlink_to(real)  # /alias -> /real
    fs = HadoopFileSystem("file://")

    with pytest.raises(ValueError, match="overlap"):
        spark_utils.atomic_write_with_staging(
            dataframe(fs), "file://" + str(real), "file://" + str(alias / "stg"))

    # Nothing was moved: the caller's data under the aliased path is intact.
    assert (real / "sentinel").read_text() == "caller data"
    assert not list(tmp_path.glob("real_backup_*"))


# --- #2037 follow-ups: mid-job destination race and shared staging root -------


class _ConcurrentDestinationWriter(HadoopWriter):
    """Delegates to the normal staged write, then creates the destination
    itself, simulating a second writer that wins the race during the job."""

    def __init__(self, fs, final_path, marker="concurrent.csv", files=None):
        super().__init__(fs, files)
        self._final_path = final_path
        self._marker = marker

    def save(self, destination):
        super().save(destination)
        dest = self.fs.local(self._final_path)
        dest.mkdir(parents=True, exist_ok=True)
        (dest / self._marker).write_text("concurrent writer\n")


def test_error_mode_rechecks_destination_created_during_the_job(tmp_path):
    """From #2037 item 1: the destination does not exist at the pre-write
    check but a concurrent writer creates it during the Spark job. mode='error'
    must refuse at the re-check before publication, not back up and replace."""
    fs = HadoopFileSystem("hdfs://namenode", tmp_path)
    writer = _ConcurrentDestinationWriter(fs, "/final")

    with pytest.raises(FileExistsError, match="created during the write"):
        spark_utils.atomic_write_with_staging(
            dataframe(fs, writer), "/final", "/staging", mode="error")

    # The concurrent destination is left untouched; nothing was backed up or
    # replaced, and the staged output was discarded.
    assert (fs.local("/final") / "concurrent.csv").read_text() == "concurrent writer\n"
    assert not (fs.local("/final") / "part-00000.csv").exists()
    assert not list(fs.local("/").glob("final_backup_*"))


def test_ignore_mode_discards_output_when_destination_created_during_the_job(tmp_path):
    """From #2037 item 1: for mode='ignore', a destination that appears during
    the job is left untouched and the staged output is discarded (not published)."""
    fs = HadoopFileSystem("hdfs://namenode", tmp_path)
    writer = _ConcurrentDestinationWriter(fs, "/final")

    spark_utils.atomic_write_with_staging(
        dataframe(fs, writer), "/final", "/staging", mode="ignore")

    assert (fs.local("/final") / "concurrent.csv").read_text() == "concurrent writer\n"
    assert not (fs.local("/final") / "part-00000.csv").exists()
    assert not list(fs.local("/").glob("final_backup_*"))


class _ConcurrentChildWriter(HadoopWriter):
    """Delegates to the normal staged write, then creates a sibling child in
    the shared staging root, simulating a second concurrent call's in-progress
    staging child."""

    def save(self, destination):
        super().save(destination)
        sibling = self.fs.local(destination).parent / "staging_concurrent_other"
        sibling.mkdir(parents=True, exist_ok=True)
        (sibling / "part-00000.csv").write_text("other writer\n")


def test_concurrent_fresh_staging_root_is_left_with_a_warning_naming_it(tmp_path, caplog):
    """From #2037 item 2: two calls share one freshly created staging root. The
    #1840 contract removes only the child this call made, and the root only if
    empty; a second call's in-progress child keeps it non-empty, so the root is
    left in place and the cleanup warning NAMES it for the caller to remove."""
    fs = HadoopFileSystem("file://")
    staging = tmp_path / "shared_stg"  # fresh: created by this call
    final = tmp_path / "final"

    caplog.set_level(logging.WARNING, logger="siege_utilities")
    spark_utils.atomic_write_with_staging(
        dataframe(fs, _ConcurrentChildWriter(fs)),
        "file://" + str(final), "file://" + str(staging))

    # Published fine; the root is left in place because the concurrent child
    # remains, and a warning names the root.
    assert (final / "part-00000.csv").exists()
    assert staging.exists()
    assert (staging / "staging_concurrent_other").exists()
    assert any(
        str(staging) in record.getMessage() and "in place" in record.getMessage()
        for record in caplog.records
    ), caplog.text
