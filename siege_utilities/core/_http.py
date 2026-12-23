"""Internal helpers for safe HTTP diagnostics."""

import json
import re
from collections.abc import Iterator
from urllib.parse import quote, quote_plus, unquote, unquote_plus

from ._sensitivity import SECRET_FIELD_NAME


# Provider abbreviations that cannot be inferred from a standalone word, plus
# ``code``: an OAuth authorization code is a credential in a query/callback URL
# even though the bare word is not a secret name. This mirrors how the form
# pattern already redacts a top-level ``?code=`` and extends it to nested,
# percent-encoded callback URLs scanned as decoded query layers (#1987).
_ALWAYS_SENSITIVE_QUERY_PARAMS = frozenset({
    "sig", "signature", "x-amz-signature", "x-goog-signature", "code",
})
_URL_USERINFO = re.compile(r'(://[^\s/:?#@]*:)[^\s/?#]*(@)')
_QUERY_PARAM = re.compile(
    r"[?&#]([^=?&#\s'\"<>,)]+)=",
)
_SECRET_VALUE = re.compile(r"[^&#\s'\"<>]*")
_OUTER_VALUE = re.compile(r"[^?&#\s'\"<>]*")
_ENCODED_BYTE = re.compile(r"%[0-9a-f]{2}|.", re.IGNORECASE | re.DOTALL)
_MAX_ENCODING_LAYERS = 32


def _query_key(raw: str) -> str | None:
    """Decode a parameter name, or fail closed if it exceeds the layer bound."""
    for _ in range(_MAX_ENCODING_LAYERS):
        if "%" not in raw:
            break
        decoded = unquote_plus(raw)
        if decoded == raw:
            break
        raw = decoded
    if "%" in raw and unquote_plus(raw) != raw:
        return None
    return raw.lower()


def _query_fields(text: str) -> Iterator[tuple[int, int, int, bool]]:
    """Yield fields, consuming sensitive values before scanning nested URLs."""
    position = 0
    while match := _QUERY_PARAM.search(text, position):
        key = _query_key(match[1])
        sensitive = (key is None or SECRET_FIELD_NAME.search(key) is not None
                     or key in _ALWAYS_SENSITIVE_QUERY_PARAMS)
        value_pattern = _SECRET_VALUE if sensitive else _OUTER_VALUE
        end = value_pattern.match(text, match.end()).end()
        yield match.start(), match.end(), end, sensitive
        position = end


def _redact_encoded_value(value: str, replacement: str) -> str:
    """Decode to a bounded fixed point, retaining offsets into the original."""
    decoded = value
    offsets = list(range(len(value) + 1))
    spans = set()
    # Plain (layer 0) userinfo must be redacted even when the URL carries no
    # percent-encoding -- ``https://user:PASSWORD@host`` would otherwise pass
    # through unchanged, because the decoding loop only scanned deeper layers
    # (#1987). Offsets are the identity at layer 0, so match positions map
    # straight onto the original text.
    for match in _URL_USERINFO.finditer(value):
        spans.add((match.end(1), match.start(2)))
    if "%" in value:
        for _ in range(_MAX_ENCODING_LAYERS):
            # Latin-1 keeps one character per decoded byte. Only ASCII URL syntax
            # is inspected; original UTF-8 bytes and escape casing remain intact.
            tokens = list(_ENCODED_BYTE.finditer(decoded))
            next_value = "".join(unquote(token[0], encoding="latin-1") for token in tokens)
            if next_value == decoded:
                break
            offsets = [offsets[token.start()] for token in tokens] + [offsets[-1]]
            decoded = next_value
            for _, start, end, sensitive in _query_fields(decoded):
                if sensitive:
                    spans.add((offsets[start], offsets[end]))
            for match in _URL_USERINFO.finditer(decoded):
                spans.add((offsets[match.end(1)], offsets[match.start(2)]))
        if unquote(decoded, encoding="latin-1") != decoded:
            return replacement
    if not spans:
        return value

    # Earlier layers can identify a whole secret containing encoded delimiters.
    # Merge overlapping spans so later decoding cannot expose its tail again.
    parts = []
    position = 0
    for start, end in sorted(spans, key=lambda span: (span[0], -span[1])):
        if start >= position:
            parts.extend((value[position:start], replacement))
        position = max(position, end)
    parts.append(value[position:])
    return "".join(parts)


