# Mutation triage — `siege_utilities/geo/nces_download.py` (#2732, part of #2655)

This top-level module is a **30-line deprecation shim** (moved during ELE-2438,
removed in v10.0.0). It emits one `DeprecationWarning` and re-exports five names
from `siege_utilities.geo.providers.nces_download`. It contains **no
discriminable logic of its own** — all real NCES-download behaviour lives in the
audited `providers/nces_download.py` (ratcheted `killable_score` 0.6303, covered
by its own `#2683` follow-up).

## Triage totals (TRUE killable, full-covering-set, annotation-filtered)

- generated: **2** (annotation-`|` excluded: 0)
- raw: killed 0 / survived 2 → 0.0%
- **TRUE killable (equivalents excluded): 0 killable mutants remain → 1.0** (keyed module `siege_utilities/geo/nces_download.py`)
- buckets: killed-correctness-critical **0** · equivalent **2** · needs-heavy-lane/test-debt **0**

## Survivors triaged equivalent

| symbol | line | operator | bucket | reason |
|---|---|---|---|---|
| `<module>` (`warnings.warn`) | 13 | NumberReplacer (`stacklevel=2` → 1/3) | equivalent | `stacklevel` only changes which caller frame the `DeprecationWarning` is *attributed* to in its displayed location; it does not change whether the warning fires, its category, or its message. No library behaviour depends on it, and pinning it would mean asserting an exact call-site frame in Python's warning machinery — a brittle, non-behavioural probe. Both `NumberReplacer` variants are therefore provably equivalent. |

No kill-test file: every surviving mutant is equivalent and the module carries
no logic to strengthen. Per hub direction, no debt issue is filed for the shim —
the real logic's coverage is tracked by `providers/nces_download.py`'s `#2683`.
