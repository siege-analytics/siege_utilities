# Self-review: ACS margins of error in the temporal and timeseries paths (#1477)

Review-Tier: C. Library behavior changes for callers (MOE values and, in unsupported cases, MOE columns), recorded as BREAKING with a migration note.

## Assumptions

- Goal source: ticket #1477. (1) `TemporalTimeseriesBuilder.build` must find an estimate's MOE, which `build_snapshots` stores under the API `..._NNNM` code. (2) Boundary normalization must never sum MOEs linearly: root-sum-of-squares with split shares as `w * MOE` under a documented approximation, or exclusion with a warning.
- Ticket assumption: Census ACS naming, estimate `..._NNNE`, MOE `..._NNNM`.
- Formula source, read from the publication: U.S. Census Bureau, "Understanding and Using American Community Survey Data: What All Data Users Need to Know" (2020), chapter 8 "Calculating Measures of Error for Derived Estimates". Formula (1), p. 59: MOE of a sum = sqrt(sum of squared component MOEs). Page 61: the approximation ignores covariance. Formula (9), p. 66, MOE of a product; with a fixed share `w` (MOE 0) it gives `MOE(w * X) = w * MOE(X)`. Formula (6): proportions and percentages use a different formula.
- Base: develop `b81b876c` (7.0.0). Develop does not fix either item: on that tree the builder returns `[None, None, None]` for the ticket's probe, and a 2-to-1 merge of MOEs 3 and 4 returns 7.
- Prior behavior kept: the #1945 missing-contributor rule, #1779 `<col>_coverage` outputs and chaining, #1408 crosswalk-unavailable fallback and intensive-merge refusal, #2062 download-failure propagation. The MOE path reuses the extensive bookkeeping, so a missing contributing MOE makes the target MOE missing and coverage is reported like any value column.
- The earlier draft for this ticket was written against an older develop; this change ports its intent onto the current code and leaves that draft untouched.
- Pre-author-inventory: callers of the builder lookup, of `CrosswalkProcessor.transform` / `apply_crosswalk` / `normalize_to_year`, `_normalize_boundaries_multi_year`, `LongitudinalAligner.align` and its areal fallback, found by searching the package; notebooks and examples call none of them.

## Design decisions

- An ACS-coded `..._NNNM` column is a margin of error by its name, with or without its estimate in the frame, so it is never summed as a count. Non-ACS names (`ITEM`, `SUM`) and annotation columns (`..._NNNMA`) keep count behavior.
- The builder reads the `..._NNNM` key first and falls back to the estimate's own key, so snapshots that keyed MOEs by estimate keep working.
- Exclusion with a WARNING, removing the MOE and its coverage, for: any aggregation other than `sum`, an MOE or its estimate listed as intensive, a percent MOE (`..._NNNPM`), and the aligner's areal fallback (no uncertainty propagation there). After an areal step, coverage that no longer exists is not carried into a later step.

## Test plan

- New `tests/test_1477_acs_moe_temporal_timeseries.py` (22 tests): builder probe and missing-year and non-ACS key cases; merge RSS; split `w * MOE`; mixed split and merge; missing contributing MOE and zero shares; int64 overflow; explicit `value_columns`; subject and profile table codes; an MOE without its estimate; non-ACS names; exclusion for `mean`, `weighted_mean` and `max`, for an intensive estimate or MOE, and for a percent MOE; `_normalize_boundaries_multi_year`; aligner crosswalk path including the EXTENSIVE warning list; a two-step chain; the areal fallback.
- Red first: the same test file on an extraction of develop `b81b876c`.
- The 67 existing test files selected by content (`git grep -l -i -E "crosswalk|areal|longitudinal|timeseries|moe_values|TemporalTimeseriesBuilder|build_snapshots" -- "tests/test_*.py"`), on the branch and on the develop extraction.
- Guards: every `scripts/check_*.py`, flake8 ratchet rules, test litter.

## Findings

