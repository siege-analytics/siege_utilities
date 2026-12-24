"""Verify CONNECTOR_KWARG_MAPS against LIVE parsons constructor signatures.

``_auth.CONNECTOR_KWARG_MAPS`` hand-encodes, per connector, which kwargs
``bridge_credentials`` will splat into the Parsons class constructor. That
table was transcribed from ``docs/PARSONS_AUTH_MATRIX.md`` (P0-4) by hand,
so it can silently drift from the real ``parsons`` API: a connector could
rename ``api_key`` to ``apikey``, drop ``db``, etc., and every unit test —
which mocks the resolver — would stay green while a live call blew up with
``TypeError: __init__() got an unexpected keyword argument``.

This test closes that gap by reflecting the ACTUAL installed parsons
constructor via :func:`inspect.signature` and asserting every kwarg the
bridge would pass is a parameter the constructor accepts (or that the
constructor accepts ``**kwargs``). (#1168 item A.)

Runtime reality: the dedicated ``test-parsons`` CI job installs
``parsons[ngpvan,pandas]`` only. ``parsons`` core happens to ship VAN /
ActionKit / MobilizeAmerica / ActBlue importable, while Redshift needs its
own extra. So each connector is imported independently and SKIPPED if its
class can't be imported in the current environment — the test is
non-vacuous for whatever connectors ARE installed (at minimum VAN /
EveryAction in the parsons-van job) and never red-fails merely because an
optional extra is absent.
"""

from __future__ import annotations

import importlib
import inspect

import pytest

parsons = pytest.importorskip("parsons")

from siege_utilities.integrations.parsons._auth import (  # noqa: E402
    CONNECTOR_KWARG_MAPS,
)

# siege connector name -> (module path, class attribute) to reflect.
# ``everyaction`` is an alias over ``parsons.VAN`` (it hardcodes
# db="EveryAction"), so it reflects the same class.
_CONNECTOR_CLASSES: dict[str, tuple[str, str]] = {
    "van": ("parsons", "VAN"),
    "everyaction": ("parsons", "VAN"),
    "action_kit": ("parsons", "ActionKit"),
    "mobilize_america": ("parsons", "MobilizeAmerica"),
    "actblue": ("parsons", "ActBlue"),
    "redshift": ("parsons", "Redshift"),
}


def _import_connector_class(connector: str):
    """Import the parsons class for a connector, or skip if unavailable."""
    module_path, attr = _CONNECTOR_CLASSES[connector]
    try:
        module = importlib.import_module(module_path)
        return getattr(module, attr)
    except Exception as exc:  # noqa: BLE001 — any import/extra failure => skip
        pytest.skip(
            f"parsons class for {connector!r} ({module_path}.{attr}) not "
            f"importable in this environment ({type(exc).__name__}); its "
            f"optional extra is not installed."
        )


def test_every_connector_is_mapped() -> None:
    """Guard: every connector in the bridge table has a reflection target,
    so a newly-added connector can't silently escape this check."""
    unmapped = set(CONNECTOR_KWARG_MAPS) - set(_CONNECTOR_CLASSES)
    assert not unmapped, (
        f"CONNECTOR_KWARG_MAPS has connectors with no parsons class mapping "
        f"in this test: {sorted(unmapped)} — add them to _CONNECTOR_CLASSES."
    )


@pytest.mark.parametrize("connector", sorted(CONNECTOR_KWARG_MAPS))
def test_connector_kwargs_match_live_signature(connector: str) -> None:
    """Every kwarg the bridge would pass is accepted by the live
    constructor (or the constructor takes ``**kwargs``)."""
    cls = _import_connector_class(connector)
    spec = CONNECTOR_KWARG_MAPS[connector]

    sig = inspect.signature(cls.__init__)
    params = sig.parameters
    accepts_var_kwargs = any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
    )

    # Every kwarg name the bridge emits: the resolved credential kwargs
    # plus any hardcoded kwargs (e.g. everyaction's db="EveryAction").
    bridge_kwarg_names = {c.kwarg_name for c in spec.creds} | set(spec.hardcoded)

    if accepts_var_kwargs:
        pytest.skip(
            f"{cls.__name__}.__init__ accepts **kwargs; any kwarg name is "
            f"structurally valid, so a name-match assertion is vacuous."
        )

    accepted = set(params) - {"self"}
    unexpected = bridge_kwarg_names - accepted
    assert not unexpected, (
        f"CONNECTOR_KWARG_MAPS[{connector!r}] would pass kwargs "
        f"{sorted(unexpected)} that {cls.__name__}.__init__ does not accept "
        f"(live params: {sorted(accepted)}). The bridge table has drifted "
        f"from the installed parsons API — update CONNECTOR_KWARG_MAPS and "
        f"docs/PARSONS_AUTH_MATRIX.md together."
    )
