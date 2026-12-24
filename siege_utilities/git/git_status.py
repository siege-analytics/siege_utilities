"""
Git status utilities for repository information and reporting.
Comprehensive repository state analysis and monitoring.
"""

import logging
from pathlib import Path
from typing import List, Dict, Optional, Union
from datetime import datetime

from siege_utilities.exceptions import GitError
from ._utils import run_git_command

__all__ = [
    'get_branch_info',
    'get_file_status',
    'get_log_summary',
    'get_remote_info',
    'get_repository_size',
    'get_repository_status',
    'get_stash_list',
    'get_tag_list',
]

log = logging.getLogger(__name__)

def get_repository_status(repo_path: str = ".") -> Dict[str, Union[str, int, bool]]:
    """Get comprehensive repository status information.

    Raises
    ------
    ValueError
        If *repo_path* is not a git repository.
    GitError
        If any git command fails while gathering status.
    """

    repo_path = Path(repo_path).resolve()

    if not (repo_path / ".git").exists():
        raise ValueError(f"Not a git repository: {repo_path}")

    # Basic repository info. `git branch --show-current` prints the branch
    # name on a branch and *nothing* in a detached-HEAD state, so an empty
    # result means detached (the old `"HEAD" in current_branch` check never
    # matched and always reported attached, #1568).
    current_branch = run_git_command("branch", "--show-current", repo_path=repo_path)
    is_detached = current_branch == ""

    # Working directory status. strip=False preserves the leading status
    # column: `git status --porcelain` lines are "XY filename" where a
    # worktree-only change begins with a space (" M file"); stripping would
    # shift the first line's columns and miscount staged vs unstaged.
    status_output = run_git_command(
        "status", "--porcelain", repo_path=repo_path, strip=False
    )
    status_lines = [line for line in status_output.split('\n') if line.strip()]

    # Unmerged (conflict) codes per `git status` porcelain v1. Counted on
    # their own so a conflicted tree is never reported clean (#1568) and so
    # codes like AA/DD are not also double-counted as staged/unstaged.
    _CONFLICT_CODES = {'DD', 'AU', 'UD', 'UA', 'DU', 'AA', 'UU'}

    staged_files = 0
    unstaged_files = 0
    untracked_files = 0
    conflicted_files = 0
    for line in status_lines:
        code = line[:2]
        if code == '??':
            untracked_files += 1
        elif code in _CONFLICT_CODES:
            conflicted_files += 1
        else:
            # 'T' = typechange, 'C' = copied, both real changes the old code
            # dropped silently.
            if code[0] in 'AMDRTC':
                staged_files += 1
            if code[1] in 'AMDT':
                unstaged_files += 1

    # Get commit info
    try:
        last_commit_hash = run_git_command("rev-parse", "HEAD", repo_path=repo_path)[:7]
        last_commit_date = run_git_command("log", "-1", "--format=%cd", "--date=short", repo_path=repo_path)
        last_commit_author = run_git_command("log", "-1", "--format=%an", repo_path=repo_path)
        last_commit_message = run_git_command("log", "-1", "--format=%s", repo_path=repo_path)
    except (GitError, RuntimeError) as exc:
        raise GitError(
            f"Could not retrieve last commit info for {repo_path}: {exc}"
        ) from exc

    # Get remote info
    try:
        remote_url = run_git_command(
            "config",
            "--get",
            "remote.origin.url",
            repo_path=repo_path,
            check=False,
        )
        if remote_url == "":
            remote_url = None
        upstream_branch = run_git_command("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}", repo_path=repo_path, check=False)
        if upstream_branch == "":
            upstream_branch = None
    except (GitError, RuntimeError) as exc:
        raise GitError(
            f"Could not retrieve remote info for {repo_path}: {exc}"
        ) from exc
    
    # Get ahead/behind info
    ahead_behind = "0 0"
    if upstream_branch:
        try:
            ahead_behind = run_git_command("rev-list", "--count", "--left-right", f"{upstream_branch}...HEAD", repo_path=repo_path)
        except (GitError, RuntimeError) as exc:
            log.warning("Could not determine ahead/behind for %s: %s", upstream_branch, exc)
            ahead_behind = "0 0"
    
    behind, ahead = ahead_behind.split()

    return {
        "repository_path": str(repo_path),
        "current_branch": current_branch,
        "is_detached": is_detached,
        "staged_files": staged_files,
        "unstaged_files": unstaged_files,
        "untracked_files": untracked_files,
        "conflicted_files": conflicted_files,
        "total_changes": staged_files + unstaged_files + untracked_files + conflicted_files,
        "last_commit": {
            "hash": last_commit_hash,
            "date": last_commit_date,
            "author": last_commit_author,
            "message": last_commit_message
        },
        "remote": {
            "url": remote_url,
            "upstream_branch": upstream_branch,
            "ahead": int(ahead),
            "behind": int(behind)
        },
        "working_directory_clean": (
            staged_files + unstaged_files + untracked_files + conflicted_files == 0
        ),
        "last_updated": datetime.now().isoformat()
    }

