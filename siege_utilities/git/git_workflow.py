"""
Git workflow utilities for automated git operations and best practices.
Standardized workflows for feature development, releases, and hotfixes.
"""

from pathlib import Path
from typing import Any, List, Dict, Optional, Union
import copy
import math
import os
import re
import stat
import subprocess
import tempfile
import tomllib

from siege_utilities.core.logging import log_info, log_warning
from siege_utilities.exceptions import GitError
from siege_utilities.files.operations import atomic_write_path
from .validation import validate_branch_name
from ._utils import run_git_command

__all__ = [
    'complete_feature_workflow',
    'enforce_commit_conventions',
    'get_workflow_status',
    'hotfix_workflow',
    'release_workflow',
    'start_feature_workflow',
    'validate_branch_naming',
]

def validate_branch_naming(branch_name: str) -> Dict[str, Union[bool, str, List[str]]]:
    """Validate branch naming conventions."""

    # Common branch naming patterns
    patterns = {
        "feature": r"^feature/[a-z0-9-]+$",
        "bugfix": r"^bugfix/[a-z0-9-]+$",
        "hotfix": r"^hotfix/(v?\d+\.\d+\.\d+|[a-z0-9-]+)$",
        "release": r"^release/v?\d+\.\d+\.\d+(-rc\.\d+)?$",
        "chore": r"^chore/[a-z0-9-]+$",
        "docs": r"^docs/[a-z0-9-]+$",
        "test": r"^test/[a-z0-9-]+$",
        "developer": r"^[a-z]+/[a-z0-9-]+$",
    }

    matched_pattern = None

    for pattern_name, pattern in patterns.items():
        if re.match(pattern, branch_name):
            matched_pattern = pattern_name
            break

    # Check for common issues
    issues = []

    if not matched_pattern:
        issues.append("Branch name doesn't follow any standard pattern")

    if len(branch_name) > 50:
        issues.append("Branch name is too long (max 50 characters)")

    if branch_name.startswith('-') or branch_name.endswith('-'):
        issues.append("Branch name starts or ends with hyphen")

    if re.search(r'[A-Z]', branch_name):
        issues.append("Branch name contains uppercase letters (use lowercase)")

    if re.search(r'[^a-z0-9/.\-]', branch_name):
        issues.append("Branch name contains invalid characters")

    # Check for common prefixes
    valid_prefixes = ["feature", "bugfix", "hotfix", "release", "chore", "docs", "test"]
    prefix = branch_name.split('/')[0] if '/' in branch_name else ""

    # Developer-prefixed branches (e.g., dheerajchand/feature-name) are valid
    if prefix and prefix not in valid_prefixes and not matched_pattern:
        issues.append(f"Unknown branch prefix: {prefix}")

    is_valid = len(issues) == 0

    return {
        "is_valid": is_valid,
        "matched_pattern": matched_pattern,
        "issues": issues,
        "suggestions": _generate_branch_suggestions(branch_name, issues, matched_pattern)
    }

def _generate_branch_suggestions(branch_name: str, issues: List[str], matched_pattern: Optional[str] = None) -> List[str]:
    """Generate suggestions for improving branch naming."""

    suggestions = []

    if "uppercase" in str(issues):
        suggestions.append(f"Use lowercase: {branch_name.lower()}")

    if "too long" in str(issues):
        suggestions.append("Keep branch names under 50 characters")

    if "invalid characters" in str(issues):
        suggestions.append("Use only lowercase letters, numbers, hyphens, and forward slashes")

    if "unknown prefix" in str(issues):
        suggestions.append("Use standard prefixes: feature/, bugfix/, hotfix/, release/, chore/, docs/, test/")

    # Suggest a better name if possible
    if not branch_name.startswith(('feature/', 'bugfix/', 'hotfix/', 'release/', 'chore/', 'docs/', 'test/')) and not matched_pattern:
        if 'feature' in branch_name.lower():
            suggestions.append(f"feature/{branch_name.lower().replace('feature', '').strip('-/')}")
        elif 'bug' in branch_name.lower() or 'fix' in branch_name.lower():
            suggestions.append(f"bugfix/{branch_name.lower().replace('bug', '').replace('fix', '').strip('-/')}")
        elif 'hot' in branch_name.lower():
            suggestions.append(f"hotfix/{branch_name.lower().replace('hot', '').strip('-/')}")
        else:
            suggestions.append(f"feature/{branch_name.lower()}")

    return suggestions

