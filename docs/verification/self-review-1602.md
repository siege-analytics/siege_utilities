# Self-review: report table sorting (#1602)

Review-Tier: B (reporting table sort; one caller-visible BREAKING entry with migration).

## Assumptions
Domain(s): software engineering (sorting report table rows).
Geospatial cross-cut: no.
Goal source: #1602 (Problem / Done when / Falsifier; no comments).
State reviewed: develop `b81b876c`.
Assumptions:
- Report tables carry preformatted strings ("$1,200", "45.0%") produced by the library's own formatters, as the issue says.
- `.` is a decimal point. European thousands separators (`1.200`) are out of scope and parse as decimals, as before.

## Decisions
- **Number parsing:** `_number_from_text` handles:
  - currency symbols `$ € £ ¥ ₹ ₩`, thousands commas and `%`;
  - the Unicode minus `−`;
  - accounting negatives in parentheses;
  - the existing trailing-`s` strip, which is kept.

  Text that does not parse stays in the text group, after numbers, as before.
- **Missing values** (`None`, NaN, NaT, pandas NA) are kept out of the sort and appended last, in input order, in both directions. Reversing a key that puts them last would put them first, and NaN compares false with everything.
- **`has_header=bool(headers)`** in `add_table_section`, as the Done-when says. `headers` is set exactly when a header row was prepended: an explicit `headers`, or a DataFrame's columns.
- **The same one-line change in `PowerPointGenerator.add_table_slide`**, which has the identical call. Leaving the sibling with the defect would make the two builders disagree. That file is also touched by open PR #2131, in a different method.
- **Exception-contract allow-list:** the `ValueError` handler moved from `sort_table_data._sort_key` into `_number_from_text`. Its #1708 entry is replaced by one for the new fingerprint, giving the actual reason: the handler classifies non-numeric text and swallows no failure.

## Test plan
- `tests/test_1602_table_sort.py`, 14 cases:
  - **The issue's four probes:** currency order both ways, NaN last both ways, `None` last both ways, headerless `add_table_section` giving B, A, C. Also the headerless `add_table_slide`, and a guard that a given header stays first;
  - **Parsing:** accounting negatives and signs, the Unicode minus, currency symbols, percent (guard), a negative percent;
  - **Grouping:** numbers, then text, then missing values, in both directions.
- **Red first:** the file on a `b81b876c` export gives 11 failed, 4 passed (three guards and an import-origin probe).
- **Mutation,** on a copy of the fixed tree with an import-origin probe. Each mutant was killed:
  - only `None` treated as missing: 3 failures;
  - parenthesis negatives removed: 2;
  - Unicode minus removed: 1;
  - `has_header` dropped from `add_table_section`: 1.
- **Existing tests replaced.** `tests/test_table_utils.py::TestAddTableSectionSort::test_sort_by_passed_through` and `TestAddTableSlideSort::test_sort_by_passed_through` passed the header row inside `table_data` without `headers=`. They relied on the defect to keep that row first. They now pass `headers=["Name", "Val"]` and data rows only, with the same assertions.

## Findings
- New file: 14 passed. With `tests/test_table_utils.py` and the exception-contract guard tests: 114 passed.
- Table, reporting, PowerPoint, IDML, facade, notebook, public-API, CHANGELOG and release suites (20 files): 1114 passed, 1 skipped.
- Guards, all PASS or OK:
  - exception contracts: 215 flagged, 0 unlisted, 0 stale, after the allow-list move above;
  - broad except, stub docstrings, test hygiene, atomic writes, unbounded IO (both CI invocations);
  - lazy imports (this tree first on `sys.path`).
- flake8: CI selection 0; ratchet rules on the changed Python files 0.
- Public API contract against `b81b876c`: PASS, with 0 added, 0 removed, 0 signature and 0 kind changes. Only private helpers were added.
- **Callers.** In the README, live notebooks and library code, every `add_table_section` call with sorting passes `headers=` or a DataFrame. The notebooks' other `sort_by` calls go to the CRM `tabular_adapter`, which is unrelated. `ContentPageTemplate.add_table` already passed `has_header=bool(headers)`.
