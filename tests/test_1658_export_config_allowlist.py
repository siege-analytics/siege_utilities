"""#1658: UserConfigManager.export_config is secret-safe by allowlist.

The export must serialize only an explicit allowlist of shareable fields, so a
newly added UserProfile field -- including a credential-bearing one -- is
excluded by default instead of leaking until someone remembers to denylist it.
"""
import dataclasses
import os
import stat
import warnings

import pytest
import yaml

from siege_utilities.config.user_config import (
    _EXPORT_SAFE_FIELDS,
    UserConfigManager,
    UserProfile,
)

# The five secret/path fields export_config must never write.
_SECRET_FIELDS = {
    "google_analytics_key", "facebook_business_key", "census_api_key",
    "postgresql_connection", "duckdb_path",
}

CANARY = "CANARY-1658-SECRET-VALUE"


def _manager(tmp_path):
    cfg = tmp_path / "cfg"
    cfg.mkdir(mode=0o700)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        return UserConfigManager(config_dir=cfg)


def test_allowlist_is_a_positive_subset_without_secret_fields():
    declared = {f.name for f in dataclasses.fields(UserProfile)}
    # The allowlist references only real fields...
    assert _EXPORT_SAFE_FIELDS <= declared
    # ...and never any of the known secret/path fields.
    assert _EXPORT_SAFE_FIELDS.isdisjoint(_SECRET_FIELDS)


def test_export_omits_known_secret_fields_and_keeps_public(tmp_path):
    old = os.umask(0o022)
    try:
        m = _manager(tmp_path)
        m.set_api_key("census", CANARY)
        m.set_database_connection("postgresql", "postgresql://u:" + CANARY + "@h/db")
        out = tmp_path / "export.yaml"
        m.export_config(str(out))
        body = out.read_text(encoding="utf-8")
        data = yaml.load(body, Loader=yaml.Loader) or {}

        assert CANARY not in body
        for secret in _SECRET_FIELDS:
            assert secret not in data, f"{secret} must not be exported"
        # A known public field survives the allowlist filter.
        assert "default_output_format" in data
        # Nothing outside the allowlist is written.
        assert set(data) <= _EXPORT_SAFE_FIELDS
        assert stat.S_IMODE(os.stat(out).st_mode) == 0o600
    finally:
        os.umask(old)


def test_new_unlisted_field_is_excluded_by_default(tmp_path):
    """A field added to a UserProfile subclass but not to the allowlist is
    excluded from the export without touching any denylist -- the safe default."""

    @dataclasses.dataclass
    class _ProfileWithNewSecret(UserProfile):
        slack_bot_token: str = dataclasses.field(default=CANARY, repr=False)

    m = _manager(tmp_path)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        m.user_profile = _ProfileWithNewSecret(username="u")

    out = tmp_path / "export.yaml"
    m.export_config(str(out))
    data = yaml.load(out.read_text(encoding="utf-8"), Loader=yaml.Loader) or {}

    assert "slack_bot_token" not in data
    assert CANARY not in out.read_text(encoding="utf-8")
    # The listed public field is still exported.
    assert data.get("username") == "u"
