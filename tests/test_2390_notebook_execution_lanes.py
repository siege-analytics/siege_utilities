"""#2390 (follow-up to #2389): the governed notebooks that used to run in NO
lane must now execute in CI, and the lanes must not be able to silently become
no-ops.

focal-flower's #2389 coverage map found that siege CI hard-executed only the
`pure` group: the 6 geo notebooks (`requires_gdal`, excluded by the pure lane's
`-k` name filter) and the offline-heavy groups (spark / databricks /
reports_integration / release_acceptance, all `integration`-marked and dropped
by the pure lane's `-m "not integration"`) never ran — coverage theater. The
`notebook-governance` job now runs two extra executing steps (gated to Python
3.11, reusing that job's GDAL + `--extra all` env).

The failure mode this guards is a lane that *looks* wired but executes nothing:
a renamed/emptied group, a typo'd `-k`, or the step quietly deleted. Each
assertion below pins one piece of the chain CI → test-function → non-empty
group. The runtime proof (a deliberately broken geo notebook actually reds the
geo lane) is done against a real CI run, since GDAL/pyspark are not available in
the unit-test sandbox — this file guards the wiring, not the execution.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CI = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))

# test-function name -> NOTEBOOK_GROUPS key it parametrizes over.
GEO_LANE = {"test_geo_notebook": "geo"}
HEAVY_LANE = {
    "test_spark_notebook": "spark",
    "test_databricks_notebook": "databricks",
    "test_reports_integration_notebook": "reports_integration",
}
ALL_WIRED = {**GEO_LANE, **HEAVY_LANE}

# `release_acceptance` is a DOCUMENTED runner gap, not a wired lane: its test
# asserts SU_RELEASE_ACCEPTANCE_* provenance (a built-wheel repo/sha/wheel/
# runs/lane) and "fails, never skips" when absent, so wiring it into a general
# PR lane would red CI on missing provenance. It belongs to the release
# pipeline (scripts/run_release_seams.py), not general CI (#2390).
PROVENANCE_GATED_EXCLUDED = "test_release_acceptance_notebook"


def _notebook_groups() -> dict:
    spec = importlib.util.spec_from_file_location(
        "nb_mod", ROOT / "tests" / "test_notebooks.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.NOTEBOOK_GROUPS


def _governance_run_blobs() -> str:
    steps = CI["jobs"]["notebook-governance"]["steps"]
    return "\n".join(s.get("run", "") for s in steps if "test_notebooks.py" in s.get("run", ""))


def test_ci_wires_every_non_pure_execution_lane() -> None:
    runs = _governance_run_blobs()
    for fn in ALL_WIRED:
        assert fn in runs, (
            f"{fn} is not selected by any notebook-governance execution step; its notebooks "
            f"would run in ZERO lanes again (#2390). Add it to a `-k` expression."
        )


def test_wired_test_functions_exist_in_the_harness() -> None:
    src = (ROOT / "tests" / "test_notebooks.py").read_text(encoding="utf-8")
    for fn in ALL_WIRED:
        assert f"def {fn}(" in src, (
            f"CI selects {fn} by name but tests/test_notebooks.py defines no such function — "
            f"a rename would make the lane collect nothing (exit 5) or, worse, silently drift"
        )


def test_wired_groups_are_non_empty() -> None:
    # A `-k` that selects a function whose group is empty collects nothing: the
    # lane passes while executing no notebook — exactly the no-op #2390 closes.
    groups = _notebook_groups()
    for fn, key in ALL_WIRED.items():
        assert key in groups, f"NOTEBOOK_GROUPS has no {key!r} group backing wired lane {fn}"
        assert groups[key], (
            f"NOTEBOOK_GROUPS[{key!r}] is empty, so the {fn} lane executes nothing; either "
            f"populate it or drop the lane — do not leave a green no-op (#2390)"
        )


def test_provenance_gated_release_notebook_is_not_wired_into_a_pr_lane() -> None:
    # Wiring it would red CI on missing SU_RELEASE_ACCEPTANCE_* provenance
    # (the test fails-never-skips), so it must stay OUT of the general lanes and
    # be documented as a runner gap instead (#2390). Guards against a naive
    # "cover all 12" re-add that would break every PR.
    runs = _governance_run_blobs()
    assert PROVENANCE_GATED_EXCLUDED not in runs, (
        f"{PROVENANCE_GATED_EXCLUDED} must NOT be wired into a general CI lane: it asserts "
        f"SU_RELEASE_ACCEPTANCE_* provenance and fails-never-skips, so a PR run would red on "
        f"missing provenance. Keep it in the release pipeline; document the gap (#2390)."
    )


def test_execution_steps_clear_default_integration_filter() -> None:
    # pytest.ini defaults `-m "not integration"`; the heavy groups are
    # integration-marked, so the executing steps MUST clear addopts or they
    # would deselect every heavy notebook and pass vacuously.
    steps = CI["jobs"]["notebook-governance"]["steps"]
    for fn in HEAVY_LANE:
        step = next((s for s in steps if fn in s.get("run", "")), None)
        assert step is not None, f"no step runs {fn}"
        assert "addopts=''" in step["run"], (
            f"the step running {fn} must pass `-o addopts=''` to clear pytest.ini's default "
            f"`-m \"not integration\"`, or the integration-marked heavy notebooks are deselected"
        )
