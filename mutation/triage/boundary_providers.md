# Mutation triage — `siege_utilities/geo/boundary_providers.py` (#2731)

Top-level `geo/boundary_providers.py` is a **deprecation shim** (ELE-2438): it
re-exports the provider API from `geo/providers/boundary_providers.py` (audited
separately, keyed `siege_utilities/geo/providers/boundary_providers.py` @0.7939,
#2683 child) and emits a `DeprecationWarning` on import. No prior test imported
the shim, so its only two mutants — both `NumberReplacer` on `stacklevel=2` —
survived.

- Covering set: a new dedicated kill-test, `tests/test_2731_boundary_providers_shim.py`,
  forces a fresh import (clearing `sys.modules`) to re-fire the module-level
  warning and asserts: the warning fires exactly once, is a `DeprecationWarning`,
  names both the old and new import paths and the `v10.0.0` removal, re-exports
  each public name as the *same object* as the canonical module, and `__all__`
  lists exactly the public exports.
- Annotation-`|` equivalents removed: 0.

## Triage totals

- **killed (correctness)**: 1
- **equivalent-with-reason**: 1
- **tracked-killable / needs-heavy-lane**: 0

## Survivors by function

| function | line | operator | bucket | reason |
|---|---|---|---|---|
| `<module>` | 14 | NumberReplacer (`stacklevel=2`→`1`) | killed | a warning attributed to the shim's own `warnings.warn` line instead of the importer; killed by `test_warning_points_outside_the_shim_module` (tamper-proven RED). |
| `<module>` | 14 | NumberReplacer (`stacklevel=2`→`3`) | equivalent-with-reason | over-attributes the warning one frame higher (into importlib internals). Does not change whether the warning fires, its message, category, or the re-exported objects — the shim's contract. A robust kill would require asserting the exact CPython import-machinery frame, which is implementation-fragile; classified equivalent and removed from the killable denominator. |

**TRUE killable (full-covering-set, annotation-filtered, documented-equivalents removed): killed 1 / survived 0 → 100.0%** (keyed `siege_utilities/geo/boundary_providers.py`). No shipped wrong-result defect.
