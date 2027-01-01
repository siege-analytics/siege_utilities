# Mutation triage — `siege_utilities/geo/spatial_data.py` (#2674 A3/A4 core)

- Baseline run: killed **996** / survived **421** → 70.3% (1417 mutants, 45-file
  covering set, contention-free under the fleet scoring-lock; 0 annotation-`|`
  equivalents).
- #2674 kill-tests (`tests/test_2674_spatial_data_mutation_kills.py`, 18 tests)
  killed **9** more via a contention-free survivor re-run of all 421 survivors.
- **Measured killable (survivor re-run): killed 1005 / survived 412 → 70.92%**
  (all worker_outcome NORMAL, contention-free under the lock).
- **Flaky-kill caveat**: a 152-mutant KILLED-sample backstop (3 flips) plus a
  partial full-kill re-verify (222 re-verified, 1 flip) measured a **~1% flaky
  kill rate, entirely in the HTTP directory-discovery functions**
  (`get_available_years` / `get_year_directory_contents` /
  `_known_tiger_directories_for_year` — "kills" there depend on mock/timing, not
  geography). Those flaky kills are reclassified as **needs-heavy-lane**.
- **Ratchet floor set CONSERVATIVELY at 0.69** (≤ honest TRUE even at the
  worst-case sampled flaky rate) so the regression ratchet can only move UP — no
  false-regression. The exact floor (~69.5–70.9%) and a full contention-free
  kill re-verify are carried by the `9.0.x-immediate-follow` child of #2683.
  Below 80% → does not block the cut.

## Correctness tier — audited + killed
The wrong-RESULT tier (wrong year-vintage / FIPS / download URL) was the target.
Exact-value kill-tests now pin:
- **TIGER filename vintage**: `tabblock10`/`tabblock20`/`tabblock` (year≥2020,
  2011–2013), `zcta510`/`zcta520` (year≥2020), `uac10` + the year==2021
  exception, `submcd`/`subbarrio` (year≥2013).
- **FIPS guard**: ANRC is Alaska-only (state FIPS '02'); a non-'02' request raises.
- **VTD-PL vintage**: 2020 PL path is exact; 2010 is unsupported (raises).
- **Year discovery**: `_parse_year_links` TIGER/GENZ 4-digit + TGRGDB/TGRGPKG
  `2000+NN` century, the `1990 ≤ year ≤ now+1` bound, dedup/sort.
No surviving mutant in this tier implies a shipped wrong-result: the residual
URL/FIPS/year survivors are **equivalent** — error-message display-truncation
slices (`list(...)[:10]` / `[:5]` / `[:20]`), identity-vs-equality on interned
boundary-type literals (`== 'anrc'` → `is`/`<=`), and bounded-domain comparison
direction swaps that don't change the selected branch.

## Survivor buckets (412) — by cluster
| cluster (functions) | ~count | bucket | reason |
|---|---|---|---|
| `get_available_years` HTTP retry/backoff/SSL | 102 | needs-heavy-lane | retry-count, `2**attempt` backoff, SSL-fallback branching — resilience, not geography; killable only by injecting timeout/SSL/HTTP faults. A wrong backoff ≠ wrong result (`_parse_year_links` output is unchanged). |
| `update_census_inventory` / `get_year_directory_contents` / `_download_and_process_tiger` / `_download_and_process_dataset` / `download_dataset` / `download_osm_data` | ~127 | needs-heavy-lane | HTTP listing/download orchestration — killable only by mocking HTTP responses / fault-injecting network + filesystem paths. |
| `construct_download_url` / `_construct_filename_with_fips_validation` / `get_year_specific_url_patterns` / `validate_download_url` residual | ~56 | equivalent | display-truncation slices + interned-literal `is`/`<=` swaps (branch unchanged); correctness boundaries already killed above. |
| `_validate_census_parameters` | ~27 | mixed (mostly equivalent) | year-range guard partly killable; the `list(valid_levels)[:10]` "show first 10" truncation is cosmetic/equivalent. |
| `_find_best_format` / `_known_tiger_directories_for_year` / `_parse_*` residual / misc | ~100 | tracked-killable | real but low-value assertion gaps (format preference, dir fallback lists); deferred to the raise-to-80 follow-up. |

Totals are cluster estimates; the mechanical per-survivor pre-bucket (crude) is
not reproduced here. The honest summary: the **wrong-geography correctness tier
is audited + its killable mutants killed with zero shipped defects**; the bulk of
the residual is HTTP-resilience (needs-heavy-lane fault-injection) and cosmetic
display-truncation (equivalent), with a tracked-killable tail carried by the
#2683 child issue.

Part of #2683. Part of #2655.
