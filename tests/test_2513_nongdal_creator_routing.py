"""#2513 — non-GDAL slice: caller-supplied creators now route through the files
choke point and refuse unsafe new path components.

Draining the #1763 creator-guard allowlist: the caller-supplied directory/file
creators in cache.py, admin/profile_manager.py and git/branch_analyzer.py used a
raw ``mkdir`` / ``open('w')`` that happily created a control-character directory
or file. They now go through ``files.operations.ensure_directory_exists`` /
``files.validation.reject_unsafe_new_file_path``, so an unsafe new component is
refused and nothing is created.

Tamper check: revert any routed callsite to its raw ``mkdir``/``open`` and the
matching case stops raising (and creates the unsafe path).
"""

from __future__ import annotations

import os
import shutil

import pytest

from siege_utilities.files.validation import PathSecurityError

pytestmark = pytest.mark.unit

ESC = "a\x1bb"  # an ESC control character in a new path component


def test_ensure_sample_dataset_refuses_unsafe_cache_dir(tmp_path):
    from siege_utilities import cache

    bad = tmp_path / ESC
    with pytest.raises(PathSecurityError):
        cache.ensure_sample_dataset("ds.geojson", "https://example.test/ds", cache_dir=bad)
    assert os.listdir(tmp_path) == []


def test_create_default_profiles_refuses_unsafe_location(tmp_path):
    from siege_utilities.admin.profile_manager import create_default_profiles

    bad = tmp_path / ESC
    with pytest.raises(PathSecurityError):
        create_default_profiles(profile_location=bad)
    assert os.listdir(tmp_path) == []


def test_migrate_profiles_refuses_unsafe_target(tmp_path):
    from siege_utilities.admin.profile_manager import migrate_profiles

    source = tmp_path / "source"
    source.mkdir()
    bad = tmp_path / ESC
    with pytest.raises(PathSecurityError):
        migrate_profiles(source, bad, backup=False)
    assert not bad.exists()


def _init_git_repo(path):
    import subprocess

    def g(*args):
        subprocess.run(["git", *args], cwd=path, check=True,
                       capture_output=True, text=True)
    path.mkdir(parents=True, exist_ok=True)
    g("init", "-b", "main")
    g("config", "user.email", "t@t.test")
    g("config", "user.name", "t")
    (path / "f.txt").write_text("x\n", encoding="utf-8")
    g("add", "-A")
    g("commit", "-m", "init")


def test_generate_branch_report_refuses_unsafe_output_file(tmp_path):
    from siege_utilities.git import branch_analyzer

    repo = tmp_path / "repo"
    _init_git_repo(repo)
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    bad = out_dir / f"{ESC}.md"
    with pytest.raises(PathSecurityError):
        branch_analyzer.generate_branch_report(output_file=str(bad), repo_path=str(repo))
    assert os.listdir(out_dir) == []


def test_routed_dir_creators_still_work_on_safe_paths(tmp_path):
    """GREEN sibling: a clean location still creates profiles."""
    from siege_utilities.admin.profile_manager import create_default_profiles

    ok = tmp_path / "profiles"
    create_default_profiles(profile_location=ok)
    assert (ok / "users").is_dir() and (ok / "clients").is_dir()
    shutil.rmtree(ok, ignore_errors=True)
