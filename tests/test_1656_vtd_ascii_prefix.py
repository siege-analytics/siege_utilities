"""Regression tests for #1656.

The VTD GEOID validator must accept only an ASCII ``[0-9]{5}`` FIPS prefix.
Python's ``\\d`` matches Unicode decimal digits (e.g. Arabic-Indic U+0660),
which the validator previously accepted even though a PostgreSQL CHECK (whose
``\\d`` is ASCII) rejects them -- so an application-accepted VTD GEOID could
then fail to persist. These tests pin the ASCII-only behaviour.
"""

import pytest

from siege_utilities.geo.geoid_utils import validate_geoid


# Unicode decimal digits that ``\d`` matches but ``[0-9]`` does not, each
# placed in a FIPS-prefix position of an otherwise-valid 11-char VTD code
# (Unicode digit + 4 ASCII digits + 6-char ASCII tail). Every entry is a true
# discriminator: accepted under ``\d``, rejected under ``[0-9]``.
UNICODE_DIGIT_PREFIXES = [
    "٠10130012.2",  # Arabic-Indic zero (U+0660)
    "۰10130012.2",  # Extended Arabic-Indic zero (U+06F0)
    "０10130012.2",  # Fullwidth digit zero (U+FF10)
    "०10130012.2",  # Devanagari zero (U+0966)
]

# Genuine TIGER VTD codes: 5 ASCII FIPS digits + 6-char tail drawn from
# [0-9A-Za-z./-]. All should validate.
VALID_ASCII_VTDS = [
    "010130012.2",   # period in tail
    "0101300/2A1",   # slash + letter in tail
    "0101300-2A1",   # hyphen in tail
    "01013VTDA12",   # letters in tail
    "01013000001",   # all digits
]


@pytest.mark.parametrize("geoid", UNICODE_DIGIT_PREFIXES)
def test_unicode_digits_rejected(geoid):
    assert validate_geoid(geoid, "vtd") is False


@pytest.mark.parametrize("geoid", VALID_ASCII_VTDS)
def test_ascii_tiger_vtds_accepted(geoid):
    assert len(geoid) == 11
    assert validate_geoid(geoid, "vtd") is True


def test_unicode_digit_in_tail_also_rejected():
    # The six-char tail is ASCII-only independently of the prefix fix; a Unicode
    # digit there must never validate.
    assert validate_geoid("0101300٠12.2", "vtd") is False
