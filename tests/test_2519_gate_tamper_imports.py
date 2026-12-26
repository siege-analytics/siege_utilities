"""#2519 — tamper harness for the check_imports gate (part of #2417/#2263).

The import-diagnostic gate checks a curated public-symbol set against the
installed package, so #2417 split it out. These drive its two pure, importable
entrypoints against a self-contained fixture module on ``sys.path``:

  * ``test_individual_module_import(modpath)`` — GREEN for an importable module,
    RED (``success=False``) for one whose import fails;
  * ``check_function_dependencies(module, fn)`` — GREEN ([]) for a function with
    no missing helper, RED (non-empty) for one that calls a helper the module
    does not provide (the "broken declared dependency" the issue names).

Tamper check: make ``test_individual_module_import`` swallow the import error,
or ``check_function_dependencies`` stop flagging the missing pattern, and the
matching case flips to (wrongly) GREEN.
"""

from __future__ import annotations

import importlib
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_imports.py"
pytestmark = pytest.mark.unit


def _load():
    spec = importlib.util.spec_from_file_location("_gate_imports", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_gate = _load()


def _write_module(tmp_path: Path, name: str, body: str):
    (tmp_path / f"{name}.py").write_text(body, encoding="utf-8")
    sys.path.insert(0, str(tmp_path))
    try:
        importlib.invalidate_caches()
        return importlib.import_module(name)
    finally:
        sys.path.remove(str(tmp_path))


def _cleanup(name: str):
    sys.modules.pop(name, None)


def test_individual_module_import_passes_clean_module(tmp_path):
    result = _gate.test_individual_module_import(
        _write_module(tmp_path, "imp_clean", "def f():\n    return 1\n").__name__
    )
    _cleanup("imp_clean")
    assert result["success"] is True, result


def test_individual_module_import_flags_broken_import(tmp_path):
    # Import a module whose top-level import does not resolve.
    (tmp_path / "imp_broken.py").write_text("import a_module_that_does_not_exist_xyz\n", encoding="utf-8")
    sys.path.insert(0, str(tmp_path))
    try:
        importlib.invalidate_caches()
        result = _gate.test_individual_module_import("imp_broken")
    finally:
        sys.path.remove(str(tmp_path))
        _cleanup("imp_broken")
    assert result["success"] is False, result
    assert "error" in result


def test_check_function_dependencies_clean_is_empty(tmp_path):
    mod = _write_module(tmp_path, "dep_clean", "def g():\n    return 1\n")
    try:
        assert _gate.check_function_dependencies(mod, "g") == []
    finally:
        _cleanup("dep_clean")


def test_check_function_dependencies_flags_missing_helper(tmp_path):
    # g() calls log_info(...) but the module provides no log_info -> missing dep.
    mod = _write_module(tmp_path, "dep_missing", "def g():\n    log_info('x')\n    return 1\n")
    try:
        missing = _gate.check_function_dependencies(mod, "g")
        assert any("log_info" in m for m in missing), missing
    finally:
        _cleanup("dep_missing")
