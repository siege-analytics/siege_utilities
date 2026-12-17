"""The API contract sees signature changes behind lazy optional-dependency exports (#2087).

A synthetic package in ``tmp_path`` reproduces the siege_utilities pattern: a
``_LAZY_IMPORTS`` registry and a PEP 562 ``__getattr__`` that returns a
``(*args, **kwargs)`` stand-in flagged ``__siege_optional_dependency_wrapper__``
when the optional dependency is missing. Both contract sides then show the
same wrapper signature, so only the static (source) signature can reveal a
changed default.
"""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts" / "contracts"
PACKAGE = "lazypkg2087"

INIT = '''
import importlib

_LAZY_IMPORTS = {}


def _register_lazy(names, module, deps=None):
    for name in names:
        _LAZY_IMPORTS[name] = (module, name, deps or [])


def _create_dependency_wrapper(func_name, required_deps):
    def wrapper(*args, **kwargs):
        raise ImportError(func_name + " requires " + ", ".join(required_deps))
    wrapper.__name__ = func_name
    wrapper.__qualname__ = func_name
    wrapper.__siege_optional_dependency_wrapper__ = True
    wrapper.__siege_missing_dependencies__ = tuple(required_deps)
    return wrapper


_register_lazy(["write_table", "Reporter", "DEFAULT_URL", "make_chart"], ".io_mod",
               deps=["missing_dep_2087"])
_register_lazy(["plain_helper"], ".plain_mod")


def __getattr__(name):
    if name in _LAZY_IMPORTS:
        module_path, attr, deps = _LAZY_IMPORTS[name]
        try:
            return getattr(importlib.import_module(module_path, __package__), attr)
        except ImportError:
            return _create_dependency_wrapper(attr, deps)
    raise AttributeError(name)


def __dir__():
    return sorted(set(globals()) | set(_LAZY_IMPORTS))
'''

IO_MOD = '''
import missing_dep_2087  # noqa: F401  (absent, so the package returns wrappers)

from .charts import make_chart  # noqa: F401  (re-export, followed statically)

DEFAULT_URL = "{url}"


def write_table(df, path: str, mode: str = "{mode}") -> None:
    pass


class Reporter:
    def __init__(self, client: str, output_dir=None{extra_param}):
        pass
'''

CHARTS = '''
def make_chart(data, width: {width_type} = {width}, height: {width_type} = {height}):
    pass
'''

PLAIN = '''
def plain_helper(x, y: int = {y}):
    return x
'''


def _load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def generate():
    return _load("generate_public_api_contract")


@pytest.fixture(scope="module")
def compare():
    return _load("compare_public_api_contracts")


def _write_package(root: Path, *, mode, url="https://example.invalid", extra_param="",
                   width_type="int", width="800", height="600", y="1"):
    pkg = root / PACKAGE
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text(INIT, encoding="utf-8")
    (pkg / "io_mod.py").write_text(
        IO_MOD.format(mode=mode, url=url, extra_param=extra_param), encoding="utf-8")
    (pkg / "charts.py").write_text(
        CHARTS.format(width_type=width_type, width=width, height=height), encoding="utf-8")
    (pkg / "plain_mod.py").write_text(PLAIN.format(y=y), encoding="utf-8")
    return root


def _contract(generate, root, monkeypatch):
    for module in [m for m in sys.modules if m == PACKAGE or m.startswith(PACKAGE + ".")]:
        del sys.modules[module]
    monkeypatch.syspath_prepend(str(root))
    try:
        return generate.build_contract(PACKAGE)
    finally:
        for module in [m for m in sys.modules if m == PACKAGE or m.startswith(PACKAGE + ".")]:
            del sys.modules[module]


@pytest.fixture
def contracts(generate, tmp_path, monkeypatch):
    base = _write_package(tmp_path / "base", mode="overwrite")
    cand = _write_package(tmp_path / "cand", mode="errorifexists", extra_param=", branding=None",
                          width_type="float", width="8.0", height="6.0")
    return _contract(generate, base, monkeypatch), _contract(generate, cand, monkeypatch)


def test_wrapped_lazy_names_record_a_static_signature(contracts):
    base, cand = contracts
    for contract in (base, cand):
        entry = contract["symbols"]["write_table"]
        assert entry["signature"] == "(*args, **kwargs)"
        assert entry["optional_dependency_wrapper"] is True
        assert entry["missing_dependencies"] == ["missing_dep_2087"]
        assert entry["lazy"] is True
    assert base["symbols"]["write_table"]["static_signature"] == "(df, path: str, mode: str='overwrite') -> None"
    assert cand["symbols"]["write_table"]["static_signature"] == "(df, path: str, mode: str='errorifexists') -> None"


