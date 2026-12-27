"""git_workflow writes only to repo_path and only what it means to (#1554).

Every repository here is a temporary one under ``tmp_path``: a bare ``origin``,
a ``work`` clone that the helpers operate on, and an ``other`` repository that
is the process cwd. Git configuration is isolated from the user's global and
system settings. No network is used.
"""

import ast
import os
import stat
import subprocess
import tomllib
from pathlib import Path

import pytest

from siege_utilities.git import git_workflow
from siege_utilities.git.git_workflow import (
    _set_pyproject_version,
    _update_version_files,
    complete_feature_workflow,
    release_workflow,
)

PYPROJECT = """\
[project]
name = "demo"
version = "1.0.0"  # bumped by release_workflow
requires-python = ">=3.11"

[tool.mypy]
python_version = "3.11"

[tool.ruff]
target-version = "py311"

[tool.example]
version = "keep-me"
"""


def test_pyproject_version_rewrite_skips_bad_speculative_candidate_and_nan():
    source = '''[tool.other]
version = "say \\"hi\\""
measure = nan

[project]
name = "demo"
version = "1.0.0"
'''

    updated = _set_pyproject_version(source, "1.2.0")

    assert 'version = "1.2.0"' in updated
    assert 'version = "say \\"hi\\""' in updated
    assert "measure = nan" in updated
    assert tomllib.loads(updated)["project"]["version"] == "1.2.0"


def _git(cwd, *args):
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True, timeout=30,
    ).stdout.strip()


@pytest.fixture
def isolated_git(tmp_path, monkeypatch):
    """A git environment that ignores the user's configuration.

    Inherited GIT_* variables are removed first: git exports GIT_DIR,
    GIT_INDEX_FILE and others to hooks and to commands it runs, and they
    would point these tests at the developer's own repository.
    """
    for name in list(os.environ):
        if name.startswith("GIT_"):
            monkeypatch.delenv(name)
    config = tmp_path / "gitconfig"
    config.write_text("")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "Test Author")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "test@example.invalid")
    return tmp_path


@pytest.fixture
def warnings(monkeypatch):
    """The messages git_workflow logs as warnings."""
    messages = []
    monkeypatch.setattr(git_workflow, "log_warning", messages.append)
    return messages


@pytest.fixture
def work_repo(isolated_git):
    """A clone of a bare origin with one pushed commit on main."""
    origin = isolated_git / "origin.git"
    _git(isolated_git, "init", "--bare", "-b", "main", str(origin))
    work = isolated_git / "work"
    _git(isolated_git, "init", "-b", "main", str(work))
    _git(work, "remote", "add", "origin", str(origin))
    (work / "README.md").write_text("demo\n")
    _git(work, "add", "README.md")
    _git(work, "commit", "-m", "initial")
    _git(work, "push", "-u", "origin", "main")
    return work


@pytest.fixture
def other_repo(isolated_git, monkeypatch):
    """A different repository with a staged change, used as the process cwd."""
    other = isolated_git / "other"
    _git(isolated_git, "init", "-b", "main", str(other))
    (other / "base.txt").write_text("base\n")
    _git(other, "add", "base.txt")
    _git(other, "commit", "-m", "other initial")
    (other / "unrelated.txt").write_text("must not be committed\n")
    _git(other, "add", "unrelated.txt")
    monkeypatch.chdir(other)
    return other


# --- Item 1: every git command runs in repo_path ------------------------------


def test_every_run_git_command_call_passes_repo_path():
    source = Path(git_workflow.__file__).read_text(encoding="utf-8")
    calls = [
        node for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name) and node.func.id == "run_git_command"
    ]
    assert calls
    missing = [node.lineno for node in calls
               if not any(kw.arg == "repo_path" for kw in node.keywords)]
    assert missing == []


def test_squash_commit_lands_in_repo_path_not_the_cwd_repository(work_repo, other_repo):
    _git(work_repo, "switch", "-c", "feature/x")
    (work_repo / "feature.txt").write_text("feature\n")
    _git(work_repo, "add", "feature.txt")
    _git(work_repo, "commit", "-m", "feature work")
    _git(work_repo, "switch", "main")

    result = complete_feature_workflow("feature/x", target_branch="main", repo_path=str(work_repo))

    # The merge and push succeeded, so the call reports success (item 4).
    assert result["status"] == "success", result
    assert _git(work_repo, "log", "-1", "--format=%s", "main") == "feat: x"
    assert "feature.txt" in _git(work_repo, "show", "--name-only", "--format=", "main")
    assert _git(work_repo, "rev-parse", "main") == _git(work_repo, "rev-parse", "origin/main")
    # The cwd repository is untouched: same HEAD, its staged change still staged.
    assert _git(other_repo, "log", "-1", "--format=%s") == "other initial"
    assert _git(other_repo, "diff", "--cached", "--name-only") == "unrelated.txt"


# --- Item 4: a refused local delete after a successful push -------------------


