# Self-review: PowerPoint decks hold real content (#1607)

Review-Tier: B (reporting PowerPoint generator; caller-visible BREAKING entry with migration).

## Assumptions
Domain(s): software engineering (python-pptx deck generation).
Geospatial cross-cut: no.
Goal source: #1607 (Problem / Done when / Falsifier; no comments).
State reviewed: develop `b81b876c`.
Assumptions:
- These decks are client deliverables (the issue's assumption and the generator's docstrings), so a slide reading "will be added here" is a defect, never an acceptable output.
- The `trends` values passed to `create_performance_presentation` were never shown on the slide (the slide wrote fixed placeholder text). Making them the trend's chart loses no content that reached a deck.

## Decisions (within the Done-when options)
- **Chart, trend and image slides: embed or raise.** They go through one helper, `_add_image_content_slide`, which:
  - calls the existing embedder `_add_chart_to_slide`;
  - raises `ValueError` naming the slide unless the result is a Picture. That covers no image, a missing file, or a non-image.
  - The embedder's labelled textbox fallback is kept as is for `generate_powerpoint_presentation`, its other caller (#1934). In these paths it can never be saved, because the raise stops the deck before `prs.save`.
- **Captions:** chart and image slides put a `caption` in a text box under the image, where they used to replace the slide body with it.
- **Content slides:** a content slide with no `content` raises, because its default was the placeholder "Content will be added here.". The Done-when requires that placeholder strings never reach the output.
- **Statistics slide:** every numeric column is shown, the first half (rounded up) on the left and the rest on the right. With no numeric columns the slide says so.
- **Tables paginate** at 12 data rows per slide (12 rows plus the header fill the 5.5" the table had). Later slides are titled `"<title> (continued)"`, the convention the module already uses for chart slides, and each repeats the header row.
  - A row with more values than headers raises, where the extra values used to be dropped silently.
  - `_add_table_slide` still returns one Slide, the first.
- **Column names:** the data-frame sample slide joins column names with `str()`.

## Test plan
- `tests/test_1607_pptx_content.py`, 20 cases:
  - **Embedding and placeholders:** a Picture on the analytics chart slide, both trend slides and the custom chart and image slides, with the caption kept and no "will be added here" text anywhere in the deck;
  - **Raising, with no deck written:** a chart with no image or a missing file, a text trend, custom chart and image slides with no image, and a content slide with no content;
  - **Statistics slide:** one numeric column shown with its mean; 2, 3 and 5 columns all shown (guards); no numeric columns stated;
  - **Tables:** 30 rows give three slides, each holding at most the header plus 12 rows, with every row present once in order, for analytics and custom decks; 12 rows stay on one slide (guard); a long row raises;
  - **Column names:** non-string names appear in the sample slide.
- **Red first:** the file on a `b81b876c` export gives 16 failed, 5 passed (the four guards and an import-origin probe).
- **Mutation,** on a copy of the fixed tree with an import-origin probe. Each mutant was killed:
  - Picture check removed: 5 failures;
  - page size raised to 1000: 2;
  - row-length check removed: 1;
  - develop's statistics split and `len > 1` guard restored: 1.
- **Existing fixtures replaced.** `tests/test_powerpoint_generator.py` built its analytics deck with a chart config that had no image, and its performance deck with text trends (`"Upward"`). Both produced placeholder slides, so 11 tests failed once placeholders raise. The fixtures now give a real image; the tests' assertions are unchanged.

## Findings
- New file: 20 passed.
- PowerPoint, reporting-module, mapping-example, facade, notebook, public-API, CHANGELOG and release suites (20 files): 790 passed, 6 skipped.
- Guards, all PASS or OK:
  - exception contracts: 215 flagged, 0 unlisted, 0 stale;
  - broad except, stub docstrings, test hygiene;
  - atomic writes, secure writes, unbounded IO (both CI invocations), secret literals, subprocess safety;
  - lazy imports (this tree first on `sys.path`).
- flake8: CI selection 0; ratchet rules on the changed Python files 0.
- Public API contract against `b81b876c`: PASS, with 0 added, 0 removed, 0 signature and 0 kind changes. Only private methods and a private constant were added.
- Callers: no live notebook, doc or library module calls `create_analytics_presentation`, `create_performance_presentation`, `create_custom_presentation` or `create_presentation_from_dataframe`. The archived onboarding notebook defines its own helpers.
