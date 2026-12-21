"""Custom DataFrame-engine registration seam (#2269).

The built-in engines live in a closed ``Engine`` enum + ``_ENGINE_MAP``. A
downstream project with an out-of-tree executor (a lakehouse/Delta engine, a
Sedona-native engine) must be able to plug it in WITHOUT editing
``dataframe_engine.py`` or the enum. ``register_engine`` is that seam;
``get_engine`` resolves registered names after the built-ins.

These guards verify: the seam works end-to-end, it validates its input
(errors are not data), built-ins are protected, and the resolver stays correct.

Tamper test (must go RED): make ``register_engine`` skip the
``issubclass(cls, DataFrameEngine)`` check and
``test_register_rejects_non_engine`` fails; make ``get_engine`` ignore the
custom registry and ``test_get_engine_resolves_registered`` fails.
"""

from __future__ import annotations

import pytest

from siege_utilities.engines.dataframe_engine import (
    DataFrameEngine,
    Engine,
    available_engines,
    get_engine,
    register_engine,
    unregister_engine,
)


class _StubEngine(DataFrameEngine):
    """Minimal concrete engine; records constructor kwargs.

    DataFrameEngine declares ~40 abstract methods; this stub only needs to be
    *instantiated* by the seam, never used, so its abstract set is cleared
    rather than implementing every method.
    """

    def __init__(self, **kwargs):
        self.kwargs = kwargs


# ABCMeta recomputes __abstractmethods__ at class creation, so it must be
# cleared AFTER the class statement for the stub to be instantiable.
_StubEngine.__abstractmethods__ = frozenset()


@pytest.fixture
def _clean_registry():
    """Ensure test-registered names never leak into other tests."""
    yield
    for name in ("delta", "lakehouse", "Delta"):
        unregister_engine(name)


def test_get_engine_resolves_registered(_clean_registry):
    """A registered custom engine is returned by get_engine (the seam works)."""
    register_engine("delta", _StubEngine)
    inst = get_engine("delta", connection_string="x")
    assert isinstance(inst, _StubEngine)
    assert inst.kwargs == {"connection_string": "x"}
    # case-insensitive
    assert isinstance(get_engine("DELTA"), _StubEngine)
    assert "delta" in available_engines()


def test_builtins_still_resolve():
    """Built-in engines resolve by both string and enum after adding the seam."""
    assert isinstance(get_engine(Engine.PANDAS), DataFrameEngine)
    assert isinstance(get_engine("pandas"), DataFrameEngine)


def test_register_rejects_non_engine(_clean_registry):
    """A non-DataFrameEngine cannot be registered (errors are not data)."""
    class NotAnEngine:
        pass

    with pytest.raises(TypeError):
        register_engine("lakehouse", NotAnEngine)
    assert "lakehouse" not in available_engines()


def test_register_protects_builtins():
    """A custom registration cannot shadow a built-in engine name."""
    with pytest.raises(ValueError):
        register_engine("pandas", _StubEngine)


def test_rebind_same_name_different_class_rejected(_clean_registry):
    """Re-registering a name to a different class is rejected; same class is idempotent."""
    class _Other(DataFrameEngine):
        pass
    _Other.__abstractmethods__ = frozenset()

    register_engine("delta", _StubEngine)
    register_engine("delta", _StubEngine)  # idempotent, no raise
    with pytest.raises(ValueError):
        register_engine("delta", _Other)


def test_unknown_engine_lists_available(_clean_registry):
    """An unknown name raises ValueError naming the available engines."""
    register_engine("delta", _StubEngine)
    with pytest.raises(ValueError) as exc:
        get_engine("nope")
    msg = str(exc.value)
    assert "pandas" in msg and "delta" in msg
