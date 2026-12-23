"""#2393: path-safety validation in files.operations fails CLOSED.

Earlier revisions wrapped the ``validate_*`` import in ``try/except ImportError``
and fell back to a bare ``Path(path)``, silently dropping every security check if
the validation module could not be imported. These tests pin both sides of the
contract:

* guard PRESENT  -> paths are actually validated (a sensitive path is rejected);
* guard ABSENT   -> the operation RAISES rather than silently operating on an
  unvalidated path (fail-closed), and the target is left untouched.
"""

import sys

import pytest

import siege_utilities.files.operations as ops


def test_require_path_validation_returns_module():
    """Normal path: the helper returns the real validation module."""
    validation = ops._require_path_validation()
    assert hasattr(validation, "validate_safe_path")
    assert hasattr(validation, "validate_file_path")
    assert hasattr(validation, "validate_directory_path")
    assert hasattr(validation, "PathSecurityError")


def test_require_path_validation_fails_closed_on_import_error(monkeypatch):
    """If the validation module cannot be imported, the helper RAISES.

    It must never return a stand-in that would let an unvalidated path through.
    """
    import siege_utilities.files as files_pkg

    # Force ``from siege_utilities.files import validation`` to fail: drop the
    # already-bound attribute and poison the submodule slot in sys.modules so
    # the import machinery raises ImportError instead of resolving a cached one.
    monkeypatch.delattr(files_pkg, "validation", raising=False)
    monkeypatch.setitem(sys.modules, "siege_utilities.files.validation", None)

    with pytest.raises(ImportError):
        ops._require_path_validation()


def test_validation_active_rejects_sensitive_path():
    """Guard present: a sensitive system path is rejected, not acted upon."""
    validation = ops._require_path_validation()
    with pytest.raises(validation.PathSecurityError):
        # remove_tree validates BEFORE touching the filesystem, so this never
        # removes anything -- the rejection happens in validate_safe_path.
        ops.remove_tree("/etc/shadow")


def test_public_ops_fail_closed_when_validation_unavailable(monkeypatch, tmp_path):
    """Guard absent: every public op raises ImportError and leaves state intact.

    Proves no call site silently degrades to an unvalidated ``Path(path)``.
    """
    def _boom():
        raise ImportError("validation unavailable (simulated, #2393)")

    monkeypatch.setattr(ops, "_require_path_validation", _boom)

    victim = tmp_path / "keepme.txt"
    victim.write_text("data")
    a_dir = tmp_path / "adir"
    a_dir.mkdir()

    guarded_calls = [
        lambda: ops.remove_tree(str(victim)),
        lambda: ops.file_exists(str(victim)),
        lambda: ops.touch_file(str(tmp_path / "new.txt")),
        lambda: ops.count_lines(str(victim)),
        lambda: ops.copy_file(str(victim), str(tmp_path / "copy.txt")),
        lambda: ops.move_file(str(victim), str(tmp_path / "moved.txt")),
        lambda: ops.get_file_size(str(victim)),
        lambda: ops.get_file_size_mb(str(victim)),
        lambda: ops.list_directory(str(a_dir)),
        lambda: ops.list_files_recursive(str(a_dir)),
        lambda: ops.ensure_directory_exists(str(tmp_path / "d2")),
        lambda: ops.safe_file_write(str(tmp_path / "w.txt"), "x"),
        lambda: ops.safe_file_read(str(victim)),
        lambda: ops.safe_json_write(str(tmp_path / "w.json"), {"a": 1}),
        lambda: ops.safe_json_read(str(victim)),
    ]
    for call in guarded_calls:
        with pytest.raises(ImportError):
            call()

    # The fail-closed guard must run BEFORE any filesystem mutation: the victim
    # file and directory are untouched, and no new files were created.
    assert victim.exists()
    assert victim.read_text() == "data"
    assert not (tmp_path / "new.txt").exists()
    assert not (tmp_path / "copy.txt").exists()
    assert not (tmp_path / "moved.txt").exists()
    assert not (tmp_path / "d2").exists()
