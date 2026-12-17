"""#1612: CI gates must detect what they claim to check.

One test group per gate. Each probe is a case the gate used to pass.
"""

import configparser
import importlib.util
import subprocess
import sys
import textwrap
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"


def _load(name):
    spec = importlib.util.spec_from_file_location(f"gate_{name}", SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- Lint ratchet: flake8 failures and repeated violations --------------------

@pytest.fixture
def ratchet():
    return _load("check_lint_ratchet")


# Tests run in a temporary cwd (tests/conftest.py), so the changed-file list
# carries the absolute path (phase 2 keeps files that exist) and the
# repository-relative one (phase 3 matches domain prefixes).
CHANGED = f"scripts/check_lint_ratchet.py\n{SCRIPTS / 'check_lint_ratchet.py'}\n"


def _fake_run(flake8_rc=0, flake8_stdout="", flake8_stderr=""):
    """Capture flake8_rc, flake8_stdout and flake8_stderr for the fake runner."""
    def run(cmd):
        if cmd[0] == "git":
            return subprocess.CompletedProcess(cmd, 0, CHANGED, "")
        return subprocess.CompletedProcess(cmd, flake8_rc, flake8_stdout, flake8_stderr)
    return run


def _run_main(ratchet, monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["check_lint_ratchet.py", *args])
    return ratchet.main()


@pytest.mark.parametrize("phase", ["phase2", "phase3", "phase4"])
def test_flake8_exiting_2_with_empty_stdout_fails(ratchet, monkeypatch, capsys, tmp_path, phase):
    monkeypatch.setattr(ratchet, "run", _fake_run(flake8_rc=2))
    monkeypatch.setattr(ratchet, "PHASE3_DOMAINS", [Path("scripts")])
    baseline = tmp_path / "baseline.txt"
    baseline.write_text("")
    monkeypatch.setattr(ratchet, "PHASE4_BASELINE", baseline)

    rc = _run_main(ratchet, monkeypatch, "--phase", phase, "--base-sha", "a", "--head-sha", "b")

    assert rc == 1
    assert "flake8 exited 2" in capsys.readouterr().out


def test_flake8_writing_to_stderr_fails(ratchet, monkeypatch, capsys):
    monkeypatch.setattr(ratchet, "run", _fake_run(flake8_rc=0, flake8_stderr="plugin crashed"))

    rc = _run_main(ratchet, monkeypatch, "--phase", "phase2", "--base-sha", "a", "--head-sha", "b")

    assert rc == 1
    assert "plugin crashed" in capsys.readouterr().out


def test_flake8_that_cannot_start_fails(ratchet, monkeypatch, capsys):
    def run(cmd):
        if cmd[0] == "git":
            return subprocess.CompletedProcess(cmd, 0, CHANGED, "")
        raise FileNotFoundError("flake8")
    monkeypatch.setattr(ratchet, "run", run)

    rc = _run_main(ratchet, monkeypatch, "--phase", "phase2", "--base-sha", "a", "--head-sha", "b")

    assert rc == 1
    assert "could not be run" in capsys.readouterr().out


def test_flake8_timeout_fails(ratchet, monkeypatch):
    def run(cmd):
        raise subprocess.TimeoutExpired(cmd, timeout=1)
    monkeypatch.setattr(ratchet, "run", run)

    with pytest.raises(ratchet.Flake8Failed, match="could not be run"):
        ratchet.flake8_fingerprints(["file.py"], "E9,F,E722")


VIOLATION = "pkg/mod.py::F841::local variable 'x' is assigned to but never used"


def test_phase4_second_identical_violation_is_new(ratchet, monkeypatch, capsys, tmp_path):
    baseline = tmp_path / "baseline.txt"
    baseline.write_text(f"{VIOLATION}::1\n")
    monkeypatch.setattr(ratchet, "PHASE4_BASELINE", baseline)
    monkeypatch.setattr(ratchet, "run", _fake_run(flake8_rc=1, flake8_stdout=f"{VIOLATION}\n{VIOLATION}\n"))

    rc = _run_main(ratchet, monkeypatch, "--phase", "phase4")

    assert rc == 1
    assert f"{VIOLATION}::2" in capsys.readouterr().out


def test_phase4_baselined_violations_still_pass(ratchet, monkeypatch, capsys, tmp_path):
    baseline = tmp_path / "baseline.txt"
    baseline.write_text(f"{VIOLATION}::1\n{VIOLATION}::2\n")
    monkeypatch.setattr(ratchet, "PHASE4_BASELINE", baseline)
    monkeypatch.setattr(ratchet, "run", _fake_run(flake8_rc=1, flake8_stdout=f"{VIOLATION}\n{VIOLATION}\n"))

    assert _run_main(ratchet, monkeypatch, "--phase", "phase4") == 0
    assert "Phase 4: PASS" in capsys.readouterr().out


def test_clean_flake8_run_passes(ratchet, monkeypatch, capsys):
    monkeypatch.setattr(ratchet, "run", _fake_run(flake8_rc=0))

    rc = _run_main(ratchet, monkeypatch, "--phase", "phase2", "--base-sha", "a", "--head-sha", "b")

    assert rc == 0
    assert "Phase 2: PASS" in capsys.readouterr().out


# --- Lazy-import integrity without extras ---------------------------------------

MISSING_DEP = "siege_missing_dep_1612"


@pytest.fixture
def lazy_pkg(tmp_path, monkeypatch):
    """A synthetic package whose modules need a dependency that is not installed."""
    root = tmp_path / "lazy1612"

    def write(rel, text):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text), encoding="utf-8")

    write("__init__.py", """
        _LAZY_IMPORTS = {
            "real": (".heavy", "real", ["dep"]),
            "drifted": (".heavy", "totally_missing_symbol", ["dep"]),
        }
    """)
    write("heavy.py", f"""
        import {MISSING_DEP}

        def real():
            return 1
    """)
    # A subpackage whose own __init__ needs the missing dependency.
    write("broken/__init__.py", f"""
        import {MISSING_DEP}
        from .mod import good

        _LAZY_IMPORTS = {{}}

        def _register(names, module):
            for name in names:
                _LAZY_IMPORTS[name] = module

        _register(["helper", "ghost_helper"], ".helpers")
        __all__ = ["good", "ghost", "helper"]
    """)
    write("broken/mod.py", "def good():\n    return 1\n")
    write("broken/helpers.py", "def helper():\n    return 1\n")
    # A package that keeps its lazy map in _LAZY and resolves via __getattr__.
    write("lazymap/__init__.py", """
        import importlib

        _LAZY = {"Thing": ".things", "Ghost": ".things"}
        __all__ = list(_LAZY)

        def __getattr__(name):
            if name in _LAZY:
                return getattr(importlib.import_module(_LAZY[name], __package__), name)
            raise AttributeError(name)
    """)
    write("lazymap/things.py", f"""
        import {MISSING_DEP}

        class Thing:
            pass
    """)
    monkeypatch.syspath_prepend(str(tmp_path))
    for name in [m for m in sys.modules if m == "lazy1612" or m.startswith("lazy1612.")]:
        monkeypatch.delitem(sys.modules, name)
    yield "lazy1612"
    for name in [m for m in sys.modules if m == "lazy1612" or m.startswith("lazy1612.")]:
        sys.modules.pop(name, None)


