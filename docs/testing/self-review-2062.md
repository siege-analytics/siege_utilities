# Self-review: pin that a crosswalk download failure on a published step is not treated as unavailable (#2062)

Review-Tier: B. Test-only change: one new test file and this artifact. No library code changes.

## Assumptions

- Goal source: ticket #2062. After #1775 (#1408), only `CrosswalkUnavailable` lets `LongitudinalAligner.align` fall back to areal interpolation. A download failure on a published crosswalk step must propagate out of the client and the aligner unchanged, and must not be turned into `CrosswalkUnavailable`.
- Done when (from the ticket): a test pins that behavior; it passes on `develop` after #1775 and fails on each of the three mutants that survived the review of #1775; the change is test-only.
- Base: develop `eece43b1`, which contains #1775.
- Provenance: the test body was written by the independent reviewer of #1775 and is adopted unchanged; only the module docstring was rewritten to disclose that and to reference #2062.
- No CHANGELOG entry: the change has no user-visible behavior.
- Pre-author-inventory: the download path in `siege_utilities/geo/crosswalk/crosswalk_client.py` (`requests.get` and `raise_for_status` in `_download_crosswalk`, and the `_download_crosswalk` call in `get_crosswalk`), and the existing tests that touch the client and the aligner, listed by searching the test tree for the client, the aligner and `CrosswalkUnavailable`.

## Test plan

- New test `tests/test_2062_crosswalk_download_failure_not_unavailable.py`, two cases on the published 2010 to 2020 tract step: a connection failure (`requests.ConnectionError`) and an HTTP 503 (`requests.HTTPError`). Each asserts the download error reaches the caller from the client and from the aligner, is not `CrosswalkUnavailable`, that areal interpolation is not called, and that nothing is written to the cache.
- Mutants, each applied alone to `crosswalk_client.py` by an exact single-match replacement and reverted with `git checkout` afterwards:
  - m1: in `_download_crosswalk`, wrap `requests.get(...)` in `try` and re-raise `requests.ConnectionError` as `CrosswalkUnavailable(str(exc)) from exc`.
  - m2: in `_download_crosswalk`, wrap `response.raise_for_status()` in `try` and re-raise `requests.HTTPError` as `CrosswalkUnavailable(str(exc)) from exc`.
  - m3: in `get_crosswalk`, wrap `df = self._download_crosswalk(...)` in `try` and re-raise any `Exception` as `CrosswalkUnavailable(str(exc)) from exc`.

## Findings

| Check | Result |
|---|---|
| New test on develop `eece43b1` | 2 passed |
| New test under m1 | 1 failed (connection case: `CrosswalkUnavailable: network down`), 1 passed |
| New test under m2 | 1 failed (HTTP 503 case: `CrosswalkUnavailable: 503 Server Error`), 1 passed |
| New test under m3 | 2 failed (both cases) |
| Falsifier: the 32 existing crosswalk, areal, longitudinal and timeseries test files under each mutant, without the new test | m1, m2 and m3 each 1232 passed, 37 skipped, so every mutant survives without this test |
| New test plus the 32 files on develop | 1234 passed, 37 skipped |
| Exception contracts | 210 flagged, 0 unlisted, 0 stale |
| Broad except, atomic writes, secure writes, secrets, subprocess safety, test file hygiene | pass |
| flake8 with the ratchet rules (E9, F, E722) on the new file | clean |
| Error-path coverage | flags `geo/_geographic_crs.py` and `reporting/_brand_colors.py`, both unchanged from develop |
| Public API contract comparison | NOT RUN: no library file changes, so the public surface is identical; hosted CI (api, security and build) is the evidence |

The working tree was clean apart from the new test after every mutant was reverted.

## Independent review

Pending. The independent review of this head will be posted on the pull request.

## Lead review

Test-only and additive; reverting the commit removes the pin and nothing else. No claim here exceeds what was observed.
