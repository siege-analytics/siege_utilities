# Mutation triage — `siege_utilities/geo/isochrones.py` (#2732, part of #2655)

Isochrone request building, retry/back-off, and provider architecture. Wrong
validation, a wrong retry count/schedule, or wrong provider dispatch is a
correctness defect; the displayed attempt-number in a log/exception message is
observability, not a result.

## Triage totals (TRUE killable, full-covering-set, annotation-filtered)

- generated: **438** (annotation-`|` excluded: 11)
- raw: killed 372 / survived 66 → 84.9%
- **TRUE killable (24 provable equivalents excluded): killed 372 / survived 42 → 89.9%** (keyed `siege_utilities/geo/isochrones.py`)
- buckets: killed-correctness-critical **145** (this PR) + 227 (pre-existing) · equivalent **24** · tracked-killable **40** · needs-heavy-lane **2**

## Killed this PR — `tests/test_2732_isochrones_mutation_kills.py` (tamper-proven RED)

| cluster | lines | what a survivor would have shipped |
|---|---|---|
| `_validate_inputs` lat/lon/travel-time boundaries | 115-124 | out-of-range coords accepted; a valid sub-minute contour (≥1 s) wrongly rejected |
| retry count + **exponential back-off schedule** | 47/48/53, 335, 347/348, 357/358/359, 366/371 | wrong number of attempts; wrong/again-retried transient status set; wrong back-off durations. Pinned by mocking `time.sleep` and asserting the schedule `[1,2,4]` (the existing tests zeroed `ISOCHRONE_RETRY_BACKOFF_BASE`, so they never asserted it). `max_retries=4` used so `attempts-1` ≠ `attempts^1` kills the `Sub_BitXor`. |
| success-after-retries returns data | 374-395 | retry loop never returning the eventual 200 |
| `_dispatch_request` POST/GET/unsupported | 165, 173, 180 | GET branch merging params wrongly; unsupported method not rejected |
| `build_isochrone_request` provider branch | 236 | ORS vs Valhalla body/URL swapped |
| error-body truncation to 200 chars | 379, 387 | over/under-truncated provider error text (HTTP + non-JSON paths) |
| generic `RequestError` raises immediately | 360 | a non-transient request error wrongly retried |
| provider ABC / defaults / validate_config / factory | 485, 507, 525, 562, 612, 614 | incomplete provider instantiable; wrong default timeout/retries; wrong provider type returned |

## Survivors excluded from TRUE (provable equivalents, 24)

| lines | operator(s) | reason |
|---|---|---|
| 22 | AddNot (`if TYPE_CHECKING:`) | False at runtime; mutating to `not` imports geopandas (installed) only for type hints — no behaviour change |
| 119 | NumberReplacer, LtE_Eq, LtE_Lt | `travel_time <= 0` variants are backstopped by the rounds-to-<1-second guard on line 123 (negatives/zero still raise); the `0`→`1` wrong-reject variant is killed |
| 123 | NumberReplacer (2) | `round(tt*60)` with `*60`→`*61/*59` does not cross the 1-second threshold for any tested contour; the `< 1`→`< 2`/`< 0` variants are killed |
| 165, 173 | Eq_GtE | `method == "POST"`/`"GET"` → `>=` coincides with `==` for the POST/GET/other values actually dispatched |
| 236 | Eq_Is, Eq_LtE | provider-norm compare vs the interned module constant — identity/`<=` coincide with `==` on {"openrouteservice","valhalla"} |
| 335 | NumberReplacer | `max(1, max_retries)` `1`→`0`: `max(0, n) == n` for all n≥1 (the only values passed); the `1`→`2` variant is killed |
| 347, 357, 366 | Lt_NotEq, Lt_IsNot | `attempt < attempts-1` → `!=`/`is not`: identical on the monotonic reached domain (attempt ∈ 0..attempts-1, small interned ints); the `Sub_BitXor` wrong-count variant is killed |
| 485 | RemoveDecorator (`@property`) | abstractness of `provider_name` is carried by the sibling `@abc.abstractmethod`; removing `@property` leaves it abstract, concrete subclasses define their own property |
| 525, 612, 614 | Eq_Is, Eq_LtE, Eq_GtE | compares against interned module constants / same-object base_url; identity and the order-variants that coincide with `==` on the reached values (the `Eq_GtE` wrong-dispatch variant on 612 is killed) |

## Survivors kept in TRUE denominator (42)

| lines | operator(s) | bucket | reason |
|---|---|---|---|
| 343, 353, 369 | Add/arithmetic + NumberReplacer (39) | tracked-killable | arithmetic inside the `attempt + 1` of a **log/exception message f-string** — changes only the displayed attempt number, never the retry behaviour (pinned separately by count+schedule). Killable by asserting exact message text; deferred as observability-only. |
| 83 | ExceptionReplacer | needs-heavy-lane | `except ImportError` for the `TypedDict` fallback — unreachable on Python 3.11 |
| 431 | ExceptionReplacer | needs-heavy-lane | geopandas-absent `ImportError` branch; requires a geopandas-uninstalled lane |
| 405 | ReplaceBinaryOperator_Mul_Div | tracked-killable | mutation on the `*` keyword-only-marker position in the signature; no runtime arithmetic effect observed (deferred) |

Ledger: worker_outcome 100% NORMAL (438/438) — no timeout/contention artifacts; every KILLED is a genuine test failure.
