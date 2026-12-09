# Self-review: #1599 red-evidence branch (not for merging)

Review-Tier: B. Evidence only: develop plus the #1599 regression test file, with no library change.

## Assumptions

- Purpose: show, in CI's PostGIS lane, which #1599 tests fail on the unchanged library and why, for PR #2096.
- Base: develop `b81b876c`. The test file is identical to `tests/test_1599_redistricting_plan_dates.py` at PR #2096 head `9bc79864`.
- This branch is not meant to be merged; its runs are linked from PR #2096.

## Test plan

- CI `test-postgis` on this branch: tests that take the new `effective_from` keyword fail with `TypeError`; tests without it reach their assertions and fail on the defect (stale district kept; numpy value rejected by the JSON field; status "enacted" for proposed plans).

## Findings

Recorded in PR #2096 once the run finishes.

## Independent review

Not applicable to an evidence branch; the change under review is PR #2096.
