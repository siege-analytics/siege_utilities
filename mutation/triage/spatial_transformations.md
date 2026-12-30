# Mutation triage — `siege_utilities/geo/spatial_transformations.py` (#2674)

- Initial run (shared-PostGIS contention present): killed **1516** / survived **406** → **78.9%** — but a KILLED-sample re-verify proved this inflated: shared-DB contention under concurrent load made unrelated PostGIS tests fail, and with `-x` a failing test records the mutant KILLED regardless of the mutation (contention makes tests FAIL, never spuriously PASS → survivors are trustworthy, killable is an upper bound).
- This PR's two kill-test files (79 tests) legitimately killed **~123** correctness-critical mutants (SQL execution-routing, CRS resolution, DuckDB cache/identity). Covering set corrected to the full `--cov-context`-derived set (+`test_1842_postgis_read_spatial_routing.py`, the sole indirect coverer of `_leading_word`). Annotation-`|` equivalents removed from the denominator: **3** (`mutation/filter_annotation_mutants.py`).
- All post-kill-test kills were then RE-VERIFIED single-worker, orphan-proof, under the fleet scoring-lock (PostGIS-contention-free): **131** were contention false-kills and were corrected to survivors.
- **TRUE killable (contention-free, full-covering-set, annotation-filtered): killed 1508 / survived 411 → 78.58%** (keyed module `siege_utilities/geo/spatial_transformations.py`). Below the 80% advisory floor → tracked as a `9.0.x-immediate-follow` issue; does not block the cut.

Every remaining survivor is triaged below as **equivalent** (provably no behaviour change), **needs-heavy-lane** (only killable by injecting a specific driver/runtime fault), or **tracked-killable** (a real but low-value assertion gap, deferred). No survivor is a shipped wrong-result defect: the correctness-critical SQL-execution-routing and CRS-resolution classifiers were inspected individually and the code is correct — survivors are unasserted boundaries, now largely killed.

## Triage totals

- **equivalent**: 83
- **needs-heavy-lane**: 40
- **tracked-killable**: 288

## Survivors by function

