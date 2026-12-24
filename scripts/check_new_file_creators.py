#!/usr/bin/env python3
"""Reject unguarded new file/directory creators in siege_utilities (#1763).

Every directory and file creation under ``siege_utilities/`` must go through
the ``files`` package (the choke point, which validates new component names),
or its enclosing function must call ``reject_unsafe_new_directory_names`` /
``reject_unsafe_new_file_path`` before creating, so a new component with a
C0/DEL/C1 control character or a lone surrogate is refused. This AST scan
flags any ``Path.mkdir`` / ``os.mkdir`` / ``os.makedirs`` /
``open(..., 'w'|'a'|'x')`` / ``Path.open(..., 'w'|'a'|'x')`` / ``Path.write_text``
/ ``Path.write_bytes`` / ``Path.touch`` / ``tempfile.mkstemp`` /
``tempfile.mkdtemp`` / ``tempfile.NamedTemporaryFile`` callsite that is neither
in ``files/`` nor guarded by a ``reject_*`` call in its enclosing function.

SCOPING (#1763, interpretation of the issue's "allow-list starts empty"):
a literally empty allow-list would require routing all ~175 creator callsites
through the choke point at once (an unreviewable epic). Following the #1709
exception-contract precedent the issue cites, "starts empty" means NO blanket
file-level exemptions and EVERY entry justified -- not zero entries. This PR
routes the named caller-supplied-path writers (config/*.py + core/logging.py)
and SEEDS the allow-list with the remaining pre-existing creators, each
justified by class. The result is ZERO UNLISTED (every creator is either
guarded or justified), so the falsifier holds: a NEW raw ``Path('x').mkdir()``
anywhere under ``siege_utilities/`` fails RED. Draining the seeded entries is
tracked in the follow-up issue referenced by the allow-list justifications.

Allow-list keys bind the path, qualified owner and creator-call AST digest, so
editing or moving a creator invalidates its reviewed entry. Stale entries and
empty justifications fail.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)

# Attribute-call creators: <x>.mkdir(...), os.makedirs(...), tempfile.mkstemp(...), etc.
CREATOR_ATTRS = frozenset({
    "mkdir", "makedirs", "mkstemp", "mkdtemp", "NamedTemporaryFile",
    "write_text", "write_bytes", "touch",
})
# The reject helpers that sanction an enclosing function.
REJECT_CALLS = frozenset({
    "reject_unsafe_new_directory_names", "reject_unsafe_new_file_path",
})
WRITE_MODE_CHARS = ("w", "a", "x")


def call_name(func):
    """The attribute or bare name a Call targets ('mkdir', 'open', ...)."""
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return None


def is_write_open(node):
    """True for ``open(path, 'w'|'a'|'x'...)`` or ``p.open('w'...)`` (creating modes).

    Reads ('r', 'rb', 'r+') never create and are not flagged. The mode may be
    a ``mode=`` keyword or a positional string; a non-literal mode is treated
    conservatively as NOT a creator (it cannot be statically proven to create).
    """
    if call_name(node.func) != "open":
        return False
    mode = None
    for keyword in node.keywords:
        if keyword.arg == "mode" and isinstance(keyword.value, ast.Constant):
            mode = keyword.value.value
    if mode is None:
        # builtin open(path, mode) has mode as the 2nd positional; Path.open(mode)
        # has it as the 1st. Scan positionals for a string literal either way.
        for argument in node.args:
            if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
                mode = argument.value
                break
    return isinstance(mode, str) and any(char in mode for char in WRITE_MODE_CHARS)


def is_creator(node):
    """True when a Call creates a file or directory by the patterns above."""
    if not isinstance(node, ast.Call):
        return False
    name = call_name(node.func)
    if name in CREATOR_ATTRS:
        return True
    return is_write_open(node)


def function_is_guarded(function, parents):
    """True when ``function``'s own scope calls a reject_* helper.

    Walks the function body without descending into nested def/lambda/class
    scopes, so a reject call must sit in the same function as the creator it
    sanctions (the granularity the #1763 choke-point contract specifies).
    """
    if function is None:
        return False

    def walk(nodes):
        for node in nodes:
            if isinstance(node, SCOPES):
                continue
            yield node
            yield from walk(ast.iter_child_nodes(node))

    for node in walk(function.body):
        if isinstance(node, ast.Call) and call_name(node.func) in REJECT_CALLS:
            return True
    return False


def canonical_ast(node):
    """Serialize semantic AST fields consistently across Python 3.11-3.15.

    Ignore absent/empty optional fields while preserving node types and all
    populated fields, so a creator-call edit invalidates its reviewed entry.
    """
    if isinstance(node, ast.AST):
        return (
            type(node).__name__,
            tuple(
                (name, canonical_ast(value))
                for name, value in sorted(ast.iter_fields(node))
                if value is not None and value != []
            ),
        )
    if isinstance(node, list):
        return tuple(canonical_ast(value) for value in node)
    return node


class SourceRootNotFound(FileNotFoundError):
    """The scan root has no ``siege_utilities/`` directory to check."""


def scan(root):
    """Return keyed creator violations, without importing any scanned module.

    A creator is sanctioned (not returned) when its file is under
    ``siege_utilities/files/`` or its enclosing function calls a reject_*
    helper. Every other creator is returned and must be allow-listed.
    """
    source = root / "siege_utilities"
    if not source.is_dir():
        raise SourceRootNotFound(f"ERROR: source root not found: {source}")
    found = []
    for path in sorted(source.rglob("*.py")):
        if "tests" in path.parts or path.name.startswith("test_"):
            continue
        relative = path.relative_to(root).as_posix()
        in_files_choke_point = "files" in path.relative_to(source).parts[:1]
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        parents = {
            child: parent
            for parent in ast.walk(tree)
            for child in ast.iter_child_nodes(parent)
        }
        occurrences = {}
        for node in ast.walk(tree):
            if not is_creator(node):
                continue
            owner = []
            function = None
            child = node
            while child in parents:
                parent = parents[child]
                if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    owner.append(parent.name)
                    if function is None and not isinstance(parent, ast.ClassDef):
                        function = parent
                child = parent
            if in_files_choke_point or function_is_guarded(function, parents):
                continue
            digest = hashlib.sha256(repr(canonical_ast(node)).encode()).hexdigest()[:16]
            qualified = ".".join(reversed(owner)) or "<module>"
            key = f"{relative}::{qualified}::{digest}"
            occurrences[key] = occurrences.get(key, 0) + 1
            found.append({
                "key": f"{key}::{occurrences[key]}",
                "location": f"{relative}:{node.lineno}",
                "creator": call_name(node.func),
            })
    return found


ALLOWLIST_ERROR = "Every allow-list entry must have a nonempty justification"


def load_allowlist(root, allowlist=None):
    """Read the allow-list and reject any entry without a nonempty justification."""
    path = allowlist or root / "scripts/new_file_creators_allowlist.json"
    allow = json.loads(path.read_text()) if path.exists() else {}
    if not isinstance(allow, dict) or any(
        not isinstance(reason, str) or not reason.strip() for reason in allow.values()
    ):
        raise ValueError(ALLOWLIST_ERROR)
    return allow


def main(argv=None):
    """Check the tree against reviewed creators and print zero-unlisted proof."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--allowlist", type=Path)
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args(argv)
    try:
        allow = load_allowlist(args.root, args.allowlist)
    except ValueError as exc:
        parser.error(str(exc))
    try:
        found = scan(args.root)
    except SourceRootNotFound as exc:
        print(exc, file=sys.stderr)
        return 1
    # Keys starting with '_' are documentation (e.g. '_scope_note'), not
    # creator entries: they never match a creator key, so exclude them from the
    # stale check rather than reporting them as dangling.
    entry_keys = {key for key in allow if not key.startswith("_")}
    unlisted = [item for item in found if item["key"] not in allow]
    stale = sorted(entry_keys - {item["key"] for item in found})
    print(
        f"creators flagged: {len(found)}; unlisted: {len(unlisted)}; stale allow-list: {len(stale)}"
    )
    if args.list:
        for item in unlisted:
            print(f"  {item['location']} {item['key']}")
        for key in stale:
            print(f"  STALE {key}")
    return int(bool(unlisted or stale))


if __name__ == "__main__":
    raise SystemExit(main())
