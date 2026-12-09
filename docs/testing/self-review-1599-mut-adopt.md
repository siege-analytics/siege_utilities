# Self-review: #1599 undated-row adoption removal mutant (not for merging)

Review-Tier: B. Evidence only: PR #2096 at `70f48201` with one behaviour removed.

## Assumptions

- Purpose: show, in CI's PostGIS lane, that the adoption test of PR #2096 reaches its assertion and fails when undated-row adoption is removed, since on develop it stops earlier at the missing `effective_from` keyword.
- Base: develop `b81b876c` fast-forwarded to PR #2096 head `70f48201`; one change: `load_enacted_plan` no longer renames an existing undated row on the first dated load (the existence check and the rename are removed).
- This branch is not meant to be merged; its run is linked from PR #2096.

## Test plan

- CI `test-postgis` on this branch: `test_first_dated_load_adopts_the_undated_row` fails on its first assertion, `dated.pk == undated.pk`: the dated load creates a second row and leaves the undated one beside it. The other #1599 tests are expected to pass; any other failure is recorded in PR #2096.

## Findings

Recorded in PR #2096 once the run finishes.

## Independent review

Not applicable to an evidence branch; the change under review is PR #2096.
