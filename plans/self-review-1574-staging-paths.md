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
5. A directory rename is atomic within one HDFS namespace, and is a copy
   followed by a delete, not atomic, on object stores such as S3A, GCS and
   Azure Blob. Hadoop's local filesystem renames with rename(2) but falls
   back to a file-by-file copy when that fails, for example across mounts,
   and two local mounts are the same Hadoop filesystem. So on the local
   filesystem the staged output is first moved into a hidden sibling of the
   destination, `.<name>_staging_<uuid>`, and the destination is then
   replaced by a rename within its own directory, as 6.0.0 did (#1509). The
   docstring and CHANGELOG state this per filesystem class.
6. Replacing a destination follows develop: a non-empty destination's backup
   is kept, an empty destination directory is replaced without a backup, and
   a file at the destination raises before anything is published.

## Test plan

- Red before: on develop's code, the current
  `tests/test_atomic_write_with_staging_hadoop_fs.py` fails 85 of its 101
  tests (16 pass), because the Spark double writes to a separate Hadoop root
  and develop looks at the driver's path. (At head `2d850b1d`, before the
  two `#`/`?` refusing-mode tests were added, it was 83 of 99.) Measured by
  replacing only the module with develop's
  (`git restore --source=21281e20 --worktree siege_utilities/distributed/spark_utils.py`),
  running `python -m pytest -p no:cacheprovider --no-cov -q
  tests/test_atomic_write_with_staging_hadoop_fs.py`, and restoring it with
  `git restore --source=HEAD --worktree siege_utilities/distributed/spark_utils.py`.
  The "48 of 62" stated at earlier heads is withdrawn: its run was not
  recorded and it does not match the 78-case version of this file at those
  heads, on which the independent reviewer measured 64 failed and 14
  passed. `tests/test_1840_staging_ownership.py` (also 78 cases) is a parity
  file, not a red-first file: run the same way against develop's module it
  gives 78 passed, 0 failed, because develop already had the #1840 rules on
  the local filesystem and the file's Hadoop double runs on `file://`.
- The 78 tests of `tests/test_1840_staging_ownership.py` keep every test body
  and assertion. Only the `_df` helper changes, from a `Mock` DataFrame to one
  with a JVM-shaped session over the disk-backed Hadoop double on `file://`.
  All 78 pass, including 10 tests that use real Spark on the local
  filesystem.
- The Hadoop-filesystem test file covers promotion on HDFS, S3A, ABFS and DBFS
  paths and on `file:` URIs; ownership of the staging directory, including a
  relative path resolved against the filesystem's working directory and
  `file:` URIs containing `#` or `?`; a refusing mode reading a `file:`
  destination containing `#` or `?`; both not-empty delete behaviours;
  root-removal errors after success and after a failure; narrow not-empty
  detection; overlap checks on qualified paths; backup retention; symbolic
  link destinations; the local copy fallback, with a reader's view recorded
  after every copied file; and five real-Spark cases. It has 101 tests, all
  passing.
- `tests/test_atomic_write_review_regressions.py` again carries develop's
  #1509 test `test_staging_copy_failure_preserves_destination` (the copy into
  the hidden sibling fails part-way and the destination is untouched) and
  develop's assertion that the published directory's parent is the
  destination's parent.
- Mutants: sixteen single-line mutants, each recorded exactly in the
  Mutants section below. Fifteen are killed and one survives. They replace
  the mutant counts given at earlier heads and in the `2d850b1d` commit
  message (16, 65, 12, 6, 2, 1, 1 and 1). Those were run on mostly
  unrecorded forms of the edits, some with the real-Spark tests excluded,
  so they are withdrawn.
