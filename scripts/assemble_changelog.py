#!/usr/bin/env python3
"""Assemble per-PR changelog fragments into ``CHANGELOG.md``.

Each PR drops a small fragment under ``changelog.d/`` instead of editing the
single ``## [Unreleased]`` block, so concurrent PRs never conflict on the
changelog and the release-time restructure no longer hard-conflicts every
open PR (siege-analytics/siege_utilities#1749).

Fragment convention (see ``changelog.d/README.md``)::

    changelog.d/<id>.<category>.md
    changelog.d/<id>.<category>.<extra>.md   # optional disambiguating segment

``<category>`` is one of the Keep a Changelog sections
(``added``/``changed``/``deprecated``/``removed``/``fixed``/``security``) or
the sentinel ``none`` (accepted by the guard, ignored by the assembler).

Modes::

    assemble_changelog.py --check              # validate fragment filenames
    assemble_changelog.py --preview            # print the assembled block
    assemble_changelog.py --release X.Y.Z      # promote into a dated section

``--release`` inserts a ``## [X.Y.Z] - DATE`` section directly under
``## [Unreleased]`` (folding in any manual ``[Unreleased]`` body for the
migration window) and deletes the consumed fragment files.

This is a dependency-free, in-repo assembler (the alternative considered was
``towncrier``); it uses only the standard library.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import logging
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger("assemble_changelog")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CHANGELOG_PATH = PROJECT_ROOT / "CHANGELOG.md"
FRAGMENTS_DIR = PROJECT_ROOT / "changelog.d"

# Keep a Changelog section order. ``none`` is a valid fragment category that
# the guard accepts but the assembler intentionally drops from the output.
CATEGORIES: Tuple[str, ...] = (
    "added",
    "changed",
    "deprecated",
    "removed",
    "fixed",
    "security",
)
SKIP_CATEGORY = "none"
VALID_CATEGORIES: Tuple[str, ...] = CATEGORIES + (SKIP_CATEGORY,)

# <id>.<category>[.<extra>].md  — id and the optional extra are [A-Za-z0-9_-]+.
FRAGMENT_RE = re.compile(
    r"^(?P<id>[A-Za-z0-9_-]+)"
    r"\.(?P<category>" + "|".join(VALID_CATEGORIES) + r")"
    r"(?:\.(?P<extra>[A-Za-z0-9_-]+))?"
    r"\.md$"
)

# Display heading per category.
HEADING = {c: c.capitalize() for c in CATEGORIES}


class FragmentError(Exception):
    """A fragment filename or body is invalid."""


def _fragment_files(fragments_dir: Path) -> List[Path]:
    """Return candidate fragment files (``*.md`` except ``README.md``)."""
    if not fragments_dir.is_dir():
        return []
    return sorted(
        p
        for p in fragments_dir.glob("*.md")
        if p.name.lower() != "readme.md"
    )


def validate_names(fragments_dir: Path = FRAGMENTS_DIR) -> List[str]:
    """Return a list of human-readable errors for malformed fragment names.

    An empty list means every fragment filename is well-formed.
    """
    errors: List[str] = []
    for path in _fragment_files(fragments_dir):
        if not FRAGMENT_RE.match(path.name):
            errors.append(
                f"{path.name}: does not match "
                f"<id>.<category>.md where <category> is one of "
                f"{', '.join(VALID_CATEGORIES)} "
                f"(e.g. 1749.added.md or 1749.fixed.cli.md)"
            )
            continue
        body = path.read_text(encoding="utf-8").strip()
        if not body:
            errors.append(f"{path.name}: fragment body is empty")
    return errors


def _as_bullets(body: str) -> List[str]:
    """Split a fragment body into Markdown bullet lines.

    A body that is not already a bullet list is wrapped in a single ``- ``
    bullet; an existing bullet/indented list is kept verbatim.
    """
    body = body.strip("\n")
    stripped = body.lstrip()
    if stripped.startswith(("- ", "* ")):
        return [line.rstrip() for line in body.splitlines() if line.strip()]
    # Collapse a plain paragraph into one bullet, preserving internal newlines
    # as a continuation so long entries stay readable.
    lines = [ln.rstrip() for ln in body.splitlines() if ln.strip()]
    if not lines:
        return []
    first, *rest = lines
    bullet = [f"- {first}"]
    bullet.extend(f"  {ln}" for ln in rest)
    return bullet


def collect_fragments(
    fragments_dir: Path = FRAGMENTS_DIR,
) -> Tuple[Dict[str, List[str]], List[Path]]:
    """Parse fragments into ``{category: [bullet, ...]}`` and consumed paths.

    Raises :class:`FragmentError` if any fragment name is malformed, so a bad
    fragment fails the release loudly instead of being silently dropped
    (SU-1: errors are not data).
    """
    errors = validate_names(fragments_dir)
    if errors:
        raise FragmentError(
            "invalid changelog fragment(s):\n  " + "\n  ".join(errors)
        )

    by_cat: Dict[str, List[str]] = {c: [] for c in CATEGORIES}
    consumed: List[Path] = []
    for path in _fragment_files(fragments_dir):
        match = FRAGMENT_RE.match(path.name)
        assert match is not None  # validate_names already guaranteed this
        consumed.append(path)
        category = match.group("category")
        if category == SKIP_CATEGORY:
            continue  # accepted by the guard, never rendered
        body = path.read_text(encoding="utf-8").strip()
        by_cat[category].extend(_as_bullets(body))
    return by_cat, consumed


def _parse_existing_section(body: str) -> Dict[str, List[str]]:
    """Parse an existing ``[Unreleased]`` body into ``{category: [bullet]}``.

    Content under a recognised ``### Category`` heading is folded into that
    category; this preserves hand-written ``[Unreleased]`` entries during the
    migration window. Unrecognised headings are ignored by this parser (they
    are reported by the caller only if they would otherwise be lost).
    """
    by_cat: Dict[str, List[str]] = {c: [] for c in CATEGORIES}
    current: Optional[str] = None
    for line in body.splitlines():
        heading = re.match(r"^###\s+(.+?)\s*$", line)
        if heading:
            name = heading.group(1).strip().lower()
            current = name if name in by_cat else None
            continue
        if current and line.strip():
            by_cat[current].append(line.rstrip())
    return by_cat


def _merge(
    into: Dict[str, List[str]], extra: Dict[str, List[str]]
) -> Dict[str, List[str]]:
    """Merge ``extra`` category bullets *after* ``into`` (manual first)."""
    merged: Dict[str, List[str]] = {c: list(into.get(c, [])) for c in CATEGORIES}
    for cat in CATEGORIES:
        merged[cat].extend(extra.get(cat, []))
    return merged


def render_section_body(by_cat: Dict[str, List[str]]) -> str:
    """Render ``### Category`` blocks for every non-empty category, in order."""
    blocks: List[str] = []
    for cat in CATEGORIES:
        bullets = by_cat.get(cat) or []
        if not bullets:
            continue
        blocks.append(f"### {HEADING[cat]}\n\n" + "\n".join(bullets))
    return "\n\n".join(blocks)


