"""#1987: redact_secrets must mask plain URL userinfo and nested OAuth codes.

Two credential shapes previously survived ``redact_secrets``:

1. Plain (unencoded) URL userinfo -- ``https://user:<secret>@host`` -- because
   the userinfo pattern was only applied inside percent-encoded layers.
2. A percent-encoded nested ``code`` -- ``...%3Fcode%3D<value>`` -- because the
   decoded query-layer scan did not treat ``code`` as a credential name, unlike
   the top-level ``?code=`` form.

All secrets are synthetic.
"""
from urllib.parse import quote

import pytest

from siege_utilities.core._http import redact_secrets

USERINFO_SECRET = 'synth_1987_userinfo_sentinel_XYZ'
CODE = 'synth_1987_oauth_authcode_value_XYZ'


def test_plain_url_userinfo_password_is_redacted():
    url = 'https://user:' + USERINFO_SECRET + '@db.example.test/name'
    out = redact_secrets(url)
    assert USERINFO_SECRET not in out
    assert out == 'https://user:[REDACTED]@db.example.test/name'


def test_encoded_url_userinfo_stays_redacted():
    # The encoded form was already redacted; it must not regress.
    url = quote('https://user:' + USERINFO_SECRET + '@db.example.test/name', safe='')
    assert USERINFO_SECRET not in redact_secrets('error fetching ' + url)


@pytest.mark.parametrize('depth', [1, 2])
def test_percent_encoded_nested_code_is_redacted(depth):
    inner = 'https://id.example.test/cb?code=' + CODE
    encoded = inner
    for _ in range(depth):
        encoded = quote(encoded, safe='')
    url = 'https://app.example.test/?next=' + encoded
    out = redact_secrets(url)
    assert CODE not in out
    assert '[REDACTED]' in out


def test_direct_encoded_callback_code_is_redacted():
    url = 'https://app.example.test/callback%3Fcode%3D' + CODE
    assert CODE not in redact_secrets(url)


def test_top_level_query_code_stays_redacted():
    assert CODE not in redact_secrets('https://app.example.test/cb?code=' + CODE)


@pytest.mark.parametrize('ordinary', ['INVALID_DATA', 'row-7', 'E1234'])
def test_ordinary_quoted_code_field_is_not_newly_redacted(ordinary):
    # A quoted JSON ``code`` carrying an ordinary literal still survives.
    out = redact_secrets('{"code": "' + ordinary + '"}')
    assert ordinary in out


def test_non_url_bare_code_word_is_untouched():
    text = 'the status code was returned'
    assert redact_secrets(text) == text
