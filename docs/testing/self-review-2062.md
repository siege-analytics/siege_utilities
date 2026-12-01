# Self-review: pin that a crosswalk download failure on a published step is not treated as unavailable (#2062)

Review-Tier: B. Test-only change: one new test file and this artifact. No library code changes.

## Assumptions

- Goal source: ticket #2062. After #1775 (#1408), only `CrosswalkUnavailable` lets `LongitudinalAligner.align` fall back to areal interpolation. A download failure on a published crosswalk step must propagate out of the client and the aligner unchanged, and must not be turned into `CrosswalkUnavailable`.
- Done when (from the ticket): a test pins that behavior; it passes on `develop` after #1775 and fails on each of the three mutants that survived the review of #1775; the change is test-only. The ticket's falsifier is wider: re-raising any download failure as `CrosswalkUnavailable` must not leave the suite green.
- Base: develop `eece43b1`, which contains #1775.
- Provenance: the test was adopted from the independent review of #1775 and extended with two cases (a timeout and an HTTP 404) from the independent review of this pull request; the module docstring says so.
- Contract decision recorded in the test: a 404 on a configured, published crosswalk file is a download failure, not "unavailable". Only a step with no published crosswalk is unavailable.
- No CHANGELOG entry: the change has no user-visible behavior.
- Pre-author-inventory: the download path in `siege_utilities/geo/crosswalk/crosswalk_client.py` (`requests.get` and `raise_for_status` in `_download_crosswalk`, and the `_download_crosswalk` call in `get_crosswalk`), and the existing tests that touch the client and the aligner, listed by searching the test tree for the client, the aligner and `CrosswalkUnavailable`.

## Test plan

- New test `tests/test_2062_crosswalk_download_failure_not_unavailable.py`, four cases on the published 2010 to 2020 tract step: a connection failure (`requests.ConnectionError`), a timeout (`requests.Timeout`), an HTTP 503 and an HTTP 404 (both `requests.HTTPError`). Each asserts the download error reaches the caller from the client and from the aligner, is not `CrosswalkUnavailable`, that areal interpolation is not called, and that nothing is written to the cache.
- Mutants, each applied alone to `crosswalk_client.py` by an exact single-match replacement and reverted with `git checkout` afterwards:
  - m1: in `_download_crosswalk`, wrap `requests.get(...)` and re-raise `requests.ConnectionError` as `CrosswalkUnavailable(str(exc)) from exc`.
  - m2: in `_download_crosswalk`, wrap `response.raise_for_status()` and re-raise `requests.HTTPError` as `CrosswalkUnavailable(str(exc)) from exc`.
  - m3: in `get_crosswalk`, wrap `df = self._download_crosswalk(...)` and re-raise any `Exception` as `CrosswalkUnavailable(str(exc)) from exc`.
  - m4: in `_download_crosswalk`, wrap `requests.get(...)` and re-raise only `requests.Timeout` as `CrosswalkUnavailable(str(exc)) from exc`.
  - m5: in `_download_crosswalk`, wrap `response.raise_for_status()` and re-raise an `HTTPError` as `CrosswalkUnavailable(str(exc)) from exc` only when its response status is 404, re-raising every other status unchanged.
- Related files: every test file whose contents mention crosswalk, areal, longitudinal or timeseries, selected with `git grep -l -i -E "crosswalk|areal|longitudinal|timeseries" -- "tests/test_*.py"` (66 files with the new test).

## Findings

Second round (four cases, after the independent review of this pull request):

| Check | Result |
|---|---|
| New test, unmutated | 4 passed |
| Under m1 | 1 failed (connection case: `CrosswalkUnavailable: network down`), 3 passed |
| Under m2 | 2 failed (503 and 404 cases), 2 passed |
| Under m3 | 4 failed |
| Under m4 | 1 failed (timeout case: `CrosswalkUnavailable: timed out`), 3 passed |
| Under m5 | 1 failed (404 case: `CrosswalkUnavailable: 404 Client Error`), 3 passed |
| Before this round, m4 and m5 survived all 66 related files including the two-case test | reported by the independent review: 1920 passed under each, as unmutated |
| 66 related files, unmutated | 1889 passed, 42 skipped, 2 failed, 5 not collected. The 2 failures are `tests/test_distributed.py` HDFS cache-path tests that compare an unresolved and a resolved macOS temporary-directory path, unrelated and failing the same way on develop. The 5 not collected need Django (4 files) or geopy (1 file), which are not installed locally |

First round (two cases):

| Check | Result |
|---|---|
| New test on develop `eece43b1` | 2 passed |
| Under m1, m2, m3 | 1 failed, 1 failed, 2 failed |
| Falsifier: 32 existing files under each mutant, without the new test | m1, m2 and m3 each 1232 passed, 37 skipped. The 32 files were `test_1437_ct_2022_boundary_guard`, `test_1460_round5_dropin`, `test_1460_round6_dropin`, `test_1494_crosswalk_advertised_transitions`, `test_1494_crosswalk_forward_fallback_real_client`, `test_1994_crosswalk_cache_engine`, `test_1995_block_group_parent`, `test_areal_equal_area`, `test_areal_interpolation`, `test_batch1_1373`, `test_batch2_1373`, `test_crosswalk`, `test_crosswalk_analytics`, `test_crosswalk_areal_missing_and_coverage`, `test_crosswalk_carried_coverage_chains`, `test_crosswalk_own_table_then_normalize`, `test_crosswalk_weights_1409`, `test_final_hardening_consensus`, `test_geo_crosswalk_crosswalk_client_errors`, `test_geo_crosswalk_crosswalk_processor_errors`, `test_geo_crosswalk_relationship_types_errors`, `test_geo_crosswalk_review_1408`, `test_longitudinal_aligner`, `test_longitudinal_normalization_consensus`, `test_populate_crosswalks_errors`, `test_round5_class_hardening`, `test_round6_class_hardening`, `test_timeseries`, `test_timeseries_cagr_moe`, `test_timeseries_catalog_1374`, `test_timeseries_errors`, `test_timeseries_rollup_services` (each under `tests/`, `.py`) |
| New test plus those 32 files on develop | 1234 passed, 37 skipped |
| Exception contracts | 210 flagged, 0 unlisted, 0 stale |
| Broad except, atomic writes, secure writes, secrets, subprocess safety, test file hygiene | pass |
| flake8 with the ratchet rules (E9, F, E722) on the new file | clean |
| Public API contract comparison | NOT RUN locally: no library file changes; hosted CI (api, security and build) is the evidence |

The working tree was clean apart from the intended test change after every mutant was reverted.

## Independent review

The independent review of the previous head `1e4afa2e` passed the code and asked for the timeout and 404 cases added here. A short delta review of this head follows.

## Lead review

Test-only and additive; reverting the commits removes the pin and nothing else. No claim here exceeds what was observed.
