# A1 connectors mutation triage — zoho.py (#2669, part of #2655)

cosmic-ray 8.10.0, deterministic (`-p no:randomly`), single-worker (worker-outcome
ledger all-NORMAL; 11 NO_TEST empty-diff no-ops excluded).

## Score
| stage | killed | survived | killable |
|---|---:|---:|---:|
| baseline | 530 | 150 | 77.94% |
| + strengthened tests (test_2669_zoho_mutation_killers.py, 29 tests) | 570 | 99 | **85.20%** |
| killable-adjusted (23 proven-equivalents excluded) | 570 | 76 | **88.24%** |

Raw 85.20% clears the 80% floor on real kills.

## Security/auth (gate-critical) ~100% killable
constructor credential + data-center validation + retry floor; is_connected
state; `_known_api_domain` origin validation (https + known Zoho host, no
port/path/query); request() 404→NotFound / 5xx retry-count / 2xx; upsert auth
propagation.

## 3-bucket triage of the 99 residuals
- **equivalent (23):** keyword-only `*,`→`/,`; request retry `<`→`!=`/`is not`;
  dead getattr `_max_retry_wait`; log-only `batch_idx+1`; RemoveDecorator;
  module constants (None scope).
- **test-debt — killable, above floor (76):** `request` boundary/detail (20),
  `upsert_records` residual non-index edges (20), `_list_records` pagination (19),
  `create/update_record` (11), `_coql_query` (3), `to_crm_{accounts,opportunities}`
  (6), `_exchange_token` (4). Killable with further value-asserting tests;
  floor met, tracked follow-up. (upsert_records aggregation driven for real via
  mocked request() — 58→20 killed.)