def enforce_commit_conventions(commit_message: str) -> Dict[str, Union[bool, str, List[str]]]:
    """Enforce conventional commit message format."""

    # Conventional commit pattern
    conventional_pattern = r"^(feat|fix|docs|style|refactor|test|chore|perf|ci|build|revert)(\([a-z-]+\))?: .+"

    is_conventional = bool(re.match(conventional_pattern, commit_message))

    # Check for common issues
    issues = []

    if not is_conventional:
        issues.append("Commit message doesn't follow conventional format")

    if len(commit_message) > 72:
        issues.append("Commit message is too long (max 72 characters for first line)")

    if commit_message.startswith('WIP'):
        issues.append("Avoid 'WIP' in commit messages - use conventional format")

    if commit_message.lower().startswith('update') or commit_message.lower().startswith('change'):
        issues.append("Use specific conventional prefixes instead of generic words")

    # Check for imperative mood on the DESCRIPTION's first word, not the type.
    # The old code inspected the type token, so a valid "docs:"/"perf:" commit
    # (type ends in 's') was flagged while a real "feat: adds ..." slipped
    # through (#1575).
    if is_conventional:
        description = commit_message.split(':', 1)[1].strip()
    else:
        description = commit_message
    desc_words = description.split()
    first_word = desc_words[0] if desc_words else ""
    # "ss" endings (e.g. "process", "address") are imperative verbs, not a
    # present-tense "-s"; only a single trailing 's' signals "adds"/"fixes".
    if (
        first_word
        and first_word.lower().endswith('s')
        and not first_word.lower().endswith('ss')
    ):
        issues.append("Use imperative mood (e.g., 'add' not 'adds')")

    is_valid = len(issues) == 0

    return {
        "is_valid": is_valid,
        "is_conventional": is_conventional,
        "issues": issues,
        "suggestions": _generate_commit_suggestions(commit_message, issues)
    }

def _generate_commit_suggestions(commit_message: str, issues: List[str]) -> List[str]:
    """Generate suggestions for improving commit messages."""

    suggestions = []

    if "conventional format" in str(issues):
        suggestions.append("Use format: type(scope): description")
        suggestions.append("Types: feat, fix, docs, style, refactor, test, chore, perf, ci, build, revert")

    if "too long" in str(issues):
        suggestions.append("Keep first line under 72 characters")
        suggestions.append("Use body for detailed explanation")

    if "generic words" in str(issues):
        suggestions.append("Instead of 'update', use: feat, fix, refactor, docs, etc.")
        suggestions.append("Instead of 'change', use: feat, fix, refactor, docs, etc.")

    if "imperative mood" in str(issues):
        suggestions.append("Use imperative mood: 'add', 'fix', 'update', 'remove'")
        suggestions.append("Not: 'adds', 'fixes', 'updates', 'removes'")

    # Suggest a conventional format
    if "conventional format" in str(issues):
        if 'fix' in commit_message.lower() or 'bug' in commit_message.lower():
            suggestions.append(f"fix: {commit_message.lower().replace('fix', '').replace('bug', '').strip()}")
        elif 'add' in commit_message.lower() or 'new' in commit_message.lower():
            suggestions.append(f"feat: {commit_message.lower().replace('add', '').replace('new', '').strip()}")
        elif 'update' in commit_message.lower():
            suggestions.append(f"refactor: {commit_message.lower().replace('update', '').strip()}")
        else:
            suggestions.append(f"feat: {commit_message}")

    return suggestions

def start_feature_workflow(
    feature_name: str,
    base_branch: str = "main",
    repo_path: str = ".",
    auto_push: bool = True
) -> Dict[str, Union[str, bool, Dict[str, str]]]:
    """Start a feature workflow; reject invalid base branch names."""
    base_branch = validate_branch_name(base_branch, repo_path=repo_path)

    # Validate feature name
    validation = validate_branch_naming(f"feature/{feature_name}")
    if not validation["is_valid"]:
        raise ValueError(f"Invalid feature name: {validation['issues']}")

    branch_name = validate_branch_name(f"feature/{feature_name}", repo_path=repo_path)

    try:
        # Ensure we're on base branch
        current_branch = run_git_command("branch", "--show-current", repo_path=repo_path)
        if current_branch != base_branch:
            run_git_command("switch", "--", base_branch, repo_path=repo_path)
            log_info(f"Switched to base branch: {base_branch}")

        # Pull latest changes
        run_git_command("pull", "--", "origin", f"refs/heads/{base_branch}", repo_path=repo_path)
        log_info(f"Pulled latest changes from {base_branch}")

        # Create feature branch
        run_git_command("switch", "-c", branch_name, "--", repo_path=repo_path)
        log_info(f"Created feature branch: {branch_name}")

        # Push to remote if requested
        if auto_push:
            run_git_command("push", "-u", "--", "origin", f"refs/heads/{branch_name}", repo_path=repo_path)
            log_info(f"Pushed feature branch to remote: origin/{branch_name}")

        return {
            "status": "success",
            "branch_name": branch_name,
            "base_branch": base_branch,
            "auto_push": auto_push,
            "workflow": "feature_started"
        }

    except (GitError, RuntimeError) as e:
        return {
            "status": "failed",
            "error": str(e),
            "branch_name": branch_name,
            "base_branch": base_branch
        }

