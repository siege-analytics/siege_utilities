"""Regression tests for #1568 — get_repository_status / get_file_status
misreport several ordinary git states.

Defects:
  * detached HEAD is never detected (``git branch --show-current`` is empty in
    a detached state, and the old code tested ``"HEAD" in current_branch``);
  * merge-conflict (unmerged) entries and typechanges are counted as nothing,
    so a conflicted or typechanged tree reports ``working_directory_clean``;
  * ``get_file_status`` keys only off the first porcelain column, so an ``MM``
    file never reaches ``unstaged`` and the ``deleted`` bucket is never
    populated at all (deletions were filed under staged/unstaged).

Each test builds a throw-away repo under ``tmp_path``; the Siege Utilities
repo is never touched.
"""
import subprocess

import pytest

from siege_utilities.git.git_status import (
    get_repository_status,
    get_file_status,
)


def _git(cwd, *args, env=None):
    subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
    )


def _init(repo):
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "symbolic-ref", "HEAD", "refs/heads/main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")


# --- detached HEAD ----------------------------------------------------------

def test_detached_head_detected(tmp_path):
    repo = tmp_path / "repo"
    _init(repo)
    (repo / "a.txt").write_text("1\n")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-m", "c1")
    (repo / "a.txt").write_text("2\n")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-m", "c2")
    first = subprocess.run(
        ["git", "rev-parse", "HEAD~1"], cwd=str(repo),
        check=True, capture_output=True, text=True, timeout=30,
    ).stdout.strip()
    _git(repo, "checkout", first)

    status = get_repository_status(str(repo))
    assert status["is_detached"] is True


def test_on_branch_not_detached(tmp_path):
    repo = tmp_path / "repo"
    _init(repo)
    (repo / "a.txt").write_text("1\n")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-m", "c1")

    status = get_repository_status(str(repo))
    assert status["is_detached"] is False


# --- merge conflict is not a clean tree -------------------------------------

def test_merge_conflict_is_not_clean(tmp_path):
    repo = tmp_path / "repo"
    _init(repo)
    (repo / "f.txt").write_text("base\n")
    _git(repo, "add", "f.txt")
    _git(repo, "commit", "-m", "base")
    _git(repo, "checkout", "-b", "feature")
    (repo / "f.txt").write_text("feature\n")
    _git(repo, "add", "f.txt")
    _git(repo, "commit", "-m", "feature change")
    _git(repo, "checkout", "main")
    (repo / "f.txt").write_text("main\n")
    _git(repo, "add", "f.txt")
    _git(repo, "commit", "-m", "main change")
    # Produce a conflict (do not raise — merge exits non-zero on conflict).
    subprocess.run(
        ["git", "merge", "feature"], cwd=str(repo),
        capture_output=True, text=True, timeout=30,
    )

    status = get_repository_status(str(repo))
    assert status["working_directory_clean"] is False
    assert status["conflicted_files"] >= 1
    assert status["total_changes"] >= 1


# --- typechange is a change -------------------------------------------------

def test_typechange_counts_as_change(tmp_path):
    repo = tmp_path / "repo"
    _init(repo)
    target = repo / "target.txt"
    target.write_text("target\n")
    link = repo / "item"
    link.write_text("regular file\n")
    _git(repo, "add", "target.txt", "item")
    _git(repo, "commit", "-m", "init")
    # Replace the regular file with a symlink -> worktree typechange (" T item").
    link.unlink()
    link.symlink_to("target.txt")

    status = get_repository_status(str(repo))
    assert status["total_changes"] >= 1
    assert status["working_directory_clean"] is False


# --- get_file_status: MM reaches both buckets, deletions reach `deleted` ----

def test_file_status_mm_and_deleted(tmp_path):
    repo = tmp_path / "repo"
    _init(repo)
    (repo / "mm.txt").write_text("v1\n")
    (repo / "del.txt").write_text("to be deleted\n")
    _git(repo, "add", "mm.txt", "del.txt")
    _git(repo, "commit", "-m", "init")
    # Stage a modification, then modify again in the worktree -> "MM".
    (repo / "mm.txt").write_text("v2\n")
    _git(repo, "add", "mm.txt")
    (repo / "mm.txt").write_text("v3\n")
    # Stage a deletion -> "D ".
    _git(repo, "rm", "del.txt")

    files = get_file_status(str(repo))
    assert "mm.txt" in files["staged"]
    assert "mm.txt" in files["unstaged"]
    assert "del.txt" in files["deleted"]
    assert "del.txt" not in files["staged"]
