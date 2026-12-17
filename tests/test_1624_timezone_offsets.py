"""Regression tests for #1624.

``TimezonePopulationService._lookup_offset`` assumed January == standard time
and July == DST, which swaps std/dst for every DST-observing *southern*-
hemisphere zone (and the hard-coded ``Australia/Sydney`` row had the same
inversion). ``TimezoneGeometry.__str__`` formatted ``"?"`` with ``{:+}`` for a
0.0 or None offset, raising ``ValueError``.
"""

from decimal import Decimal

import pytest

try:
    from django.core.exceptions import ImproperlyConfigured
except ImportError:
    ImproperlyConfigured = ImportError
try:
    from django.contrib.gis.db import models as gis_models  # noqa: F401

    _DJANGO_AVAILABLE = True
except (ImportError, RuntimeError, ImproperlyConfigured, OSError):
    _DJANGO_AVAILABLE = False

pytestmark = pytest.mark.skipif(
    not _DJANGO_AVAILABLE, reason="GeoDjango/GDAL not available"
)


class TestLookupOffsetSouthernHemisphere:
    def _svc(self):
        from siege_utilities.geo.django.services.timezone_service import (
            TimezonePopulationService,
        )

        return TimezonePopulationService()

    def test_southern_zone_std_is_the_non_dst_offset(self):
        # Melbourne: standard +10 (winter, Jul), DST +11 (summer, Jan).
        assert self._svc()._lookup_offset("Australia/Melbourne") == (10.0, 11.0, True)

    def test_auckland_std_is_non_dst(self):
        assert self._svc()._lookup_offset("Pacific/Auckland") == (12.0, 13.0, True)

    def test_northern_zone_still_correct(self):
        assert self._svc()._lookup_offset("America/New_York") == (-5.0, -4.0, True)

    def test_non_dst_zone(self):
        assert self._svc()._lookup_offset("Asia/Tokyo") == (9.0, 9.0, False)

    def test_reference_year_follows_vintage(self):
        # A past vintage still resolves; New York was UTC-5/-4 in 2020 too.
        assert self._svc()._lookup_offset("America/New_York", vintage_year=2020) == (
            -5.0,
            -4.0,
            True,
        )


class TestHardcodedTableCorrected:
    def test_sydney_table_entry_not_inverted(self):
        from siege_utilities.geo.django.services.timezone_service import (
            TIMEZONE_OFFSETS,
        )

        assert TIMEZONE_OFFSETS["Australia/Sydney"] == (10.0, 11.0, True)


class TestStrHandlesZeroAndNone:
    def _model(self, std):
        from siege_utilities.geo.django.models.timezone import TimezoneGeometry

        return TimezoneGeometry(timezone_id="X/Y", utc_offset_std=std)

    def test_zero_offset_does_not_raise(self):
        result = str(self._model(Decimal("0.0")))
        assert "X/Y" in result
        assert "UTC+0" in result

    def test_none_offset_does_not_raise(self):
        result = str(self._model(None))
        assert "X/Y" in result
