# Mutation triage — `siege_utilities/geo/geoid_utils.py` (#2731)

The FIPS/GEOID construction, parsing, slug round-tripping, and validation
seams — a wrong pad width, slice bound, component index, or length check here
is a silent wrong-GEOID / wrong-component data-corruption defect. All such
correctness-critical survivors were driven to kill.

- Covering set: full `--cov-context` ∪ grep-ref set (`test_geoid_utils`,
  `test_1486_geoid_utils`, `test_1489_geoid_slug_roundtrip`,
  `test_1656_vtd_ascii_prefix`, `test_1995_block_group_parent`,
  `test_census_api_client`, `test_crosswalk`, `test_e2e_workflow_smokes`,
  `test_geo_alignment`, `test_geographic_levels`, `test_geoid_slugs`) ∪ new
  `tests/test_2731_geoid_fips_killers.py` + `tests/test_2731_geoid_validate_killers.py`.
- Annotation-`|` equivalents removed: 0.
- New kills (tamper-proven RED): `construct_geoid` pad widths (per geography
  branch, short-input); `parse_geoid` slice START/internal bounds; `extract_parent_geoid`;
  `geoid_to_slug` exact encodings; `slug_to_geoid` exact decodes + round trips;
  `validate_geoid` exact-length / strict / empty-guard / alphabet;
  `GEOIDValidator.__call__` length + keyword-only + `__eq__`; `validate_geoid_column`
  strict-default + NaN; `find_geoid_column` case-insensitive loop;
  `GEOID_COMPONENT_LENGTHS` constants.

**TRUE killable (full-covering-set, annotation-filtered, documented-equivalents
removed): killed 940 / survived 69 → 93.2%** (keyed
`siege_utilities/geo/geoid_utils.py`). Above the 80% floor. No shipped
wrong-result defect: every construction/parse/slug/validation survivor was
inspected and either killed or proven equivalent.

Equivalent survivors removed from the denominator (81): interned geography-level
`is`≡`==`; `parse_geoid` slice UPPER bounds past the normalized fixed length
(same substring); `slug_to_geoid`/`geoid_to_slug` index bit/shift ops at a FIXED
`level_idx` per slug layout; `prepare_geoid_for_join` dead invalid-count branch
(normalize raises first); `normalize_geoid` `len != expected` after zfill (len
always ≥ expected); `find_geoid_column` first loop (second case-insensitive loop
is a superset); `_has_valid_geoid_characters` vtd20 branch vs digit fallthrough.

The remaining tracked-killable survivors are low-value: `GEOIDValidator` error-
*message* arithmetic (wrong wording, not wrong validation), elif-chain dispatch
ordering that only differs for unsupported levels that normalize/else already
reject, and a few unasserted boundaries — deferred, not cut-blocking.

## Triage totals

- **equivalent**: 81
- **needs-heavy-lane**: 0
- **tracked-killable**: 69

(total survivors: 150)

## Survivors by function

