# Self-review: assert drawn content in the #2063 dashboard test (#2071)

Review-Tier: B (test and CHANGELOG only; no library change).

## Assumptions
Domain(s): software engineering (matplotlib dashboard composition, image-content assertions).
Geospatial cross-cut: no.
Goal source: #2071. The with-matplotlib case added for #2063 asserted only that no placeholder was used and that the image was larger than 1x1, so single-line changes to `create_dashboard` that skip charts left it green.
State reviewed: develop `60d06127`, which contains #2064.
Scope: `tests/test_2063_dashboard_matplotlib_missing.py` and one CHANGELOG Documentation entry. No library code changes.

## Test plan
- New case `test_dashboard_with_matplotlib_contains_both_charts`, from the independent review of #2064 and used as written. It draws a two-chart dashboard (bars, then a line, layout `2x1`) and requires the first palette colour, within 2 per channel, in the left half and in the right half of the image.
- The existing case is renamed from `test_dashboard_with_matplotlib_draws_charts_without_a_placeholder` to `test_dashboard_with_matplotlib_uses_no_placeholder`, with a docstring saying it checks only that no placeholder is created or warned about and that the image is not blank-sized. The module docstring names both cases.
- Mutants, each a scratch copy of develop's tree with an import-origin probe, editing `siege_utilities/reporting/engines/composite_engine.py`:
  - M1 (line 277): `for i, chart_config in enumerate(charts):` becomes `for i, chart_config in enumerate([]):`, so no chart is drawn.
  - M2: M1, plus line 293 `for i in range(len(charts), len(axes)):` becomes `for i in range(0, len(axes)):`, so every panel is hidden.
  - M3 (line 277): `enumerate(charts)` becomes `enumerate(charts[:1])`, so only the first chart is drawn.
- Related suites: the dashboard, composite engine and dashboard wrapper tests, and the CHANGELOG and release tests.

## Findings
| Tree | Test file (6 cases) |
|----|----|
| develop `60d06127` | 6 passed |
| M1 | 1 failed (`test_dashboard_with_matplotlib_contains_both_charts`) |
| M2 | 1 failed (same case) |
| M3 | 1 failed (same case) |

- Related suites: 91 passed. Test file hygiene PASS. flake8 (CI syntax rules plus the ratchet rules) on the test file: 0.
