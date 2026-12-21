"""Regression tests for #1561 — run_git_command robustness.

Three defects, all observable through run_git_command:

1. The timeout was hard-coded to 30 s, so a legitimately slow network
   operation (push / pull / fetch / clone / rebase) was killed mid-flight.
   The wait must be configurable, and network subcommands must get a
   generous default instead of 30 s.
2. ``subprocess.TimeoutExpired`` escaped raw instead of being wrapped as
   ``GitError`` (check=True) / swallowed to ``""`` (check=False).
3. A missing ``git`` executable (``FileNotFoundError``) / other ``OSError``
   escaped raw too, breaking both the GitError and the check=False contract.
"""
import subprocess

import pytest

from siege_utilities.exceptions import GitError
from siege_utilities.git import _utils


def _patch_run(monkeypatch, raiser):
    def fake_run(*args, **kwargs):
        return raiser(kwargs)
    monkeypatch.setattr(subprocess, "run", fake_run)


# --- defect 2: TimeoutExpired must become GitError / "" ---------------------

def test_timeout_check_true_raises_giterror(monkeypatch):
    def raiser(_kwargs):
        raise subprocess.TimeoutExpired(cmd=["git", "pull"], timeout=30)
    _patch_run(monkeypatch, raiser)
    with pytest.raises(GitError):
        _utils.run_git_command("pull", check=True)


def test_timeout_check_false_returns_empty(monkeypatch):
    def raiser(_kwargs):
        raise subprocess.TimeoutExpired(cmd=["git", "pull"], timeout=30)
    _patch_run(monkeypatch, raiser)
    assert _utils.run_git_command("pull", check=False) == ""


# --- defect 3: missing git / OSError must become GitError / "" --------------

def test_missing_git_check_true_raises_giterror(monkeypatch):
    def raiser(_kwargs):
        raise FileNotFoundError(2, "No such file or directory", "git")
    _patch_run(monkeypatch, raiser)
    with pytest.raises(GitError):
        _utils.run_git_command("status", check=True)


def test_missing_git_check_false_returns_empty(monkeypatch):
    def raiser(_kwargs):
        raise FileNotFoundError(2, "No such file or directory", "git")
    _patch_run(monkeypatch, raiser)
    assert _utils.run_git_command("status", check=False) == ""


# --- defect 1: configurable + network-aware timeout -------------------------

def test_explicit_timeout_is_passed_through(monkeypatch):
    seen = {}

    class R:
        stdout = "ok"

    def fake_run(*args, **kwargs):
        seen["timeout"] = kwargs.get("timeout")
        return R()

    monkeypatch.setattr(subprocess, "run", fake_run)
    _utils.run_git_command("status", timeout=123)
    assert seen["timeout"] == 123


def test_network_op_gets_generous_default_timeout(monkeypatch):
    seen = {}

    class R:
        stdout = "ok"

    def fake_run(*args, **kwargs):
        seen.setdefault("timeouts", {})
        # first positional arg is the command list
        cmd = args[0]
        seen["timeouts"][cmd[1]] = kwargs.get("timeout")
        return R()

    monkeypatch.setattr(subprocess, "run", fake_run)
    _utils.run_git_command("status")
    _utils.run_git_command("push")
    _utils.run_git_command("pull")
    local = seen["timeouts"]["status"]
    for netop in ("push", "pull"):
        assert seen["timeouts"][netop] > local, (
            f"{netop} default timeout {seen['timeouts'][netop]} "
            f"should exceed local default {local}"
        )
