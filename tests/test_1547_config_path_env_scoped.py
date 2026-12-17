"""Regression tests for #1547 (scoped security change, Dheeraj-approved).

`_env_path` previously refused ANY operator env var resolving outside $HOME,
so a legitimate container/Airflow mount (`SIEGE_CACHE=/data/cache`) was
silently replaced by a `~`-default — and `config.constants` honoured it, so one
env var yielded two different directories. The guard is now narrowed:

  * an explicit operator env var is TRUSTED and honoured even outside $HOME;
  * a path-traversal signature (a ``..`` component) is still REJECTED.

Both directions below fail if the code is wrong (over-blocked / over-relaxed).
"""

from pathlib import Path

from siege_utilities.config.paths import _env_path


def test_explicit_absolute_outside_home_is_honoured(monkeypatch):
    # The legitimate operator case #1547 is about: a mount outside $HOME.
    monkeypatch.delenv("SIEGE_ALLOW_UNSAFE_PATHS", raising=False)
    monkeypatch.setenv("SIEGE_TEST_VAR", "/data/siege_cache")
    result = _env_path("SIEGE_TEST_VAR", Path.home() / "fallback")
    assert result == Path("/data/siege_cache")


def test_traversal_value_is_still_rejected(monkeypatch):
    # A '..' traversal signature stays guarded even though it is an env var.
    monkeypatch.delenv("SIEGE_ALLOW_UNSAFE_PATHS", raising=False)
    default = Path.home() / "fallback"
    monkeypatch.setenv("SIEGE_TEST_VAR", "/data/siege/../../etc/passwd")
    result = _env_path("SIEGE_TEST_VAR", default)
    assert result == default  # refused, fell back to the default


def test_home_relative_still_honoured(monkeypatch):
    monkeypatch.delenv("SIEGE_ALLOW_UNSAFE_PATHS", raising=False)
    target = Path.home() / "_pytest_1547_target"
    monkeypatch.setenv("SIEGE_TEST_VAR", str(target))
    assert _env_path("SIEGE_TEST_VAR", Path.home() / "fallback") == target.resolve()


def test_traversal_allowed_with_explicit_opt_in(monkeypatch):
    # The power-user escape hatch still forces even a traversal value through.
    monkeypatch.setenv("SIEGE_ALLOW_UNSAFE_PATHS", "1")
    monkeypatch.setenv("SIEGE_TEST_VAR", "/data/siege/../cache")
    result = _env_path("SIEGE_TEST_VAR", Path.home() / "fallback")
    assert result == Path("/data/siege/../cache").resolve()


def test_missing_env_returns_default(monkeypatch):
    monkeypatch.delenv("SIEGE_TEST_VAR", raising=False)
    default = Path.home() / "x"
    assert _env_path("SIEGE_TEST_VAR", default) == default
