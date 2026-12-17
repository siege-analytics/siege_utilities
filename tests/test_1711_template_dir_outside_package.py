"""Regression tests for #1711.

PageTemplateManager must not create or write custom templates inside its own
installed package directory. The default custom-template location must live
under the library's user/config home (honouring the ``SIEGE_UTILITIES`` env
override), construction must not create any directory, and saving a custom
template must create the directory lazily under the user home.
"""

import sysconfig
from pathlib import Path

import siege_utilities.config.constants as sc
import siege_utilities.reporting.templates.page_templates as pt
from siege_utilities.reporting.templates.page_templates import (
    PageTemplate,
    PageTemplateManager,
)


def _package_dir() -> Path:
    return Path(pt.__file__).resolve().parent


def _point_home_at(monkeypatch, path: Path) -> None:
    """Redirect the config home to ``path`` and drop the cached resolution."""
    monkeypatch.setenv("SIEGE_UTILITIES", str(path))
    sc.__dict__.pop("SIEGE_UTILITIES_HOME", None)


def test_default_dir_outside_package_and_not_created(tmp_path, monkeypatch):
    home = tmp_path / "home"
    _point_home_at(monkeypatch, home)

    mgr = PageTemplateManager()
    td = mgr.templates_dir.resolve()

    # Default lives under the config home, never inside the package tree.
    assert td == (home / "templates").resolve()
    pkg = _package_dir()
    assert td != pkg and pkg not in td.parents
    purelib = Path(sysconfig.get_paths()["purelib"]).resolve()
    assert purelib not in td.parents

    # Construction must not create anything on disk.
    assert not td.exists()
    assert not (td / "custom").exists()
    # And it must never have created the stray package-local templates dir.
    assert not (pkg / "templates").exists()


def test_save_creates_dir_lazily_under_user_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    _point_home_at(monkeypatch, home)

    mgr = PageTemplateManager()
    assert not mgr.templates_dir.exists()

    mgr.create_custom_template(PageTemplate(name="custom_demo", template_type="pdf"))

    saved = (home / "templates" / "custom" / "custom_demo.yaml").resolve()
    assert saved.is_file()
    # Nothing was written into the installed package.
    assert not (_package_dir() / "templates").exists()


def test_round_trip_reload_from_user_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    _point_home_at(monkeypatch, home)

    mgr = PageTemplateManager()
    mgr.create_custom_template(
        PageTemplate(name="custom_rt", template_type="pdf", description="rt")
    )

    # A fresh manager on the same home reads the previously saved custom template.
    mgr2 = PageTemplateManager()
    reloaded = mgr2.get_template("custom_rt")
    assert reloaded is not None
    assert reloaded.description == "rt"