def get_branch_info(repo_path: str = ".") -> Dict[str, Union[str, List[str], int]]:
    """Get detailed information about all branches.

    Raises
    ------
    GitError
        If any git command fails while gathering branch info.
    """

    # Local branches
    local_branches = run_git_command("branch", "--list", "--format=%(refname:short)|%(upstream:short)|%(upstream:track)", repo_path=repo_path)

    branches = []
    for line in local_branches.split('\n'):
        if line.strip():
            parts = line.split('|')
            branch_name = parts[0]
            upstream = parts[1] if len(parts) > 1 and parts[1] else None
            tracking = parts[2] if len(parts) > 2 and parts[2] else None

            # Get branch details
            try:
                last_commit = run_git_command("log", "-1", "--format=%H|%cd|%an|%s", "--date=short", branch_name, repo_path=repo_path)
            except (GitError, RuntimeError) as exc:
                raise GitError(
                    f"Could not retrieve commit info for branch {branch_name}: {exc}"
                ) from exc
            if last_commit:
                hash_part, date, author, message = last_commit.split('|', 3)
                branches.append({
                    "name": branch_name,
                    "upstream": upstream,
                    "tracking": tracking,
                    "last_commit": {
                        "hash": hash_part[:7],
                        "date": date,
                        "author": author,
                        "message": message
                    }
                })
    
    # Remote branches
    remote_branches = run_git_command("branch", "-r", "--format=%(refname:short)", repo_path=repo_path)
    remote_branch_list = [branch.strip() for branch in remote_branches.split('\n') if branch.strip()]

    # Current branch
    current_branch = run_git_command("branch", "--show-current", repo_path=repo_path)

    return {
        "current_branch": current_branch,
        "local_branches": branches,
        "remote_branches": remote_branch_list,
        "total_local_branches": len(branches),
        "total_remote_branches": len(remote_branch_list)
    }

def get_remote_info(repo_path: str = ".") -> Dict[str, Union[str, List[Dict[str, str]]]]:
    """Get information about remote repositories.

    Raises
    ------
    GitError
        If any git command fails while gathering remote info.
    """

    # Get remote names
    remotes = run_git_command("remote", repo_path=repo_path)
    remote_list = [remote.strip() for remote in remotes.split('\n') if remote.strip()]

    remote_info = []
    for remote_name in remote_list:
        try:
            url = run_git_command("config", "--get", f"remote.{remote_name}.url", repo_path=repo_path)
        except (GitError, RuntimeError) as exc:
            raise GitError(
                f"Could not retrieve URL for remote {remote_name}: {exc}"
            ) from exc

        # Get fetch and push URLs if different
        fetch_url = run_git_command("config", "--get", f"remote.{remote_name}.fetch", repo_path=repo_path, check=False)
        push_url = run_git_command("config", "--get", f"remote.{remote_name}.push", repo_path=repo_path, check=False)

        remote_info.append({
            "name": remote_name,
            "url": url,
            "fetch_url": fetch_url if fetch_url else url,
            "push_url": push_url if push_url else url
        })
    
    return {
        "remotes": remote_info,
        "total_remotes": len(remote_info),
        "default_remote": "origin" if "origin" in remote_list else remote_list[0] if remote_list else None
    }

def get_stash_list(repo_path: str = ".") -> List[Dict[str, str]]:
    """Get list of stashed changes.

    Raises
    ------
    GitError
        If the git stash list command fails.
    """
    try:
        stash_output = run_git_command("stash", "list", "--format=%gd|%cd|%s", "--date=short", repo_path=repo_path)
        
        stashes = []
        for line in stash_output.split('\n'):
            if line.strip():
                parts = line.split('|', 2)
                if len(parts) == 3:
                    stash_ref, date, message = parts
                    stashes.append({
                        "ref": stash_ref,
                        "date": date,
                        "message": message
                    })
        
        return stashes
    except (GitError, RuntimeError) as exc:
        raise GitError(f"Could not retrieve stash list: {exc}") from exc

def get_tag_list(repo_path: str = ".") -> List[Dict[str, str]]:
    """Get list of tags with details.

    Raises
    ------
    GitError
        If the git tag list command fails.
    """
    try:
        tag_output = run_git_command("tag", "--format=%(refname:short)|%(creatordate:short)|%(creator)", repo_path=repo_path)
        
        tags = []
        for line in tag_output.split('\n'):
            if line.strip():
                parts = line.split('|', 2)
                if len(parts) == 3:
                    tag_name, date, author = parts
                    tags.append({
                        "name": tag_name,
                        "date": date,
                        "author": author
                    })
        
        return tags
    except (GitError, RuntimeError) as exc:
        raise GitError(f"Could not retrieve tag list: {exc}") from exc