def test_refused_branch_delete_after_push_reports_success(work_repo, other_repo):
    _git(work_repo, "switch", "-c", "feature/y")
    (work_repo / "y.txt").write_text("y\n")
    _git(work_repo, "add", "y.txt")
    _git(work_repo, "commit", "-m", "y work")
    _git(work_repo, "switch", "main")

    # After a squash merge, `git branch -d` refuses: feature/y is not merged.
    result = complete_feature_workflow("feature/y", repo_path=str(work_repo))

    assert result["status"] == "success", result
    assert result["branch_deleted"] is False
    assert "feature/y" in _git(work_repo, "branch", "--list", "feature/y")
    assert _git(work_repo, "rev-parse", "main") == _git(work_repo, "rev-parse", "origin/main")


def test_refused_local_delete_keeps_the_remote_branch_and_teammate_work(
    work_repo, other_repo, warnings,
):
    # The review's reproducer: pushed without upstream tracking, squash-merged,
    # and a teammate has pushed one more commit to origin/feature/t.
    origin = work_repo.parent / "origin.git"
    _git(work_repo, "switch", "-c", "feature/t")
    (work_repo / "t.txt").write_text("t\n")
    _git(work_repo, "add", "t.txt")
    _git(work_repo, "commit", "-m", "t work")
    _git(work_repo, "push", "origin", "feature/t")
    _git(work_repo, "switch", "main")
    mate = work_repo.parent / "mate"
    _git(work_repo.parent, "clone", str(origin), str(mate))
    _git(mate, "switch", "feature/t")
    (mate / "mate.txt").write_text("a teammate's unmerged work\n")
    _git(mate, "add", "mate.txt")
    _git(mate, "commit", "-m", "teammate commit")
    _git(mate, "push", "origin", "feature/t")
    teammate_commit = _git(mate, "rev-parse", "HEAD")

    result = complete_feature_workflow("feature/t", repo_path=str(work_repo))

    assert result["status"] == "success", result
    assert result["branch_deleted"] is False
    assert result["remote_branch_deleted"] is False
    assert _git(origin, "rev-parse", "refs/heads/feature/t") == teammate_commit
    assert "feature/t" in _git(work_repo, "branch", "--list", "feature/t")
    assert any("remote branch kept: local branch not fully merged" in message
               for message in warnings)


def test_stale_upstream_tracking_ref_cannot_delete_unmerged_remote_commits(
    work_repo, other_repo, warnings,
):
    origin = work_repo.parent / "origin.git"
    _git(work_repo, "switch", "-c", "feature/u")
    (work_repo / "u.txt").write_text("feature work\n")
    _git(work_repo, "add", "u.txt")
    _git(work_repo, "commit", "-m", "feature work")
    _git(work_repo, "push", "-u", "origin", "feature/u")
    _git(work_repo, "switch", "main")

    mate = work_repo.parent / "mate-upstream"
    _git(work_repo.parent, "clone", str(origin), str(mate))
    _git(mate, "switch", "feature/u")
    (mate / "mate.txt").write_text("teammate work\n")
    _git(mate, "add", "mate.txt")
    _git(mate, "commit", "-m", "teammate commit")
    _git(mate, "push", "origin", "feature/u")
    teammate_commit = _git(mate, "rev-parse", "HEAD")

    result = complete_feature_workflow(
        "feature/u", repo_path=str(work_repo), squash=False,
    )

    assert result["status"] == "success", result
    assert result["branch_deleted"] is True
    assert result["remote_branch_deleted"] is False
    assert _git(origin, "rev-parse", "refs/heads/feature/u") == teammate_commit
    assert any(teammate_commit[:7] in message and "remote branch kept" in message
               for message in warnings)


def test_branch_is_deleted_when_git_allows_it(work_repo, other_repo, monkeypatch):
    origin = work_repo.parent / "origin.git"
    _git(work_repo, "switch", "-c", "feature/z")
    (work_repo / "z.txt").write_text("z\n")
    _git(work_repo, "add", "z.txt")
    _git(work_repo, "commit", "-m", "z work")
    _git(work_repo, "push", "origin", "feature/z")
    _git(work_repo, "switch", "main")
    expected_remote_tip = _git(work_repo, "rev-parse", "refs/remotes/origin/feature/z")
    calls = []
    original = git_workflow.run_git_command

    def record_calls(*args, **kwargs):
        calls.append(args)
        return original(*args, **kwargs)

    monkeypatch.setattr(git_workflow, "run_git_command", record_calls)

    result = complete_feature_workflow("feature/z", repo_path=str(work_repo), squash=False)

    assert result["status"] == "success", result
    assert result["branch_deleted"] is True
    assert result["remote_branch_deleted"] is True
    assert _git(work_repo, "branch", "--list", "feature/z") == ""
    assert _git(origin, "for-each-ref", "--format=%(refname)", "refs/heads/feature") == ""
    delete_calls = [call for call in calls if call[0] == "push" and "--delete" in call]
    assert delete_calls == [(
        "push", f"--force-with-lease=refs/heads/feature/z:{expected_remote_tip}",
        "--delete", "--", "origin", "refs/heads/feature/z",
    )]


