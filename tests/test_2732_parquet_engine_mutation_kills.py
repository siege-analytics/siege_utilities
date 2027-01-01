"""Mutation-kill coverage for the fastparquet fallback branch of
``siege_utilities.geo._parquet_engine.parquet_engine_available`` (#2732,
part of #2655).

The module documents a supported ``[geo]``+fastparquet install (pyarrow
absent). The existing #2006 guards only exercise the *both-present* and
*both-absent* states, so the ``return True`` in the fastparquet-only branch
(geo/_parquet_engine.py:74) was never reached and its ``ReplaceTrueWithFalse``
mutant survived. On a genuine fastparquet-only system that mutant would make
``parquet_engine_available()`` wrongly report ``False`` — cache writes would be
skipped and ``ensure_parquet_engine()`` would raise on a perfectly capable
install.

This reproduces the fastparquet-only state honestly: pyarrow is blocked from
import while a stand-in ``fastparquet`` module is importable, so the fallback
branch is the only way to ``True``.
"""

import builtins
import sys
import types

import pytest

from siege_utilities.geo._parquet_engine import parquet_engine_available


@pytest.fixture
def fastparquet_only(monkeypatch):
    """pyarrow unimportable; a stand-in fastparquet importable."""
    # Drop any cached pyarrow so the blocked import is actually attempted.
    for name in list(sys.modules):
        if name.split(".")[0] == "pyarrow":
            monkeypatch.delitem(sys.modules, name, raising=False)
    # Provide a stand-in fastparquet that imports cleanly.
    monkeypatch.setitem(sys.modules, "fastparquet", types.ModuleType("fastparquet"))
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name.split(".")[0] == "pyarrow":
            raise ImportError("blocked 'pyarrow' for #2732 fastparquet-only test")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)


def test_available_via_fastparquet_when_pyarrow_absent(fastparquet_only):
    """With pyarrow gone but fastparquet present, availability is True via the
    fallback branch. Kills ``return True`` → ``return False`` at line 74."""
    assert parquet_engine_available() is True
