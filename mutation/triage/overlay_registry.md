# Mutation triage — `siege_utilities/geo/overlay_registry.py` (#2732, part of #2655)

Extensible overlay registry for place-history queries: an abstract
`PlaceHistoryOverlay` contract plus an `OverlayRegistry` that resolves
class-/instance-registered overlays by name.

## Triage totals (TRUE killable, full-covering-set, annotation-filtered)

- generated: **27** (annotation-`|` excluded: 0)
- raw: killed 26 / survived 1 → 96.3%
- **TRUE killable (equivalent excluded): killed 26 / survived 0 → 100.0%** (keyed module `siege_utilities/geo/overlay_registry.py`)
- buckets: killed-correctness-critical **3** · equivalent **1** · needs-heavy-lane/test-debt **0**

## Survivors killed (correctness-relevant)

| function | line | operator | bucket | resolution |
|---|---|---|---|---|
| `PlaceHistoryOverlay.fetch` | 47 | RemoveDecorator (`@abc.abstractmethod`) | killed | Without it a subclass omitting `fetch` instantiates, shipping an overlay with no data-fetch. Killed: `_MissingFetch()` must raise `TypeError`. Tamper-proven RED. |
| `PlaceHistoryOverlay.name` | 43 | RemoveDecorator (`@abc.abstractmethod`) | killed | Without it a subclass omitting `name` instantiates. Killed: `_MissingName()` must raise `TypeError`. Tamper-proven RED. |
| `OverlayRegistry.list_overlays` | 151 | ReplaceBinaryOperator_BitOr_BitXor (`\|` → `^`) | killed | Symmetric difference silently drops any name registered both as a class and as an instance, under-reporting the registry. Killed: a dual-registered `"dup"` must still be listed once. Tamper-proven RED. |

## Survivor triaged equivalent

| function | line | operator | bucket | reason |
|---|---|---|---|---|
| `PlaceHistoryOverlay.name` | 42 | RemoveDecorator (`@property`) | equivalent | Removing `@property` from the abstract declaration changes no behaviour: ABC abstractness is carried by the `@abstractmethod` on line 43 (still enforced), and concrete subclasses declare their own `name` property. No test can discriminate without asserting the decorator object itself (a non-behavioural, mutated-decorator probe), so it is excluded from the killable denominator. |