def test_remote_delete_timeout_is_verified_after_the_merge(work_repo, other_repo, monkeypatch):
    _git(work_repo, "switch", "-c", "feature/timeout-delete")
    (work_repo / "timeout.txt").write_text("work\n")
    _git(work_repo, "add", "timeout.txt")
    _git(work_repo, "commit", "-m", "timeout delete work")
    _git(work_repo, "push", "origin", "feature/timeout-delete")
    _git(work_repo, "switch", "main")
    original = git_workflow.run_git_command

    def timeout_after_remote_delete(*args, **kwargs):
        result = original(*args, **kwargs)
        if args[0] == "push" and "--delete" in args:
            raise subprocess.TimeoutExpired(["git", *args], timeout=30)
        return result

    monkeypatch.setattr(git_workflow, "run_git_command", timeout_after_remote_delete)
    result = complete_feature_workflow(
        "feature/timeout-delete", repo_path=str(work_repo), squash=False,
    )

    assert result["status"] == "success", result
    assert result["remote_branch_deleted"] is True
    assert result["remote_branch_delete_status"] == "deleted"
    assert _git(work_repo.parent / "origin.git", "for-each-ref", "--format=%(refname)", "refs/heads/feature") == ""


def test_no_branch_is_deleted_when_not_requested(work_repo, other_repo):
    origin = work_repo.parent / "origin.git"
    _git(work_repo, "switch", "-c", "feature/k")
    (work_repo / "k.txt").write_text("k\n")
    _git(work_repo, "add", "k.txt")
    _git(work_repo, "commit", "-m", "k work")
    _git(work_repo, "push", "origin", "feature/k")
    _git(work_repo, "switch", "main")

    result = complete_feature_workflow(
        "feature/k", repo_path=str(work_repo), squash=False, delete_branch=False,
    )

    assert result["status"] == "success", result
    assert result["branch_deleted"] is False
    assert result["remote_branch_deleted"] is False
    assert _git(origin, "for-each-ref", "--format=%(refname)", "refs/heads/feature") == (
        "refs/heads/feature/k"
    )


# --- Item 2: release_workflow commits only the version files it changed -------


def test_release_commits_only_the_changed_version_file(work_repo, other_repo):
    (work_repo / "pyproject.toml").write_text(PYPROJECT)
    _git(work_repo, "add", "pyproject.toml")
    _git(work_repo, "commit", "-m", "add pyproject")
    _git(work_repo, "push", "origin", "main")
    (work_repo / ".env").write_text("PLACEHOLDER=1\n")
    (work_repo / "scratch.txt").write_text("scratch output\n")
    (work_repo / "staged.txt").write_text("staged by the caller\n")
    _git(work_repo, "add", "staged.txt")

    result = release_workflow("1.2.0", base_branch="main", repo_path=str(work_repo), auto_push=False)

    assert result["status"] == "success", result
    assert _git(work_repo, "log", "-1", "--format=%s") == "chore: prepare release 1.2.0"
    assert _git(work_repo, "show", "--name-only", "--format=", "HEAD") == "pyproject.toml"
    status = _git(work_repo, "status", "--porcelain").splitlines()
    assert "?? .env" in status
    assert "?? scratch.txt" in status
    assert "A  staged.txt" in status
    # Only the [project] version changed.
    text = (work_repo / "pyproject.toml").read_text()
    assert text == PYPROJECT.replace('version = "1.0.0"', 'version = "1.2.0"')
    # The cwd repository is untouched.
    assert _git(other_repo, "log", "-1", "--format=%s") == "other initial"
    assert result["committed_files"] == ["pyproject.toml"]


def test_release_pull_keeps_caller_index_current_for_new_base_files(
    work_repo, other_repo, isolated_git,
):
    _commit_and_push(work_repo, {"pyproject.toml": PYPROJECT})
    upstream = isolated_git / "upstream"
    _git(isolated_git, "clone", str(work_repo.parent / "origin.git"), str(upstream))
    (upstream / "README.md").write_text("updated on base\n")
    _git(upstream, "add", "README.md")
    _git(upstream, "commit", "-m", "advance base")
    _git(upstream, "push", "origin", "main")

    (work_repo / "notes.txt").write_text("caller staged work\n")
    _git(work_repo, "add", "notes.txt")

    result = release_workflow(
        "1.2.0", base_branch="main", repo_path=str(work_repo), auto_push=False,
    )

    assert result["status"] == "success", result
    assert _git(work_repo, "show", "HEAD~1:README.md") == "updated on base"
    assert _git(work_repo, "diff", "--cached", "--", "README.md") == ""
    assert "A  notes.txt" in _git(work_repo, "status", "--porcelain")


def test_release_workflow_accepts_repo_path_relative_to_process_cwd(
    work_repo, other_repo,
):
    _commit_and_push(work_repo, {"pyproject.toml": PYPROJECT})

    result = release_workflow(
        "1.2.0", base_branch="main", repo_path="../work", auto_push=False,
    )

    assert result["status"] == "success", result
    assert result["committed_files"] == ["pyproject.toml"]


def _commit_and_push(repo, files):
    for name, text in files.items():
        (repo / name).write_text(text)
    _git(repo, "add", *files)
    _git(repo, "commit", "-m", "add project files")
    _git(repo, "push", "origin", "main")


