"""Focused regressions for lexical binding and timeout proof in the I/O gate."""

import importlib.util
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def scanner():
    spec = importlib.util.spec_from_file_location(
        "gate_check_unbounded_io", REPO / "scripts" / "check_unbounded_io.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _scan(scanner, tmp_path, source):
    path = tmp_path / "fixture.py"
    path.write_text(source, encoding="utf-8")
    return set(scanner.scan_file(path))


def test_function_import_does_not_override_module_import_in_other_scope(scanner, tmp_path):
    hits = _scan(
        scanner,
        tmp_path,
        """import subprocess

def shadowed():
    from asyncio import subprocess

def target():
    subprocess.run(["x"])
""",
    )

    assert hits == {(7, "subprocess.run")}


@pytest.mark.parametrize(
    "call",
    ["p.wait(*())", "p.communicate(*[b'data'], *())"],
)
def test_starred_arguments_do_not_prove_positional_timeout(scanner, tmp_path, call):
    hits = _scan(scanner, tmp_path, f"import subprocess\np = subprocess.Popen(['x'])\n{call}\n")

    assert len(hits) == 1
    assert next(iter(hits))[1] in {"Popen.wait", "Popen.communicate"}


def test_popen_receiver_bindings_do_not_leak_between_functions(scanner, tmp_path):
    hits = _scan(
        scanner,
        tmp_path,
        """import subprocess

def child():
    p = subprocess.Popen(["x"])

def unrelated():
    p = object()
    p.wait()
""",
    )

    assert hits == set()


def test_reassignment_and_with_bindings_update_popen_receiver_state(scanner, tmp_path):
    hits = _scan(
        scanner,
        tmp_path,
        """import subprocess

def reassigned():
    p = subprocess.Popen(["x"])
    p = object()
    p.wait()

def context_bound():
    with subprocess.Popen(["x"]) as p:
        p.wait()

def context_shadowed():
    with open("x") as p:
        p.wait()
""",
    )

    assert hits == {(10, "Popen.wait")}


def test_waiver_like_string_is_not_a_comment_waiver(scanner, tmp_path):
    hits = _scan(
        scanner,
        tmp_path,
        'import subprocess\nsubprocess.run(["echo", "# unbounded-io: ok -- text"])\n',
    )

    assert hits == {(2, "subprocess.run")}


def test_real_waiver_comment_still_suppresses_violation(scanner, tmp_path):
    hits = _scan(
        scanner,
        tmp_path,
        'import subprocess\nsubprocess.run(["x"])  # unbounded-io: ok -- reviewed cleanup\n',
    )

    assert hits == set()
