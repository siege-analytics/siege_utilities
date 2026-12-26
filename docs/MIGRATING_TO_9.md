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
  - [PL 94-171 geo-header columns renamed](#pl-94-171-geo-header-columns-renamed)
  - [`user_config` module singleton removed](#user_config-module-singleton-removed)
  - [Analytics Spark writers no longer overwrite by default](#analytics-spark-writers-no-longer-overwrite-by-default)
  - [`get_best_dataset_for_use_case`](#get_best_dataset_for_use_case)
  - [Internal module relocations](#internal-module-relocations)
- [Behaviour changes worth knowing](#behaviour-changes-worth-knowing)
  - [Connecticut 2020→2022 planning-region crosswalk](#connecticut-20202022-planning-region-crosswalk)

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

### PL 94-171 geo-header columns renamed

The P.L. 94-171 geographic-header parser previously emitted three **misspelled**
field names — `CHAESSION`, `AIESSION`, `AESSION` — that do not appear in the
Census 2020 P.L. 94-171 field list. Verified against the 2020 Census State
Redistricting Data (P.L. 94-171) Summary File *States Technical Documentation*,
Ch. 2 "Geographic Header Record, Figure 2-4", they are renamed to the real
Census names (#1944):

| Old (removed) | New (correct) | Meaning |
|---|---|---|
| `CHAESSION` | **`CHARITER`** | Characteristic iteration |
| `AIESSION`  | **`AIANHH`**   | American Indian Area / Alaska Native Area / Hawaiian Home Land (Census) |
| `AESSION`   | **`AIHHTLI`**  | American Indian Trust Land / Hawaiian Home Land Indicator |

`get_pl_data` and `PLFileDownloader.get_data` are affected. The parsed-cache
schema version is bumped (3 → 4), so previously cached PL parses are ignored and
re-parsed once.

**Migration:** read `CHARITER` / `AIANHH` / `AIHHTLI` instead of the old names.

```python
# 8.0.0:
df["CHAESSION"]   # characteristic iteration (misspelled)

# 9.0.0:
df["CHARITER"]    # same column, corrected name
```

For **one release only**, the old names are still emitted as deprecated alias
columns (each access path logs a `DeprecationWarning`). Both `get_pl_data` and
`PLFileDownloader.get_data` take `include_deprecated_aliases: bool = True`
(default). Pass `include_deprecated_aliases=False` to receive **only** the
corrected names now:

```python
from siege_utilities.geo.census_files.pl_downloader import get_pl_data

df = get_pl_data(..., include_deprecated_aliases=False)   # CHARITER/AIANHH/AIHHTLI only
```

The alias columns will be **removed in the next release** — migrate off them now.

### `user_config` module singleton removed

The module-level `user_config` singleton is no longer a public symbol:
`from siege_utilities import user_config` now raises `AttributeError` (#1065,
#1107). A process-wide mutable config singleton is a footgun — import-time side
effects and cross-test bleed — so it was dropped from the lazy public registry.

**Migration:** resolve the config object at the point of use with
`get_user_config()`. `UserConfigManager`, `get_user_config` and
`get_download_directory` remain public and unchanged.

```python
# 8.0.0:
from siege_utilities import user_config
path = user_config.download_directory

# 9.0.0:
from siege_utilities import get_user_config
path = get_user_config().download_directory
```

### Analytics Spark writers no longer overwrite by default

`FacebookBusinessConnector.save_as_spark` and
`GoogleAnalyticsConnector.save_as_spark` previously overwrote an existing output
path silently. They now take the same contract as the distributed Spark writers
(#1838/#1839, #2008): the default `mode` is **`'errorifexists'`**, the `mode` is
validated (case-insensitively) **before any write**, and an unrecognized mode
raises `ValueError`. Recognized modes are `append`, `overwrite`, `ignore`,
`error` and `errorifexists`.

**Migration:** pass `mode='overwrite'` to restore the old replace-on-write
behaviour; otherwise writing to an existing path now **raises** instead of
silently replacing its contents.

```python
# 8.0.0 — silently overwrote an existing path:
connector.save_as_spark(df, output_path)

# 9.0.0 — raises if output_path exists; opt in to replace:
connector.save_as_spark(df, output_path, mode="overwrite")
```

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

## Behaviour changes worth knowing

These are not breaking in the API-signature sense, but they change what the
library *does* for inputs that previously failed — worth knowing before you
upgrade.

### Connecticut 2020→2022 planning-region crosswalk

Connecticut replaced its eight legacy counties with nine councils-of-government
**planning regions** as county-equivalents for the 2022+ vintage, recoding the
county-equivalent prefix of every descendant GEOID. 9.0.0 adds a crosswalk for
this transition (#1795): `geo.crosswalk.ct_planning_region` resolves the
county / county-subdivision / tract / block-group / block recode forward and
reverse, composing with decennial transitions.

As a result, `place_history` and `geo.timeseries.longitudinal_data` now
**crosswalk** supported CT 2020↔2022 crossings instead of **raising** — land
levels as 1:1 renames, county-equivalents apportioned population-weighted with a
land-area fallback. They still raise where a mapping is genuinely unavailable
(all-water tracts, uncovered GEOIDs, integer GEOIDs without a level, and
county-level longitudinal frames, which need apportionment rather than a 1:1
relabel).

If you had code that caught the previous "CT crossing" error, that path may now
return crosswalked data instead of raising. See
[`docs/CT_2022_PLANNING_REGION_CROSSWALK.md`](CT_2022_PLANNING_REGION_CROSSWALK.md)
for the derivation and the authoritative Census sources.

---

See [`docs/FAILURE_MODES.md`](FAILURE_MODES.md) for the library's
fail-loud-over-silent-swallow policy and migration guidance for callers that
relied on old return-value behavior.