def _release_heads(repo):
    origin = repo.parent / "origin.git"
    return _git(origin, "for-each-ref", "--format=%(refname)", "refs/heads/release")


def test_release_without_version_files_fails_and_pushes_nothing(work_repo, other_repo):
    (work_repo / ".env").write_text("PLACEHOLDER=1\n")
    before = _git(work_repo, "rev-parse", "HEAD")

    result = release_workflow("1.2.0", base_branch="main", repo_path=str(work_repo))

    # A bump that would commit nothing is a failure, as on develop.
    assert result["status"] == "failed", result
    assert "nothing to commit" in result["error"]
    assert _git(work_repo, "rev-parse", "HEAD") == before
    assert _release_heads(work_repo) == ""
    assert "?? .env" in _git(work_repo, "status", "--porcelain").splitlines()


def test_release_with_every_version_file_current_fails(work_repo, other_repo):
    _commit_and_push(work_repo, {"VERSION": "1.2.0\n"})

    result = release_workflow("1.2.0", base_branch="main", repo_path=str(work_repo))

    assert result["status"] == "failed", result
    assert _release_heads(work_repo) == ""


def test_release_stages_only_files_that_changed(work_repo, other_repo):
    # VERSION already holds the version, so only pyproject.toml changes.
    _commit_and_push(work_repo, {"VERSION": "1.2.0\n", "pyproject.toml": PYPROJECT})

    result = release_workflow("1.2.0", base_branch="main", repo_path=str(work_repo), auto_push=False)

    assert result["status"] == "success", result
    assert result["committed_files"] == ["pyproject.toml"]
    assert _git(work_repo, "show", "--name-only", "--format=", "HEAD") == "pyproject.toml"


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX file-permission semantics; run on a POSIX OS (Linux/macOS), skipped on non-POSIX platforms")
def test_failed_release_restores_index_metadata_and_intent_to_add(work_repo, other_repo):
    _commit_and_push(work_repo, {"pyproject.toml": PYPROJECT, "VERSION": "1.2.0\n"})
    version_path = work_repo / "VERSION"
    version_path.chmod(0o444)
    (work_repo / "notes.txt").write_text("operator's unstaged work\n")
    _git(work_repo, "add", "--intent-to-add", "notes.txt")
    index_path = Path(_git(work_repo, "rev-parse", "--git-path", "index"))
    if not index_path.is_absolute():
        index_path = work_repo / index_path
    index_path.chmod(0o640)
    intent_to_add_entry_before = _git(work_repo, "ls-files", "--stage", "--", "notes.txt")
    hook = work_repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)

    result = release_workflow("1.2.0", base_branch="main", repo_path=str(work_repo))

    assert result["status"] == "failed", result
    assert _git(work_repo, "ls-files", "--stage", "--", "notes.txt") == intent_to_add_entry_before
    assert stat.S_IMODE(index_path.stat().st_mode) == 0o640
    assert version_path.read_text() == "1.2.0\n"
    assert version_path.stat().st_mode & 0o777 == 0o444
    assert "notes.txt" in _git(work_repo, "status", "--porcelain")
    assert _git(work_repo, "branch", "--show-current") == "main"


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX symlink semantics; run on a POSIX OS (Linux/macOS), skipped on non-POSIX platforms")
def test_failed_release_restores_symlink_target_without_replacing_link(work_repo, other_repo):
    target = work_repo / "version.data"
    target.write_text("1.2.0\n")
    link = work_repo / "VERSION"
    link.symlink_to("version.data")
    _git(work_repo, "add", "VERSION", "version.data")
    _git(work_repo, "commit", "-m", "add linked version file")
    _git(work_repo, "push", "origin", "main")
    original_target = os.readlink(link)
    original_contents = target.read_bytes()
    hook = work_repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)

    result = release_workflow("1.3.0", base_branch="main", repo_path=str(work_repo))

    assert result["status"] == "failed", result
    assert link.is_symlink()
    assert os.readlink(link) == original_target
    assert target.read_bytes() == original_contents
    assert _git(work_repo, "branch", "--show-current") == "main"


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX symlink semantics; run on a POSIX OS (Linux/macOS), skipped on non-POSIX platforms")
def test_release_commits_symlink_target_bytes_not_unchanged_link(work_repo, other_repo):
    target = work_repo / "version.data"
    target.write_text("1.2.0\n")
    link = work_repo / "VERSION"
    link.symlink_to("version.data")
    _git(work_repo, "add", "VERSION", "version.data")
    _git(work_repo, "commit", "-m", "add linked version file")
    _git(work_repo, "push", "origin", "main")

    result = release_workflow(
        "1.3.0", base_branch="main", repo_path=str(work_repo), auto_push=False,
    )

    assert result["status"] == "success", result
    assert result["committed_files"] == ["version.data"]
    assert _git(work_repo, "show", "HEAD:version.data") == "1.3.0"
    assert _git(work_repo, "show", "HEAD:VERSION") == "version.data"
    assert link.is_symlink() and os.readlink(link) == "version.data"


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX symlink semantics; run on a POSIX OS (Linux/macOS), skipped on non-POSIX platforms")
def test_version_symlink_target_must_stay_inside_repository(tmp_path):
    external = tmp_path / "external-version.data"
    external.write_text("1.0.0\n")
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "VERSION").symlink_to(external)

    with pytest.raises(ValueError, match="resolves outside the repository"):
        _update_version_files("1.2.0", str(repo))

    assert external.read_text() == "1.0.0\n"


