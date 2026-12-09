# Self-review: redistricting plans resolve by date (#1599)

Review-Tier: C. Library behavior changes for callers (loader signature, plan naming, district cleanup, status default, a data migration), recorded as BREAKING with a migration note.

## Assumptions

- Goal source: ticket #1599. (1) `for_date` never finds RDH-loaded plans because the loader sets no `effective_from`; (2) the 0009 `plan_status` default made proposed and alternative plans "enacted"; (3) a remap overwrites the earlier plan and leaves stale districts; (4) demographic `values` carry numpy scalars that `JSONField` cannot serialize.
- Ticket assumption: RDH metadata may not carry effective dates, so the caller supplies them.
- Base: develop `b81b876c`. None of the four items is fixed there (step-1 record: `rdh_loader.py:132-144`, `models/redistricting.py:116-123` and `:182-188`, `rdh_loader.py:130` and `:178-191`, `:562-566` and `:614-618`).
- Design decisions ruled for this change: keyword-only optional `effective_from` / `enacted_date` with a WARNING when omitted and no guessed dates for legacy rows; `for_date` documented as not returning undated plans; one plan row per effective date; the superseded plan is closed (`effective_to`, `superseded_by`) and keeps its status; a same-date reload updates in place and removes absent districts, scoped to that plan; a legacy undated row is adopted on the first dated load; migration 0021 is additive and data-only.
- Pre-author-inventory: `RedistrictingPlanManager`, `RedistrictingPlan`, `RDHLoaderService.load_enacted_plan` and `load_demographics_for_plan`, migrations 0006, 0009 and 0020, and the existing tests that create plans (`test_redistricting_plan_status.py`, `test_django_temporal_models_orm.py`, `test_demographic_geoid_postgis.py`), none of which depends on the old default for proposed plans; no notebook or user doc calls the changed APIs.

## Test plan

- `tests/test_1599_redistricting_plan_dates.py`: one pure test of numpy-scalar conversion, and PostGIS tests (`postgis`, `django_db`) that call the real manager, loader and migration function with RDH data mocked.
- Red first in CI: GeoDjango tests cannot run locally (Django cannot find the GDAL library here), so the tests are pushed alone first and CI's `test-postgis` lane records them failing on develop's code; the fix follows in the next commit and the same lane records them passing.

## Findings

Red, on the tests-only commit `ba17c8d7` (library identical to develop `b81b876c`), CI run 48410881247:

| Lane | Result |
|---|---|
| `test-postgis` | 12 failed, 412 passed. Failed: `test_for_date_returns_a_plan_loaded_with_an_effective_date`, `test_load_without_an_effective_date_warns_and_is_not_resolvable` (no warning), `test_remap_is_a_new_plan_that_closes_the_one_it_replaces`, `test_loading_an_older_plan_after_its_remap_closes_the_older_plan`, `test_reload_of_the_same_plan_updates_it_and_removes_missing_districts`, `test_district_cleanup_never_touches_another_plans_districts`, `test_first_dated_load_adopts_the_undated_row`, `test_csv_demographics_store_native_values`, `test_spatial_demographics_store_native_values` (all `TypeError` on the `effective_from` keyword), `test_new_plan_status_follows_plan_type[proposed-proposed]` and `[alternative-proposed]` (status "enacted"), `test_migration_0021_corrects_only_backfilled_unadopted_plans` (`ModuleNotFoundError`, no 0021) |
| `test (3.11)` | 1 failed, 19508 passed: `test_numpy_scalars_become_native_python_types` (`AttributeError`, no `_json_native`) |

Passing on develop as expected: the three adopted-type status cases and `test_an_explicit_status_on_a_proposed_plan_is_kept`.

Local checks on the fix (no database): flake8 with the ratchet rules clean; exception contracts 0 unlisted and 0 stale (a `try/except ImportError` first added in `_json_native` was removed rather than allowlisted); other `scripts/check_*` guards match develop. Public API contract, develop against this branch at `--release-impact patch`: `siege_utilities` (338 symbols) and `siege_utilities.geo` (354) report no changes; neither manifest includes `RDHLoaderService`.

Dry run without a database (#1599 issue comment 7566752570): `_json_native` turns `numpy.int64` 700 into `int` 700 where `json.dumps` of the raw value raises `TypeError`; the plan names are `AL_congress_2020_enacted` without a date and `AL_congress_2020_enacted_20220101` with one; the new signature has keyword-only `effective_from` and `enacted_date`. Not materialized locally: plan-period linking, district cleanup, the status rule and migration 0021, which need ORM queries on GeoDjango models.

Several keyword tests fail on the base only because `load_enacted_plan` rejects `effective_from`, so their assertions are not reached there. Red evidence per behaviour therefore also comes from tests without the keyword, run on the base (CI run 48417983598, develop `b81b876c` plus this test file: `test-postgis` 15 failed, 413 passed), and from CI runs of the fix with one behaviour removed. On the base:

- `test_undated_reload_removes_districts_missing_from_the_new_file` fails on the defect: `['1', '2', '3'] == ['1', '2']`, the stale district is kept.
- `test_csv_demographics_on_an_undated_plan_store_native_values` fails on the defect: `TypeError: Object of type int64 is not JSON serializable` from the real save path.
- `test_spatial_demographics_on_an_undated_plan_store_native_values` **passes**. Correction to the plan above: develop's spatial path already stores native values, because it iterates `iterrows()` over a frame that includes the string `geoid` column, so every row is boxed as Python objects. The numpy defect is on the CSV path only (as the CHANGELOG states); `_json_native` on the spatial path is defensive, and this test is a regression pin, not red evidence.
- `test_undated_reload_never_touches_another_plans_districts` fails at its first assertion (the reloaded plan's own stale district), because develop deletes nothing, so the one-plan scope is not reached on the base.

Behaviours not reached on the base are evidenced by removal mutants of `70f48201`: supersession linking removed (remap and out-of-order tests), undated-row adoption removed, and the stale-district delete unscoped (scope tests). The per-behaviour table, with the run links, is in the pull request.

Regression found on the fix: CI run 48414419272 (fix `835a2a45`), `test (3.14)`: 1 failed, 19509 passed. `tests/test_district_geoid_constraints.py::test_cd112_migration_is_single_leaf_and_matches_model` pins the `siege_geo` migration leaf and asserted `0020_seat_uniqueness`; with 0021 added the leaf is `0021_redistrictingplan_status_from_type`. Not caught locally because loading the migration graph needs GeoDjango, which cannot load GDAL here. The test now pins 0021 as the single leaf and asserts its only dependency is `0020_seat_uniqueness`, following the update made when 0020 was added; the rest of the chain is unchanged. `test-postgis` was green on that run.

Green on `70f48201`: CI run 48418798001, every job successful; `test-postgis` 428 passed with all 20 database tests of this file passing.

## Independent review

Pending. The independent review of the final head will be posted on the pull request.

## Lead review

No claim here exceeds what was observed.
