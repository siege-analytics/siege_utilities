"""
Branch analysis utilities for git repositories.
Based on the Change-Agent-AI branch status generator.
"""

import logging
import re
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Optional

from siege_utilities.core.logging import log_info
from siege_utilities.exceptions import GitError
from ._utils import run_git_command

__all__ = [
    'analyze_branch_status',
    'categorize_commits',
    'generate_branch_report',
    'get_commit_history',
    'get_file_changes',
    'get_file_stats',
    'resolve_base_branch',
]

log = logging.getLogger(__name__)

# Candidate base branches, in priority order, used when the caller does not
# name one and the remote HEAD cannot be resolved.
_BASE_BRANCH_CANDIDATES = ("main", "master", "develop")


def resolve_base_branch(repo_path, explicit: Optional[str] = None) -> Optional[str]:
    """Resolve the branch to compare a feature branch against.

    The old code hard-coded ``main``; on a repository whose base is ``master``
    (or ``develop``) ``main...HEAD`` failed, was swallowed to 0/0, and the
    report declared "READY FOR MERGE" (#1575). This resolves the real base:

    1. an explicit *explicit* branch, if given and it exists;
    2. the remote default (``refs/remotes/origin/HEAD`` → ``origin/<name>``);
    3. the first of main/master/develop that exists locally or on origin.

    Returns ``None`` when no base branch can be found, so callers can report
    "unknown" instead of a misleading clean/ready result.
    """
    def _exists(ref: str) -> bool:
        return run_git_command(
            "rev-parse", "--verify", "--quiet", ref,
            repo_path=repo_path, check=False,
        ) != ""

    if explicit:
        if _exists(explicit) or _exists(f"refs/remotes/origin/{explicit}"):
            return explicit
        return None

    remote_head = run_git_command(
        "symbolic-ref", "--short", "refs/remotes/origin/HEAD",
        repo_path=repo_path, check=False,
    )
    if remote_head:
        # e.g. "origin/main" -> "main"
        return remote_head.split("/", 1)[1] if "/" in remote_head else remote_head

    for candidate in _BASE_BRANCH_CANDIDATES:
        if _exists(candidate) or _exists(f"refs/remotes/origin/{candidate}"):
            return candidate
    return None


def analyze_branch_status(repo_path: str = ".",
                          base_branch: Optional[str] = None) -> Dict[str, Optional[str]]:
    """Analyze the current branch status.

    *base_branch* defaults to the auto-detected base (see
    :func:`resolve_base_branch`). When no base branch can be determined,
    ``ahead``/``behind`` are ``None`` (not ``"0"``) so the result is not
    mistaken for "fully merged".

    Raises
    ------
    GitError
        If the ahead/behind comparison against the base branch fails.
    """
    repo_path = Path(repo_path).resolve()

    if not (repo_path / ".git").exists():
        raise ValueError(f"Not a git repository: {repo_path}")

    current_branch = run_git_command("branch", "--show-current", repo_path=repo_path)
    base = resolve_base_branch(repo_path, base_branch)

    # Get commits ahead/behind the base branch.
    ahead: Optional[str]
    behind: Optional[str]
    if base is None:
        ahead, behind = None, None
    else:
        try:
            status_output = run_git_command(
                "rev-list", "--count", "--left-right",
                f"{base}...HEAD", repo_path=repo_path,
            )
            if status_output:
                behind, ahead = status_output.split()
            else:
                behind, ahead = "0", "0"
        except (GitError, RuntimeError) as exc:
            log.warning("Could not determine ahead/behind vs %s for %s: %s",
                        base, repo_path, exc)
            behind, ahead = None, None

    # Get last commit info
    last_commit_hash = run_git_command("rev-parse", "HEAD", repo_path=repo_path)[:7]
    last_commit_date = run_git_command("log", "-1", "--format=%cd", "--date=short", repo_path=repo_path)
    last_commit_msg = run_git_command("log", "-1", "--format=%s", repo_path=repo_path)

    return {
        "branch": current_branch,
        "base_branch": base,
        "ahead": ahead,
        "behind": behind,
        "last_commit_hash": last_commit_hash,
        "last_commit_date": last_commit_date,
        "last_commit_msg": last_commit_msg,
        "repo_path": str(repo_path)
    }

def get_commit_history(limit: int = 20, repo_path: str = ".") -> List[Dict[str, str]]:
    """Get recent commit history with details."""
    commits = []

    # Get commit log with hash, date, author, and message
    log_output = run_git_command(
        "log", f"--max-count={limit}",
        "--format=%H|%cd|%an|%s",
        "--date=short",
        repo_path=repo_path
    )

    for line in log_output.split('\n'):
        if line.strip():
            parts = line.split('|', 3)
            if len(parts) == 4:
                hash_full, date, author, message = parts
                commits.append({
                    "hash": hash_full[:7],
                    "hash_full": hash_full,
                    "date": date,
                    "author": author,
                    "message": message
                })

    return commits