- Wider set, 29 files, run at head `2d850b1d` with
  `python -m pytest -q -p no:cacheprovider --no-cov -rf --tb=line` and these
  files under `tests/`: `test_1413_spark_to_geopandas_crs.py`,
  `test_1463_sparkengine_nearest_rowid.py`,
  `test_1476_case_variant_spark_options.py`,
  `test_1479_spark_join_collisions.py`, `test_1483_spark_jdbc_cve.py`,
  `test_1838_1839_spark_write_modes.py`, `test_1840_staging_ownership.py`,
  `test_1852_spark_apportion_crs.py`, `test_1852_spark_from_geodataframe.py`,
  `test_1852_spark_join_types.py`, `test_atomic_cache_writes.py`,
  `test_atomic_write_failures.py`, `test_atomic_write_guard.py`,
  `test_atomic_write_review_regressions.py`,
  `test_atomic_write_with_staging_hadoop_fs.py`, `test_distributed.py`,
  `test_distributed_bool_pivot_contract.py`,
  `test_distributed_hdfs_canonical_contracts.py`,
  `test_distributed_spark_canonical_contracts.py`,
  `test_distributed_summary_canonical_contracts.py`,
  `test_distributed_transform_canonical_contracts.py`,
  `test_distributed_validate_geometry_contract.py`,
  `test_distributed_write_canonical_contracts.py`,
  `test_spark_engine_contract_consensus.py`, `test_sql_safety_spark.py`,
  `test_public_api_surface.py`, `test_backward_compat.py`,
  `test_exception_contract_sites.py` and `test_exception_contracts.py`.
  Result: 1036 passed, 6 skipped and 2 failed. The 2 failures are
  `test_distributed.py::TestHDFSConfigMethods::test_get_cache_path` and
  `test_distributed.py::TestAbstractHDFSOperationsInit::test_sets_up_cache_paths`,
  macOS `/private/tmp` path comparisons that fail the same way on develop.
- No live HDFS, S3, ABFS or DBFS cluster was used, and no rename across two
  real mounts; the cross-mount copy fallback is forced with a 0555 directory
  mode in the real-Spark test and modelled in the filesystem double.

## Mutants

Each mutant replaces one line of `siege_utilities/distributed/spark_utils.py`
at `2d850b1d` (blob `51c6ca8c`); the original and mutant lines are given
verbatim, without their leading indentation, which the mutant keeps. After
each mutant the line was put back and `git diff --stat` was empty before
the next one; after the last, `git hash-object` of the file equalled
`git rev-parse 2d850b1d:siege_utilities/distributed/spark_utils.py`
(`51c6ca8c`). Every mutant was run from the repository root with:

`python -m pytest -p no:cacheprovider --no-cov -q --tb=no tests/test_1840_staging_ownership.py tests/test_atomic_write_with_staging_hadoop_fs.py tests/test_atomic_write_review_regressions.py tests/test_distributed_write_canonical_contracts.py`

That is 200 tests, real-Spark tests included; all 200 pass on the
unmutated file. These runs were made at `796fd680`, before the two
refusing-mode `#`/`?` tests were added. After they were added (202 tests),
M2b was run again with the same command, and its result is given in the
M2b row; the other rows keep their 200-test results.

