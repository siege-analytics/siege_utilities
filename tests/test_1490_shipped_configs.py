"""Every shipped config under siege_utilities/configs validates (#1490).

Each file is checked through the model the library builds from it, in the
shape HydraConfigManager hands to that model. A new shipped file fails
test_every_shipped_config_file_is_covered until it is mapped here.
"""

from pathlib import Path

import pytest
import yaml

from siege_utilities.config.models import (
    BrandingConfig,
    ClientProfile,
    DatabaseConnection,
    SocialMediaAccount,
    UserProfile,
)

CONFIGS = Path(__file__).resolve().parents[1] / "siege_utilities" / "configs"
# HydraConfigManager.load_branding_config flattens these sections.
BRANDING_SECTIONS = ("colors", "typography", "logo", "layout", "charts")
COVERED = {
    "default/branding_config.yaml",
    "default/client_profile.yaml",
    "default/database_connections.yaml",
    "default/social_media_accounts.yaml",
    "default/user_profile.yaml",
    "client/client_a/branding.yaml",
    "client/client_a/database_connections.yaml",
    "client/client_b/branding.yaml",
}


def _load(relative):
    data = yaml.safe_load((CONFIGS / relative).read_text(encoding="utf-8"))
    data.pop("defaults", None)
    return data


def _flatten(data):
    flat = dict(data)
    for section in BRANDING_SECTIONS:
        if isinstance(flat.get(section), dict):
            flat.update(flat.pop(section))
    return flat


def _shipped(pattern):
    return sorted(str(p.relative_to(CONFIGS)) for p in CONFIGS.rglob(pattern))


def test_every_shipped_config_file_is_covered():
    assert set(_shipped("*.yaml")) == COVERED


@pytest.mark.parametrize("relative,name", [
    (relative, entry["name"])
    for relative in _shipped("database_connections.yaml")
    for entry in _load(relative)["connections"]
])
def test_every_shipped_connection_entry_constructs(relative, name):
    entry = next(e for e in _load(relative)["connections"] if e["name"] == name)
    assert DatabaseConnection(**entry).name == name


@pytest.mark.parametrize("relative", _shipped("branding*.yaml"))
def test_shipped_branding_validates_as_the_loader_flattens_it(relative):
    branding = _flatten(_load("default/branding_config.yaml"))
    if relative.startswith("client/"):
        branding.update(_flatten(_load(relative)))
    BrandingConfig(**branding)


def test_shipped_user_profile_validates():
    UserProfile(**_load("default/user_profile.yaml"))


def test_shipped_client_profile_template_validates_once_identified():
    # The default client profile is a template: its identity fields are left
    # empty for a client to fill. Everything else must already validate.
    template = _load("default/client_profile.yaml")
    identity = {"client_id": "fixture-id", "client_name": "Fixture Client",
                "client_code": "FX", "industry": "Fixture"}
    assert {key: template[key] for key in identity} == dict.fromkeys(identity, "")
    ClientProfile(**{**template, **identity})


def test_shipped_social_media_accounts_validate():
    accounts = _load("default/social_media_accounts.yaml")["accounts"]
    for account in accounts:
        SocialMediaAccount(**account)


def test_shipped_configs_load_through_hydra():
    pytest.importorskip("hydra")
    from siege_utilities.config.hydra_manager import HydraConfigManager

    with HydraConfigManager() as manager:
        assert [c.name for c in manager.load_database_connections()] == [
            "default_postgres", "default_duckdb",
        ]
        client_a = manager.load_config("client/client_a/database_connections")
        connections = client_a["client"]["client_a"]["connections"]
        assert [DatabaseConnection(**c).name for c in connections] == [
            "client_a_prod", "client_a_analytics",
        ]
        assert isinstance(manager.load_user_profile(), UserProfile)
        assert isinstance(manager.load_branding_config(), BrandingConfig)