def complete_feature_workflow(
    feature_branch: str,
    target_branch: str = "main",
    repo_path: str = ".",
    squash: bool = True,
    delete_branch: bool = True
) -> Dict[str, Union[str, bool, Dict[str, str]]]:
    """Merge a feature branch into the target branch and push the target.

    Rejects invalid feature/target branch names before any git command. With
    ``delete_branch``, the local feature branch is deleted with ``git branch
    -d``; only when that succeeds is ``origin/<feature_branch>`` deleted too.
    A refused local delete (for example after a squash merge, which ``-d``
    does not count as merged) is logged as a warning. Before deleting the
    remote branch, its current tip is fetched and checked against the pushed
    target; the remote delete uses a lease so a concurrent push is preserved.
    The result reports ``branch_deleted`` and ``remote_branch_deleted``.
    """
    feature_branch = validate_branch_name(feature_branch, repo_path=repo_path)
    target_branch = validate_branch_name(target_branch, repo_path=repo_path)

    try:
        # Ensure we're on target branch
        current_branch = run_git_command("branch", "--show-current", repo_path=repo_path)
        if current_branch != target_branch:
            run_git_command("switch", "--", target_branch, repo_path=repo_path)
            log_info(f"Switched to target branch: {target_branch}")

        # Pull latest changes
        run_git_command("pull", "--", "origin", f"refs/heads/{target_branch}", repo_path=repo_path)
        log_info(f"Pulled latest changes from {target_branch}")

        # Merge feature branch
        merge_args = ["merge"]
        if squash:
            merge_args.append("--squash")

        merge_args.extend(["--", f"refs/heads/{feature_branch}"])
        run_git_command(*merge_args, repo_path=repo_path)

        if squash:
            # Commit the squashed changes
            run_git_command("commit", "-m", f"feat: {feature_branch.replace('feature/', '')}", repo_path=repo_path)

        log_info(f"Successfully merged {feature_branch} into {target_branch}")

        # Push changes
        run_git_command("push", "--", "origin", f"refs/heads/{target_branch}", repo_path=repo_path)
        log_info(f"Pushed changes to {target_branch}")

        # Delete feature branch if requested. The merge is already pushed, so a
        # refused delete (for example `branch -d` after a squash merge) is a
        # warning, not a failure.
        branch_deleted = False
        remote_branch_deleted = False
        remote_branch_delete_status = "not_requested"
        if delete_branch:
            remote_branch_delete_status = "kept"
            try:
                run_git_command("branch", "-d", "--", feature_branch, repo_path=repo_path)
                branch_deleted = True
                log_info(f"Deleted local branch: {feature_branch}")
            except subprocess.TimeoutExpired as exc:
                remote_branch_delete_status = "unconfirmed"
                log_warning(
                    f"Merge and push succeeded, but local branch deletion timed out; "
                    f"remote cleanup was not attempted: {exc}"
                )
            except (GitError, RuntimeError) as exc:
                log_warning(
                    f"Merged and pushed {feature_branch}, but could not delete the local "
                    f"branch; delete it manually: {exc}"
                )

            # A local tracking ref can be stale, so local `branch -d` alone is
            # not proof that the current remote tip is merged. Fetch the remote
            # tip and only delete it when the target contains that exact tip.
            if branch_deleted:
                remote_delete_attempted = False
                remote_branch_delete_status = "unconfirmed"
                try:
                    remote_ref = f"refs/remotes/origin/{feature_branch}"
                    run_git_command(
                        "fetch", "--no-tags", "--", "origin",
                        f"+refs/heads/{feature_branch}:{remote_ref}",
                        repo_path=repo_path,
                    )
                    remote_tip = run_git_command(
                        "rev-parse", "--verify", remote_ref, repo_path=repo_path,
                    )
                    unmerged = run_git_command(
                        "rev-list", "--oneline", f"refs/heads/{target_branch}..{remote_ref}",
                        repo_path=repo_path,
                    )
                    if unmerged:
                        remote_branch_delete_status = "kept"
                        log_warning(
                            f"origin/{feature_branch}: remote branch kept because its tip "
                            f"is not merged into {target_branch}; unmerged remote commits: "
                            f"{unmerged}"
                        )
                    else:
                        remote_delete_attempted = True
                        run_git_command(
                            "push", f"--force-with-lease=refs/heads/{feature_branch}:{remote_tip}",
                            "--delete", "--", "origin", f"refs/heads/{feature_branch}",
                            repo_path=repo_path,
                        )
                        remote_branch_deleted = True
                        remote_branch_delete_status = "deleted"
                        log_info(f"Deleted remote branch: origin/{feature_branch}")
                except subprocess.TimeoutExpired as exc:
                    if remote_delete_attempted:
                        try:
                            remote_state = run_git_command(
                                "ls-remote", "--heads", "origin",
                                f"refs/heads/{feature_branch}", repo_path=repo_path,
                            )
                        except (GitError, RuntimeError, subprocess.TimeoutExpired) as verify_exc:
                            remote_state = None
                            log_warning(
                                f"Remote deletion timed out and could not be verified for "
                                f"origin/{feature_branch}: {verify_exc}"
                            )
                        if remote_state == "":
                            remote_branch_deleted = True
                            remote_branch_delete_status = "deleted"
                            log_warning(
                                f"Remote deletion command timed out, but ls-remote confirmed "
                                f"origin/{feature_branch} is absent"
                            )
                        elif remote_state is not None:
                            remote_branch_delete_status = "kept"
                            log_warning(
                                f"Remote deletion command timed out; origin/{feature_branch} "
                                f"still exists: {remote_state}"
                            )
                        else:
                            remote_branch_delete_status = "unconfirmed"
                    else:
                        remote_branch_delete_status = "unconfirmed"
                        log_warning(
                            f"Merge and push succeeded; remote cleanup fetch timed out before "
                            f"deletion was attempted for origin/{feature_branch}: {exc}"
                        )
                except (GitError, RuntimeError) as exc:
                    remote_branch_delete_status = "kept" if remote_delete_attempted else "unconfirmed"
                    log_warning(
                        f"Could not safely delete remote branch origin/{feature_branch}; "
                        f"it was kept: {exc}"
                    )
            else:
                log_warning(
                    f"origin/{feature_branch}: remote branch kept: local branch not "
                    f"fully merged (git branch -d refused); delete it manually once "
                    f"its commits are merged"
                )

        return {
            "status": "success",
            "feature_branch": feature_branch,
            "target_branch": target_branch,
            "squash": squash,
            "delete_branch": delete_branch,
            "branch_deleted": branch_deleted,
            "remote_branch_deleted": remote_branch_deleted,
            "remote_branch_delete_status": remote_branch_delete_status,
            "workflow": "feature_completed"
        }

    except (GitError, RuntimeError) as e:
        return {
            "status": "failed",
            "error": str(e),
            "feature_branch": feature_branch,
            "target_branch": target_branch
        }

