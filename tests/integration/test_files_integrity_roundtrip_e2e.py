"""End-to-end file-integrity round-trip workflow (#2657).

Exercises the public ``siege_utilities.files`` surface as one real workflow:
write a file safely, fingerprint it, take an integrity-verified backup, detect
a later corruption against the stored hash, and restore from the backup --
proving the content and hash return to the known-good state.

Everything happens under ``tmp_path``; no network. Closes the #2657 gap:
``files`` had broad unit coverage but no end-to-end workflow rig chaining the
write/hash/verify/backup/restore helpers together with asserted outcomes.
"""

from pathlib import Path

import pytest

from siege_utilities.files import (
    calculate_file_hash,
    copy_file,
    count_lines,
    create_backup_path,
    get_file_size,
    safe_file_read,
    safe_file_write,
    safe_json_read,
    safe_json_write,
    verify_file_integrity,
)


ORIGINAL = "line1\nline2\nline3\n"


@pytest.mark.e2e
class TestFilesIntegrityRoundtripE2E:
    def test_write_hash_backup_corrupt_restore_cycle(self, tmp_path: Path):
        target = tmp_path / "data.txt"

        # 1. Safe write, then independent reads of the on-disk truth.
        assert safe_file_write(str(target), ORIGINAL)
        assert safe_file_read(str(target)) == ORIGINAL
        assert get_file_size(str(target)) == len(ORIGINAL.encode("utf-8"))
        assert count_lines(str(target)) == 3

        # 2. Fingerprint, and confirm the hash verifies against itself.
        good_hash = calculate_file_hash(str(target))
        assert len(good_hash) == 64  # sha256 hex digest
        assert verify_file_integrity(str(target), good_hash) is True

        # 3. Integrity-verified backup: same bytes, same hash.
        backup = create_backup_path(target)
        copy_file(str(target), str(backup))
        assert backup.exists()
        assert calculate_file_hash(str(backup)) == good_hash

        # 4. Corruption is detected against the stored hash.
        assert safe_file_write(str(target), "CORRUPTED\n")
        assert verify_file_integrity(str(target), good_hash) is False
        assert calculate_file_hash(str(target)) != good_hash

        # 5. Restore from backup returns content AND hash to known-good.
        copy_file(str(backup), str(target), overwrite=True)
        assert verify_file_integrity(str(target), good_hash) is True
        assert safe_file_read(str(target)) == ORIGINAL

    def test_json_roundtrip_preserves_structure(self, tmp_path: Path):
        payload = {"state": "CA", "counts": [1, 2, 3], "nested": {"ok": True}}
        path = tmp_path / "out.json"

        assert safe_json_write(str(path), payload) is True
        loaded = safe_json_read(str(path))
        assert loaded == payload
        # The serialized form fingerprints stably across a read/parse cycle.
        assert verify_file_integrity(str(path), calculate_file_hash(str(path)))
