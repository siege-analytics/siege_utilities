"""Tests for the per-PR changelog fragment tooling (#1749).

Covers the in-repo assembler (``scripts/assemble_changelog.py``) and the CI
guard (``scripts/check_changelog_fragment.py``): fragment validation, the
release-time assembly into a dated section, the ``none`` skip sentinel, and
the "library-code PR must add a fragment" guard — both directions.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"


def _load(module_name: str):
    path = SCRIPTS_DIR / f"{module_name}.py"
    spec = importlib.util.spec_from_file_location(module_name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


assemble = _load("assemble_changelog")
guard = _load("check_changelog_fragment")


# --------------------------------------------------------------------------
# assemble_changelog
# --------------------------------------------------------------------------

def _write(dir_: Path, name: str, body: str) -> Path:
    dir_.mkdir(parents=True, exist_ok=True)
    path = dir_ / name
    path.write_text(body, encoding="utf-8")
    return path


def test_validate_names_accepts_well_formed(tmp_path):
    frag = tmp_path / "changelog.d"
    _write(frag, "1749.added.md", "A thing.")
    _write(frag, "1749.fixed.cli.md", "Another thing.")
    _write(frag, "slug-ok.none.md", "No note needed.")
    _write(frag, "README.md", "ignored")
    assert assemble.validate_names(frag) == []


@pytest.mark.parametrize("name", [
    "1749.md",              # no category
    "1749.wat.md",          # unknown category
    "bad name.added.md",    # space in id
])
def test_validate_names_rejects_malformed(tmp_path, name):
    frag = tmp_path / "changelog.d"
    _write(frag, name, "body")
    errors = assemble.validate_names(frag)
    assert errors and name in errors[0]


def test_non_md_file_is_ignored(tmp_path):
    # A stray non-.md file in changelog.d/ is not a fragment: ignored, not an error.
    frag = tmp_path / "changelog.d"
    _write(frag, "1749.added.txt", "body")
    assert assemble.validate_names(frag) == []


def test_validate_names_rejects_empty_body(tmp_path):
    frag = tmp_path / "changelog.d"
    _write(frag, "1749.added.md", "   \n")
    errors = assemble.validate_names(frag)
    assert errors and "empty" in errors[0]


def test_as_bullets_wraps_paragraph():
    assert assemble._as_bullets("Hello world.") == ["- Hello world."]


def test_as_bullets_preserves_existing_bullets():
    assert assemble._as_bullets("- one\n- two") == ["- one", "- two"]


def test_as_bullets_multiline_paragraph_continues():
    assert assemble._as_bullets("line one\nline two") == [
        "- line one", "  line two",
    ]


def test_collect_fragments_groups_and_skips_none(tmp_path):
    frag = tmp_path / "changelog.d"
    _write(frag, "1.added.md", "Added A.")
    _write(frag, "2.fixed.md", "Fixed B.")
    _write(frag, "3.none.md", "internal only")
    by_cat, consumed = assemble.collect_fragments(frag)
    assert by_cat["added"] == ["- Added A."]
    assert by_cat["fixed"] == ["- Fixed B."]
    # none is consumed (deleted at release) but never rendered.
    assert len(consumed) == 3
    assert all(not v for k, v in by_cat.items() if k not in {"added", "fixed"})


def test_collect_fragments_raises_on_malformed(tmp_path):
    frag = tmp_path / "changelog.d"
    _write(frag, "1.bogus.md", "x")
    with pytest.raises(assemble.FragmentError):
        assemble.collect_fragments(frag)


def test_render_section_body_canonical_order(tmp_path):
    body = assemble.render_section_body({
        "fixed": ["- f"],
        "added": ["- a"],
        "security": ["- s"],
    })
    # Added before Fixed before Security (Keep a Changelog order).
    assert body.index("### Added") < body.index("### Fixed") < body.index("### Security")


_CHANGELOG = """# Changelog

## [Unreleased]

### Changed

- Hand-written entry.

## [8.0.0] - 2026-12-17

### Added

