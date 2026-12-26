"""Real coverage for the legacy ``SiegeConfig`` wrapper (#2520).

``siege_utilities.config.enhanced_config.SiegeConfig`` is a backward-compat
shim: it owns a config directory and delegates profile load/save to the
module-level ``load_/save_user_profile`` / ``load_/save_client_profile``
helpers, composing the ``profiles/users`` and ``profiles/clients`` sub-paths.
Flagged uncovered by the symbol-coverage scanner. These tests assert the two
things SiegeConfig itself owns: directory creation and correct path-composed
delegation (the delegate helpers are covered by their own tests).
"""
import siege_utilities.config.enhanced_config as ec
from siege_utilities.config.enhanced_config import SiegeConfig


def test_init_creates_the_config_directory(tmp_path):
    target = tmp_path / "nested" / "cfg"
    assert not target.exists()
    cfg = SiegeConfig(config_dir=target)
    assert cfg.config_dir == target
    assert target.is_dir()


def test_get_and_save_user_profile_delegate_with_users_subpath(tmp_path, monkeypatch):
    calls = {}
    sentinel = object()
    monkeypatch.setattr(ec, "load_user_profile",
                        lambda username, path: (calls.__setitem__("load", (username, path)), sentinel)[1])
    monkeypatch.setattr(ec, "save_user_profile",
                        lambda profile, username, path: calls.__setitem__("save", (profile, username, path)))

    cfg = SiegeConfig(config_dir=tmp_path)
    users_dir = tmp_path / "profiles" / "users"

    assert cfg.get_user_profile("alice") is sentinel
    assert calls["load"] == ("alice", users_dir)

    prof = object()
    cfg.save_user_profile(prof, "alice")
    assert calls["save"] == (prof, "alice", users_dir)


def test_get_and_save_client_profile_delegate_with_clients_subpath(tmp_path, monkeypatch):
    calls = {}
    sentinel = object()
    monkeypatch.setattr(ec, "load_client_profile",
                        lambda client_code, path: (calls.__setitem__("load", (client_code, path)), sentinel)[1])
    monkeypatch.setattr(ec, "save_client_profile",
                        lambda profile, path: calls.__setitem__("save", (profile, path)))

    cfg = SiegeConfig(config_dir=tmp_path)
    clients_dir = tmp_path / "profiles" / "clients"

    assert cfg.get_client_profile("ACME") is sentinel
    assert calls["load"] == ("ACME", clients_dir)

    prof = object()
    cfg.save_client_profile(prof)
    assert calls["save"] == (prof, clients_dir)
