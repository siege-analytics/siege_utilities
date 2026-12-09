# Self-review: #1599 one-plan scope removal mutant (not for merging)

Review-Tier: B. Evidence only: PR #2096 at `70f48201` with one behaviour removed.

## Assumptions

- Purpose: show, in CI's PostGIS lane, that the one-plan scope tests of PR #2096 reach their assertions about other plans' districts and fail when the stale-district delete is not scoped to the loaded plan. On develop no district is ever deleted, so those tests stop earlier, at the reloaded plan's own stale district.
- Base: develop `b81b876c` fast-forwarded to PR #2096 head `70f48201`; one change: the stale-district query is `PlanDistrict.objects.exclude(...)` (every plan) instead of `plan.districts.exclude(...)`.
- This branch is not meant to be merged; its run is linked from PR #2096.

## Test plan

- CI `test-postgis` on this branch: `test_undated_reload_never_touches_another_plans_districts` and `test_district_cleanup_never_touches_another_plans_districts` fail on the other plans' district lists (districts 2 and 3 of another plan deleted). Other #1599 tests that load several plans may also fail; every failure is recorded in PR #2096.

## Findings

Recorded in PR #2096 once the run finishes.

## Independent review

Not applicable to an evidence branch; the change under review is PR #2096.
