"""#2364 → #1551/#1653: the required `test` lane must run the in-package unit
dirs, and those dirs must actually contain tests.

The bare `tests/` argument to pytest overrides `pytest.ini` `testpaths`, so the
identifier/UUID5 + name-normalization spine (`siege_utilities/identifiers/tests`),
the political readers (`siege_utilities/political/tests`), and the migration
runner discovery tests (`siege_utilities/schema/tests`) ran in ZERO lanes until
#2364 appended them explicitly. Nothing structural guarded that, so a revert or
a careless edit to the pytest invocation would silently re-strand those tests —
the classic vacuous-gate shape: the lane still goes green while no longer
exercising the spine.

This guard asserts (a) the required `test` job's pytest step names each
in-package unit dir, (b) each named dir exists and holds at least one
`test_*.py` (a dir arg pointing at nothing is as vacuous as omitting it), and
(c) the heavy `integration`/`postgis` cases stay deselected so the #2364
contract (migration-runner integration runs in the postgis lane, not here) is
preserved.
"""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CI = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))

# Appended explicitly by #2364 because the bare `tests/` arg overrides
# pytest.ini `testpaths`.
IN_PACKAGE_UNIT_DIRS = (
    "siege_utilities/identifiers/tests",
    "siege_utilities/political/tests",
    "siege_utilities/schema/tests",
)


def _required_test_pytest_step() -> dict:
    """The main unit-test lane's pytest step (matrix `test` job, coverage-gated)."""
    steps = CI["jobs"]["test"]["steps"]
    step = next(
        (
            s
            for s in steps
            if "pytest tests/" in s.get("run", "") and "cov-fail-under" in s.get("run", "")
        ),
        None,
    )
    assert step is not None, (
        "the `test` job must have a coverage-gated `pytest tests/` step (#2364 lives here)"
    )
    return step


def test_required_lane_names_every_in_package_unit_dir() -> None:
    run = _required_test_pytest_step()["run"]
    for d in IN_PACKAGE_UNIT_DIRS:
        assert d in run, (
            f"the required `test` lane no longer runs {d}; the bare `tests/` arg overrides "
            f"pytest.ini `testpaths`, so {d} would run in ZERO lanes again (#1551/#1653)"
        )


def test_named_in_package_dirs_exist_and_hold_tests() -> None:
    # A dir argument that points at nothing makes the lane vacuous — it goes
    # green while exercising no spine tests, exactly the failure #2364 fixed.
    for d in IN_PACKAGE_UNIT_DIRS:
        path = ROOT / d
        assert path.is_dir(), f"{d} is named in the CI test lane but does not exist on disk"
        collected = list(path.glob("test_*.py"))
        assert collected, (
            f"{d} is named in the CI test lane but contains no test_*.py — the lane would "
            f"collect nothing from it, re-stranding the spine it is meant to cover"
        )


def test_required_lane_still_deselects_heavy_cases() -> None:
    # #2364 relies on `-m "not integration and not postgis"` so the
    # migration-runner integration test runs in the required test-postgis lane,
    # not twice. If that marker filter is dropped the heavy/DB cases would run
    # here without a database and red the lane.
    run = _required_test_pytest_step()["run"]
    assert "not integration" in run and "not postgis" in run, (
        "the required `test` lane must keep `-m \"not integration and not postgis\"` so the "
        "in-package integration/postgis cases stay in their own lanes (#2364)"
    )
