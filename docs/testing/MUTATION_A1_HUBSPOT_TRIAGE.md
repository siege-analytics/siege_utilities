# A1 connectors mutation triage — hubspot.py (#2669, part of #2655)

cosmic-ray 8.10.0, deterministic (`-p no:randomly`), single-worker (worker ledger
all-NORMAL, 0 NO_TEST).

## Score
| stage | killed | survived | killable |
|---|---:|---:|---:|
| baseline | 472 | 161 | 74.57% |
| + strengthened tests (test_2669_hubspot_mutation_killers.py, 18 tests) | 504 | 116 | **81.29%** |
| killable-adjusted (20 proven-equivalents excluded) | 504 | 96 | **84.00%** |

Raw 81.29% clears the 80% floor on real kills.

## Security/auth (gate-critical) ~100% killable
constructor token-or-client-credentials requirement + retry floor; is_connected
state; `_validate_token` resets authenticated on failure; request() 401/403→Auth,
404→NotFound, 5xx retry-count, 204→{}, 2xx; upsert auth propagation.

## upsert_records Batch-API aggregation + #1438 context resolution
Driven for real via mocked request(): success tally, `new`→created vs updated
routing, and the #1438 error→real-row mapping — an error's `context.ids` resolve
to the failing record's GLOBAL index via `index_by_id[match_val] = batch_idx *
BATCH_SIZE + i`, NOT the batch's first row. All three (index_by_id offset,
except-path record_index, new-routing) tamper-verified RED-on-mutant.

## 3-bucket triage of the 116 residuals
- **equivalent (20):** keyword-only `*,`→`/,`; retry `<`→`!=`/`is not`; dead
  getattr `_max_retry_wait`; log-only `batch_idx+1`; RemoveDecorator; module
  constants (None scope).
- **test-debt — killable, above floor (96):** `upsert_records` residual non-index
  edges (27), `request` boundary/detail (17), `_exchange_token` parse (15),
  `_list_objects`/`_search_objects` pagination (24), `to_crm_*` (11),
  `_hubspot_record_id`/`_blank_to_none` (6). Killable follow-ups; floor met.
