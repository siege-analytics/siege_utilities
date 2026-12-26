# siege_utilities fresh architecture review — December 2026 (post-baseline pass)

**Scope.** A *fresh* hostile structural pass on `develop` @ `8524f733`, gating
9.0.0 under the re-audit epic
[#2363](https://github.com/siege-analytics/siege_utilities/issues/2363) and its
sub-issue [#2385](https://github.com/siege-analytics/siege_utilities/issues/2385).

This is **not** a re-triage of #2363's already-closed findings and **not** a
re-derivation of the Dec-19 baseline (`docs/architecture/review-2026-12.md`,
which the hub has verified as largely remediated). It surfaces what is **new /
still structurally wrong beyond that baseline**, with the critical discipline:
every finding verified empirically (runtime import/behaviour on a pinned 3.11
core+shapely env), not eyeballed — because siege's lazy-import machinery makes
static reads unreliable.

Dispositions: **CORRECTNESS-BUG (9.0-BLOCK)** · **REARCH** · **SUPERSEDED** ·
**DEFER**. Effort: S ≈ hours, M ≈ a few days, L ≈ sustained.

---

## Method & what was checked clean

Started with subsystem (1) **geo** (the gravitational center, ~70k LOC), where
the richest new findings were expected and found. Verified-clean probes (no
finding):

- **Top-level + subpackage lazy import hygiene holds.** Bare `import
  siege_utilities` pulls no heavy dep (re-confirmed). Swept all 86 library
  exception classes: under a no-extras core install, the public catchable
  exceptions import without pulling an optional dep. The P0-1 `CrosswalkUnavailable`
  case (baseline) is remediated (moved to `geo/crosswalk/_exceptions.py`).
  The only residual trap, `CTCrosswalkUnavailable`
  (`geo/crosswalk/ct_planning_region.py:88`), is a subclass of the now-catchable
  base and is only raised in a pandas-present context — **noted, not filed** (moot
  in practice; co-locating it in `_exceptions.py` is a trivial future hygiene nit).
- **Network timeouts are universal.** Every `requests.*` call carries a `timeout`
  (continuation-line args); no timeout-less network call found.
- **Session/connection lifecycle is disciplined — one exception** (see F5).
- **The repo's own advisory gates pass**, including the ones not wired into CI
  (`check_broad_except`: 50 handlers, all reviewed; `check_hollow_work`: clean;
  `check_imports`: clean; `audit_public_api_surface`: no regressions). The
  codebase is genuinely disciplined — which is why the substantive new material
  is architectural coherence, not line-level bugs.

---

## Findings

### F1 · The documented `SiegeError` base hierarchy is unrealized in geo — 13 of 14 geo exception families escape `except SiegeError`

**Disposition: REARCH (9.0-coherence), effort M — product/BREAKING decision, flagged to hub.**
Tracked: [#2594](https://github.com/siege-analytics/siege_utilities/issues/2594).

9.0 ships a documented base exception hierarchy whose headline promise is "catch
the whole family with `except SiegeError`." Empirically, in geo only
`BoundaryRetrievalError` (`geo/boundary_result.py:46`, `SiegeGeoError`) honors it.
`GeocodingError`, `CensusGeocodeError`, `SpatialQueryError`, `SpatialDataError`,
`GazetteerError`, `BoundaryFetchError`, `PlaceHistoryError`, `ReconciliationError`,
`IsochroneError`, `CensusAPIError`, `OMBDelineationError`, `PlanResolutionError`,
`PlanOverlapError` all subclass stdlib types directly. `BoundaryRetrievalError`'s
own docstring names the exact hazard ("slipped past `except SiegeError` blocks") —
the fix was applied to one class and never propagated. **This is the headline
finding; the reparent is BREAKING (MRO) and has dual-base subtleties
(`LookupError`/`ValueError` cases) → hub/Dheeraj decision.**

### F2 · `geocode_addresses_with_nominatim` collapses a hard error into a no-match-shaped row (SU-1)

**Disposition: CORRECTNESS-BUG, effort S (return-contract ripple) — flagged to hub.**
Tracked: [#2595](https://github.com/siege-analytics/siege_utilities/issues/2595).

`geo/geocoding.py:461-500` catches `GeocodingError` (hard failure after retries),
logs, and emits `{"address": addr, "lat": None, "lon": None}` — byte-identical to
a genuine no-match (`get_coordinates` returns `None` for no-match). The caller
cannot distinguish "network down" from "address unmatched." Violates SU-1 ("errors
are not data"). The ABC geocoders already model this correctly (`match_quality=
"error"` rows + an `errors` list), so the right shape exists to mirror.

### F3 · Geocoder result shape + DataFrame column names diverge across providers (decision #5)

**Disposition: REARCH (decision #5), effort M — flagged to hub.**
Tracked: [#2596](https://github.com/siege-analytics/siege_utilities/issues/2596).

Two result dataclasses with different vocabularies (`GeocodingResult`
`match_quality` enum vs `CensusGeocodeResult` `match_type` free string), and two
DataFrame serializers emit different column names for the same concept:
`BatchGeocodingResult.to_dataframe()` → `lat`/`lon`
(`geo/providers/batch_geocoder.py:115`) vs
`census_geocoder.geocode_results_to_dataframe()` → `latitude`/`longitude`
(`geo/providers/census_geocoder.py:556`). A downstream join keyed on `lat`/`lon`
silently NaNs when fed the Census frame.

### F4 · Boundary providers raise non-uniform failure types — `except BoundaryFetchError` is not portable (decision #5)

**Disposition: REARCH (decision #5), effort M — flagged to hub.**
Tracked: [#2597](https://github.com/siege-analytics/siege_utilities/issues/2597).

`CensusTIGERProvider.get_boundary` raises only `BoundaryFetchError`;
`GADMProvider`/`RDHProvider` also raise bare `ValueError` (bad input) and
`ImportError` (missing geopandas), plus `RDHProvider` can propagate
`PlanResolutionError` via the `when=` temporal path. Swapping providers changes
which exceptions a caller must handle. Remediation dovetails with F1/#2594:
input-validation failures should become `BoundaryInputError`/
`BoundaryConfigurationError` (already in `geo/boundary_result.py`, under
`SiegeGeoError`).

### F5 · `CensusGazetteer` leaks its `requests.Session` (no lifecycle) — resource safety

**Disposition: CORRECTNESS/resource-safety, effort S — FIXED in PR #2593.**
Tracked: [#2598](https://github.com/siege-analytics/siege_utilities/issues/2598).

`geo/gazetteers/census_gazetteer.py:113` holds a `requests.Session` with no
`close`/`__enter__`/`__exit__`/`__del__` — the lone session-holding backend
without a lifecycle (`WikidataGazetteer`, `RedistrictingDataHubClient`, all CRM
connectors have one). Fixed by mirroring the sibling pattern + a tamper-verified
test suite ([PR #2593](https://github.com/siege-analytics/siege_utilities/pull/2593),
green on pinned 3.11 core+shapely).

---

## Theme

F1–F4 are facets of one architectural theme: **the geo provider/error surface has
not been brought onto a single catchable, interchangeable contract.** Decision #5
("pluggable providers with shared contracts: same failure mode, same return shape")
and the 9.0 base-exception-hierarchy feature are both *declared* but only
*partially realized* in geo. The remediations interlock — resolving the exception
hierarchy (#2594) is the keystone; the boundary (#2597) and geocoder (#2596)
contract unifications build on it; the SU-1 nominatim bug (#2595) and the gazetteer
leak (#2598, fixed) are the two concrete line-level defects underneath.

### F6 · Remote XML parsed with stdlib `xml.etree` — entity-expansion DoS (#31-class trust boundary); deserialization gate misses XML

**Disposition: CORRECTNESS / security-hardening (DoS), effort S — dependency decision, flagged to hub.**
Tracked: [#2600](https://github.com/siege-analytics/siege_utilities/issues/2600).

Three sites parse **remote/server-controlled** XML with stdlib
`xml.etree.ElementTree` (Python docs: *Vulnerable* to billion-laughs /
quadratic-blowup entity expansion — XXE itself is safe):
`geo/providers/omb_delineation.py:260,270` (downloaded OMB `.xlsx`),
`geo/providers/nlrb_clients.py:259` (NLRB HTTP response),
`connectors/dynamics.py:373,380` (Dynamics API paging cookie, re-parsed per page —
the most realistic trigger, multi-tenant SaaS). `check_unsafe_deserialization.py`
covers pickle/yaml but **not** `xml.etree`; `defusedxml` is not a dep. Fix:
`defusedxml` + extend the gate — adding a dep reverses omb's deliberate
"stdlib-only" stance, so it is a product/packaging decision.

---

## Adversarial pass — trust-boundary / API-surface dimensions verified CLEAN

Per the Hub-15 guardrail (hunt what the baseline missed; "finds nothing" is
suspect — dig). Each dug, each empirically verified, each a deliberate no-finding:

- **SQL identifier injection** — `snowflake_connector.py` quotes identifiers
  correctly (`'"' + text.replace('"','""') + '"'` + length/control-char
  validation, `_quote_column_identifier:51`, `_quote_object_name:150`). Clean.
- **HTML-report XSS** — `reporting/html_report.py` escapes *all* caller content
  (`html.escape` on title/subtitle/narrative/captions/notes/table cells/summary/
  glossary; `kind`/`label` escaped at `:309-310`), plus a scheme allowlist
  `_safe_href` (blocks `javascript:`/`data:`) and CSS-token sanitization. Clean.
- **Zip-slip / decompression bomb** — `files/paths.py` provides hardened
  `_safe_extractall` + `_check_zip_bounds` (byte caps); CPython's own
  `ZipFile.extract` strips `..`/absolute. Primary download path (`nces_download.py`)
  uses the safe helper. Clean.
- **Lazy exports on core installs** — resolved every subpackage `__all__` name
  under a no-extras venv: **0** non-`ImportError` breakages. The two still-trapped
  result dataclasses (`ClassificationResult`, `BivariateAnalysisResult`) are
  **documented intentional exclusions** in the #2295 closeout (heavy-container
  dataclasses whose fields *are* numpy arrays / matplotlib figures) — not a gap.
- **Deserialization (pickle/yaml)** — gated by `check_unsafe_deserialization.py`;
  no unsafe `pickle.load`/`yaml.load` in library code. Clean (XML is the one gap → F6).

## Summary table

| ID | Finding | Disposition | Effort | Issue |
|----|---------|-------------|--------|-------|
| F1 | geo exceptions escape `except SiegeError` (13/14) | REARCH (9.0-coherence) / BREAKING decision | M | #2594 |
| F2 | nominatim batch collapses error→no-match (SU-1) | CORRECTNESS-BUG | S | #2595 |
| F3 | geocoder result/column divergence | REARCH (decision #5) | M | #2596 |
| F4 | boundary provider failure-mode non-uniform | REARCH (decision #5) | M | #2597 |
| F5 | CensusGazetteer session leak | CORRECTNESS (FIXED PR #2593) | S | #2598 |
| F6 | remote XML → stdlib `xml.etree` entity-expansion DoS + gate gap | CORRECTNESS / security-hardening | S | #2600 |

**Subsystems 2–6** (connectors/CRM, survey/analytics/reporting, core-io/packaging,
testing/CI, feature-backlog): the trust-boundary, redaction, packaging, resource-safety
and API-surface probes across these subsystems came back disciplined (the repo's own
advisory gates all pass; P0-2 data-connector redaction is actively remediating via the
hash-pinned R-1846 allowlist). The substantive new material is concentrated in the geo
provider/error contract theme (F1–F4) plus the two concrete defects F5 (fixed) and F6.
