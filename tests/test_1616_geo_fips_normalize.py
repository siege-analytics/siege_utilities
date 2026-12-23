"""#1616: the pure state/FIPS input normalizers import and work under no-extras.

``normalize_state_input``, ``normalize_state_name``,
``normalize_state_abbreviation`` and ``normalize_fips_code`` are pure string
helpers, but lived in ``geo/spatial_data.py`` (``import geopandas`` at module
top), so on a core install the lazy loader returned a dependency stub. They now
live in the dependency-free leaf ``geo/_fips_normalize.py`` and register with no
deps.

The state *lookup* helpers (``validate_state_fips``, ``get_state_abbreviation``,
…) genuinely delegate to the Census source and correctly stay gated — that is
asserted here too, so a future change that wrongly moves them is caught.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap

# geo/spatial_data optional deps; if a normalizer pulls any, core resolution fails.
_BLOCKED = ("geopandas", "pandas", "numpy", "shapely", "pyproj", "fiona")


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


def test_normalizers_work_without_geo_extras():
    proc = _run(_HEADER + """
    import siege_utilities as su
    assert su.normalize_fips_code(6) == "06", su.normalize_fips_code(6)
    assert su.normalize_fips_code("6") == "06"
    assert su.normalize_state_input("  ca ") == "CA"
    assert su.normalize_state_name("california") == "CALIFORNIA"
    assert su.normalize_state_abbreviation(" ca ") == "CA"
    print("OK")
    """)
    assert proc.returncode == 0 and "OK" in proc.stdout, (
        "pure FIPS/state normalizers did not resolve without geo extras:\n"
        f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    )


def test_leaf_imports_dependency_free():
    proc = _run(_HEADER + """
    from siege_utilities.geo import _fips_normalize as n
    assert n.normalize_fips_code(5) == "05"
    print("OK")
    """)
    assert proc.returncode == 0 and "OK" in proc.stdout, proc.stderr


def test_state_lookup_helpers_remain_gated():
    # The lookup helpers delegate to the Census source and must stay gated:
    # accessing/calling one without geo extras raises ImportError, not a wrong
    # answer. (They are NOT pure, despite the issue grouping them with the
    # normalizers.)
    proc = _run(_HEADER + """
    import siege_utilities as su
    try:
        su.get_state_abbreviation("06")
    except ImportError:
        print("OK")
    """)
    assert proc.returncode == 0 and "OK" in proc.stdout, (
        "expected get_state_abbreviation to stay gated without geo extras:\n"
        f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    )
