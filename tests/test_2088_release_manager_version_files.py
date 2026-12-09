"""release_manager checks only real version files and fails on a missing one (#2088)."""

import sys

import pytest

from scripts import release_manager


def _mapped(tmp_path, *, drop=None, unmatched=None):
    """Copy VERSION_FILES into tmp_path with version 1.2.3, optionally broken."""
    mapped = {}
    for name, spec in release_manager.VERSION_FILES.items():
        path = tmp_path / spec["path"].relative_to(release_manager.PROJECT_ROOT)
        mapped[name] = {**spec, "path": path}
        if name == drop:
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        if name == unmatched:
            path.write_text("no version here\n", encoding="utf-8")
        elif name == "pyproject.toml":
            path.write_text('[project]\nname = "demo"\nversion = "1.2.3"\n', encoding="utf-8")
        elif name == "__init__.py __version__":
            path.write_text('__version__ = "1.2.3"\n', encoding="utf-8")
        else:
            path.write_text("release = '1.2.3'\n", encoding="utf-8")
    return mapped


def test_every_listed_version_file_exists_in_the_repository():
    missing = [name for name, spec in release_manager.VERSION_FILES.items()
               if not spec["path"].exists()]
    assert missing == []
    assert "docs/conf.py" not in release_manager.VERSION_FILES


def test_check_on_the_tree_reports_no_missing_file_and_is_consistent():
    status = release_manager.check_consistency()

    assert "FILE MISSING" not in status["versions"].values()
    assert "NOT FOUND" not in status["versions"].values()
    assert status["consistent"] is True
    assert set(status["versions"].values()) == {status["canonical"]}


def test_consistent_mapped_files_pass(monkeypatch, tmp_path):
    mapped = _mapped(tmp_path)
    monkeypatch.setattr(release_manager, "VERSION_FILES", mapped)
    monkeypatch.setattr(release_manager, "PROJECT_ROOT", tmp_path)

    status = release_manager.check_consistency()

    assert status["consistent"] is True
    assert status["problems"] == []


@pytest.mark.parametrize("name", ["__init__.py __version__", "docs/source/conf.py"])
def test_a_missing_listed_file_makes_the_check_fail(monkeypatch, tmp_path, name):
    mapped = _mapped(tmp_path, drop=name)
    monkeypatch.setattr(release_manager, "VERSION_FILES", mapped)
    monkeypatch.setattr(release_manager, "PROJECT_ROOT", tmp_path)

    status = release_manager.check_consistency()

    assert status["versions"][name] == "FILE MISSING"
    assert status["consistent"] is False
    assert any(name in problem for problem in status["problems"])


def test_a_listed_file_without_a_version_makes_the_check_fail(monkeypatch, tmp_path):
    mapped = _mapped(tmp_path, unmatched="docs/source/conf_fast.py")
    monkeypatch.setattr(release_manager, "VERSION_FILES", mapped)
    monkeypatch.setattr(release_manager, "PROJECT_ROOT", tmp_path)

    status = release_manager.check_consistency()

    assert status["versions"]["docs/source/conf_fast.py"] == "NOT FOUND"
    assert status["consistent"] is False


def test_check_cli_exits_nonzero_when_a_listed_file_is_missing(monkeypatch, tmp_path, capsys):
    mapped = _mapped(tmp_path, drop="docs/source/conf_fast.py")
    monkeypatch.setattr(release_manager, "VERSION_FILES", mapped)
    monkeypatch.setattr(release_manager, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["release_manager.py", "--check"])

    with pytest.raises(SystemExit) as exc:
        release_manager.main()

    assert exc.value.code == 1
    assert '"consistent": false' in capsys.readouterr().out
