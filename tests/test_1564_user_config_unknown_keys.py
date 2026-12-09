"""#1564: user_config.yaml is shared across library versions.

An unknown key (written by a newer or older version, or a typo) or a
non-mapping document must not make UserConfigManager, and so
get_user_config(), raise TypeError.
"""

from __future__ import annotations

import logging

import pytest
import yaml

from siege_utilities.config import user_config
from siege_utilities.config.user_config import UserConfigManager

UNKNOWN_KEY = "new_field_from_newer_version"
UNKNOWN_VALUE = "fixture-unknown-value"


def _write(config_dir, document: str) -> None:
    (config_dir / "user_config.yaml").write_text(document, encoding="utf-8")


def _read(config_dir):
    return yaml.safe_load((config_dir / "user_config.yaml").read_text(encoding="utf-8"))


@pytest.fixture
def config_dir(tmp_path):
    path = tmp_path / "config"
    path.mkdir(mode=0o700)
    return path


def _with_unknown_key(config_dir) -> None:
    _write(config_dir, yaml.safe_dump({
        "username": "fixture-user",
        "default_dpi": 150,
        "default_figure_size": [12, 6],
        "preferred_download_directory": str(config_dir / "downloads"),
        UNKNOWN_KEY: UNKNOWN_VALUE,
    }))


def test_unknown_key_loads_known_fields_and_warns_without_the_value(config_dir, caplog):
    _with_unknown_key(config_dir)
    caplog.set_level(logging.WARNING, logger=user_config.log.name)

    manager = UserConfigManager(config_dir=config_dir)

    profile = manager.user_profile
    assert profile.username == "fixture-user"
    assert profile.default_dpi == 150
    assert profile.default_figure_size == (12, 6)
    assert not hasattr(profile, UNKNOWN_KEY)
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any(UNKNOWN_KEY in message for message in warnings)
    assert not any(UNKNOWN_VALUE in message for message in warnings)


def test_unknown_key_survives_a_save_by_this_version(config_dir):
    _with_unknown_key(config_dir)
    manager = UserConfigManager(config_dir=config_dir)

    manager.update_user_profile(username="fixture-renamed")

    saved = _read(config_dir)
    assert saved[UNKNOWN_KEY] == UNKNOWN_VALUE
    assert saved["username"] == "fixture-renamed"
    assert saved["default_dpi"] == 150
    # A reload still works and keeps carrying the key.
    assert UserConfigManager(config_dir=config_dir).user_profile.username == "fixture-renamed"
    assert _read(config_dir)[UNKNOWN_KEY] == UNKNOWN_VALUE


def test_known_field_wins_over_a_carried_key_of_the_same_name(config_dir):
    _with_unknown_key(config_dir)
    manager = UserConfigManager(config_dir=config_dir)
    manager._unknown_profile_keys["username"] = "stale"

    manager.update_user_profile(default_dpi=200)

    assert _read(config_dir)["username"] == "fixture-user"


def test_export_does_not_include_unknown_keys(config_dir, tmp_path):
    # An unknown key may be a newer version's secret; export strips secrets.
    _with_unknown_key(config_dir)
    manager = UserConfigManager(config_dir=config_dir)
    target = tmp_path / "export.yaml"

    manager.export_config(str(target))

    exported = target.read_text(encoding="utf-8")
    assert "username: fixture-user" in exported
    assert UNKNOWN_KEY not in exported and UNKNOWN_VALUE not in exported


def test_get_user_config_does_not_raise_on_an_unknown_key(config_dir, monkeypatch):
    _with_unknown_key(config_dir)
    monkeypatch.setenv("SIEGE_USER_CONFIG_DIR", str(config_dir))
    monkeypatch.setattr(user_config, "_user_config", None)

    manager = user_config.get_user_config()

    assert manager.config_dir == config_dir
    assert manager.user_profile.username == "fixture-user"


@pytest.mark.parametrize(("document", "type_name"), [
    ("- fixture-a\n- fixture-b\n", "list"),
    ("42\n", "int"),
    ("fixture text\n", "str"),
])
def test_non_mapping_document_uses_the_default_profile_with_a_warning(
    config_dir, caplog, document, type_name,
):
    _write(config_dir, document)
    caplog.set_level(logging.WARNING, logger=user_config.log.name)

    manager = UserConfigManager(config_dir=config_dir)

    assert manager.user_profile.username == ""
    assert manager.user_profile.default_dpi == 300
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any(type_name in message and "mapping" in message for message in warnings)
