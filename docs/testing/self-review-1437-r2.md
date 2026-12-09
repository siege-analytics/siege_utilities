# Self-review: CT 2022 recode guard for county subdivisions and integer GEOIDs (#1437, #1869)

Review-Tier: C. Library behavior changes for callers (new `ValueError` cases), recorded as BREAKING with a migration note.

## Assumptions

- Goal source: the remainder of #1437, "raise or warn when a CT county-equivalent or descendant GEOID crosses 2022", and #1869, its precise sub-ticket for county subdivisions. #1796 (in 7.0.0) took the "at minimum raise" option for county, tract, block group and block; the crosswalk itself stays deferred to #1795.
- Gaps on develop `b81b876c` (`geo/place_history.py:45-48`, `:86-91`): `cousub` is not a recoded level, the GEOID-shape check accepts lengths 5, 11, 12 and 15 only, and a non-string (integer) GEOID is skipped. `tests/test_1437_ct_2022_boundary_guard.py:45` asserted that `0900100100` passes through unchanged.
- #1869 acceptance, followed as written: `cousub` and its aliases become a recoded level; 10-digit CT GEOIDs join the shape inference; `place_history("0900100100", 2020, 2023)` raises; a non-CT cousub and a CT cousub within one vintage do not; `_normalize_boundaries_multi_year` raises for CT cousub frames crossing 2022; the old expectation is inverted with a CHANGELOG note.
- Integer GEOIDs, ruled for this change: with a known geography level, pad with `str(int).zfill(<level's geoid_length>)` from `CANONICAL_GEOGRAPHIC_LEVELS`; with no level, raise a `ValueError` naming the ambiguity. A 10-digit integer can be a CT tract without its leading zero or a 10-digit county subdivision, so the shape alone cannot decide. The check still runs only when the year pair crosses 2022.
- Scope: only `geo/place_history.py`, its test file and the CHANGELOG. `_normalize_boundaries_multi_year` in `geo/timeseries/longitudinal_data.py` already calls this guard with its geography level, so it gains the fix without changes there.
- Pre-author-inventory: the two callers of `_raise_for_ct_2022_crossing` (`place_history` without a level, `_normalize_boundaries_multi_year` with one); the eight test files that use `place_history` or the normalizer; no notebook or user doc calls them.

## Test plan

- `tests/test_1437_ct_2022_boundary_guard.py`: CT cousub crossings raise in `place_history` (old and new county codes, both directions); a non-CT cousub and CT cousubs within one side of 2022 pass; the cousub level and its two aliases raise in normalization; an integer GEOID with no level raises as ambiguous; integer CT GEOIDs with a known level (tract, county, cousub and its alias, block group) are caught; integer non-CT GEOIDs with a level pass; an integer outside the crossing window is not checked; an integer GEOID column in normalization is caught through the frame's level; a non-CT cousub frame passes normalization.
- Red first on develop's code, then the eight related test files.

## Findings

| Check | Result |
|---|---|
| Updated test file on develop `b81b876c`'s code | 14 failed, 136 passed: the cousub crossings (4), the integer cases (6), the integer normalization case and the three cousub level aliases |
| Same file with the fix | 150 passed |
| Eight related files plus the aligner and timeseries tests | 410 passed |
| Exception contracts | 0 unlisted, 0 stale (the level lookup checks `validate_geographic_level` first instead of catching `ValueError`, so no new fallback handler) |
| Other `scripts/check_*` guards, flake8 ratchet rules | pass or match develop |

## Independent review

Pending. The independent review of this head will be posted on the pull request.

## Lead review

Reverting the commit restores 7.0.0 behavior. No claim here exceeds what was observed.
