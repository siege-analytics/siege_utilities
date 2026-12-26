"""#2011 item 4 - name-floor coverage for clearly-secret value types.

The secret-name floor (`siege_utilities.core._sensitivity.SECRET_FIELD_NAME`)
backs both config-export redaction and `redact_secrets` (HTTP bodies). This
adds a TIGHT set of unambiguous credential value names it previously missed:

  single tokens: passcode, mnemonic, otp, totp, hotp, cvv, cvc
  adjacent pairs: seed_phrase, recovery_phrase, recovery_code, backup_code

Matching is whole-token (never substring) and the pairs fire only when both
tokens are adjacent, so bare `seed`/`code`/`recovery`/`backup`/`phrase` and
ordinary neighbours (`options`, `opts`, `output`, `snapshot_opts`) survive, and
every pre-existing locked exclusion (`code`/`key` alone, `public_key`,
`username`, `email`, `hash`, `digest`, `state`, `mac`) is untouched.

Deliberately NOT added (ambiguous / policy zone, or path-like): salt, pepper,
hmac, signature, nonce, pin, pan, card_number, verification_code, mfa_code,
passkey, keystore, truststore, keyfile.

Tamper check: remove any token from `_SECRET_WORDS` / `_SECRET_BIGRAMS` in
`core/_sensitivity.py` and its "caught" case below goes RED (and its
`redact_secrets` case leaks); restore to green.
"""

import pytest

from siege_utilities.config.models.person import _REDACTED, _strip_sensitive_fields
from siege_utilities.core._sensitivity import SECRET_FIELD_NAME

pytestmark = pytest.mark.unit

SECRET = "synthetic-2011-secret-value-XYZ"

# Each added name, in canonical plus a realistic tokenisation variant, must be
# classified as secret by the name floor.
CAUGHT = [
    "passcode", "user_passcode",
    "mnemonic", "wallet_mnemonic",
    "otp", "login_otp", "otp2",            # trailing digits are stripped
    "totp", "totp_secret",
    "hotp",
    "cvv", "card_cvv", "cvv2",
    "cvc",
    "seed_phrase", "seedPhrase", "wallet_seed_phrase",
    "recovery_phrase", "recoveryPhrase",
    "recovery_code", "recoveryCode", "account_recovery_code",
    "backup_code", "backupCode",
    # Run-together forms (e.g. the URL-query path lowercases camelCase to these)
    "seedphrase", "recoveryphrase", "recoverycode", "backupcode",
]

# Ordinary neighbours and bare ambiguous tokens that must NOT be classified.
SURVIVES = [
    # whole-token / substring over-match guards for the new single tokens
    "options", "opts", "snapshot_opts", "output", "input", "crypto", "adopt",
    # bare tokens of the pairs (ambiguous alone — must survive)
    "seed", "code", "recovery", "backup", "phrase",
    # ordinary compounds sharing one token with a pair
    "search_phrase", "recovery_email", "backup_path", "seed_value",
    # metadata qualifiers exempt, as for single-token matches
    "otp_count", "passcode_length", "recovery_code_count",
    "seed_phrase_version", "backup_code_count",
    # locked pre-existing exclusions that must not regress (test_1920 et al.)
    "code", "error_code", "status_code", "zip_code", "country_code",
    "public_key", "username", "email", "hash", "digest", "state", "mac",
]


@pytest.mark.parametrize("name", CAUGHT)
def test_added_secret_name_is_classified(name):
    assert SECRET_FIELD_NAME.search(name) is not None, f"{name} should be secret"


@pytest.mark.parametrize("name", SURVIVES)
def test_ordinary_name_survives(name):
    assert SECRET_FIELD_NAME.search(name) is None, f"{name} must not be classified secret"


@pytest.mark.parametrize("name", CAUGHT)
def test_added_secret_value_is_redacted_in_export(name):
    """End-to-end: a mapping value under an added name is redacted on export.

    `_strip_sensitive_fields` is the config-export redactor; it masks a mapping
    value whose key the name floor classifies as secret.
    """
    stripped = _strip_sensitive_fields({name: SECRET})
    assert stripped[name] == _REDACTED, f"{name} value leaked on export: {stripped}"


@pytest.mark.parametrize("name", ["options", "opts", "output", "seed", "recovery", "backup"])
def test_ordinary_value_is_not_redacted_in_export(name):
    """Falsifier: an ordinary neighbour's plain literal value is preserved."""
    stripped = _strip_sensitive_fields({name: "ordinary-literal-value"})
    assert stripped[name] == "ordinary-literal-value", f"{name} was wrongly redacted: {stripped}"