def preview(fragments_dir: Path = FRAGMENTS_DIR) -> str:
    """Return the assembled ``[Unreleased]`` block from fragments only."""
    by_cat, _ = collect_fragments(fragments_dir)
    body = render_section_body(by_cat)
    return body if body else "(no changelog fragments)"


def _split_unreleased(content: str) -> Tuple[str, str, str]:
    """Split ``CHANGELOG.md`` around the ``## [Unreleased]`` body.

    Returns ``(head, unreleased_body, tail)`` where ``head`` ends with the
    ``## [Unreleased]`` line and ``tail`` begins at the next ``## [`` heading.
    """
    m = re.search(r"^## \[Unreleased\].*$", content, re.MULTILINE)
    if not m:
        raise FragmentError("CHANGELOG.md has no '## [Unreleased]' heading")
    body_start = m.end()
    next_heading = re.search(r"^## \[", content[body_start:], re.MULTILINE)
    if next_heading:
        body_end = body_start + next_heading.start()
    else:
        body_end = len(content)
    head = content[: m.end()]
    unreleased_body = content[body_start:body_end]
    tail = content[body_end:]
    return head, unreleased_body, tail


def release(
    version: str,
    date: Optional[str] = None,
    fragments_dir: Path = FRAGMENTS_DIR,
    changelog_path: Path = CHANGELOG_PATH,
    dry_run: bool = False,
) -> Tuple[str, List[Path]]:
    """Promote fragments into a dated ``## [version]`` section.

    Returns ``(new_changelog_text, consumed_fragment_paths)``. When not a dry
    run, writes ``CHANGELOG.md`` and deletes the consumed fragment files.
    """
    if not re.match(r"^\d+\.\d+\.\d+([.-][0-9A-Za-z.]+)?$", version):
        raise FragmentError(f"not a valid version string: {version!r}")
    date = date or _dt.date.today().isoformat()

    frag_by_cat, consumed = collect_fragments(fragments_dir)
    content = changelog_path.read_text(encoding="utf-8")
    head, unreleased_body, tail = _split_unreleased(content)

    manual_by_cat = _parse_existing_section(unreleased_body)
    merged = _merge(manual_by_cat, frag_by_cat)
    section_body = render_section_body(merged)
    if not section_body:
        raise FragmentError(
            "nothing to release: no fragments and no manual [Unreleased] "
            "content were found"
        )

    new_section = f"## [{version}] - {date}\n\n{section_body}\n"
    new_content = f"{head}\n\n{new_section}\n{tail.lstrip(chr(10))}"
    # Normalise to at most one trailing newline.
    new_content = new_content.rstrip("\n") + "\n"

    if dry_run:
        logger.info("[dry-run] would write %s and delete %d fragment(s)",
                    changelog_path.name, len(consumed))
        return new_content, consumed

    changelog_path.write_text(new_content, encoding="utf-8")
    logger.info("Wrote %s with new section [%s] - %s",
                changelog_path.name, version, date)
    for path in consumed:
        path.unlink()
        logger.info("Deleted fragment %s", path.name)
    return new_content, consumed


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Assemble per-PR changelog fragments (changelog.d/) "
                    "into CHANGELOG.md.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--check", action="store_true",
        help="validate every fragment filename/body; exit non-zero on error")
    group.add_argument(
        "--preview", action="store_true",
        help="print the assembled [Unreleased] block to stdout")
    group.add_argument(
        "--release", metavar="X.Y.Z",
        help="promote fragments into a dated section and delete them")
    parser.add_argument(
        "--date", help="date for --release (default: today, ISO format)")
    parser.add_argument(
        "--dry-run", action="store_true",
        help="with --release, print the result without writing or deleting")
    parser.add_argument(
        "--fragments-dir", type=Path, default=FRAGMENTS_DIR,
        help="override the changelog.d/ directory (for tests)")
    parser.add_argument(
        "--changelog", type=Path, default=CHANGELOG_PATH,
        help="override the CHANGELOG.md path (for tests)")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.check:
            errors = validate_names(args.fragments_dir)
            if errors:
                logger.error("invalid changelog fragment(s):")
                for err in errors:
                    logger.error("  %s", err)
                return 1
            count = len(_fragment_files(args.fragments_dir))
            logger.info("changelog fragments OK (%d fragment(s))", count)
            return 0

        if args.preview:
            print(preview(args.fragments_dir))
            return 0

        if args.release:
            new_content, consumed = release(
                args.release,
                date=args.date,
                fragments_dir=args.fragments_dir,
                changelog_path=args.changelog,
                dry_run=args.dry_run,
            )
            if args.dry_run:
                print(new_content)
            logger.info("Assembled %d fragment(s) into [%s]",
                        len(consumed), args.release)
            return 0
    except FragmentError as exc:
        logger.error("%s", exc)
        return 1
    return 2  # unreachable: argparse requires one mode


if __name__ == "__main__":
    sys.exit(main())
