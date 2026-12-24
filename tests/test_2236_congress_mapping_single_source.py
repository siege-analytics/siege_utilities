"""#2236: the TIGER year->congress mapping must have a single source of truth.

config.census_registry.TIGER_CD_CONGRESS previously mirrored
geo.spatial_data.YEAR_TO_CONGRESS by hand (#2215) and drifted. Both now
re-export the one canonical table in siege_utilities.core._congress, so they
cannot drift, and config still imports without pulling the heavy geo module.
"""
import os
import subprocess
import sys


def test_all_three_references_are_the_same_object():
    from siege_utilities.core._congress import YEAR_TO_CONGRESS as canonical
    from siege_utilities.config.census_registry import TIGER_CD_CONGRESS
    from siege_utilities.geo.spatial_data import YEAR_TO_CONGRESS as geo_map

    # Same object -> the config mirror and the geo table cannot drift.
    assert TIGER_CD_CONGRESS is canonical
    assert geo_map is canonical


def test_canonical_mapping_has_expected_vintages():
    from siege_utilities.core._congress import YEAR_TO_CONGRESS as canonical
    # Spot-check the non-obvious vintages the inline comments document.
    assert canonical[2010] == 111
    assert canonical[2012] == 112   # seated, not the Nov-2012-elected 113th
    assert canonical[2021] == 116   # pre-redistricting hold, cd117 absent
    assert canonical[2022] == 118   # post-redistricting per-state cutover
    assert canonical[2026] == 120


def test_config_mapping_import_does_not_pull_heavy_geo_module():
    """census_registry must stay importable in the core-only install; importing
    it (and the mapping) must not drag in geo.spatial_data (the reason #2215
    kept a hand-copied table in the first place)."""
    code = (
        "import sys; import siege_utilities.config.census_registry as cr; "
        "assert cr.TIGER_CD_CONGRESS[2022] == 118; "
        "assert 'siege_utilities.geo.spatial_data' not in sys.modules, "
        "'config import pulled the heavy geo module'; print('OK')"
    )
    # Propagate the parent's import path so the clean child can find
    # siege_utilities whether it is installed (CI) or only on sys.path via
    # pytest's pythonpath=. (local worktree) -- mirrors tests/test_2266.
    env = dict(os.environ)
    paths = [p for p in sys.path if p]
    if env.get("PYTHONPATH"):
        paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(paths)
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True, text=True, env=env, timeout=120,
    )
    assert proc.returncode == 0 and "OK" in proc.stdout, (
        f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
    )
