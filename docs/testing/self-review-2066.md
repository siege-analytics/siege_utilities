# Self-review: export CrosswalkUnavailable from siege_utilities.geo and pin its __all__ entry (#2066)

Review-Tier: B. One added public export (one name in the `siege_utilities.geo` lazy registry), a CHANGELOG correction, a new test file and this artifact. No behavior change to any existing call.

## Assumptions

- Goal source: ticket #2066. `CrosswalkUnavailable`, added by #1775 (#1408), was importable from `siege_utilities.geo.crosswalk` but not from `siege_utilities.geo`, where `get_crosswalk`, `apply_crosswalk`, `normalize_to_year` and `CrosswalkClient` are exported; and nothing pinned its entry in the crosswalk package's `__all__`.
- Done when (from the ticket): `from siege_utilities.geo import CrosswalkUnavailable` works and is the same object as `siege_utilities.geo.crosswalk.CrosswalkUnavailable`, exported wherever the sibling crosswalk functions are; tests pin the package `__all__` entry and the `siege_utilities.geo` export, each failing if its entry is removed; the CHANGELOG `[Unreleased]` #1408 entry and migration note give the import location truthfully; the public API contract reflects the added export.
- Base: develop `eece43b1`, which contains #1775.
- Pre-author-inventory: the sibling functions are exported in exactly two places, found by searching the package for the quoted names: `siege_utilities/geo/crosswalk/__init__.py` (already exported `CrosswalkUnavailable`) and the `siege_utilities.geo` lazy registry, whose keys are also `siege_utilities.geo.__all__`. The top-level `siege_utilities` package does not re-export crosswalk names.

## Test plan

- New `tests/test_2066_crosswalk_unavailable_export.py`: the crosswalk package `__all__` lists `CrosswalkUnavailable`; `siege_utilities.geo.__all__` lists it with its siblings; the `siege_utilities.geo`, package and client names are one class, a `ValueError` subclass.
- Mutants, each applied alone by an exact single-match edit, with the original file text written back afterwards:
  - mA: remove `'CrosswalkUnavailable'` from `siege_utilities/geo/crosswalk/__init__.py` `__all__`.
  - mB: remove `'CrosswalkUnavailable'` from the `siege_utilities.geo` crosswalk registry.
- Public API contract with `--release-impact`, baseline develop `eece43b1` and candidate this branch.

## Findings

| Check | Result |
|---|---|
| New pins plus `test_geo_crosswalk_review_1408.py` on the branch | 5 passed |
| Under mA | 1 failed (`test_crosswalk_package_all_lists_crosswalk_unavailable`); the existing #1408 test stays green, as the ticket's falsifier says |
| Under mB | 2 failed (the `siege_utilities.geo` `__all__` pin and the identity test) |
| Public API contract, default package `siege_utilities` | 338 symbols, 0 added, 0 removed; PASS at minor. It does not track `siege_utilities.geo` names |
| Public API contract, `--package siege_utilities.geo` | 353 to 354 symbols, 1 added (`CrosswalkUnavailable`), 0 removed, 0 signature changes; PASS at minor; FAIL at patch ("Patch release cannot add symbols") as expected |
| New pins plus 32 crosswalk, areal, longitudinal and timeseries files | 1235 passed, 37 skipped |
| Lazy-import and introspection tests, public API surface tests | 293 passed, 3 failed; the same 3 fail on develop because `geopy` is not installed locally |
| check_lazy_imports, exception contracts (0 unlisted, 0 stale), broad except, secrets, hygiene | pass |
| flake8 with the ratchet rules on the changed Python files | clean |
| Error-path coverage | flags `geo/_geographic_crs.py` and `reporting/_brand_colors.py`, both unchanged from develop |

## Independent review

Pending. The independent review of this head will be posted on the pull request.

## Lead review

Additive: one exported name and its pins. Reverting the commit removes the export and nothing else. No claim here exceeds what was observed.
