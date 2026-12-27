#!/usr/bin/env python3
"""Require a ``changelog.d/`` fragment on PRs that change library code.

Mirrors the lint-ratchet touched-files pattern (#1749): given the PR/merge-queue
``--base-sha`` and ``--head-sha``, this guard fails when the diff touches
``siege_utilities/**`` Python source but adds no ``changelog.d/`` fragment —
replacing the old "did you edit ``## [Unreleased]``" expectation. A source PR
that genuinely needs no user-facing note satisfies the guard with a ``none``
fragment (``changelog.d/<id>.none.md``), which the assembler ignores.

Policy (what counts):
  * Requires a fragment only when a tracked ``.py`` file under
    ``siege_utilities/`` is added/modified/renamed in the diff. Docs-only,
    test-only and CI-only PRs are exempt.
  * A satisfying fragment is any added or modified ``changelog.d/*.md``
    (except ``README.md``) whose name is well-formed, validated through
    :mod:`assemble_changelog` so the two scripts cannot drift.

Exit status: 0 = satisfied or exempt, 1 = fragment required but missing or a
fragment name is malformed, 2 = the diff could not be computed.
"""

from __future__ import annotations

import argparse
import logging
import subprocess
import sys
from pathlib import Path
from typing import List, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from assemble_changelog import FRAGMENT_RE  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger("check_changelog_fragment")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SOURCE_PREFIX = "siege_utilities/"
FRAGMENT_PREFIX = "changelog.d/"


def _run_git(args: List[str]) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    if result.returncode != 0:
        raise RuntimeError(
            "git " + " ".join(args) + " failed:\n" + result.stderr.strip()
        )
    return result.stdout


def _diff_name_status(base_sha: str, head_sha: str) -> List[Tuple[str, str]]:
    """Return ``[(status, path), ...]`` for the PR diff.

    Prefers the three-dot (merge-base) form that GitHub shows for a PR; falls
    back to the two-dot form if the merge base is unavailable.
    """
    for spec in (f"{base_sha}...{head_sha}", f"{base_sha} {head_sha}"):
        try:
            out = _run_git(["diff", "--name-status", "-M", *spec.split()])
        except RuntimeError as exc:
            logger.warning("git diff %s failed: %s", spec, exc)
            continue
        entries: List[Tuple[str, str]] = []
        for line in out.splitlines():
            if not line.strip():
                continue
            parts = line.split("\t")
            status = parts[0]
            # Renames/copies report the destination path last.
            path = parts[-1]
            entries.append((status, path))
        return entries
    raise RuntimeError("could not compute the diff from the given SHAs")


def _is_source_change(status: str, path: str) -> bool:
    return (
        path.startswith(SOURCE_PREFIX)
        and path.endswith(".py")
        and status[:1] in {"A", "M", "R", "C"}
    )


def _is_fragment_add(status: str, path: str) -> bool:
    if not path.startswith(FRAGMENT_PREFIX) or not path.endswith(".md"):
        return False
    if Path(path).name.lower() == "readme.md":
        return False
    if status[:1] not in {"A", "M", "R", "C"}:
        return False
    return FRAGMENT_RE.match(Path(path).name) is not None


def check(base_sha: str, head_sha: str) -> int:
    entries = _diff_name_status(base_sha, head_sha)
    source_changes = [p for st, p in entries if _is_source_change(st, p)]
    fragments = [p for st, p in entries if _is_fragment_add(st, p)]

    if not source_changes:
        logger.info(
            "No siege_utilities/**.py changes in diff; changelog fragment "
            "not required."
        )
        return 0

    if fragments:
        logger.info(
            "Source change present and %d changelog fragment(s) added: %s",
            len(fragments), ", ".join(fragments),
        )
        return 0

    logger.error(
        "This PR changes library code under %s but adds no changelog.d/ "
        "fragment.", SOURCE_PREFIX,
    )
    logger.error("Changed source files include:")
    for path in source_changes[:10]:
        logger.error("  %s", path)
    logger.error(
        "Add a fragment: create changelog.d/<id>.<category>.md (category = "
        "added/changed/deprecated/removed/fixed/security). If the change "
        "needs no user-facing note, add changelog.d/<id>.none.md with a "
        "one-line reason. See changelog.d/README.md."
    )
    return 1


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Require a changelog.d/ fragment on library-code PRs.")
    parser.add_argument("--base-sha", required=True,
                        help="base commit of the PR / merge group")
    parser.add_argument("--head-sha", required=True,
                        help="head commit of the PR / merge group")
    args = parser.parse_args(argv)

    if not args.base_sha or not args.head_sha:
        logger.warning(
            "Empty base/head SHA (not a pull_request/merge_group event); "
            "skipping changelog fragment guard."
        )
        return 0
    try:
        return check(args.base_sha, args.head_sha)
    except RuntimeError as exc:
        logger.error("%s", exc)
        return 2


if __name__ == "__main__":
    sys.exit(main())