def test_version_update_requires_atomic_sibling_before_editing(tmp_path, monkeypatch):
    version = tmp_path / "VERSION"
    version.write_text("1.0.0\n")

    def deny_atomic_write(*args, **kwargs):
        raise PermissionError("cannot create sibling temporary file")

    monkeypatch.setattr(git_workflow, "atomic_write_path", deny_atomic_write)
    with pytest.raises(PermissionError, match="cannot create sibling"):
        _update_version_files("1.2.0", str(tmp_path))

    assert version.read_text() == "1.0.0\n"


def test_release_rejects_precommit_hook_paths_outside_release_set_and_preserves_index(
    work_repo, other_repo,
):
    _commit_and_push(work_repo, {"pyproject.toml": PYPROJECT})
    (work_repo / "notes.txt").write_text("caller staged work\n")
    _git(work_repo, "add", "notes.txt")
    original_staged_diff = _git(work_repo, "diff", "--cached", "--binary", "HEAD")
    surprise = work_repo / "surprise.txt"
    surprise.write_text("hook-added content\n")
    hook = work_repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\ngit add surprise.txt\n")
    hook.chmod(0o755)

    result = release_workflow("1.2.0", base_branch="main", repo_path=str(work_repo))

    assert result["status"] == "pending_push", result
    assert "outside the version-file set" in result["error"]
    assert _git(work_repo, "diff", "--cached", "--binary", "HEAD") == original_staged_diff
    assert "A  notes.txt" in _git(work_repo, "status", "--porcelain")
    assert _git(work_repo, "show", "--name-only", "--format=", "HEAD") == "pyproject.toml\nsurprise.txt"
    assert _git(work_repo, "branch", "--show-current") == "release/1.2.0"
    assert _release_heads(work_repo) == ""


def test_release_reports_timeout_after_verified_commit_as_success(
    work_repo, other_repo, monkeypatch, warnings,
):
    _commit_and_push(work_repo, {"pyproject.toml": PYPROJECT})
    original = git_workflow.run_git_command
    timed_out = False

    def timeout_after_commit(*args, **kwargs):
        nonlocal timed_out
        result = original(*args, **kwargs)
        if args[0] == "commit" and not timed_out:
            timed_out = True
            raise subprocess.TimeoutExpired(["git", *args], timeout=30)
        return result

    monkeypatch.setattr(git_workflow, "run_git_command", timeout_after_commit)
    result = release_workflow(
        "1.2.0", base_branch="main", repo_path=str(work_repo), auto_push=False,
    )

    assert result["status"] == "success", result
    assert result["committed_files"] == ["pyproject.toml"]
    assert _git(work_repo, "show", "HEAD:pyproject.toml") != PYPROJECT
    assert any("timed out after HEAD advanced" in message for message in warnings)


def test_release_timeout_before_commit_rolls_back_without_touching_caller_index(
    work_repo, other_repo, monkeypatch,
):
    _commit_and_push(work_repo, {"pyproject.toml": PYPROJECT})
    (work_repo / "notes.txt").write_text("caller staged work\n")
    _git(work_repo, "add", "notes.txt")
    original_staged_diff = _git(work_repo, "diff", "--cached", "--binary", "HEAD")
    original = git_workflow.run_git_command

    def timeout_before_commit(*args, **kwargs):
        if args[0] == "commit":
            raise subprocess.TimeoutExpired(["git", *args], timeout=30)
        return original(*args, **kwargs)

    monkeypatch.setattr(git_workflow, "run_git_command", timeout_before_commit)
    result = release_workflow("1.2.0", base_branch="main", repo_path=str(work_repo))

    assert result["status"] == "failed", result
    assert _git(work_repo, "diff", "--cached", "--binary", "HEAD") == original_staged_diff
    assert "A  notes.txt" in _git(work_repo, "status", "--porcelain")
    assert _git(work_repo, "branch", "--show-current") == "main"
    assert _release_heads(work_repo) == ""


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX file-permission semantics; run on a POSIX OS (Linux/macOS), skipped on non-POSIX platforms")
def test_failed_release_preserves_executable_version_file_mode(work_repo, other_repo):
    _commit_and_push(work_repo, {
        "VERSION": "1.2.0\n",
        "setup.py": "setup(name='demo', version='1.2.0')\n",
    })
    setup_path = work_repo / "setup.py"
    setup_path.chmod(0o755)
    _git(work_repo, "add", "setup.py")
    _git(work_repo, "commit", "-m", "make setup script executable")
    _git(work_repo, "push", "origin", "main")
    original_contents = setup_path.read_bytes()
    hook = work_repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)

    result = release_workflow("1.3.0", base_branch="main", repo_path=str(work_repo))

    assert result["status"] == "failed", result
    assert setup_path.read_bytes() == original_contents
    assert stat.S_IMODE(setup_path.stat().st_mode) == 0o755


