"""Regression tests for #1580 — git validation rejects ordinary input.

Every git command in this package runs as an argv list with ``cwd=`` and no
shell (see ``siege_utilities.git._utils.run_git_command``). Shell
metacharacters in a *message* argument (commit / annotated-tag / stash ``-m``)
are therefore inert, and a repository path legitimately contains ``..`` or a
leading ``~``. The validators used to raise ``GitSecurityError`` on all of
these, rejecting perfectly ordinary input.

What must STILL be rejected: NUL bytes (git refuses them and they cannot sit
in an argv element), empty messages, and over-length messages.
"""
import os

import pytest

from siege_utilities.git.validation import (
    GitSecurityError,
    validate_commit_message,
    validate_repo_path,
)
from siege_utilities.git import git_operations


# --- commit/tag/stash messages: shell metacharacters are inert --------------

ORDINARY_MESSAGES = [
    "Fix bug (closes #42)",
    "cleanup & refactor",
    "handle $HOME and ${VAR} expansion in docs",
    "redirect > output, read < input",
    "pipe a | b in the example",
    "backtick `code` span",
    "semicolons; are; fine; in prose",
    "Title\n\nBody with details",  # newlines already allowed, keep working
]


@pytest.mark.parametrize("msg", ORDINARY_MESSAGES)
def test_ordinary_commit_message_accepted(msg):
    assert validate_commit_message(msg) == msg


def test_nul_byte_still_rejected():
    with pytest.raises(GitSecurityError):
        validate_commit_message("msg\x00evil")


def test_empty_still_rejected():
    with pytest.raises(ValueError):
        validate_commit_message("")


def test_too_long_still_rejected():
    with pytest.raises(ValueError):
        validate_commit_message("x" * 10001)


# --- repo paths: .. and ~ are ordinary filesystem navigation ----------------

def test_parent_relative_repo_path_accepted():
    # No GitSecurityError: '..' is how you address a sibling repo.
    result = validate_repo_path("../some-sibling-repo")
    assert ".." in str(result) or os.path.isabs(str(result))


def test_home_repo_path_expanded():
    result = str(validate_repo_path("~/code/myrepo"))
    assert "~" not in result  # expanded
    assert result.endswith("code/myrepo")


def test_repo_path_nul_byte_rejected():
    with pytest.raises(GitSecurityError):
        validate_repo_path("repo\x00/evil")


# --- integration: create_tag with an ordinary annotated message -------------

def test_create_tag_accepts_parenthesised_message(monkeypatch):
    calls = []

    def fake_run(*args, **kwargs):
        calls.append(args)
        return ""

    monkeypatch.setattr(git_operations, "run_git_command", fake_run)
    # Should not raise GitSecurityError on the message.
    git_operations.create_tag(
        "v9.0.0", message="Release 9.0.0 (final) & changelog", repo_path="."
    )
    assert calls, "git was never invoked — message validation blocked the tag"