def hotfix_workflow(
    hotfix_name: str,
    base_branch: str = "main",
    repo_path: str = ".",
    auto_push: bool = True
) -> Dict[str, Union[str, bool, Dict[str, str]]]:
    """Start a hotfix workflow; reject invalid base branch names."""
    base_branch = validate_branch_name(base_branch, repo_path=repo_path)

    # Validate hotfix name
    validation = validate_branch_naming(f"hotfix/{hotfix_name}")
    if not validation["is_valid"]:
        raise ValueError(f"Invalid hotfix name: {validation['issues']}")

    branch_name = validate_branch_name(f"hotfix/{hotfix_name}", repo_path=repo_path)

    try:
        # Ensure we're on base branch
        current_branch = run_git_command("branch", "--show-current", repo_path=repo_path)
        if current_branch != base_branch:
            run_git_command("switch", "--", base_branch, repo_path=repo_path)
            log_info(f"Switched to base branch: {base_branch}")

        # Pull latest changes
        run_git_command("pull", "--", "origin", f"refs/heads/{base_branch}", repo_path=repo_path)
        log_info(f"Pulled latest changes from {base_branch}")

        # Create hotfix branch
        run_git_command("switch", "-c", branch_name, "--", repo_path=repo_path)
        log_info(f"Created hotfix branch: {branch_name}")

        # Push to remote if requested
        if auto_push:
            run_git_command("push", "-u", "--", "origin", f"refs/heads/{branch_name}", repo_path=repo_path)
            log_info(f"Pushed hotfix branch to remote: origin/{branch_name}")

        return {
            "status": "success",
            "branch_name": branch_name,
            "base_branch": base_branch,
            "auto_push": auto_push,
            "workflow": "hotfix_started"
        }

    except (GitError, RuntimeError) as e:
        return {
            "status": "failed",
            "error": str(e),
            "branch_name": branch_name,
            "base_branch": base_branch
        }

