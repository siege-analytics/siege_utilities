"""Shared internal helpers for the git sub-package."""

import os
import subprocess

from siege_utilities.exceptions import GitError

__all__ = [
    'run_git_command',
]

# Local git operations finish quickly; network/long-running operations can
# legitimately take minutes (large push/pull/fetch/clone, interactive-free
# rebases, submodule sync). A fixed 30 s wait killed the latter mid-operation
# (#1561), so the default is chosen by the subcommand unless the caller passes
# an explicit ``timeout``.
_DEFAULT_LOCAL_TIMEOUT = 30  # seconds
_DEFAULT_NETWORK_TIMEOUT = 600  # seconds
_NETWORK_SUBCOMMANDS = frozenset({
    "push", "pull", "fetch", "clone", "rebase", "merge", "submodule",
    "remote", "ls-remote",
})


def _default_timeout_for(args: tuple) -> int:
    """Pick a default timeout based on the git subcommand."""
    if args and args[0] in _NETWORK_SUBCOMMANDS:
        return _DEFAULT_NETWORK_TIMEOUT
    return _DEFAULT_LOCAL_TIMEOUT


def run_git_command(*args, repo_path: str = ".", check: bool = True,
                    strip: bool = True, env: dict[str, str] | None = None,
                    timeout: float | None = None) -> str:
    """Run a git command and return stdout.

    When ``check=True`` (default), raises ``GitError`` on non-zero exit, on a
    timeout, and when ``git`` cannot be executed. When ``check=False``,
    returns ``""`` for every one of those failure modes.

    ``strip`` defaults to ``True`` (stdout is ``.strip()``-ed, matching the
    long-standing behaviour every caller relies on). Pass ``strip=False`` when
    leading/trailing whitespace is significant -- notably ``git status
    --porcelain`` output, whose first line's two status columns start with a
    space that ``.strip()`` would shift out of alignment.

    ``timeout`` bounds the git wait in seconds. When ``None`` (default) a
    sensible value is chosen from the subcommand: ``30`` s for local
    operations, ``600`` s for network/long-running ones (push, pull, fetch,
    clone, rebase, merge, submodule). Pass an explicit number (or ``None`` is
    not accepted here -- use a large number for "effectively unbounded") to
    override; a falsy explicit value is treated as "use the default".

    .. note::
        # SU-1: intentional — check=False callers (upstream detection,
        # optional config reads, best-effort push/pull) explicitly expect
        # empty-string as a "not available" sentinel and handle it at the
        # call site. Do not remove this path without converting all callers
        # to try/except. Timeouts and a missing ``git`` binary honour the same
        # contract (#1561): GitError when check, "" otherwise.
    """
    effective_timeout = timeout if timeout else _default_timeout_for(args)
    try:
        command_env = None
        if env is not None:
            command_env = os.environ.copy()
            command_env.update(env)
        if command_env is None:
            result = subprocess.run(
                ["git"] + list(args),
                cwd=repo_path,
                capture_output=True,
                text=True,
                check=check,
                timeout=effective_timeout,
            )
        else:
            result = subprocess.run(
                ["git"] + list(args),
                cwd=repo_path,
                capture_output=True,
                text=True,
                check=check,
                timeout=effective_timeout,
                env=command_env,
            )
        return result.stdout.strip() if strip else result.stdout
    except subprocess.CalledProcessError as e:
        if check:
            raise GitError(f"Git command failed: {' '.join(args)} - {e.stderr}") from e
        return ""  # SU-1: intentional — callers must handle
    except subprocess.TimeoutExpired as e:
        if check:
            raise GitError(
                f"Git command timed out after {effective_timeout}s: "
                f"{' '.join(args)}"
            ) from e
        return ""  # SU-1: intentional — callers must handle
    except FileNotFoundError as e:
        # git executable not on PATH.
        if check:
            raise GitError(
                f"git executable not found while running: {' '.join(args)}"
            ) from e
        return ""  # SU-1: intentional — callers must handle
    except OSError as e:
        # e.g. repo_path does not exist, permission denied spawning git.
        if check:
            raise GitError(
                f"Could not execute git command {' '.join(args)}: {e}"
            ) from e
        return ""  # SU-1: intentional — callers must handle