def test_git_ignored_version_file_is_updated_but_not_committed(
    work_repo, other_repo, warnings,
):
    # The review's reproducer: a generated version.txt that .gitignore excludes.
    _commit_and_push(work_repo, {".gitignore": "version.txt\n", "pyproject.toml": PYPROJECT})
    (work_repo / "version.txt").write_text("1.0.0\n")

    result = release_workflow("1.2.0", base_branch="main", repo_path=str(work_repo))

    assert result["status"] == "success", result
    assert result["committed_files"] == ["pyproject.toml"]
    assert _git(work_repo, "show", "--name-only", "--format=", "HEAD") == "pyproject.toml"
    assert (work_repo / "version.txt").read_text() == "1.2.0\n"
    assert _release_heads(work_repo) == "refs/heads/release/1.2.0"
    assert any("version.txt" in message and "ignored" in message for message in warnings)


def test_release_with_only_an_ignored_version_file_fails(work_repo, other_repo):
    _commit_and_push(work_repo, {".gitignore": "version.txt\n"})
    (work_repo / "version.txt").write_text("1.0.0\n")

    result = release_workflow("1.2.0", base_branch="main", repo_path=str(work_repo))

    assert result["status"] == "failed", result
    assert _release_heads(work_repo) == ""


def test_failed_release_is_retryable_and_preserves_ignored_version_and_staged_work(
    work_repo, other_repo,
):
    _commit_and_push(work_repo, {".gitignore": "version.txt\n"})
    (work_repo / "version.txt").write_text("1.0.0\n")
    (work_repo / "notes.txt").write_text("operator's staged work\n")
    _git(work_repo, "add", "notes.txt")

    first = release_workflow("1.2.0", base_branch="main", repo_path=str(work_repo))
    second = release_workflow("1.2.0", base_branch="main", repo_path=str(work_repo))

    for result in (first, second):
        assert result["status"] == "failed", result
        assert "nothing to commit" in result["error"]
    assert _git(work_repo, "branch", "--show-current") == "main"
    assert _git(work_repo, "branch", "--list", "release/1.2.0") == ""
    assert (work_repo / "version.txt").read_text() == "1.0.0\n"
    assert _git(work_repo, "diff", "--cached", "--name-only") == "notes.txt"
    assert _release_heads(work_repo) == ""


def test_unwritable_version_file_fails_the_release(work_repo, other_repo, monkeypatch):
    _commit_and_push(work_repo, {"pyproject.toml": PYPROJECT})
    before = _git(work_repo, "rev-parse", "HEAD")

    def deny_atomic_write(*args, **kwargs):
        raise PermissionError("cannot create sibling temporary file")

    monkeypatch.setattr(git_workflow, "atomic_write_path", deny_atomic_write)
    result = release_workflow("1.2.0", base_branch="main", repo_path=str(work_repo))

    assert result["status"] == "failed", result
    assert (work_repo / "pyproject.toml").read_text() == PYPROJECT
    assert _git(work_repo, "rev-parse", "HEAD") == before
    assert _release_heads(work_repo) == ""


def test_pyproject_that_cannot_be_rewritten_exactly_fails_the_release(work_repo, other_repo):
    # A version declared through an inline table cannot be located on its own
    # line, so the bump fails instead of committing an unchanged version.
    text = '[tool]\npoetry = {name = "demo", version = "1.0.0"}\n'
    _commit_and_push(work_repo, {"pyproject.toml": text, "VERSION": "1.0.0\n"})

    result = release_workflow("1.2.0", base_branch="main", repo_path=str(work_repo))

    assert result["status"] == "failed", result
    assert "tool.poetry.version" in result["error"]
    # Nothing is written when pyproject.toml cannot be rewritten.
    assert (work_repo / "pyproject.toml").read_text() == text
    assert (work_repo / "VERSION").read_text() == "1.0.0\n"
    assert _release_heads(work_repo) == ""


# --- Item 3: only the project version key is rewritten ------------------------


def test_pyproject_rewrites_only_the_project_version(tmp_path):
    (tmp_path / "pyproject.toml").write_text(PYPROJECT)

    changed = _update_version_files("2.0.0", str(tmp_path))

    text = (tmp_path / "pyproject.toml").read_text()
    assert 'python_version = "3.11"' in text
    assert 'target-version = "py311"' in text
    assert 'version = "keep-me"' in text
    assert text == PYPROJECT.replace('version = "1.0.0"', 'version = "2.0.0"')
    assert changed == ["pyproject.toml"]


def test_update_version_files_accepts_default_relative_repository_path(
    other_repo, monkeypatch,
):
    (other_repo / "VERSION").write_text("1.0.0\n")

    changed = _update_version_files("2.0.0", ".")

    assert changed == ["VERSION"]
    assert (other_repo / "VERSION").read_text() == "2.0.0\n"


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX symlink semantics; run on a POSIX OS (Linux/macOS), skipped on non-POSIX platforms")
def test_update_version_files_accepts_repository_through_directory_symlink(
    other_repo, tmp_path,
):
    repo = tmp_path / "real-repo"
    repo.mkdir()
    (repo / "VERSION").write_text("1.0.0\n")
    alias = other_repo / "repo-alias"
    alias.symlink_to(repo, target_is_directory=True)

    changed = _update_version_files("2.0.0", str(alias))

    assert changed == ["VERSION"]
    assert (repo / "VERSION").read_text() == "2.0.0\n"


