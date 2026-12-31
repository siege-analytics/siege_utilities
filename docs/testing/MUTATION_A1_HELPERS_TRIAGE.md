# A1 connectors mutation triage — helper modules (#2669, part of #2655)

Modules: `_adapters, _contracts, _dedup, _http, _models, _protocol, _query_utils,
_retry` (+ `__init__`). cosmic-ray 8.10.0, deterministic (`-p no:randomly`),
single-worker (worker ledger all-NORMAL, 0 NO_TEST).

## Score — ALREADY AT FLOOR, no new tests required
| killed | survived | killable |
|---:|---:|---:|
| 777 | 0 | **100.00%** |

Raw killable 100% — zero survivors across 777 killable mutants (964 raw, 187
annotation-`|` equivalents filtered at init).

## Why 100% with no new tests
These helpers are the SHARED redaction / HTTP / retry / dedup / contract
machinery that every CRM connector routes through. They are exhaustively
exercised by the cross-cutting #1846 / #1920 / #1431 redaction + credential +
boundary test cluster (test_1846_*, test_1920_*, test_crm_*,
test_2267_connector_error_redaction_funnel, test_connector_record_sanitizer,
etc.) that already ships. The gate-critical security surface — value redaction,
secret scrubbing, credential-in-error funnel, retry/backoff caps — is at
killable-100%; every mutation of it is caught. No strengthening needed; the
existing suite is substance-complete here.

## Ratchet note
The helpers floor is recorded under the GROUP label
`siege_utilities/connectors (helpers group)` in `lint_baselines/mutation_scores.json`
(not per-module) because a 100%-killable group has zero survivors, so the ratchet
has no `survivors[0].module_path` to key per-file. The scheduled off-PR ratchet
MUST re-run the helpers group via `mutation/configs/connectors-helpers.toml` and
report with that same `--label "siege_utilities/connectors (helpers group)"` so
the score maps to this floor row.