@pytest.fixture
def lazy_checker():
    return _load("check_lazy_imports")


def test_injected_drift_behind_a_missing_dependency_fails(lazy_checker, lazy_pkg):
    static = []
    failures, skips = lazy_checker._check_package(lazy_pkg, quiet=True, static_checks=static)

    assert any("'drifted'" in f and "totally_missing_symbol" in f for f in failures), failures
    assert any("'real' verified from source" in s for s in static), static
    assert not any("'real'" in f for f in failures)


def test_package_whose_init_needs_a_missing_dependency_is_checked_from_source(
    lazy_checker, lazy_pkg,
):
    static = []
    failures, _ = lazy_checker._check_package(f"{lazy_pkg}.broken", quiet=True,
                                               static_checks=static)

    assert any("'ghost'" in f for f in failures), failures
    assert any("'ghost_helper'" in f for f in failures), failures
    assert any("'good' verified" in s for s in static), static
    assert any("'helper' verified" in s for s in static), static


def test_lazy_map_package_names_are_checked_from_source(lazy_checker, lazy_pkg):
    static = []
    failures, _ = lazy_checker._check_package(f"{lazy_pkg}.lazymap", quiet=True,
                                               static_checks=static)

    assert any("'Ghost'" in f for f in failures), failures
    assert any("'Thing' verified" in s for s in static), static


def test_lazy_static_check_fails_on_unparseable_source(lazy_checker, tmp_path):
    source = tmp_path / "broken.py"
    source.write_text("def broken(:\n", encoding="utf-8")

    with pytest.raises(lazy_checker.SourceInspectionError, match="cannot inspect"):
        lazy_checker._static_defines(source, "missing")


# --- Unbounded I/O: import aliases and Popen objects ------------------------------

UNBOUNDED_FIXTURE = '''\
import subprocess as sp
import requests as rq
from subprocess import Popen, run
from urllib.request import urlopen

p = Popen(["x"])
p.communicate()
q = sp.Popen(["x"])
q.wait()
with Popen(["x"]) as r:
    r.communicate()
run(["x"])
rq.get("https://example.invalid")
urlopen("https://example.invalid")
sp.Popen(["x"]).wait()
p.communicate(timeout=5)
p.wait(3)
p.communicate(None, 5)
run(["x"], timeout=1)
p.communicate()  # unbounded-io: ok -- reviewed drain
p.wait()  # unbounded-io: ok --
other = object()
other.wait()
'''


