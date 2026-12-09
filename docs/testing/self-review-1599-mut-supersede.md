# Self-review: #1599 supersession removal mutant (not for merging)

Review-Tier: B. Evidence only: PR #2096 at `70f48201` with one behaviour removed.

## Assumptions

- Purpose: show, in CI's PostGIS lane, that the supersession tests of PR #2096 reach their assertions and fail when supersession linking is removed, since on develop they stop earlier at the missing `effective_from` keyword.
- Base: develop `b81b876c` fast-forwarded to PR #2096 head `70f48201`; one change: `RDHLoaderService._link_plan_periods` returns before linking.
- This branch is not meant to be merged; its run is linked from PR #2096.

## Test plan

- CI `test-postgis` on this branch: `test_remap_is_a_new_plan_that_closes_the_one_it_replaces` and `test_loading_an_older_plan_after_its_remap_closes_the_older_plan` fail on their `effective_to` assertions (the earlier plan is left open). The other #1599 tests are expected to pass; any other failure is recorded in PR #2096.

## Findings

Recorded in PR #2096 once the run finishes.

## Independent review

Not applicable to an evidence branch; the change under review is PR #2096.