def release_workflow(
    version: str,
    base_branch: str = "main",
    repo_path: str = ".",
    auto_push: bool = True
) -> Dict[str, Union[str, bool, List[str]]]:
    """Create ``release/<version>`` from the base branch with a version commit.

    Rejects invalid base branch names and versions before any git command.
    The version is written to the version files present in ``repo_path``
    (``VERSION``, ``version.txt``, ``setup.py``, ``pyproject.toml``,
    ``package.json``), and only the changed files that git does not ignore
    are staged and committed; they are returned as ``committed_files``.
    Changed files that ``.gitignore`` excludes are rewritten but not
    committed, with a warning. The result is ``status: failed``, with no
    release commit and no push, when a version file cannot be read or
    written, when ``pyproject.toml``'s version cannot be rewritten exactly,
    or when no committable version file changes.
    """
    base_branch = validate_branch_name(base_branch, repo_path=repo_path)

    # Validate version format (semantic versioning, with optional v prefix and pre-release)
    if not re.match(r'^v?\d+\.\d+\.\d+(-rc\.\d+)?$', version):
        raise ValueError("Invalid version format. Use semantic versioning (e.g., 1.0.0 or v2.0.0-rc.1)")

    branch_name = validate_branch_name(f"release/{version}", repo_path=repo_path)
    release_index: Path | None = None
    release_committed = False
    index_path: Path | None = None
    actual_index_mode: int | None = None

    try:
        version_paths = ("VERSION", "version.txt", "setup.py", "pyproject.toml", "package.json")
        index_path = Path(run_git_command("rev-parse", "--git-path", "index", repo_path=repo_path))
        if not index_path.is_absolute():
            index_path = Path(repo_path) / index_path
        index_path = index_path.resolve()
        actual_index_env = {"GIT_INDEX_FILE": str(index_path)}
        if index_path.exists():
            actual_index_mode = stat.S_IMODE(index_path.stat().st_mode)
        current_head = run_git_command("rev-parse", "--verify", "HEAD", repo_path=repo_path)
        staged_version_paths = run_git_command(
            "diff-index", "--cached", "--name-only", "-z", current_head, "--", *version_paths,
            repo_path=repo_path, env=actual_index_env, strip=False,
        ).rstrip("\0").split("\0")
        if staged_version_paths != [""]:
            raise GitError(
                "version files already have staged changes; commit or unstage them before release: "
                + ", ".join(staged_version_paths)
            )
        # Synchronize the caller's real index while Git moves the checkout to
        # the current base. Git can preserve unrelated staged work and update
        # entries changed by the pull; doing this with a private index would
        # leave the caller's real index based on the old HEAD.
        current_branch = run_git_command("branch", "--show-current", repo_path=repo_path)
        if current_branch != base_branch:
            run_git_command("switch", "--", base_branch, repo_path=repo_path)
            log_info(f"Switched to base branch: {base_branch}")

        # Pull latest changes
        run_git_command(
            "pull", "--", "origin", f"refs/heads/{base_branch}",
            repo_path=repo_path,
        )
        log_info(f"Pulled latest changes from {base_branch}")

        # Create the release-only index from the now-synchronized caller
        # index. The caller keeps all staged work while the release commit
        # stages only its explicit version-file pathspec.
        current_head = run_git_command("rev-parse", "--verify", "HEAD", repo_path=repo_path)
        index_path = Path(run_git_command("rev-parse", "--git-path", "index", repo_path=repo_path))
        if not index_path.is_absolute():
            index_path = Path(repo_path) / index_path
        index_path = index_path.resolve()
        fd, index_name = tempfile.mkstemp(prefix="siege-release-index-", dir=index_path.parent)
        os.close(fd)
        release_index = Path(index_name)
        if index_path.is_file():
            release_index.write_bytes(index_path.read_bytes())
            os.chmod(release_index, stat.S_IMODE(index_path.stat().st_mode))
        else:
            release_index.unlink()
            run_git_command("read-tree", current_head, repo_path=repo_path, env={"GIT_INDEX_FILE": str(release_index)})
        release_env = {"GIT_INDEX_FILE": str(release_index)}

        existing_release_branch = run_git_command(
            "branch", "--list", "--", branch_name, repo_path=repo_path, env=release_env,
        )
        if existing_release_branch:
            raise GitError(f"Release branch already exists: {branch_name}")

        # Keep release staging isolated from caller staging and files staged
        # concurrently by hooks. The original index is never replaced.
        version_snapshots = {}
        for name in version_paths:
            path = Path(repo_path) / name
            if not path.is_file():
                continue
            link_target = os.readlink(path) if path.is_symlink() else None
            target_path = path.resolve(strict=True) if link_target is not None else path
            snapshot_stat = target_path.stat()
            version_snapshots[name] = (
                target_path.read_bytes(),
                stat.S_IMODE(snapshot_stat.st_mode),
                link_target,
            )
        release_branch_created = False
        release_base_head = None

        # Update version files if they exist
        try:
            changed_files = _update_version_files(version, repo_path)
        except (OSError, ValueError) as exc:
            raise GitError(f"Could not update the version files for {version}: {exc}") from exc

        # Stage and commit only the version files changed here, by pathspec,
        # so untracked files and changes the caller had already staged in
        # other files stay out of the release commit. Ignored files are left
        # out: `git add` refuses them, and they are not meant to be committed.
        ignored = set(run_git_command(
            "check-ignore", "--", *changed_files, repo_path=repo_path, check=False,
            env=release_env,
        ).splitlines()) if changed_files else set()
        for filename in changed_files:
            if filename in ignored:
                log_warning(
                    f"{filename} is ignored by git: it was updated to {version} "
                    f"but is not committed"
                )
        committed_files = [name for name in changed_files if name not in ignored]
        if not committed_files:
            raise GitError(
                f"No committed version file changed for {version}; nothing to commit"
            )

        # Do not create a release branch until all version files are known to
        # be writable and at least one non-ignored version change can commit.
        run_git_command("switch", "-c", branch_name, "--", repo_path=repo_path, env=release_env)
        release_branch_created = True
        log_info(f"Created release branch: {branch_name}")
        release_base_head = run_git_command("rev-parse", "--verify", "HEAD", repo_path=repo_path)
        run_git_command("add", "--", *committed_files, repo_path=repo_path, env=release_env)
        try:
            run_git_command(
                "commit", "-m", f"chore: prepare release {version}", "--", *committed_files,
                repo_path=repo_path, env=release_env,
            )
        except subprocess.TimeoutExpired as timeout:
            # A slow post-commit hook can time out after Git has already moved
            # HEAD. Verify the commit before deciding whether rollback is safe.
            current_head = run_git_command("rev-parse", "--verify", "HEAD", repo_path=repo_path)
            if current_head == release_base_head:
                raise GitError(
                    "release commit timed out before HEAD advanced; isolated index was preserved"
                ) from timeout
            release_committed = True
            log_warning("Release commit timed out after HEAD advanced; verifying its tree")
        current_head = run_git_command("rev-parse", "--verify", "HEAD", repo_path=repo_path)
        if current_head != release_base_head:
            release_committed = True
        else:
            raise GitError("release commit finished without advancing HEAD")
        paths = run_git_command(
            "diff-tree", "--no-commit-id", "--name-only", "-r", "-z", "HEAD",
            repo_path=repo_path, strip=False,
        ).rstrip("\0").split("\0")
        staged_release_paths = run_git_command(
            "diff-index", "--cached", "--name-only", "-z", release_base_head,
            "--", *paths, repo_path=repo_path, env=actual_index_env,
            strip=False,
        ).rstrip("\0").split("\0")
        concurrently_staged = {path for path in staged_release_paths if path}
        for filename in paths:
            if filename in concurrently_staged:
                log_warning(
                    f"Kept caller-staged change for {filename}; release commit is recorded in HEAD"
                )
                continue
            tree_entry = run_git_command(
                "ls-tree", "-z", "HEAD", "--", filename,
                repo_path=repo_path, env=release_env, strip=False,
            ).rstrip("\0")
            if not tree_entry:
                run_git_command(
                    "update-index", "--force-remove", "--", filename,
                    repo_path=repo_path, env=actual_index_env,
                )
                continue
            metadata, path = tree_entry.split("\t", 1)
            mode, _kind, oid = metadata.split()
            run_git_command(
                "update-index", "--add", "--cacheinfo", mode, oid, path,
                repo_path=repo_path, env=actual_index_env,
            )
        if set(paths) != set(committed_files):
            raise GitError(
                "release commit contains paths outside the version-file set; "
                f"expected {sorted(committed_files)}, found {sorted(paths)}"
            )
        release_committed = True
        log_info(f"Committed version {version} changes: {', '.join(committed_files)}")

        # Push to remote if requested
        if auto_push:
            run_git_command("push", "-u", "--", "origin", f"refs/heads/{branch_name}", repo_path=repo_path)
            log_info(f"Pushed release branch to remote: origin/{branch_name}")

        return {
            "status": "success",
            "branch_name": branch_name,
            "version": version,
            "base_branch": base_branch,
            "auto_push": auto_push,
            "committed_files": committed_files,
            "workflow": "release_started"
        }

    except (GitError, RuntimeError, OSError, subprocess.TimeoutExpired) as e:
        # A failed attempt before its release commit must be retryable and must
        # leave the caller's existing version-file/index state intact. Once a
        # commit exists, keep the release branch so a push can be retried.
        if "version_snapshots" in locals() and not locals().get("release_committed", False):
            cleanup_errors = []
            for name, (content, mode, link_target) in version_snapshots.items():
                path = Path(repo_path) / name
                try:
                    if link_target is not None:
                        if not path.is_symlink() or os.readlink(path) != link_target:
                            raise GitError(f"{name} no longer points to its original symlink target")
                        restore_path = path.resolve(strict=True)
                    else:
                        restore_path = path
                    if restore_path.read_bytes() == content and stat.S_IMODE(restore_path.stat().st_mode) == mode:
                        continue
                    with atomic_write_path(restore_path, mode=mode) as temporary:
                        temporary.write_bytes(content)
                except (OSError, GitError, RuntimeError) as cleanup_exc:
                    cleanup_errors.append(f"restore {name}: {cleanup_exc}")
            if locals().get("release_branch_created", False):
                switched_back = False
                try:
                    run_git_command("switch", "--", base_branch, repo_path=repo_path)
                    switched_back = True
                except (GitError, RuntimeError, OSError) as cleanup_exc:
                    cleanup_errors.append(f"switch to {base_branch}: {cleanup_exc}")
                if switched_back:
                    try:
                        run_git_command(
                            "branch", "-D", "--", branch_name, repo_path=repo_path,
                            env=locals().get("release_env"),
                        )
                    except (GitError, RuntimeError, OSError) as cleanup_exc:
                        cleanup_errors.append(f"delete {branch_name}: {cleanup_exc}")
            if cleanup_errors:
                e = GitError(f"{e}; cleanup incomplete: {'; '.join(cleanup_errors)}")
        if release_index is not None and release_index.exists():
            if Path(f"{release_index}.lock").exists():
                log_warning(
                    f"Isolated release index lock left for recovery at {release_index}.lock; "
                    "the caller index is unchanged"
                )
            else:
                release_index.unlink(missing_ok=True)
        return {
            "status": "pending_push" if release_committed else "failed",
            "error": str(e),
            "branch_name": branch_name,
            "version": version,
            "base_branch": base_branch
        }
    finally:
        if release_index is not None and release_index.exists() and not Path(f"{release_index}.lock").exists():
            release_index.unlink(missing_ok=True)
        if actual_index_mode is not None and index_path is not None and index_path.exists():
            try:
                index_path.chmod(actual_index_mode)
            except OSError as cleanup_exc:
                log_warning(f"Could not restore caller index permissions: {cleanup_exc}")