def test_unbounded_io_resolves_aliases_and_popen_objects(tmp_path):
    scanner = _load("check_unbounded_io")
    path = tmp_path / "fixture.py"
    path.write_text(UNBOUNDED_FIXTURE, encoding="utf-8")

    hits = set(scanner.scan_file(path))

    assert hits == {
        (7, "Popen.communicate"),
        (9, "Popen.wait"),
        (11, "Popen.communicate"),
        (12, "subprocess.run"),
        (13, "requests.get"),
        (14, "urllib.request.urlopen"),
        (15, "Popen.wait"),
        (21, "Popen.wait"),  # a waiver without a reason does not count
    }


def test_unbounded_io_keeps_plain_module_calls(tmp_path):
    scanner = _load("check_unbounded_io")
    path = tmp_path / "plain.py"
    path.write_text("import subprocess\nsubprocess.run(['x'])\n", encoding="utf-8")

    assert set(scanner.scan_file(path)) == {(2, "subprocess.run")}


def test_unbounded_io_does_not_skip_unparseable_source(tmp_path):
    scanner = _load("check_unbounded_io")
    path = tmp_path / "broken.py"
    path.write_text("if True print('broken')\n", encoding="utf-8")

    with pytest.raises(SyntaxError):
        list(scanner.scan_file(path))


# --- Extras coherence: every package, undeclared imports -------------------------

@pytest.fixture
def extras_checker():
    return _load("validate_extras_coherence")


def test_every_package_of_an_extra_needs_a_consumer(extras_checker):
    extras = {"geo": ["geopandas>=1.0", "unusedpkg>=2"], "dev": ["pytest"]}
    imported = {"geopandas"}

    violations = extras_checker.check_consumer_present(extras, imported, allowed={})

    assert len(violations) == 1
    assert "'unusedpkg'" in violations[0]


def test_allowed_unconsumed_packages_pass_and_stale_entries_fail(extras_checker):
    extras = {"geo": ["geopandas>=1.0", "fiona>=1.9"]}

    assert extras_checker.check_consumer_present(
        extras, {"geopandas"}, allowed={"fiona": "engine"}) == []
    stale = extras_checker.check_consumer_present(
        extras, {"geopandas", "fiona"}, allowed={"fiona": "engine"})
    assert len(stale) == 1 and "stale" in stale[0]


def test_undeclared_imports_are_reported(extras_checker):
    imported = {"os", "json", "pandas", "yaml", "bs4.element", "mystery.sub", "siege_utilities.core"}

    violations = extras_checker.check_undeclared_imports(
        ["pandas>=2", "pyyaml>=6"], {"web": ["beautifulsoup4>=4"]}, imported, allowed={})

    assert len(violations) == 1
    assert "'mystery'" in violations[0]


def test_google_namespace_does_not_hide_an_undeclared_distribution(extras_checker):
    violations = extras_checker.check_undeclared_imports(
        [], {"analytics": ["google-analytics-data>=0.18"]},
        {"google.analytics.data_v1beta", "google.cloud.storage"}, allowed={},
    )

    assert len(violations) == 1
    assert "'google'" in violations[0]


def test_extras_coherence_does_not_skip_unparseable_source(extras_checker, tmp_path):
    source = tmp_path / "broken.py"
    source.write_text("if True print('broken')\n", encoding="utf-8")

    with pytest.raises(SyntaxError):
        extras_checker.library_imports(tmp_path)


def test_declared_google_namespace_parent_is_provided(extras_checker):
    violations = extras_checker.check_undeclared_imports(
        [], {"analytics": ["google-analytics-data>=0.18"]},
        {"google", "google.analytics", "google.analytics.data_v1beta"}, allowed={},
    )

    assert violations == []


def test_allowed_undeclared_imports_pass_and_stale_entries_fail(extras_checker):
    assert extras_checker.check_undeclared_imports(
        [], {}, {"py4j.protocol"}, allowed={"py4j": "pyspark"}) == []
    stale = extras_checker.check_undeclared_imports(
        [], {}, set(), allowed={"py4j": "pyspark"})
    assert len(stale) == 1 and "stale" in stale[0]


def test_extras_coherence_passes_on_the_repository(extras_checker):
    assert extras_checker.main() == 0


# --- Coverage settings ----------------------------------------------------------

def test_coverage_settings_live_in_pyproject():
    pyproject = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    coverage = pyproject["tool"]["coverage"]
    assert "*/tests/*" in coverage["run"]["omit"]
    assert coverage["run"]["source"] == ["siege_utilities"]
    assert "pragma: no cover" in coverage["report"]["exclude_lines"]

    ini = configparser.ConfigParser(interpolation=None)
    ini.read(REPO / "pytest.ini", encoding="utf-8")
    assert not [section for section in ini.sections() if section.startswith("coverage:")]
