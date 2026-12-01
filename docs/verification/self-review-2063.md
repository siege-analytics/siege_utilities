# Self-review: pin create_dashboard's missing-matplotlib order (#2063)

Review-Tier: B (test and docstring only; no behaviour change).

## Assumptions
Domain(s): software engineering (matplotlib chart engines, dashboard composition).
Geospatial cross-cut: no.
Goal source: #2063. When #2045 merged with #1745's dashboard rework, `create_dashboard` kept #1745's validate-first order (an invalid configuration raises even without matplotlib) and its matplotlib check gained `missing="matplotlib"`. No committed test held either half, and the docstring said invalid data raises, which is not true without matplotlib.
State reviewed: develop `eece43b1`, which contains #2045.
Scope: one new test file, one docstring sentence in `siege_utilities/reporting/engines/composite_engine.py`, one CHANGELOG Documentation entry. No library behaviour changes.

## Test plan
- `tests/test_2063_dashboard_matplotlib_missing.py`, 5 cases. Four are without matplotlib, with `MATPLOTLIB_AVAILABLE` patched off in `base_engine` and `composite_engine`. A valid configuration returns a placeholder whose warning names matplotlib. An unknown chart type, an overflowing layout and a non-positive layout each still raise `RuntimeError`, with every warning turned into an error. One is with matplotlib: a valid two-chart dashboard draws a real image, never calls `_create_placeholder_chart` and emits no placeholder warning. The four no-matplotlib cases were written by the independent reviewer of #2045; the with-matplotlib case covers the third half of #2063.
- Mutants, each a single edit to develop's `create_dashboard` in a scratch copy of the tree, run with an import-origin probe:
  - mA: `if not MATPLOTLIB_AVAILABLE: return self._create_placeholder_chart(width, height, missing="matplotlib")` restored before the `try`, after `fig = None`.
  - mB: the check inside the `try` reverted to `self._create_placeholder_chart(width, height, "Matplotlib not available")`.
  - mC: the two-line check inside the `try` deleted.
- Related suites: the dashboard, composite engine, chart generator and #2041/#2042 tests, and the CHANGELOG and release tests.
- Static guards: exception contracts, broad except, stub docstrings, test file hygiene, and flake8 with CI's syntax rules plus the ratchet rules on the changed files.

## Findings
| Tree | New test file (5 cases) |
|----|----|
| develop `eece43b1` | 5 passed |
| mA (early return restored) | 3 failed, 2 passed: the three invalid configurations return a placeholder instead of raising |
| mB (positional message) | 1 failed, 4 passed: the warning no longer names matplotlib |
| mC (check deleted) | 1 failed, 4 passed: no placeholder warning |

- Related suites: 137 passed.
- Static guards: exception contracts 210 flagged, 0 unlisted, 0 stale. Broad except OK. Stub docstrings OK. Test file hygiene PASS. flake8 0.
- Docstring: "Invalid data, unsupported types, and grid overflow raise RuntimeError" becomes: unsupported types, non-positive layouts and grid overflow raise with or without matplotlib; invalid data raises only when matplotlib is installed, because the placeholder is returned before the data is checked.
- Not pinned on purpose: that invalid data without matplotlib returns a placeholder. It is documented, but a test would block a future change that validates the data first.
