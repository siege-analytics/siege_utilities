# Connecticut 2020→2022 planning-region crosswalk (#1795)

Connecticut replaced its eight legacy counties (FIPS `09001`–`09015`) with nine
councils-of-government **planning regions**, which the Census Bureau adopted as
county-equivalents for the **2022+ vintage** (FIPS `09110`–`09190`). Every
descendant GEOID that embeds a county-equivalent code — county, county
subdivision, tract, block group, block — changes between the 2020/2021 and
2022+ vintages. This document is the decision record for the authoritative
crosswalk that lets supported queries return crosswalked results in both
directions, composing with the decennial transitions.

- Implementation: `siege_utilities/geo/crosswalk/ct_planning_region.py`
- Vendored data + machine-readable provenance:
  `siege_utilities/geo/crosswalk/data/ct_planning_region_2022/` (`PROVENANCE.md`)
- Regenerator: `scripts/build_ct_planning_region_crosswalk.py`
- Integration points: `geo/place_history.py` and
  `geo/timeseries/longitudinal_data.py::_normalize_boundaries_multi_year`

## Authoritative source files

| File | Role | URL |
|---|---|---|
| `ct_cou_to_cousub_crosswalk.txt` | Census official county→county-subdivision crosswalk for the planning-region change. Backbone for the county-equivalent (many-to-many) and county-subdivision (1:1) recode. | `https://www2.census.gov/geo/docs/reference/ct_change/ct_cou_to_cousub_crosswalk.txt` |
| `2020_Gaz_tracts_national.zip`, `2023_Gaz_tracts_national.zip` | Old (county-prefixed) vs new (region-prefixed) tract listings; the 1:1 tract map and the water-tract edge case. | `https://www2.census.gov/geo/docs/maps-data/data/gazetteer/{2020,2023}_Gazetteer/` |
| `2020_Gaz_cousubs_national.zip` | Town land area (ALAND) for the county→region land-area allocation weight. | `https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2020_Gazetteer/` |

Context authorities: Federal Register **2020-27459** and **2022-12063**
(adoption of the planning regions as county-equivalents; block/block-group/tract
**geometry is unchanged** because the planning regions were Connecticut's 2020
PSAP participants). SHA-256 checksums and the retrieval provenance are recorded
in the vendored `PROVENANCE.md`, regenerated alongside the data.

## Vintage semantics

- **Source vintage** = 2020/2021 (legacy counties). **Target vintage** = 2022+
  (planning regions). The recode "crosses" a query whose year span straddles
  2022 (`min(from, to) < 2022 ≤ max(from, to)`).
- Because geometry did not change, each 2020 land unit maps **1:1** to a 2022
  unit: the 6-digit tract suffix (and any block-group/block descendant suffix)
  is **preserved**; only the 5-digit county-equivalent prefix changes. Verified
  empirically: the Connecticut tract-suffix *sets* are identical across the two
  gazetteers (881 distinct), with no within-region suffix collisions.

## Geography coverage

| Level | Relationship | How it is resolved |
|---|---|---|
| county subdivision (town) | 1:1 RENAMED | `cousub.csv` (Census crosswalk) |
| tract (land) | 1:1 RENAMED | `tract.csv` (gazetteer suffix match) |
| block group, block (land) | 1:1 RENAMED | derived at runtime from the tract map by nesting (a BG/block nests in exactly one tract → parent-tract prefix swap, descendant suffix preserved) |
| legacy county ↔ planning region | many-to-many (SPLIT/MERGED) | `county.csv`, with land-area allocation weights |
| all-water tracts (`9900xx`) and their descendants | **unsupported** | `unsupported_tract.csv`; the raising guard is preserved |

A blind county-code substitution is **not** sufficient: a legacy county maps to
several planning regions (e.g. Fairfield `09001` → `09120`/`09140`/`09190`), so
the correct new prefix is resolvable only through the authoritative
town/tract→region assignment.

## Allocation weighting — PENDING DECISION (do not pre-empt)

Weighting matters **only** for the many-to-many legacy-county ↔ planning-region
level (apportioning extensive counts when a county splits across regions, and
the reverse). Land units are 1:1 (weight 1.0), so the choice does not affect
them. The degenerate water-tract case is out of scope (zero population,
unsupported).

- **Decision:** the default allocation weight type for county-equivalent
  apportionment — **population-weighted** vs **housing-unit-weighted** vs
  **land-area-weighted**.
- **Candidates computed now:** all three candidate weight columns are
  populated and authoritative, each conserving to 1.0 (per source forward, per
  target reverse): `area_*` from 2020 Gazetteer town land area,
  `population_*` from 2020 PL94 P1 (total population), `housing_*` from 2020
  PL94 H1 (total housing units). Only the *default* selection is pending.
  Illustrative magnitudes (Fairfield `09001` forward): → Western CT `09190`
  is 72.7% by area, 61.7% by population, 62.3% by housing — the choice is
  material, hence the ruling.
- **Recommendation:** population-weighted default, land-area fallback when
  population is unavailable (matches `TemporalCrosswalk`'s `weight_type` default
  and the dominant demographic/political/economic use; the intensive-variable
  path already area-weights rates/medians separately).
- **Gating mechanism:** `CT_COUNTY_DEFAULT_WEIGHT_TYPE` in
  `ct_planning_region.py` is `None` until the ruling. While `None`, county-level
  CT crossings **raise** (`CTCrosswalkUnavailable`), preserving the #1437 guard;
  all other (1:1) levels crosswalk normally. Setting the constant to
  `"population"`, `"housing"` or `"land_area"` activates county apportionment —
  no other code change is required.

## Handling of incomplete or ambiguous mappings

- **All-water tracts** (`9900xx`): their per-region assignment needs
  block-level water data not present in these files; recorded as unsupported
  and left to the raising guard.
- **County many-to-many**: expressible as lineage (`place_history`) with
  conserving weights once a weight type is set, but **not** as a 1:1 relabel, so
  `longitudinal_data` raises for a county frame rather than silently dropping
  rows.
- **Integer GEOIDs without a level**: rejected up front — a lost leading zero
  cannot be restored.
- **Unknown/unresolvable level with CT-shaped GEOIDs**: fail closed (raise).
- Non-Connecticut GEOIDs and queries wholly within one CT vintage are left
  **unchanged**.

## Reverse-mapping semantics

Forward = source (earlier vintage) → target (later vintage). Reverse lineage and
reverse normalization invert the 1:1 maps directly; for the county level the
`*_reverse_weight` columns give the target's share contributed by each source
(overlap ÷ target size), so both directions conserve to 1.0.

## Composition with decennial transitions

The recode sits at the 2020↔2022 boundary. `place_history` composes it as a
lineage step: forward, after the decennial chain lands on the 2020 vintage;
reverse, before the decennial chain continues back. `longitudinal_data` applies
the decennial crosswalk and the CT relabel in the same order per direction.

## Regenerating the data

```bash
python -I scripts/build_ct_planning_region_crosswalk.py          # download + build
python -I scripts/build_ct_planning_region_crosswalk.py --offline --source-dir <cache>
```

The script re-derives every CSV and `PROVENANCE.md` from the source files above;
do not hand-edit the vendored tables.
