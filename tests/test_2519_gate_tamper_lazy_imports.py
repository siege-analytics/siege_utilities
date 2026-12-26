"""#2519 — tamper harness for the check_lazy_imports gate (part of #2417/#2263).

The lazy-import gate scans a package's PEP-562 ``_LAZY_IMPORTS`` registry, so
#2417 split it out as needing a package fixture. These drive its
``_check_package(pkg_name, ...)`` entrypoint against a self-contained fixture
package on ``sys.path``: a well-formed registry is GREEN (no failures) and each
drift it is meant to catch makes it RED — a registry entry pointing at a missing
target module, an entry whose target exists but lacks the named attribute, and a
``__all__`` name with no registry entry or definition.

Tamper check: delete the matching failure branch in ``_check_package`` and the
corresponding ``_red`` case flips to (wrongly) GREEN.
"""

from __future__ import annotations

import importlib
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_lazy_imports.py"
pytestmark = pytest.mark.unit


def _load():
    spec = importlib.util.spec_from_file_location("_gate_lazy_imports", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_gate = _load()

_INIT_TEMPLATE = '''\
_LAZY_IMPORTS = {lazy!r}
__all__ = {all!r}


def __getattr__(name):
    if name in _LAZY_IMPORTS:
        import importlib
        modpath = _LAZY_IMPORTS[name]
        mod = importlib.import_module(modpath, __name__)
        return getattr(mod, name)
    raise AttributeError(name)
'''


def _make_pkg(tmp_path: Path, pkgname: str, lazy: dict, all_: list[str],
              realmod_body: str = "") -> None:
    pkg = tmp_path / pkgname
    pkg.mkdir()
    (pkg / "__init__.py").write_text(
        _INIT_TEMPLATE.format(lazy=lazy, all=all_), encoding="utf-8"
    )
    if realmod_body:
        (pkg / "realmod.py").write_text(realmod_body, encoding="utf-8")


def _run(tmp_path: Path, pkgname: str, lazy: dict, all_: list[str], realmod_body=""):
    _make_pkg(tmp_path, pkgname, lazy, all_, realmod_body)
    sys.path.insert(0, str(tmp_path))
    try:
        importlib.invalidate_caches()
        failures, _skips = _gate._check_package(pkgname, quiet=True, static_checks=[])
        return failures
    finally:
        sys.path.remove(str(tmp_path))
        for mod in list(sys.modules):
            if mod == pkgname or mod.startswith(pkgname + "."):
                del sys.modules[mod]


def test_clean_registry_is_green(tmp_path):
    failures = _run(
        tmp_path, "lazyfix_green",
        lazy={"good": ".realmod"}, all_=["good"],
        realmod_body="good = 1\n",
    )
    assert failures == [], failures


def test_registry_points_at_missing_module_is_red(tmp_path):
    failures = _run(
        tmp_path, "lazyfix_missmod",
        lazy={"good": ".nonexistent"}, all_=["good"],
        realmod_body="good = 1\n",
    )
    assert any("cannot be imported" in f and "good" in f for f in failures), failures


def test_registry_target_missing_attribute_is_red(tmp_path):
    failures = _run(
        tmp_path, "lazyfix_noattr",
        lazy={"good": ".realmod"}, all_=["good"],
        realmod_body="something_else = 1\n",  # realmod exists but has no `good`
    )
    assert any("has no attribute" in f and "good" in f for f in failures), failures


def test_all_name_without_registry_entry_is_red(tmp_path):
    failures = _run(
        tmp_path, "lazyfix_allgap",
        lazy={"good": ".realmod"}, all_=["good", "orphan"],  # orphan unregistered/undefined
        realmod_body="good = 1\n",
    )
    assert any("orphan" in f for f in failures), failures
