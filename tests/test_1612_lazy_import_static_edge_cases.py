"""Static lazy-import fallbacks stay conservative and report edge cases."""

import importlib.util
import sys
import textwrap
import types
from pathlib import Path

import pytest


REPO = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "lazy_import_edge_cases", REPO / "scripts" / "check_lazy_imports.py"
)
lazy = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(lazy)


def write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(content), encoding="utf-8")
    return path


def test_package_init_source_wins_over_same_named_module(tmp_path, monkeypatch):
    package_dir = tmp_path / "top" / "child"
    module_file = tmp_path / "top" / "child.py"
    package_file = write(package_dir / "__init__.py", "Thing = 1\n")
    write(module_file, "Other = 1\n")
    top = types.ModuleType("top")
    top.__file__ = str(tmp_path / "top" / "__init__.py")
    monkeypatch.setitem(sys.modules, "top", top)

    assert lazy._module_source("top.child") == package_file


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    def Thing(): pass\n", False),
        ("if os.name == 'nt':\n    def Thing(): pass\n", None),
        ("if os.name == 'nt':\n    _LAZY_IMPORTS = {'Thing': '.impl'}\n", None),
        ("def _register(names): pass\n_register(names)\n", None),
        ("for Thing in values:\n    pass\n", None),
        ("Thing: int\n", False),
        ("Thing: int = 1\n", True),
    ],
)
def test_static_definition_requires_runtime_certain_binding(tmp_path, source, expected):
    path = write(tmp_path / "module.py", source)

    assert lazy._static_defines(path, "Thing") is expected


def test_static_ast_checks_parse_and_compile(tmp_path):
    path = write(tmp_path / "module.py", "def Thing(): pass\nreturn\n")

    with pytest.raises(lazy.SourceInspectionError, match="cannot inspect"):
        lazy._static_defines(path, "Thing")
    with pytest.raises(lazy.SourceInspectionError, match="cannot inspect"):
        lazy._static_registry(path)


def test_django_app_configuration_error_is_recognized_without_django_import():
    error_type = type(
        "ImproperlyConfigured",
        (Exception,),
        {"__module__": "django.core.exceptions"},
    )

    assert lazy._is_django_configuration_error(error_type("not configured"))
    assert not lazy._is_django_configuration_error(RuntimeError("other"))


def test_incomplete_declarations_keep_literal_names_and_report_uncertainty(tmp_path):
    path = write(
        tmp_path / "pkg" / "__init__.py",
        """
        __all__ = []
        __all__ += ["Ghost"]
        _LAZY_IMPORTS = {}
        _LAZY_IMPORTS.update({"Ghost": ".ghost"})
        """,
    )

    public_all, registry, uncertainty = lazy._static_registry(path)

    assert "Ghost" in public_all
    assert ("Ghost", ".ghost", "Ghost") in registry
    assert any("__all__ is modified" in item for item in uncertainty)
    assert any("_LAZY_IMPORTS is modified" in item for item in uncertainty)


def test_unresolved_mutating_declaration_is_reported_as_uncertain(tmp_path):
    path = write(
        tmp_path / "pkg" / "__init__.py",
        "__all__ = get_public_names()\n_LAZY_IMPORTS = make_registry()\n",
    )

    public_all, registry, uncertainty = lazy._static_registry(path)

    assert public_all == []
    assert registry == []
    assert any("__all__ declaration" in item for item in uncertainty)
    assert any("_LAZY_IMPORTS declaration" in item for item in uncertainty)


def test_literal_all_extend_is_preserved_but_marked_as_mutated(tmp_path):
    path = write(
        tmp_path / "pkg" / "__init__.py",
        "__all__ = []\n__all__.extend([\"Ghost\"])\n",
    )

    public_all, registry, uncertainty = lazy._static_registry(path)

    assert public_all == ["Ghost"]
    assert registry == []
    assert any("__all__ is modified by extend()" in item for item in uncertainty)


def test_registry_tuple_positions_and_literal_renames_are_preserved(tmp_path):
    path = write(
        tmp_path / "pkg" / "__init__.py",
        """
        TARGET = ".impl"
        _LAZY_IMPORTS = {"Alias": (TARGET, "Real")}
        def _register_lazy(names, module, renames=None): pass
        _register_lazy(["PublicAlias"], ".impl", renames={"PublicAlias": "Real"})
        """,
    )

    _, registry, uncertainty = lazy._static_registry(path)

    assert ("Alias", ".impl", "Real") not in registry
    assert any("module is nonliteral" in item for item in uncertainty)
    assert ("PublicAlias", ".impl", "Real") in registry


def test_invalid_relative_target_is_reported_and_scan_continues(tmp_path, monkeypatch):
    pkg_dir = tmp_path / "badpkg"
    root = write(
        pkg_dir / "__init__.py",
        "_LAZY_IMPORTS = {'bad': ('...', 'Thing'), 'good': ('.good', 'Thing')}\n",
    )
    write(pkg_dir / "good.py", "import missing_optional_edge_case\nThing = 1\n")
    pkg = types.ModuleType("badpkg")
    pkg.__file__ = str(root)
    monkeypatch.setitem(sys.modules, "badpkg", pkg)
    failures: list[str] = []
    skips: list[str] = []
    static: list[str] = []

    lazy._check_package_statically("badpkg", "missing optional", failures, skips, static)

    assert any("invalid relative module" in item for item in failures)
    assert any("'good' verified from source" in item for item in static)


def test_local_transitive_import_failure_is_not_static_success(tmp_path, monkeypatch):
    pkg_dir = tmp_path / "localfailpkg"
    write(
        pkg_dir / "__init__.py",
        """
        _LAZY_IMPORTS = {"Thing": (".heavy", "Thing", ["optional"])}
        __all__ = ["Thing"]
        def __getattr__(name):
            import importlib
            module, attr, _deps = _LAZY_IMPORTS[name]
            return getattr(importlib.import_module(module, __package__), attr)
        """,
    )
    write(pkg_dir / "heavy.py", "from .helpers import missing\nThing = 1\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    for name in [n for n in sys.modules if n == "localfailpkg" or n.startswith("localfailpkg.")]:
        monkeypatch.delitem(sys.modules, name, raising=False)
    static: list[str] = []

    failures, skips = lazy._check_package("localfailpkg", quiet=True, static_checks=static)

    assert any("local import dependency is missing" in item for item in failures)
    assert not any("'Thing' verified from source" in item for item in static)
    assert not skips


def test_local_missing_symbol_import_is_not_static_success(tmp_path, monkeypatch):
    pkg_dir = tmp_path / "localmissingpkg"
    write(
        pkg_dir / "__init__.py",
        """
        _LAZY_IMPORTS = {"Thing": (".heavy", "Thing", ["optional"])}
        __all__ = ["Thing"]
        def __getattr__(name):
            import importlib
            module, attr, _deps = _LAZY_IMPORTS[name]
            return getattr(importlib.import_module(module, __package__), attr)
        """,
    )
    write(pkg_dir / "helpers.py", "Present = 1\n")
    write(pkg_dir / "heavy.py", "from .helpers import Missing\nThing = 1\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    for name in [n for n in sys.modules if n == "localmissingpkg" or n.startswith("localmissingpkg.")]:
        monkeypatch.delitem(sys.modules, name, raising=False)
    static: list[str] = []

    failures, skips = lazy._check_package("localmissingpkg", quiet=True, static_checks=static)

    assert any("local import failed" in item for item in failures)
    assert not any("'Thing' verified from source" in item for item in static)
    assert not skips