# A line assigning a string to a key named exactly ``version``, possibly
# dotted (``project.version = ...``): ``python_version`` and
# ``target-version`` do not match. Which table the line belongs to is decided
# by parsing the result, not by this pattern.
_TOML_VERSION_ASSIGNMENT = re.compile(
    r"""^[ \t]*(?:[A-Za-z0-9_-]+[ \t]*\.[ \t]*)*(?:version|"version")[ \t]*=[ \t]*"""
    r"""(?P<quote>\"\"\"|'''|"|')(?P<value>[^\n]*?)(?P=quote)"""
)
_PYPROJECT_VERSION_KEYS = (("project", "version"), ("tool", "poetry", "version"))


def _toml_value(document: dict, path: tuple) -> Any:
    for key in path:
        if not isinstance(document, dict) or key not in document:
            return None
        document = document[key]
    return document


def _toml_equivalent(left: Any, right: Any) -> bool:
    """Compare TOML values while treating equivalent NaNs as unchanged."""
    if type(left) is not type(right):
        return False
    if isinstance(left, float) and math.isnan(left) and math.isnan(right):
        return True
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(
            _toml_equivalent(left[key], right[key]) for key in left
        )
    if isinstance(left, list):
        return len(left) == len(right) and all(
            _toml_equivalent(a, b) for a, b in zip(left, right)
        )
    return left == right