def redact_url_secrets(text: str, *, replacement: str = "[REDACTED]") -> str:
    """Redact query/fragment secrets and encoded nested URL userinfo."""
    parts = []
    position = 0
    for field_start, start, end, sensitive in _query_fields(text):
        parts.append(_redact_encoded_value(text[position:field_start], replacement))
        parts.append(text[field_start:start])
        parts.append(replacement if sensitive else _redact_encoded_value(text[start:end], replacement))
        position = end
    parts.append(_redact_encoded_value(text[position:], replacement))
    return "".join(parts)


_SECRET_HEADERS = (
    "authorization|proxy-authorization|x-api-key|api-key|apikey|"
    "x-auth-token|cookie|set-cookie"
)
_CREDENTIAL_FIELDS = (
    "client_secret|refresh_token|access_token|token|password|assertion|"
    "client_assertion|secret|private_key|api_key|apikey|api-key|x-api-key"
)
_SECRET_FIELDS = f"{_CREDENTIAL_FIELDS}|code|key"
_QUOTED_SECRET = re.compile(
    r"(?P<prefix>(?<![\w-])(?P<key_quote>[\"'])"
    rf"(?P<name>{_SECRET_HEADERS}|{_SECRET_FIELDS})(?P=key_quote)\s*:\s*)"
    # The body excludes a bare backslash, so an escape can only match via
    # ``\\.`` -- one parse per input, no exponential backtracking on long
    # runs of backslashes in an unterminated value.
    r"(?P<quote>[\"'])(?P<body>(?:\\.|(?!(?P=quote))[^\\])*)(?P=quote)",
    re.IGNORECASE | re.DOTALL,
)

# A quoted ``code`` or ``key`` field is often ordinary data in CRM bodies
# (error codes such as INVALID_DATA, record keys such as row-7), but the same
# names also carry OAuth codes and API keys. Its value survives only when it
# is a plain literal: a short run of letters, digits and ``_ . : -`` that
# contains no configured secret (of any length) and is not an opaque
# token-like run. Anything else -- URLs, userinfo, percent or backslash
# escapes, nested JSON, spaces, non-ASCII, or a configured value -- is masked
# exactly as before, so no decoding of untrusted content is needed (#1920).
# Query strings and form bodies (``?code=``, ``key=``) stay redacted by the
# form pattern regardless.
_ORDINARY_FIELDS = frozenset({"code", "key"})
_ORDINARY_LITERAL = re.compile(r"[A-Za-z0-9_.:-]{1,32}")
_TOKEN_LIKE = re.compile(r"(?=[A-Za-z0-9]*[A-Za-z])(?=[A-Za-z0-9]*[0-9])[A-Za-z0-9]{16,}")


def _is_ordinary_literal(body: str, values) -> bool:
    """True only for a plain code/key literal that carries no configured secret."""
    if not _ORDINARY_LITERAL.fullmatch(body) or _TOKEN_LIKE.fullmatch(body):
        return False
    return not any(str(value) and str(value) in body for value in values)
_HEADER_SECRET = re.compile(
    rf"(?<![\w\"'-])((?:{_SECRET_HEADERS})\s*[:=]\s*)[^\r\n,}}]+",
    re.IGNORECASE,
)
_FORM_SECRET = re.compile(
    rf"(?<![\w-])((?:{_SECRET_FIELDS})\s*=\s*)[^&\s'\"<>]*",
    re.IGNORECASE,
)
_BEARER_SECRET = re.compile(r"(\bBearer\s+)[^\s,'\"<>{}]+", re.IGNORECASE)