def categorize_commits(commits: List[Dict[str, str]]) -> Dict[str, List[Dict[str, str]]]:
    """Categorize commits by type and purpose."""
    categories = {
        "features": [],
        "fixes": [],
        "docs": [],
        "refactor": [],
        "infrastructure": [],
        "other": []
    }

    # Conventional-commit type -> category. A declared type is authoritative:
    # keying off loose substrings mis-bucketed e.g. "docs: add notes" (contains
    # "add") as a feature (#1575).
    _TYPE_TO_CATEGORY = {
        "feat": "features",
        "fix": "fixes",
        "docs": "docs",
        "refactor": "refactor",
        "perf": "refactor",
        "style": "refactor",
        "chore": "infrastructure",
        "build": "infrastructure",
        "ci": "infrastructure",
        "test": "infrastructure",
        "revert": "other",
    }
    _conventional = re.compile(
        r"^(feat|fix|docs|style|refactor|test|chore|perf|ci|build|revert)"
        r"(?:\([^)]*\))?!?:",
        re.IGNORECASE,
    )

    for commit in commits:
        raw_message = commit["message"]
        conv = _conventional.match(raw_message.strip())
        if conv:
            categories[_TYPE_TO_CATEGORY[conv.group(1).lower()]].append(commit)
            continue

        # Fall back to word-boundary keyword heuristics (no substring hits
        # like "add" inside "address").
        message = raw_message.lower()

        def _has(words):
            return any(re.search(rf"\b{w}\b", message) for w in words)

        if _has(["feat", "feature", "add", "implement"]):
            categories["features"].append(commit)
        elif _has(["fix", "bug", "resolve", "correct"]):
            categories["fixes"].append(commit)
        elif _has(["doc", "docs", "readme", "comment"]):
            categories["docs"].append(commit)
        elif _has(["refactor", "clean", "improve", "optimize"]):
            categories["refactor"].append(commit)
        elif _has(["docker", "makefile", "script", "config", "build"]):
            categories["infrastructure"].append(commit)
        else:
            categories["other"].append(commit)

    return categories

def get_file_changes(repo_path: str = ".",
                     base_branch: Optional[str] = None) -> Dict[str, List[str]]:
    """Get files that differ from the base branch.

    *base_branch* defaults to the auto-detected base (see
    :func:`resolve_base_branch`). Renames and copies are reported in their own
    ``renamed`` bucket (name-status lines like ``R100\\told\\tnew`` matched
    none of the A/M/D branches before and were silently dropped, #1575).

    Raises
    ------
    GitError
        If the diff comparison against the base branch fails.
    """
    added: List[str] = []
    modified: List[str] = []
    deleted: List[str] = []
    renamed: List[str] = []

    base = resolve_base_branch(repo_path, base_branch)
    if base is None:
        log.warning("Could not resolve a base branch for %s", repo_path)
        return {"added": added, "modified": modified,
                "deleted": deleted, "renamed": renamed}

    # Get list of changed files
    try:
        changed_files = run_git_command(
            "diff", "--name-status", f"{base}...HEAD", repo_path=repo_path
        )

        for line in changed_files.split('\n'):
            if not line.strip():
                continue
            parts = line.split('\t')
            status = parts[0]
            code = status[0]
            if code == 'A':
                added.append(parts[1])
            elif code == 'M':
                modified.append(parts[1])
            elif code == 'D':
                deleted.append(parts[1])
            elif code in ('R', 'C'):
                # "Rnnn\told\tnew" / "Cnnn\told\tnew"
                if len(parts) >= 3:
                    renamed.append(f"{parts[1]} -> {parts[2]}")
                else:
                    renamed.append(parts[-1])

        return {
            "added": added,
            "modified": modified,
            "deleted": deleted,
            "renamed": renamed,
        }
    except (GitError, RuntimeError, ValueError) as exc:
        log.warning("Could not determine file changes vs %s: %s", base, exc)
        return {"added": [], "modified": [], "deleted": [], "renamed": []}

def get_file_stats(repo_path: str = ".",
                   base_branch: Optional[str] = None) -> Dict[str, int]:
    """Get statistics about file changes against the base branch."""
    lines_added = 0
    lines_deleted = 0

    base = resolve_base_branch(repo_path, base_branch)
    if base is None:
        return {"lines_added": lines_added, "lines_deleted": lines_deleted}

    diff_stats = run_git_command(
        "diff", "--stat", f"{base}...HEAD", repo_path=repo_path
    )

    # The summary line looks like
    #   " 3 files changed, 45 insertions(+), 12 deletions(-)"
    # and contains NO '|' (per-file lines carry the '|', not the counts), so
    # the old `'|' in line and 'insertions' in line` test never matched and
    # the function always returned 0/0 (#1575). Insertions and deletions are
    # also independent — a commit may add only, or delete only.
    for line in diff_stats.split('\n'):
        if 'changed' not in line:
            continue
        ins = re.search(r'(\d+) insertion', line)
        dele = re.search(r'(\d+) deletion', line)
        if ins:
            lines_added = int(ins.group(1))
        if dele:
            lines_deleted = int(dele.group(1))
        break

    return {
        "lines_added": lines_added,
        "lines_deleted": lines_deleted
    }