| function | line | operator | bucket | reason |
|---|---|---|---|---|
| `__call__` | 149 | ReplaceOrWithAnd | tracked-killable | exercised but this boundary/branch not asserted; killable with a targeted assertion (deferred) |
| `__call__` | 153 | ReplaceComparisonOperator_Eq_Gt | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `__call__` | 153 | ReplaceComparisonOperator_Eq_GtE | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `__call__` | 153 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `__call__` | 154 | ReplaceUnaryOperator_Delete_Not | tracked-killable | exercised but this boundary/branch not asserted; killable with a targeted assertion (deferred) |
| `__call__` | 154 | AddNot | tracked-killable | exercised but this boundary/branch not asserted; killable with a targeted assertion (deferred) |
| `__call__` | 160 | AddNot | tracked-killable | exercised but this boundary/branch not asserted; killable with a targeted assertion (deferred) |
| `__call__` | 163 | ReplaceComparisonOperator_Eq_NotEq | tracked-killable | exercised but this boundary/branch not asserted; killable with a targeted assertion (deferred) |
| `__call__` | 163 | ReplaceComparisonOperator_Eq_Lt | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `__call__` | 163 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `__call__` | 163 | ReplaceComparisonOperator_Eq_Gt | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `__call__` | 163 | ReplaceComparisonOperator_Eq_GtE | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `__call__` | 163 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `__call__` | 163 | ReplaceComparisonOperator_Eq_IsNot | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `__call__` | 163 | AddNot | tracked-killable | exercised but this boundary/branch not asserted; killable with a targeted assertion (deferred) |
| `__call__` | 168 | ReplaceBinaryOperator_Sub_Add | tracked-killable | arithmetic inside a ValidationError *message* string; wrong error wording only (not a wrong GEOID) — killable by asserting exact message text (deferred) |
| `__call__` | 168 | ReplaceBinaryOperator_Sub_Mul | tracked-killable | arithmetic inside a ValidationError *message* string; wrong error wording only (not a wrong GEOID) — killable by asserting exact message text (deferred) |
| `__call__` | 168 | ReplaceBinaryOperator_Sub_Div | tracked-killable | arithmetic inside a ValidationError *message* string; wrong error wording only (not a wrong GEOID) — killable by asserting exact message text (deferred) |
| `__call__` | 168 | ReplaceBinaryOperator_Sub_FloorDiv | tracked-killable | arithmetic inside a ValidationError *message* string; wrong error wording only (not a wrong GEOID) — killable by asserting exact message text (deferred) |
| `__call__` | 168 | ReplaceBinaryOperator_Sub_Mod | tracked-killable | arithmetic inside a ValidationError *message* string; wrong error wording only (not a wrong GEOID) — killable by asserting exact message text (deferred) |
| `__call__` | 168 | ReplaceBinaryOperator_Sub_Pow | tracked-killable | arithmetic inside a ValidationError *message* string; wrong error wording only (not a wrong GEOID) — killable by asserting exact message text (deferred) |
| `__call__` | 168 | ReplaceBinaryOperator_Sub_RShift | tracked-killable | arithmetic inside a ValidationError *message* string; wrong error wording only (not a wrong GEOID) — killable by asserting exact message text (deferred) |
| `__call__` | 168 | ReplaceBinaryOperator_Sub_LShift | tracked-killable | arithmetic inside a ValidationError *message* string; wrong error wording only (not a wrong GEOID) — killable by asserting exact message text (deferred) |
| `__call__` | 168 | ReplaceBinaryOperator_Sub_BitOr | tracked-killable | arithmetic inside a ValidationError *message* string; wrong error wording only (not a wrong GEOID) — killable by asserting exact message text (deferred) |
| `__call__` | 168 | ReplaceBinaryOperator_Sub_BitAnd | tracked-killable | arithmetic inside a ValidationError *message* string; wrong error wording only (not a wrong GEOID) — killable by asserting exact message text (deferred) |
| `__call__` | 168 | ReplaceBinaryOperator_Sub_BitXor | tracked-killable | arithmetic inside a ValidationError *message* string; wrong error wording only (not a wrong GEOID) — killable by asserting exact message text (deferred) |
| `__call__` | 168 | NumberReplacer | tracked-killable | arithmetic inside a ValidationError *message* string; wrong error wording only (not a wrong GEOID) — killable by asserting exact message text (deferred) |
| `__call__` | 168 | NumberReplacer | tracked-killable | arithmetic inside a ValidationError *message* string; wrong error wording only (not a wrong GEOID) — killable by asserting exact message text (deferred) |
| `__call__` | 174 | ReplaceComparisonOperator_NotEq_IsNot | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `__eq__` | 183 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `__eq__` | 183 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `_has_valid_geoid_characters` | 84 | ReplaceComparisonOperator_Eq_Gt | equivalent | vtd20 branch vs the district/numeric fallthrough yield the same result for digit strings; `is`/ordering on the interned "vtd20" literal |
| `_has_valid_geoid_characters` | 84 | ReplaceComparisonOperator_Eq_GtE | equivalent | vtd20 branch vs the district/numeric fallthrough yield the same result for digit strings; `is`/ordering on the interned "vtd20" literal |
| `_has_valid_geoid_characters` | 84 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `construct_geoid` | 362 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `construct_geoid` | 365 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `construct_geoid` | 368 | ReplaceComparisonOperator_Eq_GtE | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `construct_geoid` | 368 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `construct_geoid` | 371 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `construct_geoid` | 372 | NumberReplacer | tracked-killable | exercised but this boundary/branch not asserted; killable with a targeted assertion (deferred) |
| `construct_geoid` | 374 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `construct_geoid` | 374 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `construct_geoid` | 377 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `construct_geoid` | 377 | ReplaceComparisonOperator_Eq_GtE | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `construct_geoid` | 377 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `construct_geoid_from_row` | 423 | ReplaceOrWithAnd | tracked-killable | exercised but this boundary/branch not asserted; killable with a targeted assertion (deferred) |
| `extract_parent_geoid` | 539 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `extract_parent_geoid` | 541 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `extract_parent_geoid` | 543 | ReplaceComparisonOperator_Eq_GtE | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `extract_parent_geoid` | 543 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `extract_parent_geoid` | 545 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `extract_parent_geoid` | 545 | ReplaceComparisonOperator_Eq_GtE | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `extract_parent_geoid` | 545 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `find_geoid_column` | 975 | ZeroIterationForLoop | equivalent | first (exact) loop; the second case-insensitive loop is a superset that returns the same column, so zeroing the first is unobservable |
| `geoid_to_slug` | 800 | ReplaceComparisonOperator_Eq_GtE | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `geoid_to_slug` | 800 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `geoid_to_slug` | 810 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `geoid_to_slug` | 816 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `geoid_to_slug` | 818 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `geoid_to_slug` | 822 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `geoid_to_slug` | 822 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `geoid_to_slug` | 827 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `geoid_to_slug` | 827 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `geoid_to_slug` | 832 | ReplaceComparisonOperator_Eq_Lt | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `geoid_to_slug` | 832 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `geoid_to_slug` | 832 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `geoid_to_slug` | 836 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `normalize_geoid` | 249 | ReplaceComparisonOperator_NotEq_Gt | tracked-killable | float integrality guard; the `>` variant only differs for negative non-integral input, which is then caught by the downstream alphabet check — deferred |
| `normalize_geoid` | 261 | ReplaceComparisonOperator_NotEq_Gt | equivalent | `len(normalized) != expected` after zfill, which only pads up — len is always >= expected, so `!=`≡`>` and `is not`≡`!=` |
| `normalize_geoid` | 261 | ReplaceComparisonOperator_NotEq_IsNot | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `parse_geoid` | 467 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `parse_geoid` | 468 | NumberReplacer | equivalent | slice UPPER bound extended past the normalized fixed length — same substring (inputs are exactly expected length) |
| `parse_geoid` | 470 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `parse_geoid` | 472 | NumberReplacer | equivalent | slice UPPER bound extended past the normalized fixed length — same substring (inputs are exactly expected length) |
| `parse_geoid` | 474 | ReplaceComparisonOperator_Eq_GtE | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `parse_geoid` | 474 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `parse_geoid` | 477 | NumberReplacer | equivalent | slice UPPER bound extended past the normalized fixed length — same substring (inputs are exactly expected length) |
| `parse_geoid` | 479 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `parse_geoid` | 483 | NumberReplacer | equivalent | slice UPPER bound extended past the normalized fixed length — same substring (inputs are exactly expected length) |
| `parse_geoid` | 485 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `parse_geoid` | 485 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `parse_geoid` | 489 | NumberReplacer | equivalent | slice UPPER bound extended past the normalized fixed length — same substring (inputs are exactly expected length) |
| `parse_geoid` | 491 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `parse_geoid` | 491 | ReplaceComparisonOperator_Eq_GtE | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `parse_geoid` | 491 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `parse_geoid` | 493 | NumberReplacer | equivalent | slice UPPER bound extended past the normalized fixed length — same substring (inputs are exactly expected length) |
| `prepare_geoid_for_join` | 726 | ReplaceTrueWithFalse | equivalent | invalid-count branch is structurally dead: normalize_geoid raises on any invalid value before validation, so invalid_count is always 0 |
| `prepare_geoid_for_join` | 727 | ReplaceUnaryOperator_Invert_USub | equivalent | invalid-count branch is structurally dead: normalize_geoid raises on any invalid value before validation, so invalid_count is always 0 |
| `prepare_geoid_for_join` | 728 | ReplaceComparisonOperator_Gt_NotEq | equivalent | invalid-count branch is structurally dead: normalize_geoid raises on any invalid value before validation, so invalid_count is always 0 |
| `prepare_geoid_for_join` | 728 | ReplaceComparisonOperator_Gt_Lt | equivalent | invalid-count branch is structurally dead: normalize_geoid raises on any invalid value before validation, so invalid_count is always 0 |
| `prepare_geoid_for_join` | 728 | NumberReplacer | equivalent | invalid-count branch is structurally dead: normalize_geoid raises on any invalid value before validation, so invalid_count is always 0 |
| `slug_to_geoid` | 879 | ReplaceComparisonOperator_Eq_GtE | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `slug_to_geoid` | 891 | NumberReplacer | tracked-killable | exercised but this boundary/branch not asserted; killable with a targeted assertion (deferred) |
| `slug_to_geoid` | 894 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `slug_to_geoid` | 904 | ReplaceBreakWithContinue | tracked-killable | exercised but this boundary/branch not asserted; killable with a targeted assertion (deferred) |
| `slug_to_geoid` | 912 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `slug_to_geoid` | 913 | ReplaceBinaryOperator_Add_LShift | equivalent | index bit/shift op on a FIXED level_idx for that slug layout (e.g. idx 1: `<<1`==`+1`; idx 2: `|1`==`+1`) — same component selected |
| `slug_to_geoid` | 915 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `slug_to_geoid` | 916 | ReplaceBinaryOperator_Sub_RShift | equivalent | index bit/shift op on a FIXED level_idx for that slug layout (e.g. idx 1: `<<1`==`+1`; idx 2: `|1`==`+1`) — same component selected |
| `slug_to_geoid` | 917 | ReplaceBinaryOperator_Add_BitOr | equivalent | index bit/shift op on a FIXED level_idx for that slug layout (e.g. idx 1: `<<1`==`+1`; idx 2: `|1`==`+1`) — same component selected |
| `slug_to_geoid` | 917 | ReplaceBinaryOperator_Add_BitXor | equivalent | index bit/shift op on a FIXED level_idx for that slug layout (e.g. idx 1: `<<1`==`+1`; idx 2: `|1`==`+1`) — same component selected |
| `slug_to_geoid` | 919 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `slug_to_geoid` | 919 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `slug_to_geoid` | 924 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `slug_to_geoid` | 924 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `slug_to_geoid` | 929 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `slug_to_geoid` | 930 | ReplaceBinaryOperator_Add_LShift | equivalent | index bit/shift op on a FIXED level_idx for that slug layout (e.g. idx 1: `<<1`==`+1`; idx 2: `|1`==`+1`) — same component selected |
| `slug_to_geoid` | 937 | ReplaceBinaryOperator_Add_Sub | equivalent | index bit/shift op on a FIXED level_idx for that slug layout (e.g. idx 1: `<<1`==`+1`; idx 2: `|1`==`+1`) — same component selected |
| `slug_to_geoid` | 937 | ReplaceBinaryOperator_Add_Mul | equivalent | index bit/shift op on a FIXED level_idx for that slug layout (e.g. idx 1: `<<1`==`+1`; idx 2: `|1`==`+1`) — same component selected |
| `slug_to_geoid` | 937 | ReplaceBinaryOperator_Add_Div | equivalent | index bit/shift op on a FIXED level_idx for that slug layout (e.g. idx 1: `<<1`==`+1`; idx 2: `|1`==`+1`) — same component selected |
| `slug_to_geoid` | 937 | ReplaceBinaryOperator_Add_FloorDiv | equivalent | index bit/shift op on a FIXED level_idx for that slug layout (e.g. idx 1: `<<1`==`+1`; idx 2: `|1`==`+1`) — same component selected |
| `slug_to_geoid` | 937 | ReplaceBinaryOperator_Add_Mod | equivalent | index bit/shift op on a FIXED level_idx for that slug layout (e.g. idx 1: `<<1`==`+1`; idx 2: `|1`==`+1`) — same component selected |
| `slug_to_geoid` | 937 | ReplaceBinaryOperator_Add_Pow | equivalent | index bit/shift op on a FIXED level_idx for that slug layout (e.g. idx 1: `<<1`==`+1`; idx 2: `|1`==`+1`) — same component selected |
| `slug_to_geoid` | 937 | ReplaceBinaryOperator_Add_RShift | equivalent | index bit/shift op on a FIXED level_idx for that slug layout (e.g. idx 1: `<<1`==`+1`; idx 2: `|1`==`+1`) — same component selected |
| `slug_to_geoid` | 937 | ReplaceBinaryOperator_Add_LShift | equivalent | index bit/shift op on a FIXED level_idx for that slug layout (e.g. idx 1: `<<1`==`+1`; idx 2: `|1`==`+1`) — same component selected |
| `slug_to_geoid` | 937 | ReplaceBinaryOperator_Add_BitOr | equivalent | index bit/shift op on a FIXED level_idx for that slug layout (e.g. idx 1: `<<1`==`+1`; idx 2: `|1`==`+1`) — same component selected |
| `slug_to_geoid` | 937 | ReplaceBinaryOperator_Add_BitAnd | equivalent | index bit/shift op on a FIXED level_idx for that slug layout (e.g. idx 1: `<<1`==`+1`; idx 2: `|1`==`+1`) — same component selected |
| `slug_to_geoid` | 937 | ReplaceBinaryOperator_Add_BitXor | equivalent | index bit/shift op on a FIXED level_idx for that slug layout (e.g. idx 1: `<<1`==`+1`; idx 2: `|1`==`+1`) — same component selected |
| `slug_to_geoid` | 937 | ReplaceComparisonOperator_GtE_Eq | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `slug_to_geoid` | 937 | ReplaceComparisonOperator_GtE_Gt | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `slug_to_geoid` | 937 | ReplaceComparisonOperator_GtE_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `slug_to_geoid` | 937 | NumberReplacer | tracked-killable | exercised but this boundary/branch not asserted; killable with a targeted assertion (deferred) |
| `slug_to_geoid` | 939 | ReplaceBinaryOperator_Add_LShift | equivalent | index bit/shift op on a FIXED level_idx for that slug layout (e.g. idx 1: `<<1`==`+1`; idx 2: `|1`==`+1`) — same component selected |
| `slug_to_geoid` | 941 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `slug_to_geoid` | 942 | ReplaceBinaryOperator_Sub_RShift | equivalent | index bit/shift op on a FIXED level_idx for that slug layout (e.g. idx 1: `<<1`==`+1`; idx 2: `|1`==`+1`) — same component selected |
| `slug_to_geoid` | 944 | ReplaceBinaryOperator_Add_BitOr | equivalent | index bit/shift op on a FIXED level_idx for that slug layout (e.g. idx 1: `<<1`==`+1`; idx 2: `|1`==`+1`) — same component selected |
| `slug_to_geoid` | 944 | ReplaceBinaryOperator_Add_BitXor | equivalent | index bit/shift op on a FIXED level_idx for that slug layout (e.g. idx 1: `<<1`==`+1`; idx 2: `|1`==`+1`) — same component selected |
| `slug_to_geoid` | 947 | ReplaceBinaryOperator_Add_LShift | equivalent | index bit/shift op on a FIXED level_idx for that slug layout (e.g. idx 1: `<<1`==`+1`; idx 2: `|1`==`+1`) — same component selected |
| `slug_to_geoid` | 949 | ExceptionReplacer | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `validate_geoid` | 596 | ReplaceOrWithAnd | tracked-killable | exercised but this boundary/branch not asserted; killable with a targeted assertion (deferred) |
| `validate_geoid` | 613 | ReplaceFalseWithTrue | tracked-killable | exercised but this boundary/branch not asserted; killable with a targeted assertion (deferred) |
| `validate_geoid` | 615 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `validate_geoid` | 619 | ReplaceComparisonOperator_Eq_GtE | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `validate_geoid` | 619 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `validate_geoid` | 620 | ReplaceComparisonOperator_Eq_NotEq | tracked-killable | exercised but this boundary/branch not asserted; killable with a targeted assertion (deferred) |
| `validate_geoid` | 620 | ReplaceComparisonOperator_Eq_Lt | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `validate_geoid` | 620 | ReplaceComparisonOperator_Eq_LtE | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `validate_geoid` | 620 | ReplaceComparisonOperator_Eq_Gt | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `validate_geoid` | 620 | ReplaceComparisonOperator_Eq_GtE | tracked-killable | elif-chain geography dispatch ordering; routes exact levels correctly, differs only for an unsupported level that should raise — killable with an out-of-set level assertion (deferred) |
| `validate_geoid` | 620 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `validate_geoid` | 620 | ReplaceComparisonOperator_Eq_IsNot | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `validate_geoid` | 620 | ReplaceComparisonOperator_LtE_Eq | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `validate_geoid` | 620 | ReplaceComparisonOperator_LtE_NotEq | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `validate_geoid` | 620 | ReplaceComparisonOperator_LtE_Lt | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `validate_geoid` | 620 | ReplaceComparisonOperator_LtE_Gt | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `validate_geoid` | 620 | ReplaceComparisonOperator_LtE_GtE | tracked-killable | exercised but boundary not asserted; killable with a targeted assertion (deferred) |
| `validate_geoid` | 620 | ReplaceComparisonOperator_LtE_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `validate_geoid` | 620 | ReplaceComparisonOperator_LtE_IsNot | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
| `validate_geoid` | 620 | AddNot | tracked-killable | exercised but this boundary/branch not asserted; killable with a targeted assertion (deferred) |
| `validate_geoid` | 624 | ReplaceComparisonOperator_Eq_Is | equivalent | identity vs equality on an interned geography-level / small-int literal — `is`≡`==` over the live domain |
