"""#1616: the sample-data registry CONSTANTS import under a no-extras install.

``SAMPLE_DATASETS`` (dict), ``CENSUS_SAMPLES`` and ``SYNTHETIC_SAMPLES`` (lists)
are pure data. They used to be registered from ``reference.sample_data`` (which
imports pandas/numpy at module top) behind ``deps=['pandas']``, so on a core
install the lazy loader returned a dependency *stub function* and
``siege_utilities.SAMPLE_DATASETS.keys()`` raised ``AttributeError``. They now
live in the dependency-free leaf ``reference._sample_catalog`` and register with
no deps, so they resolve to the real objects even when pandas is absent.

The guard runs in a fresh interpreter with the sample-data optional deps
(pandas/numpy/faker) blocked, so it holds regardless of what the pytest process
has already imported.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap

import pytest

# The optional deps that ``reference.sample_data`` imports at module top. If the
# constants pull any of these, resolving them on a core install fails.
_BLOCKED = ("pandas", "numpy", "faker")


def _run(code: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    paths = [p for p in sys.path if p]
    if env.get("PYTHONPATH"):
        paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(paths)
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code)],
        capture_output=True, text=True, env=env, timeout=120,
    )


_HEADER = f"""
    import builtins
    _real = builtins.__import__
    _blocked = {_BLOCKED!r}
    def _guard(name, *a, **k):
        if name.split('.')[0] in _blocked:
            raise ImportError('blocked optional dep: ' + name)
        return _real(name, *a, **k)
    builtins.__import__ = _guard
"""


def test_constants_resolve_as_real_objects_without_pandas():
    proc = _run(_HEADER + """
    import siege_utilities as su
    assert isinstance(su.SAMPLE_DATASETS, dict), type(su.SAMPLE_DATASETS)
    assert su.SAMPLE_DATASETS.keys(), "empty catalog"
    assert isinstance(su.CENSUS_SAMPLES, list), type(su.CENSUS_SAMPLES)
    assert isinstance(su.SYNTHETIC_SAMPLES, list), type(su.SYNTHETIC_SAMPLES)
    print("OK")
    """)
    assert proc.returncode == 0 and "OK" in proc.stdout, (
        "sample-data constants did not resolve as real objects without pandas:\n"
        f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    )


def test_leaf_module_imports_without_pandas():
    proc = _run(_HEADER + """
    from siege_utilities.reference import _sample_catalog as c
    assert isinstance(c.SAMPLE_DATASETS, dict)
    assert set(c.SAMPLE_DATASETS) == set(c.CENSUS_SAMPLES) | set(c.SYNTHETIC_SAMPLES)
    print("OK")
    """)
    assert proc.returncode == 0 and "OK" in proc.stdout, (
        f"_sample_catalog leaf is not dependency-free:\nstderr:\n{proc.stderr}"
    )


def test_sample_data_still_reexports_the_constants():
    # The historical ``reference.sample_data.SAMPLE_DATASETS`` import path is
    # preserved (full-install; sample_data imports pandas).
    pytest.importorskip("pandas")
    from siege_utilities.reference import sample_data
    from siege_utilities.reference._sample_catalog import SAMPLE_DATASETS as leaf

    assert sample_data.SAMPLE_DATASETS is leaf
    assert "SAMPLE_DATASETS" in sample_data.__all__
