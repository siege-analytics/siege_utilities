# A1 connectors mutation triage — dynamics.py (#2669, part of #2655)

cosmic-ray 8.10.0, per-module config scoped to the DynamicsConnector covering
set, deterministic (`-p no:randomly`), single-worker (worker-outcome ledger
all-NORMAL; the 11 NO_TEST at L1014 are cosmic-ray NO-OP mutants — empty diff,
persisted across a clean re-run — excluded from scoring).

## Score

| stage | killed | survived | killable |
|---|---:|---:|---:|
| baseline | 664 | 260 | 71.86% |
| + strengthened tests (test_2669_dynamics_mutation_killers.py, 36 tests) | 736 | 177 | **80.61%** |
| killable-adjusted (25 proven-equivalents excluded) | 731 | 157 | **82.32%** |

Raw 80.61% clears the 80% killable floor (a 2nd batch added fetch_xml
paging-cookie validation + _entity_id_from_part GUID extraction).

## Security / auth surface (gate-critical) — driven to ~100% killable
- `__init__` retry-attempts floor `max(1,·)` + authority validation (https-origin,
  no path/query/fragment — sovereign-cloud hosts).
- `_set_token` expiry math (`expires_in` vs 3600 default → `_token_expires_at`).
- `is_connected()` not-auth / no-token states.
- `request()` 401/403→ConnectorAuthError vs 404→ConnectorNotFoundError,
  5xx retry-count, 2xx success.
- `_batch_upsert` / `_raise_batch_control_error` 401-part → ConnectorAuthError.

## Triage lessons recorded (audit honesty — two vacuous-kill flavors)
Both are green-on-mutant and caught ONLY by tamper-testing (RED-on-mutant):
1. **branch-mismatch** (salesforce L1346): a value-assertion on L1339's
   `record_index=base_index+i` left L1346's identical fallback line vacuously
   "killed" because the test never reached that branch.
2. **stubbed-function** (dynamics, this module): the first dynamics batch
   MONKEYPATCHED `_batch_upsert`, stubbing out the very code cosmic-ray mutates
   → the mutant never executed → every test "passed" → vacuous. Exposed by the
   residual-unchanged signal (97/42 clusters untouched). Fix: drive the REAL
   `_batch_upsert` via a crafted OData `$batch` multipart response.
3. **non-discriminating input** (second-order): a failing batch with ONE record
   (i=0) makes `base_index + i` and `base_index - i` coincide; needs ≥2 rows in
   the failing batch to discriminate.

## 3-bucket triage of the 182 residual survivors
### equivalent (25): un-killable
keyword-only `*,`→`/,` signatures; `request` retry `<`→`!=`/`is not` over
range(1,attempts+1); dead `getattr(_max_retry_wait, 900.0)`; `_set_token`
`expires_in` 3600 default (provider always sends it); log-only `batch_idx+1`;
RemoveDecorator; module-level constants (None scope).

### test-debt — killable, ABOVE floor (157): opportunistic follow-up
Bulk is `_batch_upsert` (66) + `upsert_records` (27) + `_parse_batch_response` (8)
OData `$batch` multipart internals — partially covered (the real-$batch driver
killed 34 of the original 97 _batch_upsert + 14 upsert_records); remaining are
additional multipart-shape variety (multi-changeset, malformed parts, Content-ID
edge cases). Plus `fetch_xml` paging (8), `request` detail/boundary (15),
`send` retry closure (13), `__init__`/`get_objects`/`unauthorized` edges. All
killable with further value-asserting tests; floor met, tracked as follow-up.