| Check | Result |
|---|---|
| New tests on develop `b81b876c` | 19 failed, 3 passed (the 3 are guards: non-ACS builder key, pure split, non-ACS names) |
| New tests on this branch | 22 passed |
| Develop failures, examples | builder `[None, None, None]`; merge 7 not 5; mixed 6 not 4.243; chain 3.5 not 2.5; percent MOE kept; areal fallback split the MOE |
| 67 existing related files, branch | 1892 passed, 42 skipped, 2 failed, 5 not collected |
| Same 67 files, develop | identical: 1892 passed, 42 skipped, 2 failed, 5 not collected |
| The 2 failures and 5 not collected | `test_distributed` HDFS cache-path tests comparing an unresolved and a resolved macOS temporary-directory path; 4 files need Django and 1 needs geopy, not installed locally |
| New tests plus 5 closest existing files | 111 passed; test litter: no new untracked paths |
| Exception contracts | 215 flagged, 0 unlisted, 0 stale |
| Broad except, atomic and secure writes, secrets, subprocess safety, lazy imports, hygiene, unbounded IO | pass |
| flake8 ratchet rules on changed files | clean |
| Error-path coverage | flags `geo/_geographic_crs.py` and `reporting/_brand_colors.py`, unchanged from develop |
| Notebook and example impact | none call the changed functions |

## Review round (independent review of `f37d4038`)

The independent review passed the code and raised findings, four of which are fixed in this additive commit and one documented:

| Finding | Change | Evidence |
|---|---|---|
| S3-1 Puerto Rico table codes not recognised | Pattern allows an optional `PR` suffix after the table id and race letter (`B05001PR`, `B06004APR`, `S0601PR`, `DP02PR`, `K200501PR`) | 5 parametrized cases merge MOEs 3 and 4 to 5; on `f37d4038` all 5 give 7. Negatives `TOTPR`, `POP_PR`, `PRM`, `AREAPR_M`, `B01001PR_001MA` keep count behavior |
| S3-3 non-numeric MOE ignored with coverage 1.0 | MOE columns are coerced to float before coverage and the missing flag; a non-numeric value is missing (#1945) with a WARNING | `"***"` in an explicitly listed MOE column: target MOE NaN, coverage 0.5, warning; fails on `f37d4038` |
| S3-4 jam values lose their sign | A negative MOE (a margin is never negative) is missing with a WARNING, never squared into a positive margin | `-555555555`, `-666666666`, `-222222222` on a merge and on an unchanged tract: NaN, unchanged-tract coverage 0.0; each fails on `f37d4038` |
| S3-5 percent rule not pinned | New test with the percent estimate not listed as intensive | With the percent rule removed (temporary mutant, reverted), the new test fails and the older percent test still passes |
| S3-2 pieces of one source meeting again | Second commit. Within one `transform` call, `w * MOE` is summed per (target, source) before the root-sum-of-squares across sources. `LongitudinalAligner` recomputes MOE columns over a crosswalk-only chain of two or more steps by composing the steps' allocation weights into one coefficient per original row and final target, then applying the same rule. Remaining, documented: separate `transform` calls chained by the caller | One source to one target through two 0.5 rows: 10 (7.071 on `868c57cc`); 2000 to 2020 split 50/50 and rejoined: 10 (7.071); rejoined source plus independent source: 10.770 (8.124). Independent two-source chain stays 5; a jam piece makes only its target missing |

Also corrected: the CHANGELOG no longer says the builder "always" returned `None` (estimate-keyed snapshots returned MOEs before).

Results of this round (local, Python 3.11): the regression file has 42 tests, 42 passed here; 9 fail on `f37d4038` (the 5 Puerto Rico, the non-numeric and the 3 jam cases) and 3 fail on `868c57cc` (the three re-meeting cases); the 68 related files (the 67 above plus this file) give 1934 passed, 42 skipped, with the same 2 environmental failures and 5 uncollectable files as develop; exception contracts 0 unlisted, 0 stale; broad except 0 unreviewed; flake8 ratchet rules clean.

## Independent review

The independent review of `f37d4038` passed the code (no S1 or S2). A delta review of the head with these fixes follows.

## Lead review

Additive in code paths; reverting the commit restores 7.0.0 behavior, including both defects. No claim here exceeds what was observed.
