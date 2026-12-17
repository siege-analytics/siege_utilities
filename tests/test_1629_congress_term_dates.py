"""Regression tests for #1629.

`_generate_terms` gave the 73rd Congress `end_date = 1935-03-04` while the 74th
starts `1935-01-03` (the 20th Amendment cut the 73rd short), so both terms
covered 1935-01-03..1935-03-04 and date-to-term resolution there was ambiguous.
"""

from datetime import date

import pytest

try:
    from django.core.exceptions import ImproperlyConfigured
except ImportError:
    ImproperlyConfigured = ImportError
try:
    from django.contrib.gis.db import models as _gis  # noqa: F401

    _DJANGO_AVAILABLE = True
except (ImportError, RuntimeError, ImproperlyConfigured, OSError):
    _DJANGO_AVAILABLE = False

pytestmark = pytest.mark.skipif(
    not _DJANGO_AVAILABLE, reason="GeoDjango/GDAL not available"
)


def _terms():
    from siege_utilities.geo.django.management.commands.populate_congressional_terms import (  # noqa: E501
        _generate_terms,
    )

    return _generate_terms(120)


def test_73rd_congress_ends_on_20th_amendment_date():
    by_n = {t["congress_number"]: t for t in _terms()}
    assert by_n[73]["end_date"] == date(1935, 1, 3)
    assert by_n[74]["start_date"] == date(1935, 1, 3)


def test_no_overlapping_term_intervals():
    terms = sorted(_terms(), key=lambda t: t["congress_number"])
    for earlier, later in zip(terms, terms[1:]):
        # Half-open [start, end): a term's end must not run past the next
        # term's start.
        assert earlier["end_date"] <= later["start_date"], (
            f"Congress {earlier['congress_number']} end "
            f"{earlier['end_date']} overlaps {later['congress_number']} start "
            f"{later['start_date']}"
        )