| Mutant | Point | Line | Original | Mutant | Result |
|---|---|---|---|---|---|
| M1 | F1 | `:1395` | `if is_local_fs:` | `if False:` | 12 failed, 188 passed |
| M2 | F2 | `:1336` | `local_root = staging_root.toUri().getPath()` | `local_root = _driver_local_path(staging_directory)` | 2 failed, 198 passed |
| M2b | F2 | `:1108` | `return re.sub(r'^file:(//[^/]*)?', '', text, flags=re.IGNORECASE) or '/'` | `return urllib.parse.urlsplit(text).path or '/'` | 0 failed, 200 passed before the new tests (survived); 2 failed, 200 passed of 202 with them |
| M3 | F3 | `:1382` | `if (is_local_fs and os.path.islink(local_final)` | `if (False and os.path.islink(local_final)` | 2 failed, 198 passed |
| M4 | F5 | `:1438` | `if empty_destination_mode is not None:` | `if False:` | 1 failed, 199 passed |
| M5 | (b) | `:1319` | `work = fs.makeQualified(hadoop_path(work_directory))` | `work = staging_root` | 81 failed, 119 passed |
| M6 | (c) | `:1468` | `_hadoop_remove_dir_if_empty(fs, staging_root)` | `_hadoop_delete_if_exists(fs, staging_root)` | 5 failed, 195 passed |
| M7 | F4.1 | `:1351` | `created_staging_root = not fs.exists(staging_root)` | `created_staging_root = True` | 1 failed, 199 passed |
| M8 | F4.2 | `:1347` | `if fs.exists(staging_root) and not fs.isDirectory(staging_root):` | `if False and fs.exists(staging_root) and not fs.isDirectory(staging_root):` | 1 failed, 199 passed |
| M9 | F4.3 | `:1323` | `for ancestor, descendant in ((final, staging_root), (work, final)):` | `for ancestor, descendant in ((final, staging_root),):` | 1 failed, 199 passed |
| M10 | F4.4 | `:1299` | `os.path.lexists(local_final)` | `False` | 0 failed, 200 passed (survives) |
| M11 | F4.5 | `:1296` | `if is_local_fs and not exists:` | `if not exists:` | 1 failed, 199 passed |
| M12 | F4.6 | `:1045` | `raise FileNotFoundError(f'Writer did not create its output directory: {directory.toString()}')` | `raise OSError(f'Writer did not create its output directory: {directory.toString()}')` | 1 failed, 199 passed |
| M13 | F4.7 | `:1029` | `if fs.exists(destination):` | `if False and fs.exists(destination):` | 1 failed, 199 passed |
| M14 | F4.8 | `:1035` | `if fs.exists(source) or not fs.exists(destination):` | `if False and (fs.exists(source) or not fs.exists(destination)):` | 1 failed, 199 passed |
| M15 | F4.9 | `:1374` | `if not fs.mkdirs(final.getParent()):` | `if False and not fs.mkdirs(final.getParent()):` | 1 failed, 199 passed |

M2b survived the first run. Local ownership now uses the qualified Hadoop
path (`:1336`, M2), so `_driver_local_path` is reached only by the
refusing modes' driver-local existence readings (`:1297`), after
`fs.exists` has said the destination is absent, and no test exercised a
`file:` destination containing `#` or `?` there.
`hfs::test_refusing_mode_reads_a_file_uri_destination_with_hash_or_question_mark`
(`#` and `?`) now does. It creates `<tmp>/run` and publishes with
`errorifexists` to the absent `file://<tmp>/run#1/out` (or `run?1/out`). On
this head that publishes; under M2b the destination reads as `<tmp>/run`,
which exists, so the call raises `FileExistsError` and both cases fail.

One mutant survives:

- M10. By my reading this mutant is equivalent: whenever
  `os.path.lexists(local_final)` is true, the `normpath` reading (`:1302`)
  names the same entry, or the `realpath` reading (`:1306`) resolves the
  same OS path. The line is kept as develop has it.

## Review point map

Code lines are in `siege_utilities/distributed/spark_utils.py` at
`2d850b1d`; later commits on this branch do not change that file. Tests are
named as `file::test`, where `1840` is
`tests/test_1840_staging_ownership.py`, `hfs` is
`tests/test_atomic_write_with_staging_hadoop_fs.py` and `rr` is
`tests/test_atomic_write_review_regressions.py`. "Kill" names the mutant
from the Mutants section and the number of the 200 tests it fails. The points (a) to (e) are the merge requirements set before the
merge, and ROW 7 is the ruling that destination replacement matches develop.

