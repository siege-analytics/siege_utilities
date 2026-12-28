#!/usr/bin/env python3
"""Aggregate runner for hollow-work detection across production Python.

Runs four AST-based checks that catch the structural-emptiness kernel
of hollow-work failure modes (per the modernization session's
hollow-work-prevention memo, adopted as shelf edits in claude-configs-
public#649):

  1. **TODO/FIXME/HACK/XXX without ticket ref** — writing-code:19
     (new shelf rule shipped in claude-configs-public#649). Bare
     placeholder markers in production code without a ticket reference
     or inline-justification block are shipped-incomplete markers with
     no tracking that would ever cause "later" to arrive.

  2. **Tautology asserts** — writing-tests structural smell
     `tautology_assert` (also shipped in #649). Tests whose asserts
     are trivially satisfied by construction cannot fail on any revert
     of the code under test.

  3. **Empty function bodies (pass-only)** — writing-code:11 (silent
     processes must produce observable signals). An empty body fails
     the observable-signal floor.

  4. **NotImplementedError without ticket ref** — writing-code:19
     special case. Same discipline as TODO markers.

The scanner is a RUNNER of existing shelf rules, not a new rule. Each
finding cites the shelf rule it enforces.

## Carve-outs

Three well-defined carve-outs prevent false positives:

- **Abstract methods / Protocol classes** (writing-code:11 carve-out).
  `class Foo(Protocol):` methods and `@abstractmethod`-decorated
  methods legitimately have `pass` or `...` bodies. The scanner
  detects these via AST and skips.

- **Test files** (writing-code:19 carve-out). `tests/**` may carry
  TODO/FIXME markers without ticket ref — test-suite TODOs often
  track "add case when the underlying fix lands" and forcing ticket-
  ref discipline in tests creates noise.

- **Deferred-generation code** (`__init__.py` with `__getattr__`
  lazy shims, `types.SimpleNamespace()`-only bodies). The scanner
  skips module-level `pass` in `__init__.py` files whose body is
  otherwise empty (marker-only files).

## Usage

    python scripts/check_hollow_work.py           # scan siege_utilities/
    python scripts/check_hollow_work.py --strict  # exit non-zero on any hit
    python scripts/check_hollow_work.py --path P  # scan a specific path

Exit code:
    0  No hollow-work markers found (or --strict absent and only warnings).
    1  --strict AND at least one hit found.

Ratcheted per writing-rules:1: run advisory initially, promote to
blocking after per-project cleanup. siege_utilities as of 2026-08-27
has zero TODO/FIXME/HACK markers — meaning the discipline is
achievable and the scanner should exit clean on develop.
"""
from __future__ import annotations

import argparse
import ast
import re
import sys
from pathlib import Path
from typing import Iterator


REPO_ROOT = Path(__file__).resolve().parent.parent

# writing-code:19 markers
MARKER_RE = re.compile(r"#\s*(TODO|FIXME|HACK|XXX)\b", re.IGNORECASE)
TICKET_REF_RE = re.compile(r"#\d+")


def _is_name_or_attr(node: ast.AST, names: set[str]) -> bool:
    if isinstance(node, ast.Name):
        return node.id in names
    if isinstance(node, ast.Attribute):
        return node.attr in names
    if isinstance(node, ast.Subscript):
        return _is_name_or_attr(node.value, names)
    return False


def _class_inherits(cls: ast.ClassDef | None, names: set[str]) -> bool:
    if cls is None:
        return False
    return any(_is_name_or_attr(base, names) for base in cls.bases)


