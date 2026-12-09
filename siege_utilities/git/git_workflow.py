"""
Git workflow utilities for automated git operations and best practices.
Standardized workflows for feature development, releases, and hotfixes.
"""

from pathlib import Path
from typing import List, Dict, Optional, Union
import re

from siege_utilities.core.logging import log_info, log_warning
from siege_utilities.exceptions import GitError
from .validation import validate_branch_name
from ._utils import run_git_command

__all__ = [
    'validate_branch_naming',
    'enforce_commit_conventions',
    'start_feature_workflow',
    'complete_feature_workflow',
    'hotfix_workflow',
    'release_workflow',
    'get_workflow_status',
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

    # Check for imperative mood
    first_word = commit_message.split(':')[0].split('(')[-1] if ':' in commit_message else ""
    if first_word and first_word.endswith('s'):  # Simple check for imperative vs present tense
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
    """Complete a feature workflow; reject invalid feature/target branch names."""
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
        # warning, not a failure: reporting failure would invite a repeat merge.
        branch_deleted = False
        if delete_branch:
            try:
                run_git_command("branch", "-d", "--", feature_branch, repo_path=repo_path)
                branch_deleted = True
                log_info(f"Deleted local branch: {feature_branch}")
            except (GitError, RuntimeError) as exc:
                log_warning(
                    f"Merged and pushed {feature_branch}, but could not delete the local "
                    f"branch; delete it manually: {exc}"
                )

            # Delete remote branch
            try:
                run_git_command("push", "--delete", "--", "origin", f"refs/heads/{feature_branch}", repo_path=repo_path)
                log_info(f"Deleted remote branch: origin/{feature_branch}")
            except (GitError, RuntimeError) as exc:
                log_warning(f"Could not delete remote branch: origin/{feature_branch}: {exc}")

        return {
            "status": "success",
            "feature_branch": feature_branch,
            "target_branch": target_branch,
            "squash": squash,
            "delete_branch": delete_branch,
            "branch_deleted": branch_deleted,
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
) -> Dict[str, Union[str, bool, Dict[str, str]]]:
    """Start a release workflow; reject invalid base branch names."""
    base_branch = validate_branch_name(base_branch, repo_path=repo_path)

    # Validate version format (semantic versioning, with optional v prefix and pre-release)
    if not re.match(r'^v?\d+\.\d+\.\d+(-rc\.\d+)?$', version):
        raise ValueError("Invalid version format. Use semantic versioning (e.g., 1.0.0 or v2.0.0-rc.1)")

    branch_name = validate_branch_name(f"release/{version}", repo_path=repo_path)

    try:
        # Ensure we're on base branch
        current_branch = run_git_command("branch", "--show-current", repo_path=repo_path)
        if current_branch != base_branch:
            run_git_command("switch", "--", base_branch, repo_path=repo_path)
            log_info(f"Switched to base branch: {base_branch}")

        # Pull latest changes
        run_git_command("pull", "--", "origin", f"refs/heads/{base_branch}", repo_path=repo_path)
        log_info(f"Pulled latest changes from {base_branch}")

        # Create release branch
        run_git_command("switch", "-c", branch_name, "--", repo_path=repo_path)
        log_info(f"Created release branch: {branch_name}")

        # Update version files if they exist
        changed_files = _update_version_files(version, repo_path) or []

        # Commit only the version files changed here. The pathspec keeps
        # untracked files and anything the caller had already staged out of
        # the release commit.
        if changed_files:
            run_git_command("add", "--", *changed_files, repo_path=repo_path)
            run_git_command(
                "commit", "-m", f"chore: prepare release {version}", "--", *changed_files,
                repo_path=repo_path,
            )
            log_info(f"Committed version {version} changes: {', '.join(changed_files)}")
        else:
            log_warning(
                f"No version file was changed for {version}; the release branch "
                f"has no release commit"
            )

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
            "committed_files": changed_files,
            "workflow": "release_started"
        }

    except (GitError, RuntimeError) as e:
        return {
            "status": "failed",
            "error": str(e),
            "branch_name": branch_name,
            "version": version,
            "base_branch": base_branch
        }

# A TOML table header such as ``[project]`` or ``[tool.poetry]`` (not ``[[array]]``).
_TOML_TABLE = re.compile(r"^\s*\[\s*([^\[\]]+?)\s*\]\s*(?:#.*)?$")
# The bare ``version`` key: ``python_version`` and ``target-version`` do not match.
_TOML_VERSION = re.compile(r"""^(\s*version\s*=\s*)(["'])[^"']*\2""")
_PYPROJECT_VERSION_TABLES = {"project", "tool.poetry"}


def _set_pyproject_version(content: str, version: str) -> str:
    """Set ``version`` in the ``[project]`` and ``[tool.poetry]`` tables only.

    Other keys that end in ``version`` (``python_version``, ``target-version``)
    and ``version`` keys in other tables are left unchanged, as is a project
    whose version is ``dynamic``.
    """
    lines = content.splitlines(keepends=True)
    table = None
    for index, line in enumerate(lines):
        header = _TOML_TABLE.match(line)
        if header:
            table = header.group(1)
            continue
        if table in _PYPROJECT_VERSION_TABLES:
            lines[index] = _TOML_VERSION.sub(
                lambda m: f"{m.group(1)}{m.group(2)}{version}{m.group(2)}", line, count=1,
            )
    return "".join(lines)


def _update_version_files(version: str, repo_path: str) -> List[str]:
    """Update common version files and return the names of those changed.

    Only files whose content actually changes are written and returned, so
    the caller can stage exactly those files.
    """

    version_files = [
        "VERSION",
        "version.txt",
        "setup.py",
        "pyproject.toml",
        "package.json"
    ]

    changed: List[str] = []
    for filename in version_files:
        file_path = Path(repo_path) / filename
        if file_path.exists():
            try:
                content = file_path.read_text()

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
                    file_path.write_text(updated)
                    changed.append(filename)
                    log_info(f"Updated version in {filename}")
            except (OSError, ValueError) as e:
                log_warning(f"Could not update {filename}: {e}")
    return changed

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
