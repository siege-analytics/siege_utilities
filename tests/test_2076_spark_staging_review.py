"""Remaining review notes after #1739 (#2076): kill the four surviving
mutants in ``atomic_write_with_staging``, characterise the empty-destination
window, and pin the long-name and unwritable-parent behaviours.

All tests drive the disk-backed Hadoop doubles (no Spark/JVM), the same
harness #1509/#1739 used. Each mutant test is written so that reverting the
single line it guards leaves it RED (recorded inline).
"""

import os
import re
import stat
from pathlib import Path

import pytest

from siege_utilities.distributed import spark_utils
from tests.hadoop_fs_support import HadoopFileSystem, dataframe


class ThreePartWriter:
    """A Spark-writer double that emits three real part files."""

    def mode(self, mode):
        return self

    def format(self, file_format):
        return self

    def option(self, key, value):
        return self

    def save(self, destination):
        Path(destination).mkdir(parents=True, exist_ok=True)
        for index in range(3):
            (Path(destination) / f"part-{index}.csv").write_text(f"id\n{index}\n")


# --- item 1a: the staging child name is unique per write ----------------------

def test_staging_child_name_is_unique_per_write(tmp_path):
    """The Spark write lands in ``staging_<uuid4hex>`` inside the caller's
    staging directory, a fresh name every call. MUTANT (reverting the uuid to a
    constant, e.g. ``staging_fixed``): the regex and the inequality below both
    fail."""
    staging = tmp_path / "staging"
    saved = []

    class RecordingWriter(ThreePartWriter):
        def save(self, destination):
            saved.append(destination)
            super().save(destination)

    spark_utils.atomic_write_with_staging(
        dataframe(HadoopFileSystem("file://"), RecordingWriter()),
        str(tmp_path / "final-a"), str(staging),
    )
    spark_utils.atomic_write_with_staging(
        dataframe(HadoopFileSystem("file://"), RecordingWriter()),
        str(tmp_path / "final-b"), str(staging),
    )

    names = [Path(s).name for s in saved]
    assert len(names) == 2
    assert all(re.fullmatch(r"staging_[0-9a-f]{32}", n) for n in names), names
    assert names[0] != names[1]  # a fresh child per write, not a constant
    # Each child sits under the caller's staging directory.
    assert all(Path(s).parent == staging for s in saved)


# --- item 1b: BOTH halves of the post-publish check (names AND sizes) ---------

@pytest.mark.parametrize("corruption", ["size", "name"])
def test_post_publish_check_rejects_name_or_size_drift(tmp_path, corruption):
    """After promotion the inventory of the destination must equal the staged
    inventory by BOTH file name and file size. A filesystem that silently
    perturbs the promoted output on either axis must be caught.

    MUTANT (comparing only names, i.e. ``.keys()``): the ``size`` case slips
    through. MUTANT (comparing only sizes): the ``name`` case slips through.
    Both must raise, so both halves of ``!= staged_files`` are load-bearing."""

    class DriftingFS(HadoopFileSystem):
        def rename(self, source, destination):
            ok = super().rename(source, destination)
            # Perturb only the final publish (sibling -> destination named
            # 'final'), after the move, so the post-publish inventory drifts.
            if ok and destination.getName() == "final":
                part = self.local(destination) / "part-0.csv"
                if part.exists():
                    if corruption == "size":
                        part.write_text(part.read_text() + "EXTRA")
                    else:
                        part.rename(part.with_name("renamed-0.csv"))
            return ok

    with pytest.raises(OSError, match="differ from staging"):
        spark_utils.atomic_write_with_staging(
            dataframe(DriftingFS("file://"), ThreePartWriter()),
            str(tmp_path / "final"), str(tmp_path / "staging"),
        )


# --- item 1c: the permission mask keeps the high bits (setgid etc.) -----------

def test_empty_destination_permissions_restored_with_high_bits(tmp_path):
    """When an empty destination is removed and promotion then fails, recovery
    recreates it with its ORIGINAL permission bits, including the setgid/setuid
    high bits captured by ``st_mode & 0o7777``.

    MUTANT (``& 0o777`` instead of ``& 0o7777``): the setgid bit is dropped, so
    the recreated directory is 0o0750 and this assertion fails."""
    final = tmp_path / "final"
    final.mkdir()
    final.chmod(0o2750)  # setgid + rwxr-x---
    original_mode = stat.S_IMODE(final.stat().st_mode)
    assert original_mode & 0o7000, "test precondition: a high bit must be set"

    class FailPublishFS(HadoopFileSystem):
        def rename(self, source, destination):
            # Fail the publish AFTER the empty destination has been removed, so
            # recovery must recreate it and restore its mode.
            if (destination.getName() == "final"
                    and source.getName().startswith(".final_staging_")):
                raise OSError("publish boom")
            return super().rename(source, destination)

    with pytest.raises(OSError, match="publish boom"):
        spark_utils.atomic_write_with_staging(
            dataframe(FailPublishFS("file://"), ThreePartWriter()),
            str(final), str(tmp_path / "staging"),
        )
    assert final.is_dir(), "recovery must recreate the removed empty destination"
    assert stat.S_IMODE(final.stat().st_mode) == original_mode


# --- item 1d: the driver-local path keeps the file: handling ------------------

