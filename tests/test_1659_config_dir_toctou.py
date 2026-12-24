"""#1659: fallback config-dir validation must be TOCTOU-safe.

``UserConfigManager._prepare_config_dir`` validates a fallback directory and
fixes its mode through a single ``O_DIRECTORY | O_NOFOLLOW`` file descriptor
(fstat + fchmod on the inode), and refuses an untrusted temp parent
(world/group-writable without the sticky bit). These tests are deterministic
and never touch a real home directory.
"""
import os
import stat

import pytest

from siege_utilities.config.user_config import UserConfigManager

pytestmark = pytest.mark.skipif(
    os.name != "posix" or not hasattr(os, "getuid"),
    reason="POSIX uid / O_NOFOLLOW / fchmod semantics only",
)


def _private_parent(tmp_path):
    parent = tmp_path / "parent"
    parent.mkdir(mode=0o700)
    return parent


def test_valid_private_fallback_is_accepted_and_mode_fixed(tmp_path):
    parent = _private_parent(tmp_path)
    cfg = parent / "cfg"
    cfg.mkdir(mode=0o755)  # too-open mode; validation should tighten to 0700
    UserConfigManager._prepare_config_dir(cfg, fallback=True)
    assert stat.S_IMODE(os.stat(cfg).st_mode) == 0o700


def test_symlinked_config_dir_is_refused_via_no_follow(tmp_path):
    parent = _private_parent(tmp_path)
    attacker = tmp_path / "attacker"
    attacker.mkdir(mode=0o700)
    link = parent / "cfg"
    link.symlink_to(attacker, target_is_directory=True)
    # O_NOFOLLOW must refuse to open the symlink as the directory (fail closed),
    # so the attacker-controlled target is never validated or chmod'd.
    with pytest.raises(ValueError, match="not a real directory"):
        UserConfigManager._prepare_config_dir(link, fallback=True)
    # The attacker target's mode is untouched.
    assert stat.S_IMODE(os.stat(attacker).st_mode) == 0o700


def test_group_or_other_writable_fallback_is_refused(tmp_path):
    parent = _private_parent(tmp_path)
    cfg = parent / "cfg"
    cfg.mkdir(mode=0o700)
    os.chmod(cfg, 0o707)  # other-writable
    with pytest.raises(ValueError, match="group/other-writable"):
        UserConfigManager._prepare_config_dir(cfg, fallback=True)


def test_non_sticky_world_writable_parent_is_refused(tmp_path):
    parent = tmp_path / "ww_parent"
    parent.mkdir(mode=0o700)
    cfg = parent / "cfg"
    cfg.mkdir(mode=0o700)
    os.chmod(parent, 0o777)  # world-writable, NO sticky bit -> untrusted temp
    try:
        with pytest.raises(ValueError, match="sticky"):
            UserConfigManager._prepare_config_dir(cfg, fallback=True)
    finally:
        os.chmod(parent, 0o700)


def test_sticky_world_writable_parent_is_accepted(tmp_path):
    # /tmp-like: world-writable but sticky -> a dir we own inside it is safe.
    parent = tmp_path / "sticky_parent"
    parent.mkdir(mode=0o700)
    cfg = parent / "cfg"
    cfg.mkdir(mode=0o700)
    os.chmod(parent, 0o1777)  # sticky + world-writable
    try:
        UserConfigManager._prepare_config_dir(cfg, fallback=True)
        assert stat.S_IMODE(os.stat(cfg).st_mode) == 0o700
    finally:
        os.chmod(parent, 0o700)
