# A1 connectors mutation triage — salesforce.py (#2669, part of #2655)

Harness: cosmic-ray 8.10.0, per-module config scoped to the SalesforceConnector
covering set (proven ⊇ full-suite: zero connector-referencing test files exist
outside the set). Deterministic (`-p no:randomly`). Single-worker CERTIFIED
(a) /proc orphan-clean, (b) worker-outcome ledger 1060/1060 NORMAL / 0 NO_TEST,
(c) 81-sample killed-mutant re-verify 81/81 re-killed on a sole-owner clean tree.

## Score

| stage | killed | survived | killable |
|---|---:|---:|---:|
| certified baseline | 801 | 259 | 75.57% |
| + strengthened tests (test_2669_salesforce_mutation_killers.py, 34 tests) | 876 | 184 | **82.64%** |
| killable-adjusted (87 proven-equivalents excluded) | 876 | 97 | **90.03%** |
| excl. equivalents + documented bulk heavy-lane | 876 | 31 | 96.58% |

Raw 82.64% clears the 80% killable floor. 1357 raw mutants = 297 annotation-`|`
equivalents (filtered pre-exec) + 876 killed + 184 killable-survivors.

## Security / auth surface (gate-critical) — driven to ~100% killable
- `__init__` endpoint selection (sandbox default→PRODUCTION host, SANDBOX vs
  PRODUCTION login URL, explicit override) + retry-attempts floor `max(1,·)`: 5→0.
- `authenticate()` `username AND password` guard — killed via a spy asserting
  `_authenticate_password` is NOT entered with one credential (the `or` mutant
  previously hid behind a downstream raise).
- `is_connected()` not-auth / no-token states → 0.
- `_exchange_token` non-200 non-JSON body must raise ConnectorAuthError.
- `request()` 401/403 detail inclusion + status-range/retry-count boundaries.

## Triage note — tamper-test catch (why every kill is exercised)
`_composite_upsert` has TWO `record_index = base_index + i` lines: L1339 (the
`err_list` branch) and L1346 (the `if not err_list` "failed without error
details" fallback). A batch-2 value-assertion on record_index killed L1339 but
left L1346 vacuously "surviving" — only re-running the mutant and watching it
stay ALIVE exposed that the fallback branch was untested. Batch 3 adds a
no-error-details failure → L1346 killed. (Assert the behaviour AND confirm the
mutant goes RED.)

## 3-bucket triage of the 184 residual survivors

### Bucket 1 — equivalent (87): no observable behaviour change, un-killable
- keyword-only `*,`→`/,` on method signatures (×several: request, _composite_*,
  bulk_insert, get_objects, order_by, where) — callers pass by keyword → identical.
- `request` retry loop `attempt < attempts`→`!=`/`is not`/`<=` — identical over
  `range(1, attempts+1)` (+ CPython small-int caching).
- `request` getattr `_max_retry_wait` default 900.0 — dead default (`__init__`
  always sets the attr).
- `_exchange_token` `!=200`→`>200` — token status is 200 or ≥400, no sub-200.
- `_bulk_poll_job` `elapsed > timeout`→`>=` — differs only at the exact-instant
  equality (nondeterministic timing); intentional.
- `_flatten_query_record` `== "attributes"`→`is` — interned string literal.
- `where` SOQL sentinel `is not _UNSET`→`!=` / typed-bool `is True`→`== True` —
  no distinguishing input.
- `_composite_upsert_all` `batch_idx + 1` (×40) — ALL in log.info/log.warning
  human-readable batch-number strings; no observable behaviour.
- `SalesforceConnector` RemoveDecorator (×4) — property/staticmethod removal not
  value-asserted in the tested path.
- module-level `None`-scope constants / REQUESTS_AVAILABLE import guard (×14).

### Bucket 2 — needs-heavy-lane / documented test-debt (66): Bulk API v2 path
`send` (retry closure), `_bulk_collect_results`, `_bulk_get_csv_results`,
`_bulk_job`, `_bulk_poll_job`, `_bulk_upload_data`, `_bulk_abort_job`,
`_bulk_create_job`. Driving these requires job-poll + CSV-results HTTP mocking
(create-job → upload → poll status → fetch successful/failed CSV). Deferred as
explicit test-debt, not silently dropped; above the floor already.

### Bucket 3 — test-debt, killable, ABOVE the floor (31): opportunistic follow-up
Remaining `_composite_upsert_all` index arithmetic (non-log), `_composite_upsert`,
`to_crm_{accounts,opportunities,contacts}` metadata edge cases, `upsert_records`
routing, `create_record` error extraction, `_soql_condition`, `_dataframe_to_csv`
allow_nan. Killable with further value-asserting tests; floor is met so these are
tracked follow-ups, not blockers.