@pytest.mark.parametrize("table", ["[project]", "[tool.poetry]"])
def test_pyproject_version_tables_and_quote_styles(tmp_path, table):
    original = f"{table}\nname = 'demo'\n  version   =   '0.1.0'\n\n[tool.black]\ntarget-version = ['py311']\n"
    (tmp_path / "pyproject.toml").write_text(original)

    changed = _update_version_files("0.2.0", str(tmp_path))

    assert (tmp_path / "pyproject.toml").read_text() == original.replace("'0.1.0'", "'0.2.0'")
    assert changed == ["pyproject.toml"]


def test_pyproject_with_dynamic_version_is_left_alone(tmp_path):
    original = '[project]\nname = "demo"\ndynamic = ["version"]\n\n[tool.mypy]\npython_version = "3.11"\n'
    (tmp_path / "pyproject.toml").write_text(original)

    changed = _update_version_files("2.0.0", str(tmp_path))

    assert (tmp_path / "pyproject.toml").read_text() == original
    assert changed == []


def test_setup_py_rewrites_only_the_version_argument(tmp_path):
    original = "setup(\n    name='demo',\n    version='1.0.0',\n    python_version='3.11',\n)\n"
    (tmp_path / "setup.py").write_text(original)

    changed = _update_version_files("2.0.0", str(tmp_path))

    assert (tmp_path / "setup.py").read_text() == original.replace("version='1.0.0'", "version='2.0.0'", 1)
    assert changed == ["setup.py"]


def test_files_already_at_the_version_are_not_reported(tmp_path):
    (tmp_path / "VERSION").write_text("2.0.0\n")
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "demo"\nversion = "2.0.0"\n')

    assert _update_version_files("2.0.0", str(tmp_path)) == []


# --- pyproject.toml corpus from the independent review of PR #2092 ------------
#
# "bump": project.version / tool.poetry.version become the new version and no
# other parsed value changes. "none": no static project version is declared
# (or it is already current), so the file is untouched. "invalid": the input
# is not valid TOML; the bump fails and the file is untouched.

