"""#2548 — regression guard for the Sphinx docs warnings cleaned up in this PR.

The CI ``documentation`` lane is advisory (runs ``make html`` without ``-W``,
only on ``main``), so a reintroduced warning would not fail a PR. This fast,
Sphinx-free check pins the one category this PR drove to zero — "Title
underline too short" — so the cleanup cannot silently regress.

It reimplements the reStructuredText rule Sphinx applies: a section-title
underline (and overline, when present) must be at least as long as the title
text. It deliberately does NOT try to reduce the other, structural backlog
(duplicate-object autodoc warnings, library-docstring rST errors); those remain
tracked in #2548.
"""

from __future__ import annotations

from pathlib import Path

import pytest

DOCS_SOURCE = Path(__file__).resolve().parents[1] / "docs" / "source"

# The reStructuredText section-adornment characters (a title underline/overline
# is a run of one of these). Space is intentionally excluded so simple-table
# rules ("====  ====") and columned separators are not mistaken for underlines.
ADORNMENT = set("""=-`:'"~^_*+#<>.""")


def _is_adornment(line: str) -> bool:
    s = line.rstrip("\n")
    return len(s) >= 2 and set(s) == {s[0]} and s[0] in ADORNMENT


def _underline_violations(path: Path) -> list[tuple[int, str]]:
    """Return (line_no, title) for every title whose underline is too short."""
    lines = path.read_text(encoding="utf-8").splitlines()
    out: list[tuple[int, str]] = []
    for i in range(len(lines) - 1):
        under = lines[i + 1]
        title = lines[i]
        # A title line is non-blank, is not itself an adornment, and is
        # followed by an adornment line (the underline).
        if (
            title.strip()
            and not _is_adornment(title)
            and _is_adornment(under)
            and len(under.rstrip()) < len(title.rstrip())
        ):
            out.append((i + 1, title.strip()))
    return out


def _rst_files() -> list[Path]:
    assert DOCS_SOURCE.is_dir(), f"docs source tree missing: {DOCS_SOURCE}"
    return sorted(DOCS_SOURCE.rglob("*.rst"))


def test_no_short_title_underlines() -> None:
    """Every section-title underline in docs/source must be >= its title length
    (#2548). Shortening any underline below its title reintroduces the Sphinx
    "Title underline too short" warning and turns this red."""
    offenders = {
        str(p.relative_to(DOCS_SOURCE)): v
        for p in _rst_files()
        if (v := _underline_violations(p))
    }
    assert not offenders, (
        "Title underline shorter than its title (Sphinx 'Title underline too "
        f"short'):\n{offenders}"
    )


def test_guard_detects_a_short_underline(tmp_path) -> None:
    """The guard itself must fire on a genuinely short underline (so a future
    'cleanup' that neuters the check is caught)."""
    bad = tmp_path / "bad.rst"
    bad.write_text("A Long Section Title\n====\n\nbody\n", encoding="utf-8")
    assert _underline_violations(bad) == [(1, "A Long Section Title")]

    good = tmp_path / "good.rst"
    good.write_text("Title\n=====\n\nbody\n", encoding="utf-8")
    assert _underline_violations(good) == []