| Point | Code | Tests | Kill |
|---|---|---|---|
| (a) No recursive delete of the staging path before the write | Nothing is deleted between mode validation `:1269-1274`, the refusal check `:1294-1315`, the child name `:1318`, the overlap check `:1323-1328`, ownership `:1332-1353` and `writer.save` `:1371` | `1840::test_writer_failure_keeps_caller_sentinel`, `1840::test_success_keeps_caller_sentinel_and_publishes_only_new_output`, `1840::test_real_spark_write_keeps_caller_staging_contents`, `hfs::test_existing_caller_staging_contents_are_never_deleted` | not re-measured in this pass |
| (b) Spark writes into the uuid child, and only the child is promoted | child `:1318`, write `:1371`; on `file:` child to hidden sibling `:1401-1405`; publish `:1421` | `1840::test_spark_writes_to_unique_child_of_staging`, `1840::test_success_keeps_caller_sentinel_and_publishes_only_new_output`, `hfs::test_mode_is_honoured_at_the_destination_and_staging_contents_are_kept` | M5: 81 |
| (c) `finally` deletes only the child (and the hidden sibling); the staging directory is removed only if created, never recursively | `:1458-1465`; `:1466-1474`; non-recursive helper `:1082-1099` | `1840::test_staging_created_by_call_keeps_another_writers_file`, `1840::test_existing_empty_caller_staging_is_left_in_place`, `hfs::test_created_staging_root_with_other_content_is_left_in_place`, `hfs::test_real_spark_created_staging_root_with_other_content_is_left_in_place` | M6: 5 |
| (d) Mode validation and refusals as #2049/#1838/#1839 on develop | validation `:1269-1274`; `fs.exists` plus develop's three local readings `:1294-1315`; writer mode `:1363` | `1840::test_unsupported_mode_is_rejected_before_anything_is_written`, `1840::test_error_modes_refuse_an_existing_destination`, `1840::test_ignore_mode_leaves_an_existing_destination_untouched`, `1840::test_refusing_modes_see_*` (5 tests), `1840::test_real_spark_*` mode tests | not re-measured in this pass |
| (e) #2049's 78 ownership tests kept and green | `tests/test_1840_staging_ownership.py`: only the `_df` helper and imports differ from develop | all 78 pass, 10 of them on real Spark | n/a |
| ROW 7 Destination replacement matches develop | file at destination raises `:1377-1381`; empty destination removed non-recursively, non-empty renamed to a kept backup `:1406-1419`; restore on failure `:1424-1439`; kept backup logged `:1447-1448` | `hfs::test_success_publishes_partitions_and_keeps_a_nonempty_backup`, `hfs::test_replaced_nonempty_destination_backup_is_kept`, `hfs::test_real_spark_overwrite_keeps_a_backup_of_a_nonempty_destination`, `hfs::test_publish_failure_puts_back_a_removed_empty_destination`, `rr::test_staging_publishes_all_parts_together` | not re-measured in this pass |
| F1 Local promotion not atomic across mounts | hidden sibling `:1395-1405`; same-directory publish `:1421`; sibling removed in `finally` `:1458` | `hfs::test_local_copy_fallback_never_shows_a_partial_destination`, `hfs::test_real_spark_copy_fallback_never_shows_a_partial_destination`, `rr::test_staging_copy_failure_preserves_destination` (restored from develop), `rr::test_staging_publishes_all_parts_together` (parent assertion restored; rename and copy) | M1: 12 |
| F2 Ownership decided on a different path than the one removed | `os.makedirs` on the qualified path `:1336`; `file:` reading keeps `#` and `?` `:1102-1109` | `hfs::test_relative_staging_path_uses_the_filesystem_working_directory` (2), `hfs::test_file_uri_with_hash_or_question_mark_keeps_caller_staging` (2), `hfs::test_real_spark_file_uri_with_hash_or_question_mark_keeps_caller_staging` (2), `hfs::test_refusing_mode_reads_a_file_uri_destination_with_hash_or_question_mark` (2) | M2: 2; M2b: 2 (of 202) |
| F3 Symbolic link to an empty directory replaced | `:1382-1390` | `hfs::test_symlink_destination_that_is_not_a_nonempty_directory_raises` (empty directory, dangling, file), `hfs::test_symlink_to_a_nonempty_directory_is_moved_aside_as_the_backup` | M3: 2 |
| F4.1 Non-local "created" forced to True | `:1351` | `hfs::test_existing_empty_caller_staging_is_kept_on_a_hadoop_filesystem` | M7: 1 |
| F4.2 Non-local "staging path is a file" check | `:1347-1350` | `hfs::test_staging_path_that_is_a_file_raises_on_a_hadoop_filesystem` | M8: 1 |
| F4.3 Destination inside this call's child | `(work, final)` pair `:1323` | `hfs::test_destination_inside_this_calls_child_raises` | M9: 1 |
| F4.4 First `os.path.lexists(local_final)` reading | `:1299` | none; kept verbatim from develop | M10 survives. By my reading it is equivalent: when it is true, the `normpath` reading `:1302` names the same entry or the `realpath` reading `:1306` resolves the same OS path |
| F4.5 Driver-local readings on a non-local filesystem | `is_local_fs` guard `:1296` | `hfs::test_driver_path_is_ignored_for_a_hadoop_destination` | M11: 1 |
| F4.6 Writer that created nothing | `FileNotFoundError` `:1045` | `hfs::test_writer_that_creates_nothing_gets_file_not_found` | M12: 1 |
| F4.7 Rename refuses an existing destination | `:1029-1030` | `hfs::test_rename_refuses_an_existing_destination` | M13: 1 |
| F4.8 Rename postcondition | `:1035-1038` | `hfs::test_rename_checks_its_postcondition` | M14: 1 |
| F4.9 Destination parent created | `:1374-1375` | `hfs::test_destination_parent_is_created` | M15: 1 |
| F5 Undisclosed behaviour changes | lexical `..` publishing, root-removal errors after success (`:1466-1471`), and `shutil`/`tempfile` no longer being module attributes are now CHANGELOG bullets; an empty destination's mode is restored `:1410`, `:1438-1439` | `hfs::test_other_root_removal_errors_propagate_after_success`, `hfs::test_publish_failure_restores_an_empty_destination_with_its_mode` | M4: 1 |
| F6 Not-empty detection matches text | unchanged `:1069-1079`, `:1090-1095`; an unrecognised text propagates and nothing is deleted | `hfs::test_not_empty_detection_is_narrow` | no change made; S3A, ABFS, GCS and DBFS texts unchecked |
| F7 Counts did not reproduce | counts in this file's test plan, measured on this tree, each tied to its file version | n/a | n/a |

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
   Opt-in removal after a verified promotion is deferred to #2059.