def generate_branch_report(
    output_file: Optional[str] = None,
    repo_path: str = ".",
    include_commits: int = 20
) -> str:
    """Generate a comprehensive branch status report."""

    # Get all the data
    status = analyze_branch_status(repo_path)
    commits = get_commit_history(include_commits, repo_path)
    categories = categorize_commits(commits)
    diff_info = get_file_changes(repo_path)
    file_stats = get_file_stats(repo_path)

    # Generate the report
    current_date = datetime.now().strftime("%B %d, %Y")

    # Determine status text (emojis removed). When the base branch cannot be
    # resolved, ahead is None and we must NOT claim READY FOR MERGE (#1575).
    base_name = status.get("base_branch") or "base branch"
    if status["ahead"] is None:
        ahead_int = 0
        status_text = "BASE BRANCH UNKNOWN"
        ahead_display = "unknown"
        behind_display = "unknown"
    else:
        ahead_int = int(status["ahead"])
        status_text = "IN DEVELOPMENT" if ahead_int > 0 else "READY FOR MERGE"
        ahead_display = status["ahead"]
        behind_display = status["behind"]

    # Header
    report = f"""# Feature Branch Status: `{status['branch']}`

**Branch**: `{status['branch']}`
**Last Updated**: {current_date}
**Status**: **{status_text}**
**Ahead of {base_name}**: {ahead_display} commits
**Behind {base_name}**: {behind_display} commits

**Last Commit**: `{status['last_commit_hash']}` on {status['last_commit_date']}
**Message**: {status['last_commit_msg']}"""

    # Overview
    report += f"""

## **Branch Overview**

This branch represents ongoing development work with **{ahead_display} commits ahead** of the {base_name}.

**Change Statistics:**
- **Lines Added**: {file_stats['lines_added']:,}
- **Lines Deleted**: {file_stats['lines_deleted']:,}
- **Net Change**: {file_stats['lines_added'] - file_stats['lines_deleted']:,} lines"""

    # Commit History
    report += """

## **Complete Commit History**

### **Latest Commits (Most Recent First)**

| Commit | Date | Author | Description |
|--------|------|--------|-------------|"""

    # Show recent commits in table
    for commit in commits[:10]:  # Show last 10 commits
        report += f"""
| `{commit['hash']}` | {commit['date']} | {commit['author']} | {commit['message']} |"""

    report += "\n\n### **Commit Categories**\n"

    # Show categorized commits
    for category, category_commits in categories.items():
        if category_commits:
            report += f"\n#### **{category.title()}** ({len(category_commits)} commits)\n"
            for commit in category_commits[:5]:  # Show up to 5 per category
                report += f"- **`{commit['hash']}`** ({commit['date']}): {commit['message']}\n"
            if len(category_commits) > 5:
                report += f"- ... and {len(category_commits) - 5} more\n"

    # File Changes
    report += """

## **File Changes**

### **Files Added**"""

    if diff_info["added"]:
        for file_path in sorted(diff_info["added"]):
            report += f"\n- `{file_path}`"
    else:
        report += "\n- No new files added"

    report += "\n\n### **Files Modified**"
    if diff_info["modified"]:
        for file_path in sorted(diff_info["modified"]):
            report += f"\n- `{file_path}`"
    else:
        report += "\n- No files modified"

    report += "\n\n### **Files Deleted**"
    if diff_info["deleted"]:
        for file_path in sorted(diff_info["deleted"]):
            report += f"\n- `{file_path}`"
    else:
        report += "\n- No files deleted"

    report += "\n\n### **Files Renamed**"
    if diff_info.get("renamed"):
        for file_path in sorted(diff_info["renamed"]):
            report += f"\n- `{file_path}`"
    else:
        report += "\n- No files renamed"

    # Next Steps
    report += """

## **Next Steps**

### **Immediate Actions**
1. **Code Review** - Review changes and ensure quality
2. **Testing** - Verify functionality in development environment
3. **Documentation** - Update any related documentation
4. **Pull Request** - Create PR when ready for review

### **Future Considerations**
1. **Integration Testing** - End-to-end testing with other components
2. **Performance Review** - Ensure changes don't impact performance
3. **Security Review** - Verify security implications of changes
4. **Deployment Planning** - Plan production deployment strategy"""

    # Footer
    report += f"""

## **Related Resources**

- **Local Repository**: `{status['repo_path']}`
- **Branch Status**: `git status` in repository directory

---

**Branch Maintainer**: Development Team
**Last Generated**: {datetime.now().strftime("%B %d, %Y at %I:%M %p")}
**Status**: {status_text}"""

    # Save to file if specified. output_file is caller-supplied, so refuse an
    # unsafe new path component before creating it (#2513).
    if output_file:
        from siege_utilities.files.validation import reject_unsafe_new_file_path
        reject_unsafe_new_file_path(output_file)
        with open(output_file, 'w', encoding='utf-8') as f:
            f.write(report)
        log_info(f"Branch report saved to: {output_file}")

    return report
