---
ticket_refs:
  - siege-analytics/siege_utilities#1574: earlier self-review comment https://github.com/siege-analytics/siege_utilities/issues/1574#issuecomment-6651165898 (pre-merge design, superseded by this file)
---

# Self-review: #1574 / PR #1739, Hadoop-FS promotion merged with staging ownership

This file describes the branch as merged with develop `21281e20` (merge commit
`0a77e474`). The earlier version described the branch before that merge, when
`atomic_write_with_staging` cleared the caller's staging directory, applied
`mode` only to the staging write and deleted the previous destination's
backup. Develop has since adopted the #1840 ownership rules and the
#1838/#1839/#1840 save-mode rules, and the merge keeps them, so that
description no longer applies.

Goal source: https://github.com/siege-analytics/siege_utilities/issues/1574 ("Done when")
Review-Tier: C

## Assumptions

1. Spark resolves the paths it is given through Hadoop: `fs.defaultFS` for a
   scheme-less path, or the URI's scheme. Promotion must therefore use the
   same Hadoop filesystem, obtained from the DataFrame's JVM-backed Spark
   session, and not the driver's local disk.
2. The #1840 rules on develop stay in force. Spark writes into a new child,
   `<staging_directory>/staging_<uuid4hex>`, only that child is promoted and
   deleted, and the staging directory itself is removed only if this call
   created it, and then only with a non-recursive delete.
3. Hadoop's non-recursive delete refuses a non-empty directory either by
   returning False or by raising (for example
   `PathIsNotEmptyDirectoryException`), depending on the filesystem. Both mean
   another writer's content is there and the directory stays.
4. Hadoop has no exclusive mkdir. On the local filesystem `os.makedirs`
   decides whether the call created the staging directory, as on develop; on
   other filesystems it is an existence check before `mkdirs`, a race that the
   non-recursive delete keeps safe.
5. A directory rename is atomic on HDFS and the local filesystem, and is a
   copy followed by a delete, not atomic, on object stores such as S3A, GCS
   and Azure Blob. The docstring and CHANGELOG state this per filesystem
   class.
6. Replacing a destination follows develop: a non-empty destination's backup
   is kept, an empty destination directory is replaced without a backup, and
   a file at the destination raises before anything is published.

## Test plan

- Red before: on develop's code, `tests/test_atomic_write_with_staging_hadoop_fs.py`
  fails 48 of 62 tests, because the Spark double writes to a separate Hadoop
  root and develop looks at the driver's path.
- The 78 tests of `tests/test_1840_staging_ownership.py` keep every test body
  and assertion. Only the `_df` helper changes, from a `Mock` DataFrame to one
  with a JVM-shaped session over the disk-backed Hadoop double on `file://`.
  All 78 pass, including 10 tests that use real Spark on the local
  filesystem.
- The Hadoop-filesystem test file covers promotion on HDFS, S3A, ABFS and DBFS
  paths and on `file:` URIs; ownership of the staging directory; both
  not-empty delete behaviours; root-removal errors after success and after a
  failure; narrow not-empty detection; overlap checks on qualified paths;
  backup retention; and two real-Spark cases. It has 78 tests, all passing.
- Mutants on the merged tree: a recursive delete of the staging directory in
  `finally` fails 12 tests, and promoting the staging directory instead of
  the child fails 50.
- Wider set, 29 distributed, Spark, atomic-write, public API, backward
  compatibility and exception-contract files: 1010 passed, 6 skipped and 2
  failed. The 2 failures are macOS `/private/tmp` cache-path tests in
  `tests/test_distributed.py` that fail the same way on develop.
- No live HDFS, S3, ABFS or DBFS cluster was used.

## Findings

1. The branch's original promotion cleared the caller's staging directory
   before the write and deleted it recursively afterwards. Resolved: only the
   call's child is written, promoted and deleted.
2. The branch's original `mode` text said the destination was replaced
   regardless of `mode`. Resolved: develop's validation and its
   error/errorifexists/ignore refusals are kept, read through the Hadoop
   filesystem and, on the local filesystem, also through develop's three
   `os.path.lexists` readings.
3. The branch's original promotion deleted the previous destination's backup
   after a verified success. Resolved: the backup is kept, as on develop.
4. Seven branch tests asserted the pre-merge behaviour or keyed on the
   staging directory's name. They now match the child or assert develop's rules;
   each change is listed in the merge commit message.
5. The local API-contract comparison was not run; exact-head CI's contract
   job is the evidence. Reading the code, neither public signature changes.

## Independent review

Pending; the independent reviewer's record will be linked from #1574.
