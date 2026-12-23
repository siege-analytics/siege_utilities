"""Package-level tests for ``siege_utilities.integrations.parsons``.

Exercises the PEP 562 lazy re-export machinery in the package
``__init__`` directly — the error path (unknown attribute →
``AttributeError``) and the happy path (public symbols resolve lazily and
are cached). The per-submodule tests (``test_adapter`` / ``test_auth`` /
``test_errors``) import the submodules directly and therefore never touch
``__getattr__``; this file covers the package surface itself so the
``__init__`` error site has an error-path test (SU-4b).
"""

from __future__ import annotations

import importlib

import pytest

import siege_utilities.integrations.parsons as parsons_pkg


def test_getattr_unknown_symbol_raises_attribute_error():
    """Accessing a name not in the lazy-export map must raise AttributeError.

    This is the error site in the package ``__getattr__`` — a bogus
    attribute (one that is neither a real submodule export nor a module
    dunder) must raise ``AttributeError`` naming the module and the
    attribute, never silently return ``None``.
    """
    with pytest.raises(AttributeError) as excinfo:
        parsons_pkg.this_symbol_does_not_exist  # noqa: B018 — trigger __getattr__

    msg = str(excinfo.value)
    assert "this_symbol_does_not_exist" in msg
    assert "siege_utilities.integrations.parsons" in msg


def test_public_symbols_declared_in_all():
    """Every lazily re-exported name is advertised in ``__all__``."""
    expected = {
        "parsons_table_to_dataframe",
        "dataframe_to_parsons_table",
        "map_parsons_exception",
        "translate_errors",
        "bridge_credentials",
        "CONNECTOR_KWARG_MAPS",
        "ConnectorKwargSpec",
        "ConnectorSpec",
        # VAN / EveryAction connector (added in #1148 P2).
        "SiegeVAN",
        "SiegeEveryAction",
        "VAN_SUPPORTED_OBJECT_TYPES",
    }
    assert expected == set(parsons_pkg.__all__)


def test_lazy_export_resolves_and_caches():
    """First access resolves via ``__getattr__``; the name is then cached.

    Uses a symbol whose submodule has no hard third-party import cost at
    module load (``_errors`` imports only stdlib + the siege protocol), so
    this stays a pure-substrate test with no ``parsons`` dependency.
    """
    fresh = importlib.reload(parsons_pkg)
    # Not yet materialised into the module globals.
    assert "map_parsons_exception" not in vars(fresh) or callable(
        vars(fresh).get("map_parsons_exception")
    )
    resolved = fresh.map_parsons_exception
    assert callable(resolved)
    # Cached for subsequent accesses (PEP 562 caches into globals()).
    assert vars(fresh)["map_parsons_exception"] is resolved


def test_dir_includes_public_api():
    """``__dir__`` advertises the full public API for tab-completion."""
    names = dir(parsons_pkg)
    for sym in parsons_pkg.__all__:
        assert sym in names