def _enclosing_try_importerror(tree: ast.Module, fn: ast.FunctionDef | ast.AsyncFunctionDef) -> ast.Try | None:
    """Return the try node whose ImportError handler directly contains ``fn``."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.Try):
            continue
        for handler in node.handlers:
            handled = handler.type
            handles_import_error = handled is None or _is_name_or_attr(handled, {"ImportError", "ModuleNotFoundError"})
            if not handles_import_error:
                continue
            if any(child is fn for child in handler.body):
                return node
    return None


def is_fallback_logging_stub(
    tree: ast.Module,
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
) -> bool:
    """Carve out no-op log_* functions inside ImportError fallback blocks."""
    if fn.name not in {"log_info", "log_warning", "log_error", "log_debug"}:
        return False
    enclosing_try = _enclosing_try_importerror(tree, fn)
    if enclosing_try is None:
        return False
    imported_logging = False
    for stmt in enclosing_try.body:
        if isinstance(stmt, ast.ImportFrom):
            module = stmt.module or ""
            imported_names = {alias.name for alias in stmt.names}
            if module.endswith("core.logging") and fn.name in imported_names:
                imported_logging = True
    return imported_logging


def is_protocol_noop_method(fn: ast.FunctionDef | ast.AsyncFunctionDef, cls: ast.ClassDef | None) -> bool:
    """Carve out no-op protocol/context-manager/framework hook methods."""
    if cls is None:
        return False
    has_enter = any(
        isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == "__enter__"
        for item in cls.body
    )
    if fn.name == "__exit__" and has_enter:
        return True
    if fn.name in {"__init__", "update"} and cls.name.lower().startswith(("dummy", "_dummy", "noop", "_noop")):
        return True
    if fn.name == "ready" and _class_inherits(cls, {"AppConfig"}):
        return True
    return False


def is_test_path(path: Path) -> bool:
    """writing-code:19 carve-out — test files exempt from TODO/FIXME/HACK."""
    return "tests" in path.parts


def is_abstract_or_protocol(node: ast.FunctionDef | ast.AsyncFunctionDef,
                             enclosing_class: ast.ClassDef | None) -> bool:
    """writing-code:11 carve-out — abstract / Protocol methods can be empty."""
    # @abstractmethod / @abc.abstractmethod
    for dec in node.decorator_list:
        name = None
        if isinstance(dec, ast.Name):
            name = dec.id
        elif isinstance(dec, ast.Attribute):
            name = dec.attr
        if name in ("abstractmethod", "abstractproperty", "abstractclassmethod",
                    "abstractstaticmethod"):
            return True

    # Class inherits from Protocol / typing.Protocol
    if enclosing_class is not None:
        for base in enclosing_class.bases:
            base_name = None
            if isinstance(base, ast.Name):
                base_name = base.id
            elif isinstance(base, ast.Attribute):
                base_name = base.attr
            elif isinstance(base, ast.Subscript):
                if isinstance(base.value, ast.Name):
                    base_name = base.value.id
                elif isinstance(base.value, ast.Attribute):
                    base_name = base.value.attr
            if base_name in ("Protocol", "ABC", "ABCMeta"):
                return True
    return False


def check_todo_markers(path: Path, source: str) -> Iterator[str]:
    """Check 1: TODO/FIXME/HACK/XXX markers without ticket ref (writing-code:19)."""
    if is_test_path(path):
        return
    lines = source.split("\n")
    for i, line in enumerate(lines, start=1):
        m = MARKER_RE.search(line)
        if not m:
            continue
        # Look at the marker line + previous line for ticket ref
        window = line + "\n" + (lines[i - 2] if i > 1 else "")
        if TICKET_REF_RE.search(window):
            continue
        # Also accept explicit inline-justification block (writing-code:19 carve-out)
        # by looking for a "Reason:" / "Rationale:" keyword on the marker line
        if re.search(r"\b(Reason|Rationale|Justification|Because):", line):
            continue
        yield f"{path}:{i}: {m.group(0)} without ticket-ref (writing-code:19)"


def check_tautology_asserts(path: Path, tree: ast.Module) -> Iterator[str]:
    """Check 2: tautology asserts (writing-tests tautology_assert smell)."""
    if not is_test_path(path):
        return
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assert):
            continue
        t = node.test
        # assert True / assert 1 / assert "non-empty"
        if isinstance(t, ast.Constant) and t.value:
            yield f"{path}:{node.lineno}: assert <constant-truthy> (tautology_assert)"
            continue
        # assert x == x / assert x is x
        if (isinstance(t, ast.Compare)
                and len(t.comparators) == 1
                and isinstance(t.left, ast.Name)
                and isinstance(t.comparators[0], ast.Name)
                and t.left.id == t.comparators[0].id):
            op = type(t.ops[0]).__name__
            yield f"{path}:{node.lineno}: assert <name> {op} <same-name> (tautology_assert)"


def _collect_function_class_pairs(
    tree: ast.Module,
) -> Iterator[tuple[ast.FunctionDef | ast.AsyncFunctionDef, ast.ClassDef | None]]:
    """Walk the tree yielding (function_node, enclosing_class_or_None) pairs."""
    def walk(node: ast.AST, enclosing_class: ast.ClassDef | None) -> Iterator:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node, enclosing_class
            for child in ast.iter_child_nodes(node):
                yield from walk(child, None)  # nested funcs lose class context
        elif isinstance(node, ast.ClassDef):
            for child in node.body:
                yield from walk(child, node)
        else:
            for child in ast.iter_child_nodes(node):
                yield from walk(child, enclosing_class)

    for pair in walk(tree, None):
        yield pair


def check_empty_bodies(path: Path, tree: ast.Module) -> Iterator[str]:
    """Check 3: pass-only function bodies (writing-code:11 signal floor)."""
    if is_test_path(path):
        return
    for fn, cls in _collect_function_class_pairs(tree):
        if is_abstract_or_protocol(fn, cls):
            continue
        if is_fallback_logging_stub(tree, fn):
            continue
        if is_protocol_noop_method(fn, cls):
            continue
        body = fn.body
        # Skip docstring-only bodies
        if (len(body) == 1 and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)):
            continue
        # Detect (docstring? + pass) or (just pass) or (just Ellipsis)
        stmts = body[:]
        if (stmts and isinstance(stmts[0], ast.Expr)
                and isinstance(stmts[0].value, ast.Constant)
                and isinstance(stmts[0].value.value, str)):
            stmts = stmts[1:]  # strip docstring
        if len(stmts) == 1 and isinstance(stmts[0], ast.Pass):
            yield f"{path}:{fn.lineno}: def {fn.name}() has pass-only body (writing-code:11)"
        elif (len(stmts) == 1 and isinstance(stmts[0], ast.Expr)
              and isinstance(stmts[0].value, ast.Constant)
              and stmts[0].value.value is ...):
            yield f"{path}:{fn.lineno}: def {fn.name}() has ellipsis-only body (writing-code:11)"


def check_notimplemented_no_ref(path: Path, tree: ast.Module, source: str) -> Iterator[str]:
    """Check 4: raise NotImplementedError without ticket ref (writing-code:19)."""
    if is_test_path(path):
        return
    lines = source.split("\n")
    for fn, cls in _collect_function_class_pairs(tree):
        if is_abstract_or_protocol(fn, cls):
            continue
        for node in ast.walk(fn):
            if not isinstance(node, ast.Raise):
                continue
            exc = node.exc
            exc_name = None
            if isinstance(exc, ast.Call):
                if isinstance(exc.func, ast.Name):
                    exc_name = exc.func.id
                elif isinstance(exc.func, ast.Attribute):
                    exc_name = exc.func.attr
            elif isinstance(exc, ast.Name):
                exc_name = exc.id
            if exc_name != "NotImplementedError":
                continue
            # Look for ticket ref on the raise line or preceding 5 lines
            start = max(0, node.lineno - 5)
            window = "\n".join(lines[start:node.lineno])
            if TICKET_REF_RE.search(window):
                continue
            yield f"{path}:{node.lineno}: raise NotImplementedError without ticket-ref in preceding 5 lines (writing-code:19)"


def _func_has_real_assertion(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """True if the test function contains ANY real assertion signal:
    an ``assert`` statement, a ``pytest.raises``/``warns``/``deprecated_call``
    context or call, or an ``assert*``-named method call (``self.assertEqual``,
    mock ``.assert_called_with``, ...)."""
    for node in ast.walk(fn):
        if isinstance(node, ast.Assert):
            return True
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            attr = node.func.attr
            if attr.startswith("assert") or attr in ("assert_called", "assert_called_once",
                                                      "assert_called_with", "assert_called_once_with",
                                                      "assert_any_call", "assert_has_calls",
                                                      "assert_not_called"):
                return True
            if attr in ("raises", "warns", "deprecated_call"):  # pytest.raises(...) etc.
                return True
    return False


def _calls_into_code(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """True if the function body contains at least one call (so pure-skeleton
    or data-only helpers aren't flagged as assertion-free 'tests')."""
    for node in ast.walk(fn):
        if isinstance(node, ast.Call):
            return True
    return False


def _is_pytest_test(fn: ast.FunctionDef | ast.AsyncFunctionDef, cls: ast.ClassDef | None) -> bool:
    if not fn.name.startswith("test"):
        return False
    # skip fixtures / parametrize-helper decorated as non-tests is rare; keep simple
    for dec in fn.decorator_list:
        d = dec.func if isinstance(dec, ast.Call) else dec
        name = getattr(d, "attr", None) or getattr(d, "id", None)
        if name in ("fixture", "skip", "xfail"):
            return False
    return True


def _assert_is_presence_only(test: ast.expr) -> bool:
    """A single ``assert`` test that only checks presence/truthiness, never a
    concrete expected VALUE: ``assert foo(...)``, ``assert x``, ``assert x is
    not None``, ``assert x is None``, ``assert not x``, ``assert x is True``."""
    if isinstance(test, (ast.Call, ast.Name, ast.Attribute, ast.Subscript)):
        return True
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        return True
    if isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], (ast.Is, ast.IsNot)):
        comp = test.comparators[0]
        if isinstance(comp, ast.Constant) and comp.value in (None, True, False):
            return True
    return False


