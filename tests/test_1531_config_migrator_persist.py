"""Regression tests for #1531 — ConfigurationMigrator reports success without
writing anything.

migrate_all_configurations built UserProfile/ClientProfile objects and threw
them away: nothing was written to ``new_config_dir``, yet the result reported
``migrated: True`` / listed the client as migrated. A profile that fails to
parse must NOT be reported as migrated and must leave no output file.
"""
import yaml

from siege_utilities.config.migration import ConfigurationMigrator


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


def _legacy_dir(tmp_path):
    legacy = tmp_path / "legacy"
    _write(legacy / "user_config.yaml", {
        "username": "bob", "email": "bob@example.com", "full_name": "Bob",
    })
    return legacy


def test_migration_actually_writes_profiles(tmp_path):
    legacy = _legacy_dir(tmp_path)
    _write(legacy / "clients" / "acme.yaml", {"client_name": "Acme", "industry": "Retail"})
    new_dir = tmp_path / "new"

    m = ConfigurationMigrator(legacy_config_dir=legacy, new_config_dir=new_dir)
    results = m.migrate_all_configurations(dry_run=False)

    assert results["user_profile"]["migrated"] is True
    assert "acme" in results["client_profiles"]["migrated"]
    # The whole point: files are written.
    user_files = list(new_dir.rglob("*.yaml")) + list(new_dir.rglob("*.yml")) \
        + list(new_dir.rglob("*.json"))
    assert user_files, "migration reported success but wrote no files"
    # A client output exists somewhere under new_dir.
    assert any("acme" in p.name.lower() for p in user_files)


def test_failed_client_not_reported_migrated_and_not_written(tmp_path):
    legacy = _legacy_dir(tmp_path)
    # A YAML list (not a mapping) -> migrate_client_profile raises -> failure.
    (legacy / "clients").mkdir(parents=True, exist_ok=True)
    (legacy / "clients" / "broken.yaml").write_text("- just\n- a\n- list\n", encoding="utf-8")
    new_dir = tmp_path / "new"

    m = ConfigurationMigrator(legacy_config_dir=legacy, new_config_dir=new_dir)
    results = m.migrate_all_configurations(dry_run=False)

    assert "broken" not in results["client_profiles"]["migrated"]
    assert any("broken" in e for e in results["client_profiles"]["errors"])
    # No output file for the broken client.
    written = [p.name.lower() for p in new_dir.rglob("*") if p.is_file()]
    assert not any("broken" in n for n in written)


def test_dry_run_writes_nothing(tmp_path):
    legacy = _legacy_dir(tmp_path)
    _write(legacy / "clients" / "acme.yaml", {"client_name": "Acme"})
    new_dir = tmp_path / "new"

    m = ConfigurationMigrator(legacy_config_dir=legacy, new_config_dir=new_dir)
    results = m.migrate_all_configurations(dry_run=True)

    assert results["dry_run"] is True
    written = [p for p in new_dir.rglob("*") if p.is_file()] if new_dir.exists() else []
    assert written == [], "dry run must not write any file"
