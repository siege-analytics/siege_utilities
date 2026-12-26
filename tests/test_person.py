"""Name-matched error-path coverage for ``config/models/person.py`` (#1858).

The redaction walker in ``person.py`` classifies metadata keys with
:func:`_sensitive_name`. A ``bytes``/``bytearray`` key is decoded as UTF-8 to
check it against the secret-name floor; a key that is *not* valid UTF-8 raises
:class:`UnicodeDecodeError`, and the handler **fails closed** — it treats the
key as sensitive rather than guessing (``person.py`` line ~706).

This behaviour is already exercised indirectly by the falsey-nested-credential
suite, but that suite is not name-matched to ``person.py`` and only asserts the
absence of plaintext. ``scan.sh``'s ``writing-tests-5`` coverage-discovery
heuristic name-matches ``person.py`` to ``test_person.py`` and looks for a test
that explicitly names this error path. These tests satisfy that: they pin the
``UnicodeDecodeError`` branch directly and assert the resulting redaction
positively (value replaced by the redaction sentinel), so a regression that let
the handler fall through instead of failing closed turns them red.
"""
import os

os.environ.setdefault('SIEGE_AUTO_INIT_DIRS', 'false')

import pytest
from pydantic import SecretStr

from siege_utilities.config.models.person import (
    _REDACTED,
    _sensitive_name,
    _strip_sensitive_fields,
)

# A two-byte sequence that is deliberately not valid UTF-8, so decoding it
# raises UnicodeDecodeError and drives the fail-closed branch.
UNDECODABLE = b'\xff\xfe'


def test_undecodable_bytes_key_genuinely_raises_unicodedecodeerror():
    """Pin the precondition: the key cannot be decoded as UTF-8.

    If this ever stops raising, the fail-closed branch below is no longer the
    path under test and the coverage claim is stale.
    """
    with pytest.raises(UnicodeDecodeError):
        UNDECODABLE.decode('utf-8')


@pytest.mark.parametrize(
    'key',
    [
        pytest.param(UNDECODABLE, id='bytes'),
        pytest.param(bytearray(UNDECODABLE), id='bytearray'),
    ],
)
def test_sensitive_name_fails_closed_on_undecodable_key(key):
    """``_sensitive_name`` returns True when a bytes/bytearray key fails to
    decode as UTF-8 (``except UnicodeDecodeError`` branch): an un-inspectable
    key is assumed to name a secret rather than silently permitted."""
    assert _sensitive_name(key) is True


def test_strip_sensitive_fields_redacts_value_under_undecodable_bytes_key():
    """End-to-end: a secret stored under an undecodable bytes key is replaced
    by the redaction sentinel, while a decodable public key is preserved."""
    secret = SecretStr('TOP-SECRET-CREDENTIAL')
    stripped = _strip_sensitive_fields({UNDECODABLE: secret, b'display_name': 'public'})

    assert stripped[UNDECODABLE] == _REDACTED
    assert 'TOP-SECRET-CREDENTIAL' not in str(stripped)
    # Control: a decodable, non-secret-named key is not caught by the
    # fail-closed branch and keeps its public value.
    assert stripped[b'display_name'] == 'public'