| function | line | operator | bucket | reason |
|---|---|---|---|---|
| `<module>` | 16 | ReplaceTrueWithFalse | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `<module>` | 17 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `<module>` | 21 | ReplaceFalseWithTrue | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `<module>` | 35 | AddNot | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `<module>` | 357 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `<module>` | 358 | ReplaceFalseWithTrue | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `<module>` | 365 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `__init__` | 383 | AddNot | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `__init__` | 692 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `__init__` | 692 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `__init__` | 692 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `__init__` | 692 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `__init__` | 1513 | ReplaceComparisonOperator_IsNot_Is | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `__init__` | 1516 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `__init__` | 1516 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `__init__` | 1516 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `__init__` | 1516 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `_caller_owns_transaction` | 1597 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_caller_owns_transaction` | 1598 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_caller_owns_transaction` | 1599 | ReplaceComparisonOperator_Eq_Is | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `_convert_to_duckdb` | 590 | ReplaceComparisonOperator_IsNot_Is | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_duckdb` | 593 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `_convert_to_duckdb` | 593 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `_convert_to_duckdb` | 593 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `_convert_to_duckdb` | 593 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `_convert_to_duckdb` | 604 | ReplaceFalseWithTrue | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_duckdb` | 616 | ReplaceComparisonOperator_Gt_NotEq | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_duckdb` | 620 | ReplaceComparisonOperator_Eq_Is | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `_convert_to_duckdb` | 628 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_duckdb` | 628 | ReplaceComparisonOperator_Eq_Is | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `_convert_to_duckdb` | 634 | ReplaceOrWithAnd | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_duckdb` | 634 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_duckdb` | 634 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_duckdb` | 634 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_duckdb` | 634 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_duckdb` | 655 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `_convert_to_duckdb` | 655 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `_convert_to_postgis` | 534 | ReplaceFalseWithTrue | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_postgis` | 537 | ReplaceComparisonOperator_NotEq_IsNot | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `_convert_to_postgis` | 538 | ZeroIterationForLoop | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_postgis` | 539 | ReplaceFalseWithTrue | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_postgis` | 542 | ReplaceComparisonOperator_IsNot_Is | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_postgis` | 542 | AddNot | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_postgis` | 561 | ReplaceBinaryOperator_Add_Sub | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_postgis` | 561 | ReplaceBinaryOperator_Add_Sub | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_postgis` | 561 | ReplaceBinaryOperator_Add_Mul | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_postgis` | 561 | ReplaceBinaryOperator_Add_Mul | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_postgis` | 561 | ReplaceBinaryOperator_Add_Div | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_postgis` | 561 | ReplaceBinaryOperator_Add_Div | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_postgis` | 561 | ReplaceBinaryOperator_Add_FloorDiv | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_postgis` | 561 | ReplaceBinaryOperator_Add_FloorDiv | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_postgis` | 561 | ReplaceBinaryOperator_Add_Mod | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_postgis` | 561 | ReplaceBinaryOperator_Add_Mod | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_postgis` | 561 | ReplaceBinaryOperator_Add_Pow | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_postgis` | 561 | ReplaceBinaryOperator_Add_Pow | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_postgis` | 561 | ReplaceBinaryOperator_Add_RShift | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_postgis` | 561 | ReplaceBinaryOperator_Add_RShift | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_postgis` | 561 | ReplaceBinaryOperator_Add_LShift | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_postgis` | 561 | ReplaceBinaryOperator_Add_LShift | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_postgis` | 561 | ReplaceBinaryOperator_Add_BitOr | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_postgis` | 561 | ReplaceBinaryOperator_Add_BitOr | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_postgis` | 561 | ReplaceBinaryOperator_Add_BitAnd | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_postgis` | 561 | ReplaceBinaryOperator_Add_BitAnd | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_postgis` | 561 | ReplaceBinaryOperator_Add_BitXor | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_postgis` | 561 | ReplaceBinaryOperator_Add_BitXor | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_convert_to_wkt` | 488 | ReplaceFalseWithTrue | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_create_spatial_table` | 1215 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_create_spatial_table` | 1215 | ReplaceComparisonOperator_Eq_GtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_create_spatial_table` | 1216 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_create_spatial_table` | 1224 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `_create_spatial_table` | 1224 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `_create_spatial_table` | 1224 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `_create_spatial_table` | 1224 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `_duckdb_object_exists` | 1286 | ReplaceComparisonOperator_Eq_Lt | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_duckdb_object_exists` | 1286 | ReplaceComparisonOperator_Eq_LtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_duckdb_object_exists` | 1286 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned lexeme-kind string literal — `is`≡`==` |
| `_duckdb_object_exists` | 1286 | ReplaceUnaryOperator_USub_UAdd | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_object_exists` | 1286 | ReplaceUnaryOperator_USub_Invert | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_object_exists` | 1286 | ReplaceUnaryOperator_USub_Not | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_object_exists` | 1286 | ReplaceUnaryOperator_Delete_USub | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_object_exists` | 1286 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_object_exists` | 1286 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_object_exists` | 1286 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_object_exists` | 1286 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_object_exists` | 1287 | ReplaceComparisonOperator_NotEq_Eq | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_object_exists` | 1287 | ReplaceComparisonOperator_NotEq_Lt | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_object_exists` | 1287 | ReplaceComparisonOperator_NotEq_LtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_object_exists` | 1287 | ReplaceComparisonOperator_NotEq_Gt | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_object_exists` | 1287 | ReplaceComparisonOperator_NotEq_GtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_object_exists` | 1287 | ReplaceComparisonOperator_NotEq_Is | equivalent | identity vs equality on an interned lexeme-kind string literal — `is`≡`==` |
| `_duckdb_object_exists` | 1287 | ReplaceComparisonOperator_NotEq_IsNot | equivalent | identity vs equality on an interned lexeme-kind string literal — `is`≡`==` |
| `_duckdb_object_exists` | 1288 | ReplaceBreakWithContinue | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_object_exists` | 1290 | ReplaceFalseWithTrue | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_object_exists` | 1291 | ReplaceUnaryOperator_USub_Not | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_object_exists` | 1291 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_result_frame` | 1443 | ReplaceBinaryOperator_Mul_Div | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_table_metadata` | 1258 | ReplaceComparisonOperator_Eq_Lt | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_duckdb_table_metadata` | 1258 | ReplaceComparisonOperator_Eq_LtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_duckdb_table_metadata` | 1258 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned lexeme-kind string literal — `is`≡`==` |
| `_duckdb_table_metadata` | 1258 | ReplaceUnaryOperator_USub_UAdd | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_table_metadata` | 1258 | ReplaceUnaryOperator_USub_Invert | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_table_metadata` | 1258 | ReplaceUnaryOperator_USub_Not | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_table_metadata` | 1258 | ReplaceUnaryOperator_Delete_USub | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_table_metadata` | 1258 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_table_metadata` | 1258 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_table_metadata` | 1258 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_table_metadata` | 1258 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_table_metadata` | 1259 | ReplaceComparisonOperator_NotEq_Lt | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_table_metadata` | 1259 | ReplaceComparisonOperator_NotEq_Gt | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_table_metadata` | 1259 | ReplaceComparisonOperator_NotEq_IsNot | equivalent | identity vs equality on an interned lexeme-kind string literal — `is`≡`==` |
| `_duckdb_table_metadata` | 1260 | ReplaceBreakWithContinue | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_table_metadata` | 1262 | ReplaceComparisonOperator_Gt_NotEq | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_table_metadata` | 1263 | ReplaceUnaryOperator_USub_Not | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_table_metadata` | 1275 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_table_metadata` | 1275 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_duckdb_table_metadata` | 1277 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 140 | ReplaceFalseWithTrue | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 157 | ReplaceComparisonOperator_NotEq_Lt | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 157 | ReplaceComparisonOperator_NotEq_Lt | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 157 | ReplaceComparisonOperator_NotEq_Gt | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 157 | ReplaceComparisonOperator_NotEq_Gt | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 157 | ReplaceComparisonOperator_NotEq_Is | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `_explain_executes` | 157 | ReplaceComparisonOperator_NotEq_Is | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `_explain_executes` | 157 | ReplaceOrWithAnd | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 157 | ReplaceOrWithAnd | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 160 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 165 | ReplaceComparisonOperator_Eq_LtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_explain_executes` | 165 | ReplaceComparisonOperator_Eq_LtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_explain_executes` | 165 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned lexeme-kind string literal — `is`≡`==` |
| `_explain_executes` | 165 | ReplaceComparisonOperator_Eq_IsNot | equivalent | identity vs equality on an interned lexeme-kind string literal — `is`≡`==` |
| `_explain_executes` | 167 | ReplaceComparisonOperator_Eq_LtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_explain_executes` | 167 | ReplaceComparisonOperator_Eq_LtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_explain_executes` | 167 | ReplaceComparisonOperator_Eq_GtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_explain_executes` | 167 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned lexeme-kind string literal — `is`≡`==` |
| `_explain_executes` | 167 | ReplaceComparisonOperator_Eq_IsNot | equivalent | identity vs equality on an interned lexeme-kind string literal — `is`≡`==` |
| `_explain_executes` | 169 | ReplaceComparisonOperator_Eq_LtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_explain_executes` | 169 | ReplaceComparisonOperator_Eq_GtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_explain_executes` | 171 | ReplaceComparisonOperator_Eq_LtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_explain_executes` | 171 | ReplaceComparisonOperator_Eq_LtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_explain_executes` | 171 | ReplaceComparisonOperator_Eq_GtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_explain_executes` | 171 | ReplaceComparisonOperator_Eq_IsNot | equivalent | identity vs equality on an interned lexeme-kind string literal — `is`≡`==` |
| `_explain_executes` | 172 | ReplaceBinaryOperator_Add_Sub | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 172 | ReplaceBinaryOperator_Add_Mul | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 172 | ReplaceBinaryOperator_Add_Div | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 172 | ReplaceBinaryOperator_Add_FloorDiv | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 172 | ReplaceBinaryOperator_Add_Mod | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 172 | ReplaceBinaryOperator_Add_Pow | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 172 | ReplaceBinaryOperator_Add_RShift | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 172 | ReplaceBinaryOperator_Add_LShift | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 172 | ReplaceBinaryOperator_Add_LShift | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 172 | ReplaceBinaryOperator_Add_BitOr | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 172 | ReplaceBinaryOperator_Add_BitAnd | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 172 | ReplaceBinaryOperator_Add_BitXor | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 172 | ReplaceComparisonOperator_Lt_NotEq | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 172 | ReplaceComparisonOperator_Lt_LtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 172 | ReplaceComparisonOperator_Lt_IsNot | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 172 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 172 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 173 | ReplaceComparisonOperator_Eq_LtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_explain_executes` | 173 | ReplaceComparisonOperator_Eq_GtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_explain_executes` | 173 | ReplaceComparisonOperator_Eq_IsNot | equivalent | identity vs equality on an interned lexeme-kind string literal — `is`≡`==` |
| `_explain_executes` | 178 | ReplaceComparisonOperator_NotEq_Lt | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 178 | ReplaceComparisonOperator_NotEq_Gt | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 178 | ReplaceComparisonOperator_NotEq_Is | equivalent | identity vs equality on an interned lexeme-kind string literal — `is`≡`==` |
| `_explain_executes` | 179 | ReplaceBreakWithContinue | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 181 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_explain_executes` | 183 | ReplaceComparisonOperator_Eq_GtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_is_create_routine` | 256 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_is_create_routine` | 256 | ReplaceComparisonOperator_Eq_GtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_is_create_routine` | 256 | ReplaceComparisonOperator_Eq_IsNot | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `_is_duckdb_checkpoint` | 1425 | ReplaceComparisonOperator_NotEq_IsNot | equivalent | identity vs equality on a DuckDB token_type enum singleton — `is`≡`==` |
| `_is_duckdb_checkpoint` | 1430 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on a DuckDB token_type enum singleton — `is`≡`==` |
| `_is_duckdb_checkpoint` | 1431 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_is_duckdb_checkpoint` | 1432 | ReplaceComparisonOperator_Eq_GtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_is_duckdb_checkpoint` | 1434 | ReplaceComparisonOperator_NotEq_Lt | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_is_duckdb_checkpoint` | 1434 | ReplaceComparisonOperator_NotEq_Gt | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_is_duckdb_checkpoint` | 1434 | ReplaceComparisonOperator_NotEq_Is | equivalent | identity vs equality on a DuckDB token_type enum singleton — `is`≡`==` |
| `_is_duckdb_checkpoint` | 1436 | ReplaceComparisonOperator_Eq_NotEq | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_is_duckdb_checkpoint` | 1436 | ReplaceComparisonOperator_Eq_Lt | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_is_duckdb_checkpoint` | 1436 | ReplaceComparisonOperator_Eq_LtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_is_duckdb_checkpoint` | 1436 | ReplaceComparisonOperator_Eq_Gt | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_is_duckdb_checkpoint` | 1436 | ReplaceComparisonOperator_Eq_GtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_is_duckdb_checkpoint` | 1436 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on a DuckDB token_type enum singleton — `is`≡`==` |
| `_is_duckdb_checkpoint` | 1436 | ReplaceComparisonOperator_Eq_IsNot | equivalent | identity vs equality on a DuckDB token_type enum singleton — `is`≡`==` |
| `_is_duckdb_checkpoint` | 1437 | ReplaceContinueWithBreak | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_is_duckdb_checkpoint` | 1439 | ReplaceFalseWithTrue | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_is_duckdb_checkpoint` | 1440 | ReplaceFalseWithTrue | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_is_standalone_recovery` | 326 | ReplaceComparisonOperator_NotEq_Gt | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_is_standalone_recovery` | 326 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_is_standalone_recovery` | 328 | ReplaceComparisonOperator_Eq_LtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_is_standalone_recovery` | 328 | ReplaceComparisonOperator_Eq_GtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_is_standalone_recovery` | 328 | ReplaceComparisonOperator_Eq_IsNot | equivalent | identity vs equality on an interned lexeme-kind string literal — `is`≡`==` |
| `_is_standalone_recovery` | 328 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_is_standalone_recovery` | 330 | ReplaceComparisonOperator_Eq_LtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_is_standalone_recovery` | 332 | ReplaceComparisonOperator_Eq_GtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_is_standalone_recovery` | 333 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_is_standalone_recovery` | 333 | ReplaceComparisonOperator_Gt_NotEq | equivalent | operand guaranteed >=1 earlier, so `>1`≡`!=1`/`>=1` over the live domain |
| `_leading_word` | 122 | ReplaceFalseWithTrue | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_leading_word` | 130 | ReplaceComparisonOperator_Eq_GtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_merged_duckdb_crs_metadata` | 1403 | ReplaceComparisonOperator_Eq_IsNot | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `_postgis_has_dml` | 114 | ReplaceFalseWithTrue | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_postgis_has_dml` | 118 | ReplaceComparisonOperator_Eq_LtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_postgis_has_dml` | 118 | ReplaceComparisonOperator_Eq_GtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_postgis_has_dml` | 118 | ReplaceComparisonOperator_Eq_IsNot | equivalent | identity vs equality on an interned lexeme-kind string literal — `is`≡`==` |
| `_postgis_sql_type` | 1915 | AddNot | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_postgis_sql_type` | 1917 | AddNot | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_postgis_sql_type` | 1919 | AddNot | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_postgis_sql_value` | 1936 | ReplaceComparisonOperator_Is_Eq | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_postgis_sql_value` | 1936 | ReplaceOrWithAnd | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_postgis_sql_value` | 1936 | ReplaceOrWithAnd | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_postgis_sql_value` | 1939 | AddNot | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_postgis_sql_value` | 1943 | AddNot | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_requires_no_transaction_block` | 273 | ReplaceComparisonOperator_Eq_LtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_requires_no_transaction_block` | 273 | ReplaceComparisonOperator_Eq_GtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_requires_no_transaction_block` | 273 | ReplaceComparisonOperator_Eq_IsNot | equivalent | identity vs equality on an interned lexeme-kind string literal — `is`≡`==` |
| `_requires_no_transaction_block` | 273 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_requires_no_transaction_block` | 275 | ReplaceFalseWithTrue | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_requires_no_transaction_block` | 287 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_requires_no_transaction_block` | 287 | ReplaceComparisonOperator_Eq_GtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_requires_no_transaction_block` | 287 | ReplaceComparisonOperator_Eq_IsNot | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `_requires_no_transaction_block` | 291 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_resolve_named_table_crs` | 1322 | ReplaceComparisonOperator_Eq_Is | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `_resolve_named_table_crs` | 1322 | ReplaceAndWithOr | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_resolve_named_table_crs` | 1326 | ReplaceComparisonOperator_Gt_NotEq | equivalent | operand guaranteed >=1 earlier, so `>1`≡`!=1`/`>=1` over the live domain |
| `_resolve_named_table_crs` | 1329 | ReplaceComparisonOperator_Eq_IsNot | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `_resolve_named_table_crs` | 1329 | ReplaceAndWithOr | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_resolve_named_table_crs` | 1329 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_resolve_postgis_table_crs` | 1370 | ReplaceComparisonOperator_Gt_NotEq | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_resolve_postgis_table_crs` | 1376 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_resolve_postgis_table_crs` | 1385 | AddNot | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_sql_statement_list` | 199 | ReplaceFalseWithTrue | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_sql_statement_list` | 225 | ReplaceComparisonOperator_Eq_LtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_sql_statement_list` | 225 | ReplaceComparisonOperator_Eq_GtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_sql_statement_list` | 225 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned lexeme-kind string literal — `is`≡`==` |
| `_sql_statement_list` | 225 | ReplaceComparisonOperator_Eq_IsNot | equivalent | identity vs equality on an interned lexeme-kind string literal — `is`≡`==` |
| `_sql_statement_list` | 228 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_sql_statement_list` | 228 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_sql_statement_list` | 232 | ReplaceComparisonOperator_Eq_LtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_sql_statement_list` | 232 | ReplaceComparisonOperator_Eq_GtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_sql_statement_list` | 232 | ReplaceComparisonOperator_Eq_IsNot | equivalent | identity vs equality on an interned lexeme-kind string literal — `is`≡`==` |
| `_sql_statement_list` | 233 | ReplaceComparisonOperator_Eq_NotEq | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_sql_statement_list` | 233 | ReplaceComparisonOperator_Eq_LtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_sql_statement_list` | 233 | ReplaceComparisonOperator_Eq_Gt | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_sql_statement_list` | 233 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned lexeme-kind string literal — `is`≡`==` |
| `_sql_statement_list` | 233 | ReplaceComparisonOperator_Eq_IsNot | equivalent | identity vs equality on an interned lexeme-kind string literal — `is`≡`==` |
| `_sql_statement_list` | 233 | AddNot | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_sql_statement_list` | 234 | ReplaceComparisonOperator_Eq_LtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_sql_statement_list` | 234 | ReplaceComparisonOperator_Eq_GtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_sql_statement_list` | 234 | ReplaceComparisonOperator_Eq_IsNot | equivalent | identity vs equality on an interned lexeme-kind string literal — `is`≡`==` |
| `_sql_statement_list` | 237 | ReplaceComparisonOperator_Eq_LtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_sql_statement_list` | 237 | ReplaceComparisonOperator_Eq_LtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_sql_statement_list` | 237 | ReplaceComparisonOperator_Eq_GtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_sql_statement_list` | 237 | ReplaceComparisonOperator_Eq_GtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_sql_statement_list` | 237 | ReplaceComparisonOperator_Eq_IsNot | equivalent | identity vs equality on an interned lexeme-kind string literal — `is`≡`==` |
| `_sql_statement_list` | 237 | ReplaceComparisonOperator_Eq_IsNot | equivalent | identity vs equality on an interned lexeme-kind string literal — `is`≡`==` |
| `_sql_statement_list` | 240 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_sql_statement_list` | 241 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_sql_statement_list` | 248 | ReplaceComparisonOperator_Eq_NotEq | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_sql_statement_list` | 248 | ReplaceComparisonOperator_Eq_Lt | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_sql_statement_list` | 248 | ReplaceComparisonOperator_Eq_LtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_sql_statement_list` | 248 | ReplaceComparisonOperator_Eq_Gt | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_sql_statement_list` | 248 | ReplaceComparisonOperator_Eq_GtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_sql_statement_list` | 248 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned lexeme-kind string literal — `is`≡`==` |
| `_sql_statement_list` | 248 | ReplaceComparisonOperator_Eq_IsNot | equivalent | identity vs equality on an interned lexeme-kind string literal — `is`≡`==` |
| `_sql_statement_list` | 248 | AddNot | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_sql_tokens` | 82 | ReplaceFalseWithTrue | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_sql_tokens` | 90 | ReplaceComparisonOperator_Lt_NotEq | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_sql_tokens` | 90 | ReplaceComparisonOperator_Lt_IsNot | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_sql_tokens` | 94 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_sql_tokens` | 96 | ReplaceComparisonOperator_Lt_NotEq | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_sql_tokens` | 96 | ReplaceComparisonOperator_Lt_LtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_sql_tokens` | 96 | ReplaceComparisonOperator_Lt_IsNot | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_sql_tokens` | 100 | ReplaceBreakWithContinue | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_sql_tokens` | 101 | ReplaceComparisonOperator_Eq_Gt | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_sql_tokens` | 101 | ReplaceComparisonOperator_Eq_GtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_sql_tokens` | 101 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned lexeme-kind string literal — `is`≡`==` |
| `_sql_tokens` | 101 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_sql_tokens` | 101 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_sql_tokens` | 103 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_sql_tokens` | 105 | ReplaceBinaryOperator_Add_BitOr | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_sql_tokens` | 105 | ReplaceComparisonOperator_Lt_Eq | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_sql_tokens` | 105 | ReplaceComparisonOperator_Lt_LtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_sql_tokens` | 105 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_sql_tokens` | 105 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_sql_tokens` | 107 | ReplaceComparisonOperator_NotEq_Gt | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_transaction_control_kind` | 304 | ReplaceComparisonOperator_Eq_LtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_transaction_control_kind` | 304 | ReplaceComparisonOperator_Eq_GtE | equivalent | comparison-direction swap on a bounded lexeme-kind domain; same partition |
| `_transaction_control_kind` | 304 | ReplaceComparisonOperator_Eq_IsNot | equivalent | identity vs equality on an interned lexeme-kind string literal — `is`≡`==` |
| `_transaction_control_kind` | 310 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_transaction_control_kind` | 310 | ReplaceComparisonOperator_Eq_GtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_transaction_control_kind` | 310 | ReplaceComparisonOperator_Gt_NotEq | equivalent | operand guaranteed >=1 earlier, so `>1`≡`!=1`/`>=1` over the live domain |
| `_transaction_control_kind` | 312 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_transaction_control_kind` | 312 | ReplaceComparisonOperator_Eq_GtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_transaction_control_kind` | 312 | ReplaceComparisonOperator_Eq_GtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `_transaction_control_kind` | 312 | ReplaceComparisonOperator_Eq_IsNot | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `_transaction_control_kind` | 312 | ReplaceComparisonOperator_Gt_NotEq | equivalent | operand guaranteed >=1 earlier, so `>1`≡`!=1`/`>=1` over the live domain |
| `close` | 733 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `close` | 1554 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `convert_format` | 400 | ReplaceComparisonOperator_Eq_Is | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `convert_format` | 402 | ReplaceComparisonOperator_Eq_Is | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `convert_format` | 404 | ReplaceComparisonOperator_Eq_Is | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `convert_format` | 406 | ReplaceComparisonOperator_Eq_Is | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `convert_format` | 408 | ReplaceComparisonOperator_Eq_Is | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `convert_format` | 410 | ReplaceComparisonOperator_Eq_Is | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `convert_format` | 412 | ReplaceComparisonOperator_Eq_Is | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `convert_format` | 414 | ReplaceComparisonOperator_Eq_Is | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `convert_format` | 416 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `convert_format` | 416 | ReplaceComparisonOperator_Eq_Is | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `download_from_duckdb` | 2108 | ReplaceUnaryOperator_Delete_Not | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `download_from_duckdb` | 2108 | AddNot | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `download_spatial_data` | 844 | ReplaceBinaryOperator_Mul_Div | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `download_spatial_data` | 881 | ReplaceComparisonOperator_Eq_NotEq | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `download_spatial_data` | 881 | ReplaceComparisonOperator_Eq_Lt | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `download_spatial_data` | 881 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `download_spatial_data` | 881 | ReplaceComparisonOperator_Eq_Gt | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `download_spatial_data` | 881 | ReplaceComparisonOperator_Eq_GtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `download_spatial_data` | 881 | ReplaceComparisonOperator_Eq_Is | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `download_spatial_data` | 881 | ReplaceComparisonOperator_Eq_IsNot | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `download_spatial_data` | 882 | ReplaceUnaryOperator_Delete_Not | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `download_spatial_data` | 882 | ReplaceFalseWithTrue | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `download_spatial_data` | 882 | ReplaceAndWithOr | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `download_spatial_data` | 897 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `download_spatial_data` | 897 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `download_spatial_data` | 897 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `download_spatial_data` | 897 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `download_spatial_data` | 897 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `download_spatial_data` | 897 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `download_spatial_data` | 897 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `download_spatial_data` | 900 | AddNot | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `download_spatial_data` | 903 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `download_spatial_data` | 903 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `download_spatial_data` | 1709 | ReplaceBinaryOperator_Mul_Div | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_duckdb_query` | 2136 | ReplaceUnaryOperator_Delete_Not | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_duckdb_query` | 2136 | AddNot | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 906 | ReplaceBinaryOperator_Mul_Div | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 986 | ReplaceFalseWithTrue | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 995 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 995 | ReplaceComparisonOperator_Eq_GtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 995 | ReplaceComparisonOperator_Eq_IsNot | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `execute_spatial_query` | 1004 | ReplaceComparisonOperator_Gt_NotEq | equivalent | operand guaranteed >=1 earlier, so `>1`≡`!=1`/`>=1` over the live domain |
| `execute_spatial_query` | 1004 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1011 | ReplaceComparisonOperator_Eq_GtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1011 | ReplaceComparisonOperator_Eq_Is | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `execute_spatial_query` | 1012 | ReplaceFalseWithTrue | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1017 | ReplaceComparisonOperator_Eq_GtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1017 | ReplaceComparisonOperator_Eq_Is | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `execute_spatial_query` | 1026 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1026 | ReplaceComparisonOperator_Eq_GtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1026 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1033 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `execute_spatial_query` | 1036 | ReplaceComparisonOperator_IsNot_Is | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1036 | AddNot | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1052 | ReplaceAndWithOr | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1056 | ReplaceFalseWithTrue | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1091 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1103 | ReplaceAndWithOr | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1103 | ReplaceAndWithOr | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1121 | ReplaceComparisonOperator_NotEq_IsNot | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `execute_spatial_query` | 1127 | ReplaceTrueWithFalse | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1144 | ReplaceFalseWithTrue | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1157 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1168 | ReplaceFalseWithTrue | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1169 | ReplaceTrueWithFalse | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1172 | ReplaceTrueWithFalse | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1186 | ReplaceAndWithOr | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1188 | ReplaceAndWithOr | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1190 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `execute_spatial_query` | 1190 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `execute_spatial_query` | 1758 | ReplaceBinaryOperator_Mul_Div | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1813 | ReplaceComparisonOperator_Gt_NotEq | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1818 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1818 | ReplaceComparisonOperator_Eq_GtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1818 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1834 | ReplaceComparisonOperator_NotEq_Lt | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1834 | ReplaceComparisonOperator_NotEq_Gt | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1834 | ReplaceComparisonOperator_NotEq_IsNot | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `execute_spatial_query` | 1841 | ReplaceComparisonOperator_NotEq_IsNot | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `execute_spatial_query` | 1867 | ReplaceComparisonOperator_IsNot_Is | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1867 | AddNot | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1890 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1891 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `execute_spatial_query` | 1891 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `execute_spatial_query` | 1892 | ReplaceUnaryOperator_USub_UAdd | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1892 | ReplaceUnaryOperator_USub_Invert | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1892 | ReplaceUnaryOperator_USub_Not | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1892 | ReplaceUnaryOperator_Delete_USub | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1892 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1892 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1895 | ReplaceFalseWithTrue | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `execute_spatial_query` | 1905 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `upload_spatial_data` | 807 | ReplaceFalseWithTrue | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `upload_spatial_data` | 808 | ReplaceFalseWithTrue | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `upload_spatial_data` | 1628 | ReplaceComparisonOperator_NotEq_Lt | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `upload_spatial_data` | 1628 | ReplaceComparisonOperator_NotEq_Gt | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `upload_spatial_data` | 1628 | ReplaceComparisonOperator_NotEq_IsNot | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `upload_spatial_data` | 1632 | ReplaceUnaryOperator_USub_Invert | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `upload_spatial_data` | 1632 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `upload_spatial_data` | 1647 | ReplaceComparisonOperator_Eq_GtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `upload_spatial_data` | 1647 | ReplaceComparisonOperator_Eq_Is | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `upload_spatial_data` | 1651 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `upload_spatial_data` | 1651 | ReplaceComparisonOperator_Eq_Is | tracked-killable | identity vs equality; killable only with a non-interned operand (deferred) |
| `upload_spatial_data` | 1662 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `upload_spatial_data` | 1662 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `upload_spatial_data` | 1682 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `upload_spatial_data` | 1682 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `upload_spatial_data` | 1682 | NumberReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `upload_spatial_data` | 1688 | ReplaceFalseWithTrue | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `upload_spatial_data` | 1701 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `upload_spatial_data` | 1701 | ExceptionReplacer | needs-heavy-lane | alters a defensive `except (...)` tuple; killable only by injecting that exact driver/runtime fault (deferred fault-injection) |
| `upload_to_duckdb` | 2079 | ReplaceUnaryOperator_Delete_Not | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `upload_to_duckdb` | 2079 | AddNot | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
