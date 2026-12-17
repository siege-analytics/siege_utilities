"""Regression tests for #1598.

admin.profile_manager must not default profile storage inside the installed
package, must not destroy a previous backup on repeated migration, and
``validate_profile_location`` must be a side-effect-free predicate.
"""

import sysconfig
from pathlib import Path

import siege_utilities.admin.profile_manager as pm


def _package_root() -> Path:
    # siege_utilities/admin/profile_manager.py -> siege_utilities/ parent (the
    # install tree root that used to hold the stray "profiles" directory).
    return Path(pm.__file__).resolve().parent.parent.parent


def test_default_location_outside_package_and_purelib():
    loc = pm.get_default_profile_location().resolve()
    pkg_root = _package_root()
    assert pkg_root not in loc.parents and loc != pkg_root
    purelib = Path(sysconfig.get_paths()["purelib"]).resolve()
    assert purelib not in loc.parents and loc != purelib
    # Resolving it must not create anything.
    assert not (pkg_root / "profiles").exists()


def test_validate_is_side_effect_free(tmp_path):
    target = tmp_path / "profiles"
    # A pre-existing file named like the write-probe must be preserved.
    tmp_path.joinpath("existing").mkdir()
    sentinel = tmp_path / "existing" / ".write_test"
    sentinel.write_text("KEEP")

    assert pm.validate_profile_location(target) is True
    assert not target.exists()  # no directory created

    assert pm.validate_profile_location(tmp_path / "existing") is True
    assert sentinel.read_text() == "KEEP"  # not overwritten/deleted


def test_two_migrations_keep_both_backups(tmp_path):
    src = tmp_path / "src"
    (src / "users").mkdir(parents=True)
    (src / "users" / "alice.yaml").write_text("username: alice\n")

    dst = tmp_path / "dst"
    dst.mkdir()
    (dst / "marker.txt").write_text("v1")

    pm.migrate_profiles(src, dst, backup=True)
    (dst / "marker.txt").write_text("v2")
    pm.migrate_profiles(src, dst, backup=True)

    backups = sorted(dst.parent.glob(f"{dst.name}.backup-*"))
    assert len(backups) == 2
    contents = {(b / "marker.txt").read_text() for b in backups}
    # Both the pre-first-migration and pre-second-migration states survive.
    assert contents == {"v1", "v2"}
