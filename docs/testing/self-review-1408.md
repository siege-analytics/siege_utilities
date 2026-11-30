# Self-review: longitudinal aligner raises instead of masking errors (#1408, PR #1775)

Latest round: the develop 21281e20 merge, recorded in the "Develop 21281e20 merge" section below. It changes library code, so the earlier "no behavior change" statements apply only to their own rounds.

Scope of the earlier rounds: the PR as a whole at its code head, plus the process-only commit that syncs with develop, moves the release note into `[4.1.0]` and adds this file. The process commit changes `CHANGELOG.md` and this document and no library code. The PR body was also corrected to describe the code at this head.

Review-Tier: A for the process commit (documentation and release notes only). The code commits under review were reviewed independently at exact head 0df1ff40 by the external reviewer (ticket #1408, review comment 6257020991).

## Assumptions

- Goal source: ticket #1408. `LongitudinalAligner.align` must not catch every crosswalk exception and silently fall back to areal interpolation, and must raise instead of returning partial data when the fallback also fails.
- Roles: author is the PR owner; the independent reviewer is the cross-family hostile reviewer who recorded the head 0df1ff40 verdict on the ticket.
- The code diff against `origin/develop` touches the aligner, the crosswalk client and processor, the crosswalk package export, `scripts/exception_contracts_allowlist.json` (two entries removed), five test files and `CHANGELOG.md`. This commit adds no library code.
- The body claims were checked against the diff: `CrosswalkUnavailable(ValueError)` is defined in `crosswalk_client.py` and re-exported from `siege_utilities/geo/crosswalk/__init__.py`; the allowlist diff shows the two `LongitudinalAligner.align` entries removed, so the earlier description of them as an open CI blocker is out of date; `tests/test_batch1_1373.py` uses the specific availability exception.
- Release convention: user-visible notes belong in `[4.1.0]`. This commit moves the #1408 entry verbatim. No other `[Unreleased]` entry was touched.
- Pre-author-inventory: NONE. Trivial-against-state: the commit moves existing text between two sections of one file, checked with `git diff origin/develop -- CHANGELOG.md`, which shows only #1408 additions after the sync.

## Peer review

Gate evidence, all observed in this work cycle:

- Local pytest on the merged tree: `python -m pytest test_longitudinal_aligner.py test_geo_crosswalk_crosswalk_client_errors.py test_batch1_1373.py` from the `tests` directory -> 88 passed, 4 warnings in 3.19s (Python 3.11, repository pyproject as config). The warnings come from the tobler dependency replacing NaN with 0 in an existing test.
- Hosted CI at the pushed head is recorded in the PR body once it finishes.
- Known baseline: develop CI has failures from the DuckDB 2.0 break (about 30) until the #1863 pin successor lands. They are not attributable to this PR and were not chased.

## Test plan

- Confirm exact-head CI at the pushed head reports success other than the known DuckDB 2.0 failures on develop.
- Confirm `CHANGELOG.md` has the #1408 entry under `[4.1.0]` and none under `[Unreleased]`.
- Request a fresh exact-head review: the earlier result is void once the head moves, and the code diff is unchanged.

## Pre-flight (develop 71f02b0b)

Develop was merged additively. The only conflict was `CHANGELOG.md`; every develop line was kept. Develop wins on any disagreement, and none exists: no develop change touches `siege_utilities/geo/timeseries/longitudinal_data.py`.

Classification: caller code that worked on v4.0.0 now behaves differently (`align` propagates crosswalk errors other than unavailable coverage instead of falling back to areal interpolation, and raises when both methods fail instead of returning `method="failed"`). The #1408 entry moved from `### Fixed` to `### BREAKING` in `[4.1.0]` with a Migration line, at its own position in the BREAKING list so it does not conflict with the other open PRs. `git diff origin/develop -- CHANGELOG.md` shows 8 added lines and 0 removed lines. The PR body classification is updated to match.

Tests, run from the `tests` directory (Python 3.11, repository pyproject): `python -m pytest test_longitudinal_aligner.py test_geo_crosswalk_crosswalk_client_errors.py test_batch1_1373.py -q` -> 88 passed, 4 warnings in 3.31s. The library code is unchanged since the red/green run recorded in the Falsification entry below, which still applies to this head.

## Ticket-fitness exemption

Governing ticket: #1408 (the #1398 epic is context only and is not a governing ticket).

- **Reason:** #1408 predates the canonical ticket template (Context / Goal / Acceptance, a design link and Assumptions). It uses the earlier hostile-review Problem / Done-when / Falsifier narrative, so the ticket-fitness check reports a structure gap. The exemption is for ticket structure only.
- **Evidence:** the Problem (the longitudinal aligner catching every crosswalk exception and silently falling back to areal interpolation), the evidence and the Done-when live in the ticket, https://github.com/siege-analytics/siege_utilities/issues/1408, and in the PR description. The reviewer verdict is https://github.com/siege-analytics/siege_utilities/issues/1408#issuecomment-6257020991.
- **Falsification:** revert the implementation (`siege_utilities/geo/timeseries/longitudinal_data.py` and the crosswalk client changes of this PR); `tests/test_longitudinal_aligner.py::TestAlign::test_crosswalk_error_propagates_without_areal` goes red because a crosswalk processing error is swallowed into an areal fallback instead of propagating. Observed revert run: with `siege_utilities/geo/timeseries/longitudinal_data.py` restored to origin/develop (`git checkout origin/develop -- siege_utilities/geo/timeseries/longitudinal_data.py`), `python -m pytest test_longitudinal_aligner.py::TestAlign::test_crosswalk_error_propagates_without_areal -q`, run from the tests directory, gave 3 failed in 0.40s (`Failed: DID NOT RAISE` for the KeyError and ValueError parameters). Restoring all four implementation files of the PR instead makes the whole test module fail at import with `ImportError: cannot import name 'CrosswalkUnavailable'`. After `git checkout HEAD --` the named command gave 3 passed in 0.37s, `test_longitudinal_aligner.py`, `test_geo_crosswalk_crosswalk_client_errors.py` and `test_batch1_1373.py` gave 88 passed (4 warnings) on the pushed head, and the worktree was clean. The latest commit of this PR is process-only.

## Develop 21281e20 merge

Review-Tier: C. This round merges develop 21281e20 into the PR and changes library code to keep the #1408 contract true against two develop changes: the forward areal fallback for steps with no published crosswalk (#1494, PR #1829) and the crosswalk cache read path (#2047).

## Assumptions (develop 21281e20 merge)

- Goal source: ticket #1408 as above. The aligner falls back to areal interpolation only on `CrosswalkUnavailable`; every other crosswalk error propagates; an areal failure after an unavailable crosswalk raises `RuntimeError` naming both causes, chained from the areal error; a missing optional dependency (`ImportError`) propagates unchanged.
- #1494 keeps working: every documented unpublished case (2000 to 2010 at any level, block and place for 2010 to 2020, and a geography listed with `False`) reaches the aligner as `CrosswalkUnavailable` from the real client before any cache read or download.
- #2047 keeps working: an unreadable cache file makes the client download instead, inside the client, so it never reaches the aligner's fallback decision.
- Roles: author is the PR owner; the independent reviewer reviews the pushed head.
- Pre-author-inventory: the three conflicting files from a merge preview, plus the tests, docs and archived script that relied on the old fallback, found by searching for the old log text, `method="failed"` and plain `ValueError` stand-ins for an unpublished step. Recorded test evidence files under `docs/testing/` keep their historical log text.

## Conflicts (develop 21281e20 merge)

- `scripts/exception_contracts_allowlist.json`: develop's file kept, including its renamed `LongitudinalAligner.align` fingerprint, then both `align` entries removed because the narrowed handler no longer catches broadly. The guard reports 0 unlisted and 0 stale.
- `crosswalk_client.py`: both sides added a top-level definition at the same place. Kept `CrosswalkUnavailable` and develop's `_cache_read_errors()`.
- `longitudinal_data.py` docstring: develop's text on backward and non-decennial vintages kept; the fallback text names `CrosswalkUnavailable`, and the Raises section covers `RuntimeError` and the propagating errors.
- `longitudinal_data.py` loop: develop's carried-coverage keyword arguments kept on both step calls; the PR's narrowed handler kept; `ImportError` from the areal step now propagates unwrapped.

## Findings

| Priority | Finding | Status |
|---|---|---|
| P1 | The client tested only membership for a geography, so one listed with `False` would download instead of raising `CrosswalkUnavailable`. | fixed: the flag is tested |
| P1 | The areal-failure wrap also wrapped `ImportError`, hiding the install hint. | fixed: `ImportError` propagates |
| P1 | #1494 tests and a coverage test stood in for an unpublished step with a plain `ValueError`, which no longer falls back. | fixed: they raise `CrosswalkUnavailable`, and a companion test shows a plain `ValueError` propagates without areal |
| P1 | A client error-path test reached the unconfigured-file guard through 2000 to 2010, which develop now rejects earlier as unsupported. | fixed: the test reaches the guard through a supported pair with no configured file, network blocked, same assertion |
| P2 | The #1408 release note auto-merged into the released `[5.0.0]` section. | fixed: moved to `[Unreleased]` / BREAKING with a Migration note and the log wording change |
| P2 | Contributor guide, class docstring and an archived verification script still described the old fallback after a crosswalk refusal. | fixed |

## Test plan (develop 21281e20 merge)

- Focused: `test_longitudinal_aligner.py`, `test_geo_crosswalk_crosswalk_client_errors.py`, `test_geo_crosswalk_review_1408.py`, `test_batch1_1373.py`, `test_1994_crosswalk_cache_engine.py`, `test_1995_block_group_parent.py`, both `test_1494_*` files and `test_crosswalk_areal_missing_and_coverage.py`: 155 passed.
- Crosswalk, areal, longitudinal and timeseries set (32 files): 1232 passed, 37 skipped. The two Django crosswalk-service files were not collected because Django is not installed locally; this PR does not touch that service.
- Red on revert, observed: with the geography check restored to membership only, the two listed-as-`False` real-client tests fail (the client reaches the blocked download); with the `ImportError` clause removed, `test_missing_areal_dependency_propagates_unwrapped` fails because the error arrives wrapped in `RuntimeError`. Both pass again with the fix restored.
- Guards: exception contracts 0 unlisted and 0 stale; broad-except 0 unreviewed; lint ratchet phases 2 to 4 pass; flake8 clean on the changed files. The error-path coverage check flags two modules this PR does not change, as on develop.
- The archived round-6 script now passes its aligner section with the refusal propagating; it stops later at a Snowflake step because that connector is not installed locally.

## Independent review

Pending. The independent review of this head has not been posted yet; it will be posted on the pull request and linked from #1408. Earlier verdicts do not carry over because the head and the library code changed.

## Lead review

Earlier rounds were additive and reverted with one commit. This round changes library behavior as described above and reverts with one merge commit. No claim in this artifact exceeds what was observed.
