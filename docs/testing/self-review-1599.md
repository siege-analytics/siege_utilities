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

Tests-first commit: the library is unchanged from develop `b81b876c`; the new tests are expected to fail in CI. Results are recorded with the fix commit.

## Independent review

Pending. The independent review of the final head will be posted on the pull request.

## Lead review

No claim here exceeds what was observed.