def test_static_signatures_follow_reexports_classes_and_constants(contracts):
    base, cand = contracts
    assert base["symbols"]["make_chart"]["static_signature"] == "(data, width: int=800, height: int=600)"
    assert cand["symbols"]["make_chart"]["static_signature"] == "(data, width: float=8.0, height: float=6.0)"
    assert base["symbols"]["Reporter"]["static_signature"] == "class(client: str, output_dir=None)"
    assert cand["symbols"]["Reporter"]["static_signature"] == "class(client: str, output_dir=None, branding=None)"
    assert base["symbols"]["DEFAULT_URL"]["static_signature"] == "constant[Constant]"


def test_wrapper_only_changes_are_reported(contracts, compare):
    base, cand = contracts
    diff = compare.diff_contracts(base, cand)

    # The runtime records are identical (*args, **kwargs) wrappers on both sides.
    assert base["symbols"]["write_table"]["signature"] == cand["symbols"]["write_table"]["signature"]
    assert diff.signature_changes == {"write_table", "make_chart", "Reporter"}
    ok, errors = compare.evaluate(compare.apply_allowlist(diff, {}, base, cand)[0], "major")
    assert not ok
    assert any("write_table" in error for error in errors)


def test_runtime_rule_is_kept_when_static_signatures_agree(compare):
    base = {"symbols": {"f": {"kind": "function", "signature": "(x)", "static_signature": "(x)"}}}
    cand = {"symbols": {"f": {"kind": "function", "signature": "(x, y=1)", "static_signature": "(x)"}}}
    assert compare.diff_contracts(base, cand).signature_changes == {"f"}


def test_unchanged_package_passes(generate, compare, tmp_path, monkeypatch):
    base = _contract(generate, _write_package(tmp_path / "a", mode="overwrite"), monkeypatch)
    cand = _contract(generate, _write_package(tmp_path / "b", mode="overwrite"), monkeypatch)
    diff = compare.diff_contracts(base, cand)
    assert diff.signature_changes == set()
    assert diff.unverified_symbols == set()
    assert compare.evaluate(compare.apply_allowlist(diff, {}, base, cand)[0], "patch") == (True, [])


def test_unverifiable_wrapper_fails_unless_allowlisted(compare):
    wrapper = {"kind": "function", "signature": "(*args, **kwargs)", "optional_dependency_wrapper": True}
    base = {"symbols": {"g": dict(wrapper, static_signature=None)}}
    cand = {"symbols": {"g": dict(wrapper, static_signature="(x)")}}
    diff = compare.diff_contracts(base, cand)

    assert diff.unverified_symbols == {"g"}
    for impact in ("patch", "minor", "major"):
        ok, errors = compare.evaluate(compare.apply_allowlist(diff, {}, base, cand)[0], impact)
        assert not ok and any("cannot be verified" in e for e in errors), impact
    ok, _ = compare.evaluate(compare.apply_allowlist(diff, {"unverified_symbols": ["g"]}, base, cand)[0], "major")
    assert ok


def test_unresolved_symbol_without_static_signature_is_unverified(compare):
    base = {"symbols": {"h": {"kind": "unresolved", "signature": None}}}
    cand = {"symbols": {"h": {"kind": "unresolved", "signature": None}}}
    assert compare.diff_contracts(base, cand).unverified_symbols == {"h"}


def test_contract_records_its_environment(contracts, generate):
    base, _ = contracts
    env = base["environment"]
    assert env["python"] and env["platform"]
    assert env["optional_dependency_wrappers"] == 4
    assert env["missing_optional_dependencies"] == ["missing_dep_2087"]
    assert env["lazy_symbols"] == 5 and env["lazy_with_static_signature"] == 5
    assert "extras installed" in generate.describe_environment(base)