def _set_pyproject_version(content: str, version: str) -> str:
    """Set ``project.version`` and ``tool.poetry.version`` to ``version``.

    Each declared string version is rewritten in place on the line that
    assigns it, keeping the quote style, comments and every other byte. A
    candidate line is accepted only if parsing the result with ``tomllib``
    shows that exactly that key changed, to ``version``, and nothing else,
    so ``version`` keys in other tables (including ``[[array]]`` tables and
    text inside multi-line strings) are never rewritten. A ``dynamic`` or
    absent version is left alone.

    Raises:
        ValueError: ``content`` is not valid TOML, or a declared version is
            not assigned on a line of its own (for example inside an inline
            table), so it cannot be rewritten exactly.
    """
    document = tomllib.loads(content)
    lines = content.splitlines(keepends=True)
    for path in _PYPROJECT_VERSION_KEYS:
        declared = _toml_value(document, path)
        if not isinstance(declared, str) or declared == version:
            continue
        expected = copy.deepcopy(document)
        _toml_value(expected, path[:-1])[path[-1]] = version
        for index, line in enumerate(lines):
            match = _TOML_VERSION_ASSIGNMENT.match(line)
            if not match:
                continue
            candidate = (
                lines[:index]
                + [line[:match.start("value")] + version + line[match.end("value"):]]
                + lines[index + 1:]
            )
            try:
                parsed = tomllib.loads("".join(candidate))
            except tomllib.TOMLDecodeError:
                continue
            if _toml_equivalent(parsed, expected):
                lines, document = candidate, parsed
                break
        else:
            raise ValueError(
                f"pyproject.toml declares {'.'.join(path)} = {declared!r}, but no "
                f"line assigns it on its own; update it by hand"
            )
    return "".join(lines)


