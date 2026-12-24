"""
Git utilities for siege_utilities package.
Comprehensive git operations, branch management, and status reporting.
"""

from siege_utilities.exceptions import GitError  # noqa: F401

from .branch_analyzer import (
    analyze_branch_status, 
    generate_branch_report,
    get_commit_history,
    categorize_commits,
    get_file_changes
)

from .git_operations import (
    create_feature_branch,
    switch_branch,
    merge_branch,
    rebase_branch,
    stash_changes,
    apply_stash,
    clean_working_directory,
    reset_to_commit,
    cherry_pick_commit,
    create_tag,
    push_branch,
    pull_branch
)

from .git_status import (
    get_repository_status,
    get_branch_info,
    get_remote_info,
    get_stash_list,
    get_tag_list,
    get_log_summary
)

from .git_workflow import (
    start_feature_workflow,
    complete_feature_workflow,
    hotfix_workflow,
    release_workflow,
    validate_branch_naming,
    enforce_commit_conventions
)

__all__ = [
    'GitError',
    'analyze_branch_status',
    'apply_stash',
    'categorize_commits',
    'cherry_pick_commit',
    'clean_working_directory',
    'complete_feature_workflow',
    'create_feature_branch',
    'create_tag',
    'enforce_commit_conventions',
    'generate_branch_report',
    'get_branch_info',
    'get_commit_history',
    'get_file_changes',
    'get_log_summary',
    'get_remote_info',
    'get_repository_status',
    'get_stash_list',
    'get_tag_list',
    'hotfix_workflow',
    'merge_branch',
    'pull_branch',
    'push_branch',
    'rebase_branch',
    'release_workflow',
    'reset_to_commit',
    'start_feature_workflow',
    'stash_changes',
    'switch_branch',
    'validate_branch_naming'
]
