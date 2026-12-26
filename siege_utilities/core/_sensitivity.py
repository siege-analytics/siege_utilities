"""Shared secret-name floor for config exports and field-marker checks."""

import re


_SECRET_WORDS = frozenset({
    "secret", "secrets", "token", "tokens", "password", "passwords", "passphrase", "passwd", "pwd",
    "dsn", "key", "keys", "apikey", "privatekey", "connection", "connectionstring",
    "auth", "authorization", "bearer", "jwt", "cookie", "session",
    "credential", "credentials", "pem", "cert",
    # Clearly-secret value types with low false-positive risk (#2011 item 4).
    # Each is matched as a whole token (never a substring), so ordinary
    # neighbours survive: 'otp' does not fire on 'options'/'opts', 'cvc'/'cvv'
    # match only the exact token. Deliberately EXCLUDED as ambiguous/policy:
    # salt, pepper, hmac, signature, nonce, pin, pan, verification_code,
    # keystore/truststore/keyfile (path-like).
    "passcode", "mnemonic", "otp", "totp", "hotp", "cvv", "cvc",
})
# Secret concepts whose individual tokens are ambiguous (bare 'seed', 'code',
# 'recovery', 'backup' are NOT secrets and must survive — see test_1920), but
# whose adjacent pair names a credential value (#2011 item 4). Matched only when
# both tokens appear in order; a trailing metadata qualifier (count/length/…)
# still exempts, as for single-token matches.
_SECRET_BIGRAMS = frozenset({
    ("seed", "phrase"),
    ("recovery", "phrase"),
    ("recovery", "code"),
    ("backup", "code"),
})
_SECRET_INFIXES = ("secret", "token", "password", "passwd", "apikey", "privatekey", "accesskey")
_PUBLIC_WORD_PREFIXES = ("secretar", "tokeniz")  # secretary, secretariat, tokenizer, tokenized
# A public-looking prefix must not hide another secret indicator later in the
# same run-together word (e.g. secretarypassword or tokenizersessionkey).
_PUBLIC_PREFIX_SECRET_INFIXES = _SECRET_INFIXES + (
    "key", "credential", "passphrase", "pwd", "dsn", "session", "cookie", "jwt",
)
_SECRET_COMPOUNDS = frozenset(
    prefix + suffix
    for prefix in ("api", "access", "secret", "private", "signing", "ssh")
    for suffix in ("key", "keys")
) | {"sessionid"} | {
    # Run-together forms of the #2011 item-4 secret pairs, so a camelCase or
    # concatenated field name (seedPhrase -> seedphrase after the URL-query
    # path lowercases it) is caught as a single token, matching how
    # _SECRET_BIGRAMS catches the separated forms.
    "seedphrase", "recoveryphrase", "recoverycode", "backupcode",
}
_PUBLIC_KEY_QUALIFIERS = frozenset({
    "primary", "foreign", "sort", "partition", "cache", "idempotency", "public",
})
_METADATA_QUALIFIERS = frozenset({
    "count", "policy", "min", "max", "length", "type", "version",
})
_PUBLIC_NAMES = frozenset({"token_file", "onepassword_credentials"})


def _has_secret_infix(token: str) -> bool:
    if not any(word in token for word in _SECRET_INFIXES):
        return False
    for prefix in _PUBLIC_WORD_PREFIXES:
        if token.startswith(prefix):
            remainder = token[len(prefix):]
            return any(word in remainder for word in _PUBLIC_PREFIX_SECRET_INFIXES)
    return True


class _SecretFieldName:
    """Classify name tokens and secret compounds with a shared search interface."""

    def search(self, name: str) -> str | None:
        """Return the first secret token, or None for a non-secret name.

        Exclusions apply to individual tokens, so public_key_secret still
        redacts. Metadata qualifiers describe the adjacent token, not an
        unrelated secret elsewhere in the name.
        """
        name = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", name)
        name = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
        name = re.sub(r"[-.\s]+", "_", name).lower()
        if name in _PUBLIC_NAMES:
            return None
        tokens = [token.rstrip("0123456789") for token in name.split("_") if token]
        for index in range(len(tokens) - 1):
            if (tokens[index], tokens[index + 1]) not in _SECRET_BIGRAMS:
                continue
            after = tokens[index + 2] if index + 2 < len(tokens) else None
            if after in _METADATA_QUALIFIERS:
                continue
            return f"{tokens[index]}_{tokens[index + 1]}"
        for index, token in enumerate(tokens):
            if (
                token not in _SECRET_WORDS
                and token not in _SECRET_COMPOUNDS
                and not _has_secret_infix(token)
            ):
                continue
            neighbors = set(tokens[max(0, index - 1):index] + tokens[index + 1:index + 2])
            before = tokens[index - 1] if index else None
            after = tokens[index + 1] if index + 1 < len(tokens) else None
            if after in _METADATA_QUALIFIERS or before in {"min", "max"}:
                continue
            if token in {"key", "keys"} and neighbors & _PUBLIC_KEY_QUALIFIERS:
                continue
            return token
        return None


SECRET_FIELD_NAME = _SecretFieldName()
