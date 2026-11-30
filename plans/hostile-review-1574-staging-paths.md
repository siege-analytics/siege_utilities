---
ticket_refs:
  - siege-analytics/siege_utilities#1574: summarized in the self-review ticket comment
---

# Hostile review: #1574 / PR #1739 staging paths (superseded)

The earlier hostile review in this file was of the branch before it was
merged with develop `21281e20`. It reviewed `create_unique_staging_directory`
path shapes and the original promotion, which cleared the caller's staging
directory and deleted backups. That promotion design was replaced in the
merge (commit `0a77e474`), so its findings no longer describe the code and
are not repeated here as if they applied.

## Assumptions

The merged design is described in `plans/self-review-1574-staging-paths.md`.

## Test plan

See `plans/self-review-1574-staging-paths.md`.

## Findings

Still applicable from the earlier review, because `create_unique_staging_directory`
is carried over with only a docstring addition: a scheme of two or more characters is a URI and
nothing is created on the driver; a URI held in a `pathlib.Path` raises
`ValueError`; a URI with no authority or non-root path raises `ValueError`;
and a one-letter drive prefix such as `C:/` stays local. The tests for these
cases are in `tests/test_atomic_write_with_staging_hadoop_fs.py`.

No hostile review of the merged promotion code has been recorded in this
file.

## Independent review

Pending; the independent reviewer's record will be linked from #1574.
