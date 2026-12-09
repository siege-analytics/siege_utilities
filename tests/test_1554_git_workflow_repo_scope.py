"""git_workflow writes only to repo_path and only what it means to (#1554).

Every repository here is a temporary one under ``tmp_path``: a bare ``origin``,
a ``work`` clone that the helpers operate on, and an ``other`` repository that
is the process cwd. Git configuration is isolated from the user's global and
system settings. No network is used.
"""

import ast
import subprocess
from pathlib import Path

import pytest

from siege_utilities.git import git_workflow
from siege_utilities.git.git_workflow import (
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


def _git(cwd, *args):
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True, timeout=30,
    ).stdout.strip()


@pytest.fixture
def isolated_git(tmp_path, monkeypatch):
    """A git environment that ignores the user's configuration."""
    config = tmp_path / "gitconfig"
    config.write_text("")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "Test Author")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "test@example.invalid")
    return tmp_path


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


def test_branch_is_deleted_when_git_allows_it(work_repo, other_repo):
    _git(work_repo, "switch", "-c", "feature/z")
    (work_repo / "z.txt").write_text("z\n")
    _git(work_repo, "add", "z.txt")
    _git(work_repo, "commit", "-m", "z work")
    _git(work_repo, "switch", "main")

    result = complete_feature_workflow("feature/z", repo_path=str(work_repo), squash=False)

    assert result["status"] == "success", result
    assert result["branch_deleted"] is True
    assert _git(work_repo, "branch", "--list", "feature/z") == ""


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


def test_release_without_version_files_makes_no_commit(work_repo, other_repo):
    (work_repo / ".env").write_text("PLACEHOLDER=1\n")
    before = _git(work_repo, "rev-parse", "HEAD")

    result = release_workflow("1.2.0", base_branch="main", repo_path=str(work_repo), auto_push=False)

    assert result["status"] == "success", result
    assert _git(work_repo, "rev-parse", "HEAD") == before
    assert _git(work_repo, "branch", "--show-current") == "release/1.2.0"
    assert "?? .env" in _git(work_repo, "status", "--porcelain").splitlines()
    assert result["committed_files"] == []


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
