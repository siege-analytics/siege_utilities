"""#2114 → #1991/#2282: the hollow-work guard runs in CI (now BLOCKING), and is
not also local-only.

`scripts/check_hollow_work.py` was previously local-only, so a hollow-work
regression (untracked TODO/FIXME, empty bodies, tautology asserts, ticketless
NotImplementedError) could land silently. #2114 first wired it into the
`static guards (advisory)` job as a continue-on-error step because develop then
carried 3 ticketless NotImplementedError refusals (day-one red). #1991/#2282
ticket-ref'd those refusals, so develop now exits 0 and the guard graduated into
the hard `static guards` job as a blocking step alongside the other correctness
guards. It is kept OUT of `static guards (advisory)` on purpose, so that job's
#2214 never-fails-the-run invariant (it gates PyPI publish via `needs: ci`)
stays intact. The other four never-run guards (`check_broad_except`,
`check_imports`, `check_symbol_test_coverage`, `check_social_review_fidelity`)
stay local-only with documented reasons; `tests/test_1986_ci_audit.py` enforces
that every `check_*` script is either run by CI or listed local-only, never both.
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


def _static_guard_steps() -> list[dict]:
    return CI["jobs"]["static-guards"]["steps"]


def test_hollow_work_runs_in_the_hard_static_guards_job_blocking() -> None:
    step = next(
        (s for s in _static_guard_steps() if "check_hollow_work.py" in s.get("run", "")),
        None,
    )
    assert step is not None, (
        "check_hollow_work.py must run in the hard static-guards job (#1991/#2282)"
    )
    assert "--strict" in step["run"], "hollow-work must run with --strict, or it always exits 0"
    assert step.get("continue-on-error") is not True, (
        "hollow-work graduated to a blocking guard (#1991/#2282); it must not be continue-on-error"
    )


def test_hollow_work_not_left_in_advisory_job() -> None:
    adv = [s for s in _advisory_steps() if "check_hollow_work.py" in s.get("run", "")]
    assert not adv, (
        "hollow-work moved to the hard static-guards job (#1991/#2282); "
        "it must not also run in the advisory job (would re-arm the #2114 duplicate)"
    )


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