- old
"""


def test_release_promotes_merges_and_deletes(tmp_path):
    frag = tmp_path / "changelog.d"
    _write(frag, "10.fixed.md", "Fix crash (#10).")
    _write(frag, "11.added.md", "New backend (#11).")
    _write(frag, "12.none.md", "refactor only")
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(_CHANGELOG, encoding="utf-8")

    new_content, consumed = assemble.release(
        "8.1.0", date="2026-12-27",
        fragments_dir=frag, changelog_path=changelog,
    )
    assert len(consumed) == 3
    # All fragments deleted.
    assert list(frag.glob("*.md")) == []
    # Unreleased emptied, dated section inserted with merged manual entry.
    assert "## [Unreleased]\n\n## [8.1.0] - 2026-12-27" in new_content
    assert "- New backend (#11)." in new_content
    assert "- Fix crash (#10)." in new_content
    assert "- Hand-written entry." in new_content  # manual body folded in
    assert "refactor only" not in new_content      # none skipped
    assert "## [8.0.0] - 2026-12-17" in new_content  # prior release kept
    assert new_content == changelog.read_text(encoding="utf-8")


def test_release_dry_run_does_not_write_or_delete(tmp_path):
    frag = tmp_path / "changelog.d"
    f = _write(frag, "10.fixed.md", "Fix (#10).")
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(_CHANGELOG, encoding="utf-8")
    assemble.release("8.1.0", date="2026-12-27", fragments_dir=frag,
                     changelog_path=changelog, dry_run=True)
    assert f.exists()
    assert changelog.read_text(encoding="utf-8") == _CHANGELOG


def test_release_rejects_bad_version(tmp_path):
    frag = tmp_path / "changelog.d"
    _write(frag, "10.fixed.md", "Fix.")
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(_CHANGELOG, encoding="utf-8")
    with pytest.raises(assemble.FragmentError):
        assemble.release("not-a-version", fragments_dir=frag,
                         changelog_path=changelog)


def test_release_requires_unreleased_heading(tmp_path):
    frag = tmp_path / "changelog.d"
    _write(frag, "10.fixed.md", "Fix.")
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text("# Changelog\n\n## [8.0.0] - 2026-12-17\n", encoding="utf-8")
    with pytest.raises(assemble.FragmentError):
        assemble.release("8.1.0", fragments_dir=frag, changelog_path=changelog)


def test_release_nothing_to_release_raises(tmp_path):
    frag = tmp_path / "changelog.d"
    frag.mkdir()
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text("# Changelog\n\n## [Unreleased]\n\n## [8.0.0] - 2026-12-17\n",
                         encoding="utf-8")
    with pytest.raises(assemble.FragmentError):
        assemble.release("8.1.0", fragments_dir=frag, changelog_path=changelog)


# --------------------------------------------------------------------------
# check_changelog_fragment (CI guard)
# --------------------------------------------------------------------------

def _git(repo: Path, *args: str) -> str:
    env = {
        "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@e",
        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@e",
    }
    return subprocess.check_output(["git", "-C", str(repo), *args],
                                   text=True, env={**_base_env(), **env})


def _base_env() -> dict:
    import os
    return dict(os.environ)


def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "siege_utilities").mkdir()
    (repo / "siege_utilities" / "__init__.py").write_text("x = 1\n")
    (repo / "changelog.d").mkdir()
    (repo / "changelog.d" / "README.md").write_text("readme\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    return repo


def _run_guard(repo: Path, base: str, head: str) -> int:
    """Run check() with the guard pointed at a throwaway repo."""
    orig_root = guard.PROJECT_ROOT
    guard.PROJECT_ROOT = repo
    try:
        return guard.check(base, head)
    finally:
        guard.PROJECT_ROOT = orig_root


def test_guard_source_change_without_fragment_is_red(tmp_path):
    repo = _init_repo(tmp_path)
    base = _git(repo, "rev-parse", "HEAD").strip()
    (repo / "siege_utilities" / "mod.py").write_text("y = 2\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "src change, no fragment")
    head = _git(repo, "rev-parse", "HEAD").strip()
    assert _run_guard(repo, base, head) == 1


def test_guard_source_change_with_fragment_is_green(tmp_path):
    repo = _init_repo(tmp_path)
    base = _git(repo, "rev-parse", "HEAD").strip()
    (repo / "siege_utilities" / "mod.py").write_text("y = 2\n")
    (repo / "changelog.d" / "99.fixed.md").write_text("Fixed it (#99).\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "src change + fragment")
    head = _git(repo, "rev-parse", "HEAD").strip()
    assert _run_guard(repo, base, head) == 0


def test_guard_none_fragment_satisfies(tmp_path):
    repo = _init_repo(tmp_path)
    base = _git(repo, "rev-parse", "HEAD").strip()
    (repo / "siege_utilities" / "mod.py").write_text("y = 2\n")
    (repo / "changelog.d" / "99.none.md").write_text("internal refactor\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "src change + none fragment")
    head = _git(repo, "rev-parse", "HEAD").strip()
    assert _run_guard(repo, base, head) == 0


def test_guard_docs_only_change_is_exempt(tmp_path):
    repo = _init_repo(tmp_path)
    base = _git(repo, "rev-parse", "HEAD").strip()
    (repo / "README.md").write_text("docs\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "docs only")
    head = _git(repo, "rev-parse", "HEAD").strip()
    assert _run_guard(repo, base, head) == 0


def test_guard_tests_only_change_is_exempt(tmp_path):
    repo = _init_repo(tmp_path)
    base = _git(repo, "rev-parse", "HEAD").strip()
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests" / "test_x.py").write_text("def test_x():\n    assert True\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "tests only")
    head = _git(repo, "rev-parse", "HEAD").strip()
    assert _run_guard(repo, base, head) == 0


def test_guard_data_file_only_change_is_exempt(tmp_path):
    # The guard is .py-only: a non-.py data file under siege_utilities/ does
    # not require a fragment (avoids false reds).
    repo = _init_repo(tmp_path)
    base = _git(repo, "rev-parse", "HEAD").strip()
    (repo / "siege_utilities" / "data.sql").write_text("SELECT 1;\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "data file only")
    head = _git(repo, "rev-parse", "HEAD").strip()
    assert _run_guard(repo, base, head) == 0


def test_guard_malformed_fragment_does_not_satisfy(tmp_path):
    repo = _init_repo(tmp_path)
    base = _git(repo, "rev-parse", "HEAD").strip()
    (repo / "siege_utilities" / "mod.py").write_text("y = 2\n")
    (repo / "changelog.d" / "bogus.md").write_text("no category\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "src change + malformed fragment")
    head = _git(repo, "rev-parse", "HEAD").strip()
    assert _run_guard(repo, base, head) == 1


def test_guard_empty_sha_skips():
    assert guard.main(["--base-sha", "", "--head-sha", ""]) == 0
