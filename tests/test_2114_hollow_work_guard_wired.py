"""#2114: the hollow-work guard runs in CI (advisory), and is not also local-only.

`scripts/check_hollow_work.py` was previously local-only, so a hollow-work
regression (untracked TODO/FIXME, empty bodies, tautology asserts, ticketless
NotImplementedError) could land silently. It is now wired into the
`static guards (advisory)` job as a step-level continue-on-error step (quality,
not a security/correctness gate — same treatment as the other advisory guards,
#2214). The other four never-run guards (`check_broad_except`, `check_imports`,
`check_symbol_test_coverage`, `check_social_review_fidelity`) stay local-only
with documented reasons; `tests/test_1986_ci_audit.py` enforces that every
`check_*` script is either run by CI or listed local-only, never both.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CI = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
README = (ROOT / "scripts" / "README.md").read_text(encoding="utf-8")


def _advisory_steps() -> list[dict]:
    return CI["jobs"]["static-guards-advisory"]["steps"]


def test_hollow_work_runs_in_the_advisory_job_as_continue_on_error() -> None:
    step = next(
        (s for s in _advisory_steps() if "check_hollow_work.py" in s.get("run", "")),
        None,
    )
    assert step is not None, "check_hollow_work.py must run in static-guards-advisory (#2114)"
    assert "--strict" in step["run"], "hollow-work must run with --strict, or it always exits 0"
    assert step.get("continue-on-error") is True, "advisory guard step must be continue-on-error"
    assert "advisory" in step.get("name", ""), "continue-on-error step must be named advisory"


def test_hollow_work_is_not_also_listed_local_only() -> None:
    # A script run by CI must not also sit in the README local-only section
    # (the same invariant test_1986_ci_audit enforces for all check_* scripts).
    match = re.search(r"^### Local-only tools\n(.*?)(?=^#{2,3} )", README, re.MULTILINE | re.DOTALL)
    assert match, "scripts/README.md has no '### Local-only tools' section"
    assert "check_hollow_work" not in match.group(1), (
        "check_hollow_work is wired into CI, so it must not be listed local-only"
    )


def test_four_report_only_guards_stay_local_only() -> None:
    match = re.search(r"^### Local-only tools\n(.*?)(?=^#{2,3} )", README, re.MULTILINE | re.DOTALL)
    section = match.group(1)
    for name in (
        "check_broad_except",
        "check_imports",
        "check_symbol_test_coverage",
        "check_social_review_fidelity",
    ):
        assert name in section, f"{name} should stay documented local-only with its reason"