TOML_CORPUS = {
    "the PR's own fixture": ("bump", PYPROJECT),
    "tool.poetry only": (
        "bump",
        '[tool.poetry]\nname = "demo"\nversion = "1.0.0"\n\n'
        '[tool.poetry.dependencies]\npython = "^3.11"\n',
    ),
    "project and tool.poetry": (
        "bump",
        '[project]\nname = "demo"\nversion = "1.0.0"\n\n'
        '[tool.poetry]\nname = "demo"\nversion = "1.0.0"\n',
    ),
    "commented-out version before the real one": (
        "bump",
        '[project]\nname = "demo"\n# version = "0.9.0"\n#version = "0.8.0"\n'
        'version = "1.0.0"\n',
    ),
    "dynamic version": (
        "none",
        '[project]\nname = "demo"\ndynamic = ["version"]\n\n'
        '[tool.setuptools.dynamic]\nversion = {attr = "demo.__version__"}\n',
    ),
    "single quotes, no spaces": ("bump", "[project]\nname='demo'\nversion='1.0.0'\n"),
    "tabs and extra spaces": ("bump", '[project]\nname = "demo"\n\tversion\t=\t"1.0.0"   \n'),
    "trailing comment that contains quotes": (
        "bump", '[project]\nversion = "1.0.0"  # was "0.9.0", see \'notes\'\n',
    ),
    "no newline at end of file": ("bump", '[project]\nname = "demo"\nversion = "1.0.0"'),
    "header with spaces and a comment": ("bump", '[ project ]  # the package\nversion = "1.0.0"\n'),
    "header written with spaces around the dot": (
        "bump", '[tool . poetry]\nname = "demo"\nversion = "1.0.0"\n',
    ),
    "quoted table name": ("bump", '["project"]\nname = "demo"\nversion = "1.0.0"\n'),
    "top-level dotted key": ("bump", 'project.name = "demo"\nproject.version = "1.0.0"\n'),
    "version key before any table": (
        "none", 'version = "1.0.0"\n\n[project]\nname = "demo"\ndynamic = ["version"]\n',
    ),
    "poetry dependency inline tables": (
        "bump",
        '[tool.poetry]\nname = "demo"\nversion = "1.0.0"\n\n'
        '[tool.poetry.dependencies]\npython = "^3.11"\n'
        'requests = {version = "^2.28", optional = true}\n',
    ),
    "array of tables right after [tool.poetry]": (
        "bump",
        '[tool.poetry]\nname = "demo"\nversion = "1.0.0"\n\n'
        '[[tool.poetry.dependencies.requests]]\nversion = "<=2.28"\npython = "<3.11"\n\n'
        '[[tool.poetry.dependencies.requests]]\nversion = "^2.31"\npython = ">=3.11"\n',
    ),
    "array of tables right after [project]": (
        "bump",
        '[project]\nname = "demo"\nversion = "1.0.0"\n\n'
        '[[tool.example.plugin]]\nname = "a"\nversion = "3.4.5"\n',
    ),
    "array of tables after another table": (
        "bump",
        '[project]\nname = "demo"\nversion = "1.0.0"\n\n[tool.example]\nx = 1\n\n'
        '[[tool.example.plugin]]\nname = "a"\nversion = "3.4.5"\n',
    ),
    "project.urls table with a key named version": (
        "bump",
        '[project]\nname = "demo"\nversion = "1.0.0"\n\n'
        '[project.urls]\nversion = "https://example.invalid/v"\n',
    ),
    "tool.commitizen version": (
        "bump",
        '[project]\nname = "demo"\nversion = "1.0.0"\n\n'
        '[tool.commitizen]\nversion = "1.0.0"\ntag_format = "v$version"\n',
    ),
    "tool.bumpversion current_version": (
        "bump",
        '[project]\nname = "demo"\nversion = "1.0.0"\n\n'
        '[tool.bumpversion]\ncurrent_version = "1.0.0"\n',
    ),
    "multi-line string holding a version-like line": (
        "bump",
        '[tool.poetry]\nname = "demo"\ndescription = """\nPin it with\n'
        'version = "0.0.1"\nin your config.\n"""\nversion = "1.0.0"\n',
    ),
    "multi-line string holding a header-like line": (
        "bump",
        '[tool.poetry]\nname = "demo"\ndescription = """\nPut it under\n'
        '[tool.other]\nin your config.\n"""\nversion = "1.0.0"\n',
    ),
    "nested array element that looks like a header": (
        "bump",
        '[project]\nname = "demo"\nmatrix = [\n  ["a", "b"],\n  ["c"]\n]\n'
        'version = "1.0.0"\n',
    ),
    "triple-quoted version": ("bump", '[project]\nname = "demo"\nversion = """1.0.0"""\n'),
    "empty version": ("bump", '[project]\nname = "demo"\nversion = ""\n'),
    "mismatched quotes": ("invalid", '[project]\nname = "demo"\nversion = "1.0.0\'\n'),
    "byte-order mark": ("invalid", '﻿[project]\nname = "demo"\nversion = "1.0.0"\n'),
    "CRLF line endings": (
        "bump",
        '[project]\r\nname = "demo"\r\nversion = "1.0.0"\r\n\r\n'
        '[tool.mypy]\r\npython_version = "3.11"\r\n',
    ),
    "quoted standalone project version key": (
        "bump",
        '[project]\nname = "demo"\n"version" = "1.0.0"\n',
    ),
    "other keys ending in version inside [project]": (
        "bump",
        '[project]\nname = "demo"\nmin_version = "0.1"\napi-version = "2"\n'
        'version = "1.0.0"\n',
    ),
    "already at the version": ("none", '[project]\nname = "demo"\nversion = "9.9.9"\n'),
}

_VERSION_KEYS = {"project.version", "tool.poetry.version"}


def _leaves(value, prefix=""):
    if isinstance(value, dict):
        for key in value:
            yield from _leaves(value[key], f"{prefix}.{key}" if prefix else key)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _leaves(item, f"{prefix}[{index}]")
    else:
        yield prefix, value


def test_corpus_has_the_reviews_29_valid_inputs():
    valid = [name for name, (expected, _) in TOML_CORPUS.items() if expected != "invalid"]
    assert len(TOML_CORPUS) == 32
    assert len(valid) == 30


@pytest.mark.parametrize("name", sorted(TOML_CORPUS))
def test_pyproject_corpus(tmp_path, name):
    expected, original = TOML_CORPUS[name]
    path = tmp_path / "pyproject.toml"
    # Bytes, so CRLF endings reach the function unchanged on every platform.
    path.write_bytes(original.encode("utf-8"))

    if expected == "invalid":
        with pytest.raises(ValueError):
            _update_version_files("9.9.9", str(tmp_path))
        assert path.read_bytes() == original.encode("utf-8")
        return

    changed = _update_version_files("9.9.9", str(tmp_path))
    if expected == "none":
        assert changed == []
        assert path.read_bytes() == original.encode("utf-8")
        return

    after = path.read_bytes().decode("utf-8")
    if name == "CRLF line endings":
        assert path.read_bytes() == original.replace(
            'version = "1.0.0"', 'version = "9.9.9"'
        ).encode("utf-8")
    before_values = dict(_leaves(tomllib.loads(original)))
    after_values = dict(_leaves(tomllib.loads(after)))
    differing = {key for key in before_values.keys() | after_values.keys()
                 if before_values.get(key) != after_values.get(key)}
    declared = {key for key in before_values if key in _VERSION_KEYS}
    assert changed == ["pyproject.toml"]
    assert declared and differing == declared
    assert all(after_values[key] == "9.9.9" for key in declared)


def test_inherited_git_variables_do_not_reach_the_tests(monkeypatch, request):
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
        monkeypatch.setenv(name, "/nonexistent")

    request.getfixturevalue("isolated_git")

    assert not {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"} & set(os.environ)
