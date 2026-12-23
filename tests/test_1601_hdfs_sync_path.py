"""Regressions for siege#1601 — sync_directory_to_hdfs path + verification.

For a directory sync the code used to pre-create ``<subdir>/<name>/`` and then
``hdfs dfs -put local/<name>`` into it, which nests the source one level deeper
as ``<subdir>/<name>/<name>`` — so the returned path pointed at an empty
directory that ``spark.read`` then saw as missing data. Worse, verification
ran ``-test -e`` against the very directory it had just ``mkdir``'d, so it could
never fail: "✅ Sync complete" was reported unconditionally.
"""

import subprocess
from unittest.mock import patch

import pytest

from siege_utilities.distributed.hdfs_config import HDFSConfig
from siege_utilities.distributed.hdfs_operations import AbstractHDFSOperations


def _ops(tmp_path):
    return AbstractHDFSOperations(HDFSConfig(cache_directory=str(tmp_path / "cache")))


def _put_call(calls):
    """The argv of the single `hdfs dfs -put ...` invocation."""
    puts = [c.args[0] for c in calls if c.args and c.args[0][:3] == ["hdfs", "dfs", "-put"]]
    assert len(puts) == 1, f"expected exactly one -put, got {puts}"
    return puts[0]


class TestDirectorySyncLandsAtIntendedPath:
    def test_put_destination_is_not_nested(self, tmp_path):
        local = tmp_path / "mydir"
        local.mkdir()
        (local / "part-0.csv").write_text("a,b\n1,2\n")
        ops = _ops(tmp_path)

        with patch.object(ops, "check_hdfs_status", return_value=True), patch(
            "siege_utilities.distributed.hdfs_operations.subprocess.run",
            return_value=subprocess.CompletedProcess([], 0),
        ) as run:
            destination, manifest = ops.sync_directory_to_hdfs(str(local))

        # The returned path and the -put destination must be the intended
        # `<base>/inputs/mydir`, NOT the nested `<base>/inputs/mydir/mydir`.
        assert destination == "/data/inputs/mydir"
        put = _put_call(run.call_args_list)
        assert put[-1] == "/data/inputs/mydir"
        assert put[-1] != "/data/inputs/mydir/mydir"
        # We only pre-create the PARENT, never the leaf target itself.
        mkdirs = [c.args[0] for c in run.call_args_list if c.args and c.args[0][:3] == ["hdfs", "dfs", "-mkdir"]]
        assert all(m[-1] == "/data/inputs/" for m in mkdirs)
        assert all(m[-1] != "/data/inputs/mydir/" for m in mkdirs)
        assert manifest == {"mydir": {"path": str(local)}}

    def test_verification_can_go_red(self, tmp_path):
        """A wrong/missing target must make `-test -e` fail (returncode != 0)."""
        local = tmp_path / "mydir"
        local.mkdir()
        (local / "part-0.csv").write_text("a,b\n1,2\n")
        ops = _ops(tmp_path)

        def fake_run(argv, *a, **k):
            # Everything succeeds EXCEPT the post-sync existence probe, which
            # reports the target is absent on HDFS.
            rc = 1 if argv[:3] == ["hdfs", "dfs", "-test"] else 0
            return subprocess.CompletedProcess(argv, rc)

        with patch.object(ops, "check_hdfs_status", return_value=True), patch(
            "siege_utilities.distributed.hdfs_operations.subprocess.run",
            side_effect=fake_run,
        ):
            with pytest.raises(RuntimeError, match="verification failed"):
                ops.sync_directory_to_hdfs(str(local))

    def test_verification_targets_the_returned_path(self, tmp_path):
        local = tmp_path / "mydir"
        local.mkdir()
        (local / "part-0.csv").write_text("x\n")
        ops = _ops(tmp_path)

        with patch.object(ops, "check_hdfs_status", return_value=True), patch(
            "siege_utilities.distributed.hdfs_operations.subprocess.run",
            return_value=subprocess.CompletedProcess([], 0),
        ) as run:
            destination, _ = ops.sync_directory_to_hdfs(str(local))

        tests = [c.args[0] for c in run.call_args_list if c.args and c.args[0][:3] == ["hdfs", "dfs", "-test"]]
        assert tests, "no post-sync verification was performed"
        assert all(t[-1] == destination for t in tests)