def check_assertion_free_tests(path: Path, tree: ast.Module) -> Iterator[str]:
    """ADVISORY: a ``test_*`` that calls into code but makes NO assertion of any
    kind — the 'runs the code, checks nothing' shape mutation testing exposes."""
    if not is_test_path(path):
        return
    for fn, cls in _collect_function_class_pairs(tree):
        if not _is_pytest_test(fn, cls):
            continue
        if _func_has_real_assertion(fn):
            continue
        if not _calls_into_code(fn):
            continue  # no call = setup/placeholder, not a vacuous assertion
        yield (f"{path}:{fn.lineno}: test {fn.name}() exercises code but has NO "
               f"assertion (assertion-free test; ADVISORY)")


def check_presence_only_asserts(path: Path, tree: ast.Module) -> Iterator[str]:
    """ADVISORY: a ``test_*`` whose EVERY assertion is presence-only (truthiness
    / ``is [not] None``), never checking a computed VALUE — and uses no
    ``assert*`` method / ``pytest.raises``. Catches tests that assert a call
    merely ran, not that it returned the right thing."""
    if not is_test_path(path):
        return
    for fn, cls in _collect_function_class_pairs(tree):
        if not _is_pytest_test(fn, cls):
            continue
        asserts = [n for n in ast.walk(fn) if isinstance(n, ast.Assert)]
        if not asserts:
            continue  # assertion-free is the other check
        # if it uses an assert*-method or pytest.raises, it's checking something
        has_method_assert = False
        for node in ast.walk(fn):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr.startswith("assert") or node.func.attr in ("raises", "warns", "deprecated_call"):
                    has_method_assert = True
                    break
        if has_method_assert:
            continue
        if all(_assert_is_presence_only(a.test) for a in asserts):
            yield (f"{path}:{fn.lineno}: test {fn.name}() has only presence-only "
                   f"assertions (no value checked; ADVISORY)")


