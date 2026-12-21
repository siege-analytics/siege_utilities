"""Publish-gate shape: an advisory static guard can never block a PyPI release.

#2214: the v8.0.0 first tag push uploaded nothing because a #1553 test opened
``sqlite3.connect`` without a timeout, tripping the writing-code:15 scanner's
``tests`` pass. That red failed the single ``static guards`` job, which failed
the reusable ``ci`` workflow, which ``publish-tag.yml`` consumes via
``needs: ci`` -> ``build`` and ``publish`` were skipped. The PR experience
(static-guards red is non-blocking) and the release experience (same red is
hard-blocking and silent) disagreed.

The fix splits the advisory robustness guards into a dedicated
``static guards (advisory)`` job where each guard step is
``continue-on-error: true`` (the proven in-repo pattern: a failing step is
recorded but its conclusion is ``success``, so the job stays green and the
reusable ``ci`` workflow concludes success), while the security and correctness
guards stay in a hard-failing ``static guards`` job that still gates the
release. These tests pin that shape so the trap cannot silently return.
"""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
CI = yaml.safe_load((WORKFLOWS / "ci.yml").read_text(encoding="utf-8"))
PUBLISH = yaml.safe_load((WORKFLOWS / "publish-tag.yml").read_text(encoding="utf-8"))

# The writing-code:15 blocking-I/O scanner and the error-path coverage report
# are robustness/report checks, not security or correctness gates.
ADVISORY_SCRIPTS = ("check_unbounded_io.py", "check_error_path_coverage.py")
# A representative set of guards the issue classes as security/correctness;
# each one SHOULD block a release.
SECURITY_SCRIPTS = (
    "check_secret_literals.py",
    "check_exception_contracts.py",
    "check_subprocess_safety.py",
    "check_secret_repr.py",
    "check_secure_writes.py",
    "check_credential_urls.py",
)


def _run_text(job: dict) -> str:
    return "\n".join(step.get("run", "") for step in job.get("steps") or [])


def test_advisory_guard_steps_are_continue_on_error_and_named_advisory() -> None:
    job = CI["jobs"].get("static-guards-advisory")
    assert job is not None, "static-guards-advisory job is missing"
    assert "advisory" in job.get("name", ""), "advisory job must be named advisory"
    # Every step that actually runs an advisory guard must be
    # continue-on-error: true, so a carried red is recorded but the step's
    # conclusion is success -> the job stays green -> ci concludes success ->
    # the PyPI publish is not re-blocked (#2214).
    guard_steps = [
        step for step in job["steps"]
        if any(s in step.get("run", "") for s in ADVISORY_SCRIPTS)
    ]
    assert len(guard_steps) >= 2, "advisory job must run both advisory guards"
    for step in guard_steps:
        assert step.get("continue-on-error") is True, (
            f"advisory guard step must be continue-on-error: {step.get('name')!r}"
        )
        # The existing tests/test_1986_ci_audit.py invariant: any
        # continue-on-error step must be named advisory.
        assert "advisory" in step.get("name", ""), (
            f"continue-on-error step must be named advisory: {step.get('name')!r}"
        )


def test_advisory_guards_live_only_in_the_advisory_job() -> None:
    advisory_text = _run_text(CI["jobs"]["static-guards-advisory"])
    blocking_text = _run_text(CI["jobs"]["static-guards"])
    for script in ADVISORY_SCRIPTS:
        assert script in advisory_text, f"{script} must run in the advisory job"
        assert script not in blocking_text, (
            f"{script} is advisory and must NOT run in the hard-failing "
            f"static-guards job, or it would re-block the release"
        )


def test_security_guards_stay_in_the_hard_failing_job() -> None:
    job = CI["jobs"]["static-guards"]
    # No job-level continue-on-error: a security/correctness failure must fail
    # the job -> fail ci -> block publish-tag.
    assert job.get("continue-on-error") in (None, False), (
        "static-guards must NOT be continue-on-error, or a real security "
        "failure would stop blocking the release"
    )
    blocking_text = _run_text(job)
    for script in SECURITY_SCRIPTS:
        assert script in blocking_text, f"{script} must run in the blocking static-guards job"
    # And none of these security steps may be individually waved through.
    for step in job["steps"]:
        if any(s in step.get("run", "") for s in SECURITY_SCRIPTS):
            assert step.get("continue-on-error") is not True, (
                f"security guard step waved through: {step.get('name')!r}"
            )


def test_publish_depends_on_ci_which_runs_the_security_guards() -> None:
    # The needs-chain the trap lived in: publish <- build <- ci <- (ci.yml).
    jobs = PUBLISH["jobs"]
    assert jobs["ci"]["uses"].endswith("ci.yml"), "publish-tag ci job must call ci.yml"
    assert "ci" in jobs["build"]["needs"], "build must need ci"
    assert "ci" in jobs["publish"]["needs"], "publish must need ci"
    assert "build" in jobs["publish"]["needs"], "publish must need build"