def get_log_summary(
    since: Optional[str] = None,
    until: Optional[str] = None,
    author: Optional[str] = None,
    repo_path: str = ".",
    max_count: int = 100
) -> Dict[str, Union[int, List[Dict[str, str]]]]:
    """Get a summary of commit logs with filtering options.

    Raises
    ------
    GitError
        If the git log command fails.
    """

    log_args = ["log", f"--max-count={max_count}", "--format=%H|%cd|%an|%s", "--date=short"]

    if since:
        log_args.extend(["--since", since])
    if until:
        log_args.extend(["--until", until])
    if author:
        log_args.extend(["--author", author])

    try:
        log_output = run_git_command(*log_args, repo_path=repo_path)
    except (GitError, RuntimeError) as exc:
        raise GitError(f"Could not retrieve commit log: {exc}") from exc

    commits = []
    for line in log_output.split('\n'):
        if line.strip():
            parts = line.split('|', 3)
            if len(parts) == 4:
                hash_full, date, author_name, message = parts
                commits.append({
                    "hash": hash_full[:7],
                    "hash_full": hash_full,
                    "date": date,
                    "author": author_name,
                    "message": message
                })

    return {
        "total_commits": len(commits),
        "commits": commits,
        "filters": {
            "since": since,
            "until": until,
            "author": author,
            "max_count": max_count
        }
    }

def get_file_status(repo_path: str = ".") -> Dict[str, List[str]]:
    """Get detailed status of all files in the repository.

    Raises
    ------
    GitError
        If the git status command fails.
    """
    try:
        # strip=False preserves the leading status column: porcelain lines are
        # "XY filename" where a worktree-only change starts with a space
        # (" M file"); stripping would shift the first line's columns and both
        # misclassify it and corrupt its filepath slice.
        status_output = run_git_command(
            "status", "--porcelain", repo_path=repo_path, strip=False
        )
    except (GitError, RuntimeError) as exc:
        raise GitError(f"Could not retrieve file status: {exc}") from exc

    files = {
        "staged": [],
        "unstaged": [],
        "untracked": [],
        "renamed": [],
        "deleted": [],
        "conflicted": [],
    }

    # `git status --porcelain` encodes the index (staged) state in column X
    # and the worktree (unstaged) state in column Y. The old code keyed off
    # column X with an elif-chain, so a file changed in both (e.g. "MM") only
    # ever reached one bucket, and the `deleted` bucket was never populated —
    # deletions landed in staged/unstaged instead (#1568). Classify each
    # column independently so an MM file appears in both staged and unstaged
    # and every deletion (staged "D " or worktree " D") lands in `deleted`.
    _CONFLICT_CODES = {'DD', 'AU', 'UD', 'UA', 'DU', 'AA', 'UU'}

    for line in status_output.split('\n'):
        if not line.strip():
            continue
        status = line[:2]
        filepath = line[3:]
        x, y = status[0], status[1]

        if status == '??':
            files["untracked"].append(filepath)
            continue
        if status in _CONFLICT_CODES:
            files["conflicted"].append(filepath)
            continue

        # Index (staged) side.
        if x in ('R', 'C'):
            files["renamed"].append(filepath)
        elif x == 'D':
            files["deleted"].append(filepath)
        elif x in ('A', 'M', 'T'):
            files["staged"].append(filepath)

        # Worktree (unstaged) side.
        if y == 'D':
            if filepath not in files["deleted"]:
                files["deleted"].append(filepath)
        elif y in ('M', 'T'):
            files["unstaged"].append(filepath)

    return files

def get_repository_size(repo_path: str = ".") -> Dict[str, Union[int, str]]:
    """Get repository size information.

    Raises
    ------
    GitError
        If repository size cannot be calculated.
    """

    repo_path = Path(repo_path).resolve()

    try:
        # Get .git directory size
        git_dir = repo_path / ".git"
        git_size = sum(f.stat().st_size for f in git_dir.rglob('*') if f.is_file())

        # Get working directory size (excluding .git)
        working_size = 0
        for f in repo_path.rglob('*'):
            if f.is_file() and '.git' not in f.parts:
                working_size += f.stat().st_size

        return {
            "git_directory_size_bytes": git_size,
            "git_directory_size_mb": round(git_size / (1024 * 1024), 2),
            "working_directory_size_bytes": working_size,
            "working_directory_size_mb": round(working_size / (1024 * 1024), 2),
            "total_size_bytes": git_size + working_size,
            "total_size_mb": round((git_size + working_size) / (1024 * 1024), 2)
        }
    except OSError as exc:
        raise GitError(
            f"Could not calculate repository size for {repo_path}: {exc}"
        ) from exc
