"""#2285: the secure-write guard's SECRET regex must not over-match ``refresh``.

``scripts/check_secure_writes.py`` flags a write scope as a ``credential-write``
when a dict/subscript key looks like a credential. The bare ``refresh``
alternative matched benign identifiers (``refresh_complete``, ``refresh_failed``,
``refresh_interval``, ``last_refresh``) and spuriously flagged ordinary public
writes. It is narrowed to a refresh-token context; real credential keys stay
flagged.

Both directions are pinned so neither assertion is vacuous.
"""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GUARD = ROOT / "scripts/check_secure_writes.py"
spec = importlib.util.spec_from_file_location("secure_write_guard", GUARD)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


def _scan(tmp_path, source):
    path = tmp_path / "writer.py"
    path.write_text(source)
    return guard.scan_file(path)


def _credential_writes(findings):
    # scan_file returns a list of (lineno, scope, rule, digest) tuples.
    return [f for f in findings if f[2] == "credential-write"]


# Keys that name no credential: a write in their scope must not be flagged.
BENIGN_KEYS = ["refresh_complete", "refresh_failed", "refresh_interval", "last_refresh"]
# Keys that really name a credential: a write in their scope must stay flagged.
CREDENTIAL_KEYS = ["refresh_token", "api_token", "client_secret", "password", "private_key"]


def _source(key):
    # A public JSON-directory write with a dict/subscript key in scope.
    return (
        "import json\n"
        "def update_inventory(path, done):\n"
        f"    inventory = {{{key!r}: done}}\n"
        '    with open(path, "w") as fh:\n'
        "        json.dump(inventory, fh)\n"
    )


@pytest.mark.parametrize("key", BENIGN_KEYS)
def test_benign_refresh_key_is_not_flagged(tmp_path, key):
    assert _credential_writes(_scan(tmp_path, _source(key))) == []


@pytest.mark.parametrize("key", CREDENTIAL_KEYS)
def test_real_credential_key_is_still_flagged(tmp_path, key):
    assert len(_credential_writes(_scan(tmp_path, _source(key)))) >= 1


def test_subscript_refresh_token_key_is_flagged(tmp_path):
    source = (
        "import json\n"
        "def save(path, result):\n"
        '    result["refresh_token"] = fetch()\n'
        '    with open(path, "w") as fh:\n'
        "        json.dump(result, fh)\n"
    )
    assert len(_credential_writes(_scan(tmp_path, source))) >= 1


def test_subscript_benign_refresh_key_is_not_flagged(tmp_path):
    source = (
        "import json\n"
        "def save(path, result):\n"
        '    result["refresh_failed"] = True\n'
        '    with open(path, "w") as fh:\n'
        "        json.dump(result, fh)\n"
    )
    assert _credential_writes(_scan(tmp_path, source)) == []
