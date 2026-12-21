"""Regression tests for #1457 (robustness half) — default-provider resolution
must degrade gracefully, never crash the caller.

place_history and the four overlays resolve a default provider by importing
``siege_utilities.geo.django.providers`` (a module that does not yet exist —
building it is tracked as a separate forward-plan issue). When Django is
installed but not configured, importing that chain raises
``ImproperlyConfigured`` — which is neither ``ImportError`` nor one of the
narrow types the handlers caught, so it escaped and crashed any call made
without an explicit ``provider=``. The default resolution must catch ANY
failure and return ``None`` (callers already handle a ``None`` provider).

The missing module is simulated with a stub whose attribute access raises a
non-ImportError, so the test is deterministic regardless of whether Django is
installed in the running environment.
"""
import sys
import types

import pytest

from siege_utilities.geo.place_history import _get_default_provider
from siege_utilities.geo.overlays.events import EventsOverlay
from siege_utilities.geo.overlays.demographics import DemographicsOverlay
from siege_utilities.geo.overlays.seats import SeatsOverlay
from siege_utilities.geo.overlays.urbanicity import UrbanicityOverlay


class _ProviderInitError(Exception):
    """Stands in for django.core.exceptions.ImproperlyConfigured et al."""


@pytest.fixture
def providers_module_raises(monkeypatch):
    """Inject a providers module whose any attribute access raises a
    non-ImportError (as Django's ImproperlyConfigured would)."""
    mod = types.ModuleType("siege_utilities.geo.django.providers")

    def _raise(name):  # PEP 562 module __getattr__
        raise _ProviderInitError(f"apps not ready while importing {name}")

    mod.__getattr__ = _raise
    monkeypatch.setitem(
        sys.modules, "siege_utilities.geo.django.providers", mod
    )


def test_place_history_default_provider_degrades(providers_module_raises):
    # Must NOT raise _ProviderInitError; degrade to None.
    assert _get_default_provider() is None


@pytest.mark.parametrize("overlay_cls", [
    EventsOverlay, DemographicsOverlay, SeatsOverlay, UrbanicityOverlay,
])
def test_overlay_default_provider_degrades(providers_module_raises, overlay_cls):
    overlay = overlay_cls()
    assert overlay._get_default_provider() is None
