"""Regression tests for #1588 items 2 and 3.

Item 2 — built-in templates were shared mutable state:
  * ``get_client_branding`` returned ``self.branding_templates[name]`` itself,
    so a caller that tweaked the returned dict changed the template for every
    later report.
  * ``create_branding_from_template`` used a shallow ``.copy()`` and then
    ``branding_config[key].update(value)``, writing the new client's
    customisations into the template's nested dicts (``colors``, ``fonts`` …).

Item 3 — display names did not resolve: the template lookup used
``client_name.lower()`` against slug keys (``siege_analytics``), so
``"Siege Analytics"`` missed even though the disk lookup slugifies.

Item 1 (branding actually applied to the PDF) landed earlier via #1789/#2002
and is covered by ``tests/test_1993_table_fit_branding.py``.
"""

import copy
from pathlib import Path

import pytest

from siege_utilities.reporting.client_branding import (
    ClientBrandingManager,
    ClientBrandingNotFoundError,
)


@pytest.fixture
def manager(tmp_path):
    return ClientBrandingManager(config_dir=tmp_path / "branding")


# --- item 2: built-in templates are not shared mutable state --------------------

def test_get_client_branding_returns_a_deep_copy(manager):
    first = manager.get_client_branding("siege_analytics")
    first["colors"]["primary"] = "#000000"
    first["name"] = "mutated"

    again = manager.get_client_branding("siege_analytics")
    assert again["colors"]["primary"] != "#000000"
    assert again["name"] == "Siege Analytics"


def test_create_from_template_with_customisations_leaves_the_template_unchanged(manager):
    before = copy.deepcopy(manager.get_client_branding("siege_analytics"))

    manager.create_branding_from_template(
        "Acme", "siege_analytics", {"colors": {"primary": "#FF0000"}}
    )

    after = manager.get_client_branding("siege_analytics")
    assert after == before
    assert after["colors"]["primary"] == before["colors"]["primary"] != "#FF0000"


def test_customising_the_created_client_does_not_touch_the_template(manager):
    manager.create_branding_from_template(
        "Acme", "siege_analytics", {"colors": {"primary": "#FF0000"}}
    )
    acme = manager.get_client_branding("Acme")
    template = manager.get_client_branding("siege_analytics")

    assert acme["colors"]["primary"] == "#FF0000"
    assert template["colors"]["primary"] != "#FF0000"


# --- item 3: display names resolve through the same slug as disk lookup ----------

@pytest.mark.parametrize(
    "lookup", ["Siege Analytics", "siege_analytics", "SIEGE_ANALYTICS", " Siege Analytics "]
)
def test_display_name_resolves_to_the_template(manager, lookup):
    branding = manager.get_client_branding(lookup)
    assert branding["name"] == "Siege Analytics"


def test_unknown_display_name_still_raises(manager):
    with pytest.raises(ClientBrandingNotFoundError):
        manager.get_client_branding("No Such Client")


def test_delete_guard_protects_a_template_addressed_by_display_name(manager):
    from siege_utilities.reporting.client_branding import ClientBrandingError

    with pytest.raises(ClientBrandingError, match="predefined template"):
        manager.delete_client_branding("Siege Analytics")
