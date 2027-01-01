# Mutation triage — `siege_utilities/geo/_parquet_engine.py` (#2732, part of #2655)

Centralised optional-parquet-engine policy (#2006): cache paths treat a missing
engine as a miss (warn, return `None`); store paths raise a named
`ParquetEngineMissing`. A wrong decision here either silently drops persisted
data or fails a capable install.

## Triage totals (TRUE killable, full-covering-set, annotation-filtered)

- generated: **13** (annotation-`|` excluded: 0)
- **TRUE killable: killed 13 / survived 0 → 100.0%** (keyed module `siege_utilities/geo/_parquet_engine.py`)
- buckets: killed-correctness-critical **1** · equivalent **0** · needs-heavy-lane/test-debt **0**

## Survivor killed (correctness-critical)

| function | line | operator | bucket | resolution |
|---|---|---|---|---|
| `parquet_engine_available` | 74 | ReplaceTrueWithFalse (`return True` in the fastparquet-only branch) | killed-correctness-critical | The `[geo]`+fastparquet install is a documented supported config; the existing #2006 guards only exercised both-present / both-absent, so the fastparquet-only `return True` was never reached. On a fastparquet-only system the mutant makes availability wrongly report `False` (cache writes skipped, `ensure_parquet_engine` raises on a capable install). Killed by `test_2732_parquet_engine_mutation_kills.py`, which blocks `pyarrow` from import while a stand-in `fastparquet` is importable. Tamper-proven RED. |
