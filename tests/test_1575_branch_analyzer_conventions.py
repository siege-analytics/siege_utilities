"""Regression tests for #1575 — branch_analyzer / git_workflow misreports.

Defects:
  * get_file_stats always returns 0/0 (its parse keyed off lines that contain
    both '|' and 'insertions', which no `git diff --stat` line ever does);
  * get_file_changes drops renames (name-status 'R100\\told\\tnew' matched none
    of the A/M/D branches);
  * analyze_branch_status / get_file_* hard-code 'main', so on a repo whose
    base branch is 'master' the comparison fails, is swallowed to 0/0, and the
    report declares "READY FOR MERGE";
  * categorize_commits uses loose substring matching, so a conventional 'docs:'
    commit whose body contains 'add' is bucketed as a feature;
  * enforce_commit_conventions tests the *type* token for imperative mood, so a
    valid 'docs:' / 'chore:' commit is flagged "use imperative mood" while a
    real 'feat: adds ...' slips through.

Every test builds a throw-away repo under tmp_path.
"""
import subprocess

import pytest

from siege_utilities.git.branch_analyzer import (
    analyze_branch_status,
    get_file_changes,
    get_file_stats,
    categorize_commits,
    generate_branch_report,
)
from siege_utilities.git.git_workflow import enforce_commit_conventions


def _git(cwd, *args):
    subprocess.run(
        ["git", *args], cwd=str(cwd), check=True,
        capture_output=True, text=True, timeout=30,
    )


def _repo_with_base(tmp_path, base="main"):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "symbolic-ref", "HEAD", f"refs/heads/{base}")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")
    (repo / "a.txt").write_text("l1\nl2\nl3\n")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-m", "feat: base")
    _git(repo, "checkout", "-b", "feature/x")
    return repo


# --- get_file_stats real numbers --------------------------------------------

def test_get_file_stats_reports_real_counts(tmp_path):
    repo = _repo_with_base(tmp_path)
    (repo / "b.txt").write_text("one\ntwo\nthree\nfour\n")  # 4 insertions
    _git(repo, "add", "b.txt")
    _git(repo, "commit", "-m", "feat: add b")

    stats = get_file_stats(str(repo))
    assert stats["lines_added"] == 4
    assert stats["lines_deleted"] == 0


def test_get_file_stats_counts_deletions_only(tmp_path):
    repo = _repo_with_base(tmp_path)
    (repo / "a.txt").write_text("l1\n")  # remove 2 lines
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-m", "fix: trim a")

    stats = get_file_stats(str(repo))
    assert stats["lines_deleted"] == 2
    assert stats["lines_added"] == 0


# --- renames captured -------------------------------------------------------

def test_get_file_changes_captures_rename(tmp_path):
    repo = _repo_with_base(tmp_path)
    _git(repo, "mv", "a.txt", "renamed.txt")
    _git(repo, "commit", "-m", "refactor: rename a")

    changes = get_file_changes(str(repo))
    assert "renamed" in changes
    joined = " ".join(changes["renamed"])
    assert "renamed.txt" in joined


# --- base branch is detected (not hard-coded 'main') ------------------------

def test_master_base_detected_not_ready_for_merge(tmp_path):
    repo = _repo_with_base(tmp_path, base="master")
    (repo / "c.txt").write_text("x\n")
    _git(repo, "add", "c.txt")
    _git(repo, "commit", "-m", "feat: ahead commit")

    status = analyze_branch_status(str(repo))
    assert status["ahead"] == "1"
    report = generate_branch_report(repo_path=str(repo))
    assert "**Status**: **READY FOR MERGE**" not in report


# --- categorizer honours the conventional prefix ----------------------------

def test_categorize_docs_commit_with_add_in_body():
    commits = [{"message": "docs: add architecture notes", "hash": "abc", "date": "d"}]
    cats = categorize_commits(commits)
    assert [c["message"] for c in cats["docs"]] == ["docs: add architecture notes"]
    assert cats["features"] == []


# --- convention checker imperative mood targets the description -------------

def test_docs_commit_not_flagged_imperative():
    result = enforce_commit_conventions("docs: write readme")
    assert result["is_conventional"] is True
    assert not any("imperative" in i for i in result["issues"])
    assert result["is_valid"] is True


def test_non_imperative_description_is_flagged():
    result = enforce_commit_conventions("feat: adds new endpoint")
    assert any("imperative" in i for i in result["issues"])