def _update_version_files(version: str, repo_path: str) -> List[str]:
    """Update common version files and return the names of those changed.

    Every new content is computed before any file is written, and only files
    whose content actually changes are written and returned, so the caller
    can stage exactly those files.

    Raises:
        OSError: A version file cannot be read or written.
        ValueError: A version file cannot be decoded, or ``pyproject.toml``
            is not valid TOML or its version cannot be rewritten exactly
            (see ``_set_pyproject_version``). Nothing is written.
    """

    version_files = [
        "VERSION",
        "version.txt",
        "setup.py",
        "pyproject.toml",
        "package.json"
    ]

    root = Path(repo_path).resolve(strict=True)
    updates: Dict[str, tuple[Path, str]] = {}
    for filename in version_files:
        file_path = root / filename
        if not file_path.exists():
            continue
        # Preserve CRLF files byte-for-byte outside the edited value. Text
        # mode performs universal-newline conversion on some platforms.
        content = file_path.read_bytes().decode("utf-8")

        # Update version in different file formats
        if filename in ["VERSION", "version.txt"]:
            updated = version + "\n"
        elif filename == "setup.py":
            # The lookbehind skips keywords such as python_version=.
            updated = re.sub(r"(?<![\w.])version=['\"][^'\"]*['\"]", f"version='{version}'", content)
        elif filename == "pyproject.toml":
            updated = _set_pyproject_version(content, version)
        else:  # package.json
            updated = re.sub(r'"version": "[^"]*"', f'"version": "{version}"', content)

        if updated != content:
            target_path = file_path.resolve(strict=True)
            try:
                target_name = target_path.relative_to(root).as_posix()
            except ValueError as exc:
                raise ValueError(
                    f"version file {filename} resolves outside the repository"
                ) from exc
            updates[target_name] = (target_path, updated)

    for filename, (file_path, updated) in updates.items():
        mode = stat.S_IMODE(file_path.stat().st_mode)
        with atomic_write_path(file_path, mode=mode) as temporary:
            temporary.write_bytes(updated.encode("utf-8"))
        log_info(f"Updated version in {filename}")
    return list(updates)

def get_workflow_status(repo_path: str = ".") -> Dict[str, Union[str, List[str], Dict[str, str]]]:
    """Get the current workflow status of the repository."""

    try:
        current_branch = run_git_command("branch", "--show-current", repo_path=repo_path)

        # Determine workflow type based on branch name
        if current_branch.startswith("feature/"):
            workflow_type = "feature_development"
            workflow_name = current_branch.replace("feature/", "")
        elif current_branch.startswith("hotfix/"):
            workflow_type = "hotfix"
            workflow_name = current_branch.replace("hotfix/", "")
        elif current_branch.startswith("release/"):
            workflow_type = "release"
            workflow_name = current_branch.replace("release/", "")
        elif current_branch in ["main", "master"]:
            workflow_type = "main_branch"
            workflow_name = current_branch
        else:
            workflow_type = "other"
            workflow_name = current_branch

        # Get workflow-specific information
        workflow_info = {
            "current_branch": current_branch,
            "workflow_type": workflow_type,
            "workflow_name": workflow_name,
            "status": "active"
        }

        if workflow_type in ["feature_development", "hotfix", "release"]:
            # Get ahead/behind info
            try:
                ahead_behind = run_git_command("rev-list", "--count", "--left-right", "refs/heads/main...HEAD", "--", repo_path=repo_path)
                behind, ahead = ahead_behind.split()
                workflow_info.update({
                    "commits_ahead": int(ahead),
                    "commits_behind": int(behind),
                    "ready_for_merge": int(ahead) > 0 and int(behind) == 0
                })
            except (GitError, RuntimeError, ValueError) as exc:
                log_warning(f"Could not determine ahead/behind counts: {exc}")
                workflow_info.update({
                    "commits_ahead": None,
                    "commits_behind": None,
                    "ready_for_merge": None
                })

        return workflow_info

    except (GitError, RuntimeError) as e:
        return {
            "status": "error",
            "error": str(e),
            "current_branch": "unknown",
            "workflow_type": "unknown"
        }
