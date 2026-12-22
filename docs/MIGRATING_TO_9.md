# Migrating to siege_utilities 9.0.0

9.0.0 is primarily a **re-architecture and hardening** release. Most of it is
additive — new seams that make the library easier to compose — plus a small
number of genuine breaking changes. This guide covers what changed, why, and
exactly what to do if a change touches you.

- [Importing without heavy extras](#importing-without-heavy-extras)
- [New seams](#new-seams)
  - [`ReportSpec`: one authored report → many formats](#reportspec-one-authored-report--many-formats)
  - [Pluggable DataFrame executors](#pluggable-dataframe-executors)
  - [`query()` vs `query_to_pandas()`](#query-vs-query_to_pandas)
- [Breaking changes from 8.0.0](#breaking-changes-from-800)

---

## Importing without heavy extras

The top-level package is **lazily loaded** (PEP 562 `__getattr__`): importing
`siege_utilities` pulls in only core logging, settings and string utilities —
no pandas, numpy, geopandas, reportlab or any other heavy dependency. Those
are imported on first *access* of a symbol that needs them, so the package is
safe to import in a Lambda, a notebook, or a minimal container.

```python
import siege_utilities as su          # core-only; no heavy deps required

su.log_info("Ready.")                  # works with nothing but the core install
```

The core install needs only `pyyaml`, `requests`, `httpx`, `tqdm` and
`pydantic`. A symbol whose implementation needs an extra raises a clear
`ModuleNotFoundError` **when you touch it**, naming the missing package — the
error is deferred, never swallowed. Install the matching extra (see the
[Install table in the README](../README.md#getting-started-by-use-case)) for
the workflow you need, e.g.:

```bash
pip install "siege-utilities[survey,reporting,data]"
```

## New seams

### `ReportSpec`: one authored report → many formats

`ReportSpec` (`siege_utilities.reporting.ReportSpec`) promotes the existing
`Argument` to the common currency for reports, so a single authored spec can
render to **HTML, CSV/XLSX, PDF and PPTX** without re-authoring the content for
each generator.

```python
from siege_utilities.reporting import ReportSpec
from siege_utilities.reporting.pages.page_models import Argument, TableType

spec = ReportSpec(
    title="Vote Intent by Region",
    client_name="Siege Analytics",
    arguments=[Argument(headline="Regional split",
                        narrative="Democratic share is strongest in the North.",
                        table=my_dataframe,
                        table_type=TableType.CROSS_TAB)],
)

html = spec.to_html()                  # standalone branded HTML string
spec.to_pdf("report.pdf")              # PDF at the given path (returns the path)
pptx_path = spec.to_pptx()             # PPTX via PowerPointGenerator (returns a Path)
csv_bytes = spec.to_tabular("csv")     # bytes; or "xlsx"
```

Each renderer has its own output convention: `to_pdf(output_path, ...)` writes
to the path you give it, `to_pptx(...)` writes a generated file and returns its
`Path`, `to_html()` returns an HTML string, and `to_tabular(fmt)` returns
bytes. `theme`, `output_dir` and `asset_registry` are keyword-only on the
PDF/PPTX renderers.

`theme` is a **render-time** choice on every format: set a default on the spec
and override per call (`spec.to_html(theme=...)`), matching the per-call theme
HTML already had. The adapters sit on top of the untouched
`render_html_report` / `export_arguments` / `ReportGenerator` /
`PowerPointGenerator` contracts, so existing callers of those are unaffected —
you only need `ReportSpec` if you want one spec to fan out to several formats.

### Pluggable DataFrame executors

`siege_utilities.engines` now exposes a registration seam so a downstream
project can add a custom executor (a lakehouse/Delta engine, a Sedona-native
engine) **without** editing the built-in `Engine` enum or `dataframe_engine.py`:

```python
from siege_utilities.engines import (
    register_engine, unregister_engine, available_engines, get_engine,
)

available_engines()                    # ['duckdb', 'pandas', 'postgis', 'spark']

register_engine("delta", MyDeltaEngine)   # MyDeltaEngine subclasses DataFrameEngine
engine = get_engine("delta")
```

`register_engine` validates that the class is a `DataFrameEngine` subclass and
refuses to shadow a built-in name. `get_engine` resolves a registered custom
name after the built-ins.

### `query()` vs `query_to_pandas()`

Every `DataFrameEngine` now has a normalized query contract:

- **`engine.query(sql)`** returns the engine's **native** DataFrame (a pandas
  frame for the pandas engine, a Spark DataFrame for Spark, and so on) — use
  it when you want to stay on the engine and keep composing.
- **`engine.query_to_pandas(sql)`** runs `query()` and returns an **eager**
  `pandas.DataFrame` — use it when you need a materialized pandas frame
  regardless of which engine produced it.

If you previously relied on `query()` returning pandas from a non-pandas
engine, switch that call site to `query_to_pandas()`.

## Breaking changes from 8.0.0

### `get_best_dataset_for_use_case`

```python
# 8.0.0 (removed):
get_best_dataset_for_use_case(use_case, geography_level, time_sensitivity="high")

# 9.0.0:
get_best_dataset_for_use_case(use_case, geography_level="county", time_period=None)
#   -> list[CensusDataset]   (ranked; read ranked[0].dataset_id)
```

- The `time_sensitivity=` argument is **gone** — it never enforced freshness.
  If you passed a sensitivity label, just drop it. When you actually have a
  target date, pass `time_period="2020-04-01"`.
- **Do not** pass the old label positionally: the third positional argument is
  now a *date* (`time_period`), not a sensitivity label.
- The return value is a **ranked `list[CensusDataset]`**, not a dict. For a
  non-empty result read `ranked[0].dataset_id`. Rankings can also change — e.g.
  `"income"` at `"tract"` now recommends ACS 5-year first rather than the
  Decennial Census.

### Internal module relocations

Several leaf modules moved during the import-hygiene work so that core and geo
contract types live in dependency-free leaves. These are **internal** paths; the
public API exported from `siege_utilities` and its subpackages is unchanged and
is enforced by the public-API contract gate. If you imported a private
(`_`-prefixed) or deep-internal module path directly, prefer the public
re-export instead.

---

See [`docs/FAILURE_MODES.md`](FAILURE_MODES.md) for the library's
fail-loud-over-silent-swallow policy and migration guidance for callers that
relied on old return-value behavior.
