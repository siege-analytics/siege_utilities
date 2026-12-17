# Self-review: chart registry built-in types are creatable (#1608)

Review-Tier: B (reporting chart registry; caller-visible BREAKING entries with migration notes).

## Assumptions
Domain(s): software engineering (chart type registry over the ReportLab/matplotlib/Folium chart engines).
Geospatial cross-cut: yes, via the map types. Each one calls the existing `ChartGenerator` map method unchanged, so no CRS or geometry handling changes.
Goal source: #1608 (Problem / Done when / Falsifier; no comments).
State reviewed: develop `b81b876c`.
Assumptions:
- A type listed by the registry is meant to be creatable through `create_chart`, as the issue says.
- `time_series`, `comparison_chart` and `sales_pipeline` have no drawing method anywhere in the package (`git grep` finds the names only in `chart_types.py`). The Done-when allows removing such types from the defaults.

## Decisions (within the Done-when options)
- **Wired, nine types.** Each calls one `ChartGenerator` method through a small explicit creator:
  - `bar_chart`: `orientation` maps to the engine's `chart_type`, and an unknown value raises;
  - `line_chart`: `y_column` becomes `y_columns=[y_column]`;
  - `scatter_plot` and `3d_map`;
  - `bivariate_choropleth`: the static matplotlib map. `data` doubles as `geodata` when it is a GeoDataFrame; with no geometry at all it raises;
  - `marker_map`, `heatmap_map`, `cluster_map`, `flow_map`: Folium.
  - The generator is built lazily, as in the module-level chart helpers. No generator argument is added to `create_chart` (ADR 0002 keeps it an internal dispatcher).
- **Removed from the defaults:** `time_series`, `comparison_chart` and `sales_pipeline`. Marking them "not creatable" inside `list_chart_types` would have changed the documented register-now, add-creator-later contract for custom types (`test_reporting_chart_type_registry_contract.py`). Removal keeps that contract and needs no signature change.
- **Help text.** `custom_options` are empty for every built-in type: none was implemented by any engine. Optional parameters are exactly what each engine method takes, so `create_chart`'s default filling never passes an argument the method ignores. A keyword the method does not take raises `TypeError`, which `create_chart` reports as `ChartCreationError`.
- **Known, pre-existing engine behaviour, not changed here:** the Folium map methods save an HTML map under `~/.siege_utilities` with a fixed file name and return an Image noting the path (`_save_folium_map`). The fixed names are #1597's subject.

## Test plan
- `tests/test_1608_chart_registry_creators.py`, 33 cases:
  - the listed built-in names equal the nine with minimal parameters in the test;
  - each one creates a ReportLab Image with its minimal required parameters, with the missing-dependency placeholder warning turned into an error. For Folium types an HTML map is saved; for the others none is;
  - the three removed types are not listed and have no help;
  - no `custom_options`, and none of `natural_breaks`, `kmeans`, `logarithmic`, `color`, `line_style`, `size_column` or `bins` in any help;
  - every advertised optional default is accepted;
  - an unsupported keyword is refused with a `TypeError` cause;
  - orientation mapping, and an unknown orientation refused;
  - the line-chart series mapping;
  - bivariate `geodata` from a GeoDataFrame, passed through when explicit, and refused with no geometry;
  - a registered creator still replaces the built-in one (guard).
- **Red first:** the same file on a `b81b876c` export gives 32 failed, 2 passed (the guard and an import-origin probe).
- **Mutation:** each mutant ran on a copy of the fixed tree, with an import-origin probe, and was killed:
  - horizontal orientation mapped to `bar`: 1 failure;
  - orientation validation removed: 1;
  - the GeoDataFrame-as-geodata fallback removed: 3;
  - the old `color` default restored: 3.
- **Existing tests replaced:** `test_temporal_types` and `test_comparative_types` pinned the advertised but uncreatable `time_series` and `comparison_chart`. They are replaced by `test_unimplemented_temporal_and_comparative_types_are_not_built_in`. `test_get_chart_categories` now expects exactly geographic and statistical.

## Findings
- New file: 33 passed.
- Registry, chart, map, notebook-hygiene and reporting suites (21 files): 841 passed, 1 skipped.
- Guards, all PASS or OK:
  - exception contracts: 215 flagged, 0 unlisted, 0 stale;
  - broad except, stub docstrings, test-file hygiene;
  - atomic writes, secure writes, subprocess safety, secret literals and repr, credential URLs;
  - unbounded IO (both CI invocations);
  - lazy imports (this tree first on `sys.path`);
  - notebook inventory and capability coverage.
- Pre-existing and identical on develop, not touched here:
  - `check_error_path_coverage` (advisory in CI) fails;
  - `check_hollow_work` reports three `NotImplementedError` sites in `dataframe_engine.py` and `sample_data.py`.
- flake8: CI selection 0; ratchet rules on the changed Python files 0.
- Public API contract against `b81b876c`: PASS, with 0 added, 0 removed, 0 signature and 0 kind changes. Only private helpers were added.
- **Notebook impact.** `notebooks/reports/04_survey_full_showcase.ipynb` lists the statistical types and registers its own `bar_chart` creator, which still replaces the built-in one.
  - Its creator takes `**_`, so the new `width`, `height` and `orientation` defaults are absorbed.
  - The registry no longer injects `color='steelblue'`, so the notebook's own `color='#0B3D91'` default now applies. Before, the injected value overrode it.
  - The statistical list no longer includes `sales_pipeline`.
- `siege_utilities/examples/enhanced_features_demo.py` reads `description`, `required_parameters` and `supports_interactive` from the bivariate help. All three are still present; `supports_interactive` is now False, because the map is static.
