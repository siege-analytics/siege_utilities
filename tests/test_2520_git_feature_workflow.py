"""Real coverage for ``start_feature_workflow`` (#2520).

``siege_utilities.git.git_workflow.start_feature_workflow`` was flagged
uncovered by the symbol-coverage scanner. These tests drive it against a real
local git repo with a ``file://`` bare remote (no network), covering the happy
path (branch created + pushed) and the invalid-feature-name guard.
"""
import subprocess

import pytest

from siege_utilities.git.git_workflow import start_feature_workflow


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True,
                   capture_output=True, text=True)


@pytest.fixture
def repo_with_remote(tmp_path):
    """A working repo on 'main' with one commit and a bare 'origin' remote."""
    bare = tmp_path / "origin.git"
    work = tmp_path / "work"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(bare)],
                   check=True, capture_output=True, text=True)
    subprocess.run(["git", "init", "-b", "main", str(work)],
                   check=True, capture_output=True, text=True)
    _git(work, "config", "user.email", "dev@example.com")
    _git(work, "config", "user.name", "Dev")
    (work / "README.md").write_text("hello\n")
    _git(work, "add", "README.md")
    _git(work, "commit", "-m", "initial")
    _git(work, "remote", "add", "origin", bare.as_uri())
    _git(work, "push", "-u", "origin", "main")
    return work


def test_happy_path_creates_and_pushes_feature_branch(repo_with_remote):
    result = start_feature_workflow(
        "my-feature", base_branch="main", repo_path=str(repo_with_remote),
        auto_push=True,
    )
    assert result["status"] == "success"
    assert result["branch_name"] == "feature/my-feature"
    assert result["base_branch"] == "main"
    assert result["workflow"] == "feature_started"
    # The working repo is actually on the new branch now.
    current = subprocess.run(
        ["git", "branch", "--show-current"], cwd=repo_with_remote,
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    assert current == "feature/my-feature"
    # And the branch was pushed to the bare remote.
    remote_branches = subprocess.run(
        ["git", "ls-remote", "--heads", "origin"], cwd=repo_with_remote,
        check=True, capture_output=True, text=True,
    ).stdout
    assert "refs/heads/feature/my-feature" in remote_branches


def test_invalid_feature_name_raises_before_any_git_op(repo_with_remote):
    # "Bad" -> "feature/Bad" has an uppercase letter, which
    # validate_branch_naming rejects, so the workflow refuses up front.
    with pytest.raises(ValueError, match="Invalid feature name"):
        start_feature_workflow(
            "Bad", base_branch="main", repo_path=str(repo_with_remote),
            auto_push=False,
        )
