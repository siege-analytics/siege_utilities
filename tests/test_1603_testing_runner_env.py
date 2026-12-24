"""Regression tests for #1603.

Each test pins a behaviour that was broken before the fix and fails on the
pre-fix code:

- ``build_pytest_command`` passed unexpanded globs to a shell-less subprocess
  (pytest exit 4), ran the whole suite in ``smoke`` mode, and let unknown
  modes/modules fall through silently.
- ``run_command`` could deadlock on a full stderr pipe with a log file, and
  raised ``TimeoutExpired`` instead of returning ``False`` without one.
- ``check_java_version`` rejected Java 17 GA (``version "17"``) and Java 21,
  and reported Java 8/11 as compatible regardless of the installed Spark.
"""

from __future__ import annotations

import subprocess
from unittest.mock import MagicMock, patch

import pytest

from siege_utilities.testing.runner import build_pytest_command, run_command
from siege_utilities.testing.environment import (
    _parse_java_major,
    check_java_version,
)


# ----------------------------------------------------------------
# build_pytest_command: modes and module filters
# ----------------------------------------------------------------


class TestModeValidation:
    def test_unknown_mode_raises(self):
        with pytest.raises(ValueError, match="Unknown test mode"):
            build_pytest_command(mode="distributed")  # the old docstring example

    @pytest.mark.parametrize("mode", ["smoke", "fast", "unit", "integration",
                                      "coverage", "all"])
    def test_known_modes_do_not_raise(self, mode):
        assert isinstance(build_pytest_command(mode=mode), list)

    def test_smoke_selects_marker(self):
        cmd = build_pytest_command(mode="smoke")
        # Skip the leading "python -m pytest"; the marker -m comes after.
        pytest_idx = cmd.index("pytest")
        markers = [cmd[i + 1] for i in range(pytest_idx + 1, len(cmd))
                   if cmd[i] == "-m"]
        assert "smoke" in markers


class TestModuleFilters:
    def test_unexpanded_glob_never_reaches_pytest(self):
        for module in ("core", "files", "distributed", "geo"):
            cmd = build_pytest_command(mode="all", module=module)
            assert not any("*" in arg for arg in cmd), module
            assert any(arg.endswith(".py") for arg in cmd), module

    def test_unknown_module_raises(self):
        with pytest.raises(ValueError, match="Unknown test module"):
            build_pytest_command(mode="all", module="does_not_exist")

    def test_module_matching_nothing_raises_loudly(self):
        # A valid module whose pattern matches no files must fail loudly,
        # not silently emit a path that makes pytest exit 4 at run time.
        with patch("siege_utilities.testing.runner.glob.glob", return_value=[]):
            with pytest.raises(ValueError, match="matched no test files"):
                build_pytest_command(mode="all", module="core")


# ----------------------------------------------------------------
# run_command: timeout handling
# ----------------------------------------------------------------


class TestRunCommandTimeout:
    @patch("siege_utilities.testing.runner.subprocess.run")
    def test_no_log_file_timeout_returns_false(self, mock_run):
        mock_run.side_effect = subprocess.TimeoutExpired(cmd=["x"], timeout=600)
        assert run_command(["sleep", "999"], "slow") is False

    @patch("siege_utilities.testing.runner.subprocess.Popen")
    @patch("builtins.open", new_callable=MagicMock)
    def test_log_file_timeout_returns_false(self, mock_file, mock_popen):
        proc = MagicMock()
        # First communicate() (with timeout) raises; after kill(), the second
        # communicate() drains the pipes.
        proc.communicate.side_effect = [
            subprocess.TimeoutExpired(cmd=["x"], timeout=600),
            ("partial out", "partial err"),
        ]
        proc.returncode = -9
        mock_popen.return_value = proc

        assert run_command(["sleep", "999"], "slow", log_file="/tmp/x.log") is False
        proc.kill.assert_called_once()

    @patch("siege_utilities.testing.runner.subprocess.Popen")
    @patch("builtins.open", new_callable=MagicMock)
    def test_log_file_uses_communicate_not_stdout_iteration(self, mock_file, mock_popen):
        # Reading stdout via communicate() (which drains stderr concurrently)
        # is what prevents the full-stderr-pipe deadlock. If the code iterated
        # proc.stdout to EOF first, this stdout-via-communicate value would be
        # ignored and nothing would be written.
        handle = MagicMock()
        mock_file.return_value.__enter__.return_value = handle
        proc = MagicMock()
        proc.communicate.return_value = ("hello\n", "")
        proc.returncode = 0
        mock_popen.return_value = proc

        assert run_command(["echo", "hi"], "echo", log_file="/tmp/x.log") is True
        proc.communicate.assert_called_once()
        handle.write.assert_any_call("hello\n")


# ----------------------------------------------------------------
# check_java_version: numeric major + Spark-aware compatibility
# ----------------------------------------------------------------


class TestJavaMajorParsing:
    @pytest.mark.parametrize("version,expected", [
        ("17", 17),
        ("17.0.2", 17),
        ("21.0.2", 21),
        ("1.8.0_292", 8),
        ("11.0.22", 11),
        ("garbage", None),
        ("", None),
    ])
    def test_parse_major(self, version, expected):
        assert _parse_java_major(version) == expected


def _java_stderr(version: str) -> MagicMock:
    result = MagicMock()
    result.stderr = f'openjdk version "{version}" 2024-01-16\n'
    return result


class TestCheckJavaVersion:
    @patch("siege_utilities.testing.environment._installed_pyspark_major",
           return_value=3)
    @patch("siege_utilities.testing.environment.subprocess.run")
    def test_java17_ga_accepted_on_spark3(self, mock_run, _mock_py):
        mock_run.return_value = _java_stderr("17")  # GA reports bare "17"
        version, ok = check_java_version()
        assert (version, ok) == ("17", True)

    @patch("siege_utilities.testing.environment._installed_pyspark_major",
           return_value=4)
    @patch("siege_utilities.testing.environment.subprocess.run")
    def test_java21_accepted_on_spark4(self, mock_run, _mock_py):
        mock_run.return_value = _java_stderr("21.0.2")
        version, ok = check_java_version()
        assert (version, ok) == ("21.0.2", True)

    @patch("siege_utilities.testing.environment._installed_pyspark_major",
           return_value=4)
    @patch("siege_utilities.testing.environment.subprocess.run")
    def test_java11_rejected_on_spark4(self, mock_run, _mock_py):
        mock_run.return_value = _java_stderr("11.0.22")
        version, ok = check_java_version()
        assert version == "11.0.22"
        assert ok is False

    @patch("siege_utilities.testing.environment._installed_pyspark_major",
           return_value=3)
    @patch("siege_utilities.testing.environment.subprocess.run")
    def test_legacy_java8_accepted_on_spark3(self, mock_run, _mock_py):
        mock_run.return_value = _java_stderr("1.8.0_292")
        version, ok = check_java_version()
        assert (version, ok) == ("1.8.0_292", True)

    @patch("siege_utilities.testing.environment._installed_pyspark_major",
           return_value=None)
    @patch("siege_utilities.testing.environment.subprocess.run")
    def test_default_support_when_pyspark_absent(self, mock_run, _mock_py):
        # With pyspark not importable, only Java 17 (common to 3.x and 4.x) is
        # treated as compatible.
        mock_run.return_value = _java_stderr("17.0.2")
        assert check_java_version()[1] is True
        mock_run.return_value = _java_stderr("11.0.22")
        assert check_java_version()[1] is False
