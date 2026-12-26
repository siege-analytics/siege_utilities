"""#2022 - no-home fallback: a private, shared fallback root and lazy home.

Follow-up to #1448/#1800. With no home directory ~30 cache and path defaults
point at ``<tempdir>/siege_utilities-<uid>`` — the same directory the config
manager uses as its fallback and will only accept when it is private (owned by
this uid, ``0o700``). Cache code used a plain ``mkdir`` whose mode followed the
umask, so under umask 002 a cache that ran first left the shared root ``0o775``
and the config manager then refused to start. The shared helper
``config._home._ensure_cache_directory`` now creates that root the one safe way
(``0o700`` + owner/mode/parent validation) regardless of which subsystem
reaches it first; several sibling modules also stopped calling ``Path.home()``
at import time.

Tamper check: revert any wired ``_ensure_cache_directory(...)`` call back to a
plain ``mkdir(parents=True, exist_ok=True)`` and
``test_cache_first_under_umask_still_lets_config_manager_start`` goes RED;
restore a module's import-time ``Path.home()`` and its no-home import test fails.
"""

import os
import stat
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from siege_utilities.config import _home

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[1]
_POSIX = os.name == "posix" and hasattr(os, "getuid")

ITEM3_MODULES = [
    "siege_utilities.economic.irs.soi",
    "siege_utilities.economic.bls.qcew",
    "siege_utilities.education.nces.files",
    "siege_utilities.geo.temporal.store",
    "siege_utilities.geo.providers.nlrb_cache",
    "siege_utilities.geo.crosswalk.crosswalk_client",
    "siege_utilities.geo.crosswalk",
]


# --- direct helper behaviour (items 1 & 2), POSIX only --------------------------

@pytest.mark.skipif(not _POSIX, reason="POSIX uid / mode semantics only")
def test_ensure_cache_directory_makes_fallback_root_private(tmp_path, monkeypatch):
    """A cache mkdir under the fallback root leaves the root 0o700 under umask 002."""
    root = tmp_path / f"siege_utilities-{os.getuid()}"
    monkeypatch.setattr(_home, "_fallback_home_directory", lambda: root)
    old = os.umask(0o002)
    try:
        _home._ensure_cache_directory(root / ".siege_utilities" / "cache" / "pl_files")
    finally:
        os.umask(old)
    assert stat.S_IMODE(os.stat(root).st_mode) == 0o700
    assert (root / ".siege_utilities" / "cache" / "pl_files").is_dir()


@pytest.mark.skipif(not _POSIX, reason="POSIX uid / mode semantics only")
def test_ensure_cache_directory_refuses_group_writable_preplanted_root(tmp_path, monkeypatch):
    """Item 2: a pre-planted fallback root with a bad mode is refused by cache code."""
    root = tmp_path / f"siege_utilities-{os.getuid()}"
    root.mkdir(mode=0o777)
    os.chmod(root, 0o777)  # group/other-writable, planted by another user
    monkeypatch.setattr(_home, "_fallback_home_directory", lambda: root)
    with pytest.raises(ValueError, match="group/other-writable"):
        _home._ensure_cache_directory(root / ".siege_utilities" / "cache" / "x")


@pytest.mark.skipif(not _POSIX, reason="POSIX uid / mode semantics only")
def test_ensure_cache_directory_refuses_symlinked_root(tmp_path, monkeypatch):
    """A symlink planted in place of the fallback root is refused (no-follow)."""
    real_root = tmp_path / f"siege_utilities-{os.getuid()}"
    attacker = tmp_path / "attacker"
    attacker.mkdir()
    real_root.symlink_to(attacker, target_is_directory=True)
    monkeypatch.setattr(_home, "_fallback_home_directory", lambda: real_root)
    with pytest.raises(ValueError, match="not a real directory"):
        _home._ensure_cache_directory(real_root / "cache")


