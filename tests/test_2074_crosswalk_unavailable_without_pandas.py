"""CrosswalkUnavailable is importable and catchable without pandas (#2074).

Callers who only want to catch the "no crosswalk configured" error should not
need the optional data stack (pandas, pyarrow) installed. ``GeocodingError`` is
the precedent: an exception defined without its optional dependency.

The exception now lives in ``relationship_types`` (stdlib-only), and the
crosswalk package exposes it eagerly while the pandas-dependent client and
processor names stay lazy. These tests run in a fresh interpreter with pandas
made unimportable before any siege_utilities module loads, so the import guards
see the missing package exactly as a pandas-free install would.
"""
from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

# ``sys.modules["pandas"] = None`` makes any ``import pandas`` raise
# ModuleNotFoundError, the same failure a pandas-free install produces.
_NO_PANDAS_PRELUDE = textwrap.dedent(
    """
    import sys
    sys.modules["pandas"] = None
    """
)


def _run_without_pandas(body: str) -> subprocess.CompletedProcess:
    script = _NO_PANDAS_PRELUDE + textwrap.dedent(body)
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(REPO_ROOT)] + [p for p in [env.get("PYTHONPATH")] if p]
    )
    return subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_crosswalk_unavailable_importable_from_both_locations_without_pandas():
    proc = _run_without_pandas(
        """
        # Prove pandas really is blocked in this interpreter.
        try:
            import pandas  # noqa: F401
        except ModuleNotFoundError:
            pass
        else:
            raise SystemExit("pandas was NOT blocked")

        from siege_utilities.geo import CrosswalkUnavailable as from_geo
        from siege_utilities.geo.crosswalk import CrosswalkUnavailable as from_pkg

        assert from_geo is from_pkg, "geo and geo.crosswalk must expose one class"
        assert issubclass(from_geo, ValueError), "must remain a ValueError"
        # Catchable as the error it names.
        try:
            raise from_geo("no crosswalk")
        except from_pkg:
            pass
        print("OK")
        """
    )
    assert proc.returncode == 0, (
        f"import under no-pandas failed\nstdout={proc.stdout}\nstderr={proc.stderr}"
    )
    assert "OK" in proc.stdout


def test_crosswalk_functions_still_require_pandas():
    """The behaviour change is scoped to the exception; the data functions still
    need pandas and fail with a clear ModuleNotFoundError when it is missing."""
    proc = _run_without_pandas(
        """
        try:
            from siege_utilities.geo.crosswalk import get_crosswalk  # noqa: F401
        except ModuleNotFoundError:
            print("OK")
        else:
            raise SystemExit("get_crosswalk imported without pandas")
        """
    )
    assert proc.returncode == 0, (
        f"get_crosswalk should still require pandas\n"
        f"stdout={proc.stdout}\nstderr={proc.stderr}"
    )
    assert "OK" in proc.stdout


def test_exception_identity_matches_the_client_with_pandas():
    """With pandas present, the class the client raises is the same object the
    public locations export (identity is preserved by the move to
    relationship_types)."""
    from siege_utilities.geo import CrosswalkUnavailable as from_geo
    from siege_utilities.geo.crosswalk import CrosswalkUnavailable as from_pkg
    from siege_utilities.geo.crosswalk.crosswalk_client import (
        CrosswalkUnavailable as from_client,
    )
    from siege_utilities.geo.crosswalk.relationship_types import (
        CrosswalkUnavailable as from_types,
    )

    assert from_geo is from_pkg is from_client is from_types
    assert issubclass(from_geo, ValueError)