4. Seven branch tests asserted the pre-merge behaviour or keyed on the
   staging directory's name. They now match the child or assert develop's rules;
   each change is listed in the merge commit message.
5. The local API-contract comparison was not run; exact-head CI's contract
   job is the evidence. Reading the code, neither public signature changes.
6. The first independent review of the merged tree found that local
   promotion was not atomic across mounts: Hadoop's local rename copied file
   by file straight into the destination, and a reader saw it empty and
   partly filled. The claim of local atomicity was wrong, and 6.0.0's #1509
   guarantee had been dropped without mention. Resolved: the output is moved
   into a hidden sibling of the destination first, develop's #1509 test and
   assertion are restored, and a real-Spark test with a concurrent reader
   checks that no partial destination is ever seen.
7. The same review found that local ownership was decided on the driver's
   spelling of the staging path but removal used Hadoop's, which differ for a
   relative path after a change of directory and for `file:` URIs containing
   `#` or `?`. Resolved: both use the qualified Hadoop path.
8. It also found that a destination that is a symbolic link to an empty
   directory was replaced, where 6.0.0 raised; resolved as in 6.0.0. Further
   behaviour changes it listed are now in the CHANGELOG: `..` spellings
   publish at their lexical reading, root-removal errors after success
   propagate, and `shutil` and `tempfile` are no longer module attributes. An
   empty destination put back after a failed publish keeps its permissions
   on the local filesystem.

## Independent review

The first review of the merged tree failed on finding 6. This revision
addresses findings 6 to 8. Independent hostile review of the merged code:
FAIL at a72b344e; the re-review at this head is in progress. The hub posts
the review record on this PR before enqueue.