def test_cli_reports_allowlisted_changes_with_before_and_after(contracts, tmp_path):
    base, cand = contracts
    paths = {}
    for name, data in (("base", base), ("cand", cand),
                       ("allow", {"signature_changes": ["write_table", "make_chart", "Reporter"]})):
        paths[name] = tmp_path / f"{name}.json"
        paths[name].write_text(json.dumps(data), encoding="utf-8")

    result = subprocess.run(
        [sys.executable, str(SCRIPTS / "compare_public_api_contracts.py"),
         "--baseline", str(paths["base"]), "--candidate", str(paths["cand"]),
         "--release-impact", "major", "--allowlist", str(paths["allow"])],
        capture_output=True, text=True, timeout=60,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    out = result.stdout
    assert "Signature changes: 3 (0 unallowlisted, 3 allowlisted)" in out
    assert "static:  (df, path: str, mode: str='overwrite') -> None  ->  " \
           "(df, path: str, mode: str='errorifexists') -> None" in out
    assert "environment: Python " in out and "optional-dependency wrappers: 4" in out
    assert "API contract check: PASS" in out


def test_unused_allowlist_entries_are_found_per_category(contracts, compare):
    base, cand = contracts
    raw = compare.diff_contracts(base, cand)
    allowlist = {
        "signature_changes": ["write_table", "make_chart", "Reporter", "gone_long_ago"],
        "removed_symbols": ["old_name"],
        "kind_changes": ["write_table"],
        "unverified_symbols": ["never_unverified"],
    }

    _, outcome = compare.apply_allowlist(raw, allowlist, base, cand)
    assert outcome.unused == {
        "removed_symbols": ["old_name"],
        "signature_changes": ["gone_long_ago"],
        "kind_changes": ["write_table"],
        "unverified_symbols": ["never_unverified"],
    }
    _, outcome2 = compare.apply_allowlist(raw, {"signature_changes": ["write_table"]}, base, cand)
    assert outcome2.unused == {}


def test_cli_warns_on_unused_entries_without_failing(contracts, tmp_path):
    base, cand = contracts
    (tmp_path / "base.json").write_text(json.dumps(base), encoding="utf-8")
    (tmp_path / "cand.json").write_text(json.dumps(cand), encoding="utf-8")
    (tmp_path / "allow.json").write_text(json.dumps(
        {"signature_changes": ["write_table", "make_chart", "Reporter", "gone_long_ago"],
         "removed_symbols": ["old_name"]}), encoding="utf-8")

    result = subprocess.run(
        [sys.executable, str(SCRIPTS / "compare_public_api_contracts.py"),
         "--baseline", str(tmp_path / "base.json"), "--candidate", str(tmp_path / "cand.json"),
         "--release-impact", "major", "--allowlist", str(tmp_path / "allow.json")],
        capture_output=True, text=True, timeout=60,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "WARNING: 2 allow-list entries matched no change" in result.stdout
    assert "  removed_symbols: ['old_name']" in result.stdout
    assert "  signature_changes: ['gone_long_ago']" in result.stdout
    assert "API contract check: PASS" in result.stdout


def _pinned(base, cand, name):
    bs, cs = base["symbols"][name], cand["symbols"][name]
    return {
        "name": name,
        "baseline": base.get("package_version"),
        "before": {"runtime": bs.get("signature"), "static": bs.get("static_signature")},
        "after": {"runtime": cs.get("signature"), "static": cs.get("static_signature")},
    }


def test_cli_prints_no_warning_when_every_entry_is_used(contracts, tmp_path):
    base, cand = contracts
    (tmp_path / "base.json").write_text(json.dumps(base), encoding="utf-8")
    (tmp_path / "cand.json").write_text(json.dumps(cand), encoding="utf-8")
    # Pinned entries that match exactly exempt silently - no legacy/unused warning.
    (tmp_path / "allow.json").write_text(json.dumps(
        {"signature_changes": [_pinned(base, cand, n)
                               for n in ("write_table", "make_chart", "Reporter")]}), encoding="utf-8")

    result = subprocess.run(
        [sys.executable, str(SCRIPTS / "compare_public_api_contracts.py"),
         "--baseline", str(tmp_path / "base.json"), "--candidate", str(tmp_path / "cand.json"),
         "--release-impact", "major", "--allowlist", str(tmp_path / "allow.json")],
        capture_output=True, text=True, timeout=60,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "WARNING" not in result.stdout
    assert "matched no change" not in result.stdout
    assert "API contract check: PASS" in result.stdout


def test_repository_allowlist_has_only_entries_a_category_can_use():
    allowlist = json.loads((SCRIPTS / "contract_allowlist.json").read_text(encoding="utf-8"))
    categories = {"added_symbols", "removed_symbols", "signature_changes",
                  "kind_changes", "unverified_symbols"}
    # Only the known categories (plus an optional "_comment" doc key).
    assert set(allowlist) - {"_comment"} <= categories
    for key in categories:
        entries = allowlist.get(key, [])
        # Names unique per category (entries may be plain names or pinned objects, #2107).
        names = [e if isinstance(e, str) else e["name"] for e in entries]
        assert len(names) == len(set(names)), key
    # Pinned categories carry the exact baseline + before/after they permit.
    for key in ("signature_changes", "kind_changes"):
        for entry in allowlist.get(key, []):
            if isinstance(entry, dict):
                assert {"name", "baseline", "before", "after"} <= set(entry), entry


def test_cli_fails_on_unallowlisted_wrapper_change(contracts, tmp_path):
    base, cand = contracts
    (tmp_path / "base.json").write_text(json.dumps(base), encoding="utf-8")
    (tmp_path / "cand.json").write_text(json.dumps(cand), encoding="utf-8")
    (tmp_path / "allow.json").write_text("{}", encoding="utf-8")

    result = subprocess.run(
        [sys.executable, str(SCRIPTS / "compare_public_api_contracts.py"),
         "--baseline", str(tmp_path / "base.json"), "--candidate", str(tmp_path / "cand.json"),
         "--release-impact", "major", "--allowlist", str(tmp_path / "allow.json")],
        capture_output=True, text=True, timeout=60,
    )

    assert result.returncode == 1
    assert "Signature changes: 3 (3 unallowlisted, 0 allowlisted)" in result.stdout
    assert "API contract check: FAIL" in result.stdout
