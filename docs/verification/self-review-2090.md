# Self-review: report builder residuals of #1485 (#2090)

Review-Tier: B (reporting builders; caller-visible BREAKING entries with migration notes).

## Assumptions
Domain(s): software engineering (ReportLab PDF report builders and renderer).
Geospatial cross-cut: no.
Goal source: #2090 and its comment of 2026-12-09, which split from #1485 the defects found by an independent 56-call probe of the builders at develop `b81b876c`. #1485 itself is fixed by #1736 under its own Done-when.
State reviewed: develop `b81b876c`.
Assumptions:
- The builders' only consumer is `generate_pdf_report`. In this repository every caller of `add_section` uses type `text` with string content, and every other builder call passes a valid shape.
- Validating at the builder therefore moves an existing failure earlier. No working call is broken.

## Decisions (each within the options #2090's Done-when allows)
- `layout` and `map_type`: deprecated with a `DeprecationWarning` for any non-default value, and marked deprecated in the docstrings. Neither ever changed the PDF, and side-by-side layout would be new feature work. The shipped mapping example stops passing `map_type` to `add_map_section`. Its PowerPoint `add_map_slide` calls are a different API and keep it.
- `appendix_type`: implemented rather than deprecated, so the default call works:
  - `'data'`: text as text, tabular content as a table;
  - `'text'`: text only;
  - `'charts'`: images;
  - anything else raises.
  It is stored on the section. No signature change.
- Builder input the renderer cannot draw is rejected at the builder by `ReportGenerator._check_section_shape`, with the renderer's own message. The supported types are one module-level set, now shared by the renderer. A parity test holds the builder and renderer messages equal over 13 bad and 7 good shapes. One friendly exception: `add_chart_section` wraps a single image into a list.
- `generate_pdf_report` raises `ValueError` before creating any file when the report has no sections and no title. A title-only report still builds.
- `create_content_page` checks every section type before drawing anything.

## Test plan
- `tests/test_2090_report_builders.py` (50 cases), one or more per Done-when line:
  - `charts=None`;
  - deprecation warnings, and no warning for the defaults;
  - data, text and chart appendices rendered into real PDFs, and mismatched ones rejected at the builder with the report unchanged;
  - `str` `output_dir`;
  - empty table header row in the PDF text;
  - builder rejection for `add_text_section(None)` and five `add_section` shapes;
  - single-image charts (str, Path, PIL);
  - builder/renderer parity;
  - unknown `create_content_page` type;
  - empty report raising with no `.pdf` or `.part` left;
  - title-only report.
- Red first: on `b81b876c` the file gives 47 failed, 3 passed. The 3 passes are the guards for unchanged behaviour: the default layout does not warn, text appendices render, and a title-only report builds.
- Mutation: one copy of the fixed tree with the description check deleted from `_check_section_shape` makes the parity test fail (`[section8]`), with an import-origin probe confirming the mutant tree. Every other fix's test is red on `b81b876c`.
- Existing test updated: `test_reporting_errors.py::test_generate_pdf_report_empty_content_succeeds` pinned the 0-page PDF that #2090 calls a defect. It is replaced by `..._empty_content_raises` and `..._title_only_succeeds`.

## Findings
- New file: 50 passed. With the #1485 suites (`test_report_generator_renders_sections.py`, `test_content_page_template_errors.py`): 107 passed.
- Broad reporting set (48 files, including the mapping-example, PowerPoint, facade, notebook-truth, backward-compat and CHANGELOG tests): 1601 passed, 1 skipped.
- The mapping-example tests pass with the example module's DeprecationWarnings turned into errors.
- Exception contracts: 215 flagged, 0 unlisted, 0 stale. Broad except, stub docstrings, test-file hygiene and lazy imports: OK.
- flake8: CI selection 0; ratchet rules on the changed files 0.
- Public API contract against `b81b876c`: PASS, with 0 added, 0 removed and 0 signature changes.
- CHANGELOG `[Unreleased]`:
  - BREAKING: builder rejection, empty-report raise, `create_content_page`, each with migration;
  - Deprecated: `layout`, `map_type`;
  - Fixed: five entries;
  - Documentation: corrects the `[5.0.0]` note's text-content rule and lists the 15 section types. The released note is unchanged.
- Notebooks: the live notebooks call `add_text_section` with strings and `add_chart_section` with lists, without `layout`, so none is affected.