def scan_tests_advisory(path: Path) -> list[str]:
    """Run the ADVISORY test-substance checks on a single test file."""
    try:
        source = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return []
    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError:
        return []
    findings: list[str] = []
    findings.extend(check_assertion_free_tests(path, tree))
    findings.extend(check_presence_only_asserts(path, tree))
    return findings


def scan_file(path: Path) -> list[str]:
    """Run all 4 checks on a single file. Returns list of finding strings."""
    try:
        source = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return []
    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError:
        return []
    findings: list[str] = []
    findings.extend(check_todo_markers(path, source))
    findings.extend(check_tautology_asserts(path, tree))
    findings.extend(check_empty_bodies(path, tree))
    findings.extend(check_notimplemented_no_ref(path, tree, source))
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--path", default="siege_utilities",
                        help="Root path to scan (default: siege_utilities)")
    parser.add_argument("--strict", action="store_true",
                        help="Exit non-zero on any finding (default: report only)")
    parser.add_argument("--tests-path", default="tests",
                        help="Root for the ADVISORY test-substance checks "
                             "(assertion-free + presence-only; default: tests)")
    parser.add_argument("--test-substance", action="store_true",
                        help="Run the ADVISORY test-substance scan (assertion-free "
                             "+ presence-only tests, #2675). Opt-in so it does not "
                             "alter the existing production hollow-work gate; wire a "
                             "dedicated advisory CI step when ready.")
    args = parser.parse_args()

    root = REPO_ROOT / args.path if not Path(args.path).is_absolute() else Path(args.path)
    if not root.exists():
        print(f"ERROR: {root} does not exist", file=sys.stderr)
        return 1

    files = sorted(root.rglob("*.py"))
    findings: list[str] = []
    for path in files:
        if "__pycache__" in path.parts:
            continue
        findings.extend(scan_file(path))

    print(f"check_hollow_work: scanned {len(files)} files under {root}")
    if findings:
        print(f"{len(findings)} finding(s):")
        for f in findings:
            print(f"  {f}")
        if args.strict:
            print("\n--strict: failing due to findings above.")
            return 1
    else:
        print("OK: no hollow-work markers found.")

    # ADVISORY test-substance scan (#2675): assertion-free + presence-only tests.
    # Advisory-FIRST — reported, never fails the build yet; promote to blocking
    # per module after cleanup (same ratchet rollout as the production checks).
    if args.test_substance:
        tests_root = (REPO_ROOT / args.tests_path
                      if not Path(args.tests_path).is_absolute() else Path(args.tests_path))
        if tests_root.exists():
            tfiles = [p for p in sorted(tests_root.rglob("test_*.py"))
                      if "__pycache__" not in p.parts]
            advisory: list[str] = []
            for p in tfiles:
                advisory.extend(scan_tests_advisory(p))
            print(f"\ncheck_hollow_work[test-substance, ADVISORY]: scanned "
                  f"{len(tfiles)} test files under {tests_root}")
            if advisory:
                print(f"{len(advisory)} advisory finding(s) (NOT failing the build):")
                for f in advisory:
                    print(f"  {f}")
            else:
                print("OK: no assertion-free / presence-only tests found.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