@pytest.mark.parametrize("given,expected", [
    ("file:///data/out", "/data/out"),
    ("file://localhost/data/out", "/data/out"),
    ("FILE:///data/out", "/data/out"),          # scheme match is case-insensitive
    ("file:/data/out", "/data/out"),            # no authority
    ("/data/out", "/data/out"),                 # scheme-less: returned verbatim
    ("file:///data/weird#name", "/data/weird#name"),  # '#'/'?' stay in the path
    ("file:///data/weird?name", "/data/weird?name"),
    ("file://", "/"),                           # empty path degrades to root
])
def test_driver_local_path_strips_only_file_scheme_and_authority(given, expected):
    """MUTANT (dropping the ``file:`` branch, or mangling the scheme/authority
    regex): at least one of these spellings resolves to the wrong OS path."""
    assert spark_utils._driver_local_path(given) == expected


# --- item 3: the empty-destination replace window (documented + reader test) --

def test_empty_destination_is_briefly_absent_before_publish(tmp_path):
    """An empty destination is removed and then replaced by a rename, so a
    reader can see it ABSENT in the window between the two steps. This pins the
    documented non-atomicity (docstring + CHANGELOG): the window is real for an
    empty destination, and the new output does appear once publish completes.

    MUTANT (publishing without first removing the empty destination): the
    rename into an existing directory would nest instead of replace, so the
    'absent at publish' observation would not hold and the final contents would
    be wrong."""
    final = tmp_path / "final"
    final.mkdir()  # empty, existing destination
    reader_view_at_publish = {}

    class ObservingFS(HadoopFileSystem):
        def rename(self, source, destination):
            if (destination.getName() == "final"
                    and source.getName().startswith(".final_staging_")):
                # A concurrent reader looking at the destination right now, at
                # the moment of publish, sees it absent: it was removed above.
                reader_view_at_publish["exists"] = self.local(destination).exists()
            return super().rename(source, destination)

    spark_utils.atomic_write_with_staging(
        dataframe(ObservingFS("file://"), ThreePartWriter()),
        str(final), str(tmp_path / "staging"),
    )
    # The window existed: the destination was absent just before publish...
    assert reader_view_at_publish == {"exists": False}
    # ...and the promoted output is present and correct once publish completes.
    assert sorted(p.name for p in final.iterdir()) == [
        "part-0.csv", "part-1.csv", "part-2.csv",
    ]
    assert not list(tmp_path.glob("final_backup_*"))  # empty dest: no backup


# --- item 2: a too-long destination name fails early with a clear limit -------

def test_long_destination_name_fails_early_with_a_clear_limit(tmp_path):
    """A destination whose final component is long enough that the derived
    ``.<name>_staging_<32hex>`` sibling would exceed NAME_MAX is rejected BEFORE
    anything is written, with a message naming the limit — not left to fail
    mid-flight with a raw 'File name too long' after the Spark write ran.

    MUTANT (removing the early guard): the write proceeds and the sibling
    rename raises OSError errno 36 instead of this clean ValueError, and
    ``saved``/``staging`` show work was already done."""
    name = "x" * 220  # 220 + 42 overhead = 262 > 255
    final = tmp_path / name
    staging = tmp_path / "staging"
    saved = []

    class RecordingWriter(ThreePartWriter):
        def save(self, destination):
            saved.append(destination)
            super().save(destination)

    with pytest.raises(ValueError, match="too long to stage safely") as exc_info:
        spark_utils.atomic_write_with_staging(
            dataframe(HadoopFileSystem("file://"), RecordingWriter()),
            str(final), str(staging),
        )
    assert "255" in str(exc_info.value)  # the limit is named in the message
    assert saved == []            # nothing was written
    assert not final.exists()     # destination untouched
    assert not staging.exists()   # no staging directory created


def test_destination_name_just_under_the_limit_still_writes(tmp_path):
    """The longest safe final component (255 - 42 overhead = 213) still stages
    and publishes normally — the guard rejects only names that would overflow."""
    name = "y" * (255 - 42)
    final = tmp_path / name
    spark_utils.atomic_write_with_staging(
        dataframe(HadoopFileSystem("file://"), ThreePartWriter()),
        str(final), str(tmp_path / "staging"),
    )
    assert (final / "part-0.csv").read_text() == "id\n0\n"


# --- item 4: an unwritable destination parent is pinned (OSError, untouched) --

@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root bypasses directory permission bits, so 0o500 would not block",
)
def test_unwritable_destination_parent_raises_oserror_and_leaves_it_untouched(tmp_path):
    """Pin (#2076 item 4): when the destination's parent cannot be written, the
    publish into it fails and the call raises an OSError — concretely a
    PermissionError, which is an OSError subclass, so ``except OSError`` catches
    it. The destination is never created. (6.0.0 surfaced this as
    PermissionError too; this test fixes the contract so future refactors keep
    it an OSError.)"""
    parent = tmp_path / "ro"
    parent.mkdir()
    final = parent / "final"
    staging = tmp_path / "staging"
    parent.chmod(0o500)  # r-x------: cannot create entries inside
    try:
        with pytest.raises(OSError) as exc_info:
            spark_utils.atomic_write_with_staging(
                dataframe(HadoopFileSystem("file://"), ThreePartWriter()),
                str(final), str(staging),
            )
    finally:
        parent.chmod(0o700)  # restore so tmp_path teardown can clean up
    assert isinstance(exc_info.value, PermissionError)
    assert not final.exists()  # the destination was never created