@pytest.mark.skipif(not _POSIX, reason="POSIX uid / mode semantics only")
def test_ensure_cache_directory_is_plain_mkdir_outside_fallback_root(tmp_path, monkeypatch):
    """A path not under the fallback root is created with a plain mkdir (no 0o700)."""
    monkeypatch.setattr(_home, "_fallback_home_directory", lambda: tmp_path / "nope")
    target = tmp_path / "project" / "data"
    old = os.umask(0o022)
    try:
        _home._ensure_cache_directory(target)
    finally:
        os.umask(old)
    assert target.is_dir()
    # Not forced to 0o700 — only the shared fallback root is hardened.
    assert stat.S_IMODE(os.stat(target).st_mode) != 0o700


# --- no-home integration (subprocess so Path.home() genuinely fails) -------------

def _run_without_home(source: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.pop("HOME", None)
    for name in list(env):
        if name.startswith("SIEGE_") or name in {
            "SIEGE", "GEOCODE", "MASAI", "SPARK_CACHE", "CENSUS_DATA",
            "NCES_DATA", "SAMPLE_DATA",
        }:
            env.pop(name)
    script = (
        'import pwd\nfrom unittest.mock import patch\n'
        'with patch.object(pwd, "getpwuid", side_effect=KeyError("unmapped uid")):\n'
        + textwrap.indent(textwrap.dedent(source), "    ")
    )
    return subprocess.run(
        [sys.executable, "-c", script], cwd=REPO_ROOT, env=env,
        capture_output=True, text=True, timeout=120,
    )


@pytest.mark.skipif(not _POSIX, reason="Requires POSIX passwd lookup to drop home")
@pytest.mark.parametrize("module", ITEM3_MODULES)
def test_item3_module_imports_without_home(module):
    result = _run_without_home(f"import {module}; print('ok')")
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(not _POSIX, reason="Requires POSIX passwd lookup to drop home")
def test_user_profile_and_user_construct_without_home():
    result = _run_without_home("""
        from siege_utilities.config.models.user_profile import UserProfile
        from siege_utilities.config.models.actor_types import User
        UserProfile()
        print('ok')
    """)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(not _POSIX, reason="POSIX uid / mode semantics only")
def test_cache_first_under_umask_still_lets_config_manager_start(tmp_path):
    """Acceptance: with no home and umask 002, a cache creating the fallback root
    first does not stop the config manager from starting (it is now 0o700)."""
    sticky_tmp = tmp_path / "tmp"
    sticky_tmp.mkdir()
    os.chmod(sticky_tmp, 0o1777)  # world-writable + sticky, like /tmp
    env = dict(os.environ)
    env.pop("HOME", None)
    for name in list(env):
        if name.startswith("SIEGE_") or name in {
            "SIEGE", "GEOCODE", "MASAI", "SPARK_CACHE", "CENSUS_DATA",
            "NCES_DATA", "SAMPLE_DATA",
        }:
            env.pop(name)
    env["TMPDIR"] = str(sticky_tmp)
    script = (
        'import pwd\nfrom unittest.mock import patch\n'
        'with patch.object(pwd, "getpwuid", side_effect=KeyError("x")):\n'
        + textwrap.indent(textwrap.dedent("""
            import os, stat
            os.umask(0o002)
            from siege_utilities.config._home import _home_directory, _ensure_cache_directory, _fallback_home_directory
            # A cache creates its directory under the fallback home first.
            _ensure_cache_directory(_home_directory() / ".siege_utilities" / "cache" / "pl_files")
            root = _fallback_home_directory()
            assert stat.S_IMODE(os.stat(root).st_mode) == 0o700, oct(os.stat(root).st_mode)
            from siege_utilities.config.user_config import UserConfigManager
            manager = UserConfigManager()
            assert manager._read_only is False, "config manager fell back to read-only"
            print("ok")
        """), "    ")
    )
    result = subprocess.run(
        [sys.executable, "-c", script], cwd=REPO_ROOT, env=env,
        capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