def redact_secrets(text: str, *, replacement: str = "[REDACTED]", values=()) -> str:
    """Redact URL, header, bearer, form and quoted JSON secret values.

    Keep non-sensitive fields intact. Quoted pairs also cover Python mapping
    diagnostics; escaped quotes in JSON values do not terminate the secret.
    A quoted ``"code"`` or ``"key"`` field keeps its value only when the value
    is a plain literal (letters, digits and ``_ . : -``, at most 32
    characters, not an opaque token-like run) containing none of ``values``;
    any other value is masked. In query strings and form bodies ``code`` and
    ``key`` are always redacted.

    ``values`` are the caller's configured secret values (access/refresh token,
    client secret, API key, password). After key-based redaction, each such
    value is replaced verbatim and in its URL/JSON-encoded forms, so an upstream
    body that echoes the secret without a recognised field name is still
    redacted. This is diagnostic-text redaction only: never call it on an
    outgoing request payload, URL, or header.
    """
    text = str(text)
    values = tuple(values or ())
    # D4 (#1846 r4): whole-value replacement FIRST, longest-first across all
    # encodings, so a configured secret that contains spaces or quotes is
    # removed in full before the syntax passes -- otherwise a form/URL pattern
    # stops at an inner delimiter and leaves the secret's unique suffix exposed.
    # One non-recursive pass over the original text: a single re.sub does not
    # rescan its own inserted markers, so values=[SECRET, "REDACTED"] yields a
    # single [REDACTED], not [[REDACTED]] (#1846 r4 item 6).
    expanded = _expand_secret_values(values)
    if expanded:
        text = re.compile("|".join(_secret_regex_source(secret) for secret in expanded)).sub(
            lambda _match: replacement, text,
        )
    # Then syntax/key redaction.
    text = redact_url_secrets(text, replacement=replacement)
    def quoted(m: re.Match) -> str:
        if m["name"].lower() in _ORDINARY_FIELDS and _is_ordinary_literal(m["body"], values):
            return m[0]
        return m["prefix"] + m["quote"] + replacement + m["quote"]

    text = _QUOTED_SECRET.sub(quoted, text)
    for pattern in (_HEADER_SECRET, _FORM_SECRET, _BEARER_SECRET):
        text = pattern.sub(lambda m: m[1] + replacement, text)
    return text


_MIN_SECRET_VALUE_LEN = 8

_PERCENT_HEX = re.compile(r"%[0-9A-Fa-f]{2}")


def _secret_regex_source(form: str) -> str:
    """Regex source for a secret form, with any %HH triplet case-insensitive.

    Ordinary characters are escaped literally; a percent-hex triplet matches the
    same byte in either case (``%2F`` == ``%2f``, ``%CE%A9`` == ``%ce%a9``) so an
    equivalently-encoded credential -- including mixed case like ``%2f%2B%CE%A9``
    -- is still redacted, without loosening the match on the credential's own
    letters.
    """
    parts: list[str] = []
    index = 0
    while index < len(form):
        match = _PERCENT_HEX.match(form, index)
        if match:
            parts.append("%" + "".join(
                f"[{char.upper()}{char.lower()}]" if char.isalpha() else re.escape(char)
                for char in match.group(0)[1:]
            ))
            index = match.end()
        else:
            parts.append(re.escape(form[index]))
            index += 1
    return "".join(parts)


def _expand_secret_values(values) -> list[str]:
    """Literal forms of each configured secret value to redact.

    For each value of at least ``_MIN_SECRET_VALUE_LEN`` characters, include the
    value itself plus its ``quote(safe='')``, ``quote_plus`` and JSON-escaped
    forms when they differ. Longest first, so a longer form is replaced before
    any shorter substring of it. Empty or very short values are skipped so a
    common short string cannot blank out diagnostics.
    """
    forms: set[str] = set()
    for value in values or ():
        if not isinstance(value, str):
            value = str(value)
        if len(value) < _MIN_SECRET_VALUE_LEN:
            continue
        forms.add(value)
        for encoded in (quote(value, safe=""), quote_plus(value), json.dumps(value)[1:-1]):
            if encoded and encoded != value:
                forms.add(encoded)
    # %HH case-equivalence is handled by _secret_regex_source at match time, so
    # only one canonical form per encoding is kept here (no all-lowercase variant).
    return sorted(forms, key=len, reverse=True)
