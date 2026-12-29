# Per-module geo mutation configs (#2673, part of #2655)

These 33 single-module cosmic-ray configs are the SCORING UNIT for the geo
crosswalk+misc slice (they replace the under-scoped group-geo-crosswalk.toml /
group-geo-misc.toml for ratcheting). Each module's test-command is the
FULL-SUITE-derived covering set (coverage --cov-context=test over every
geo-referencing test ∪ grep-reference), minus 3 baseline-erroring files
(test_2312_django_providers_postgis, test_geoid_validator,
test_rdh_precinct_loader — require services unavailable in the proof lane).
`-p no:randomly` pins a deterministic, baseline-green order. Run one per
worktree, serially, via mutation/run.sh.
