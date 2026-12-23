"""#1616: the pure LakeBase string helpers import and work under no-extras.

``build_jdbc_url``, ``parse_conninfo``, ``build_pgpass_entry`` and
``build_lakebase_psql_command`` are pure (``lakebase.py`` imports only
re/shlex/typing + conf). They used to be unreachable without pandas because
``databricks/__init__.py`` eagerly imported ``dataframe_bridge`` (→ pandas) and
``auth``/``secrets``/``session`` (→ databricks-sdk/pyspark) at package import,
so even ``from siege_utilities.databricks import build_jdbc_url`` raised
``ModuleNotFoundError: pandas`` on a ``[databricks]`` (no-pandas) install.

The package ``__init__`` is now lazy (PEP 562), so importing the pure helpers no
longer drags in the heavy submodules; the Spark/pandas bridges stay gated.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap

_BLOCKED = ("pandas", "numpy", "geopandas", "pyspark", "databricks", "shapely")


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


def test_lakebase_helpers_work_without_pandas():
    proc = _run(_HEADER + """
    import siege_utilities as su
    assert su.build_jdbc_url("h", "db") == "jdbc:postgresql://h:5432/db", su.build_jdbc_url("h", "db")
    info = su.parse_conninfo("host=h dbname=db")
    assert info["host"] == "h" and info["dbname"] == "db", info
    assert callable(su.build_pgpass_entry) and callable(su.build_lakebase_psql_command)
    print("OK")
    """)
    assert proc.returncode == 0 and "OK" in proc.stdout, (
        "pure LakeBase helpers did not resolve without pandas:\n"
        f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    )


def test_from_databricks_import_pure_helper_without_pandas():
    proc = _run(_HEADER + """
    from siege_utilities.databricks import build_jdbc_url
    assert build_jdbc_url("h", "db", 6543).endswith(":6543/db")
    print("OK")
    """)
    assert proc.returncode == 0 and "OK" in proc.stdout, (
        f"`from siege_utilities.databricks import build_jdbc_url` failed without pandas:\n{proc.stderr}"
    )


def test_spark_bridges_remain_gated_without_pyspark():
    # The dataframe bridges genuinely need pyspark/pandas and must stay gated.
    proc = _run(_HEADER + """
    import siege_utilities as su
    try:
        su.spark_to_pandas(None)
    except ImportError:
        print("OK")
    """)
    assert proc.returncode == 0 and "OK" in proc.stdout, (
        f"expected spark_to_pandas to stay gated:\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    )
