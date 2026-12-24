"""
Tests for TimezoneGeometry model and TimezonePopulationService.
"""

import os

import pytest

try:
    from django.core.exceptions import ImproperlyConfigured
except ImportError:  # Django absent; the gis import below raises ImportError
    ImproperlyConfigured = ImportError
try:
    from django.contrib.gis.db import models as gis_models  # noqa: F401

    _DJANGO_AVAILABLE = True
except (ImportError, RuntimeError, ImproperlyConfigured, OSError):
    # GeoDjango without system libgdal raises ImproperlyConfigured (or
    # OSError for an unloadable GDAL_LIBRARY_PATH); django(.contrib.gis)
    # absent raises ImportError. Narrowed so an UNRELATED error fails
    # loudly instead of silently skipping these tests (writing-code:7).
    _DJANGO_AVAILABLE = False


@pytest.mark.skipif(not _DJANGO_AVAILABLE, reason="GeoDjango/GDAL not available")
class TestTimezoneGeometryModel:
    """Tests for TimezoneGeometry model definition."""

    def test_import(self):
        from siege_utilities.geo.django.models.timezone import TimezoneGeometry

        assert TimezoneGeometry is not None

    def test_has_timezone_id(self):
        from siege_utilities.geo.django.models.timezone import TimezoneGeometry

        field = TimezoneGeometry._meta.get_field("timezone_id")
        assert field is not None
        assert field.max_length == 100

    def test_has_utc_offset_std(self):
        from siege_utilities.geo.django.models.timezone import TimezoneGeometry

        field = TimezoneGeometry._meta.get_field("utc_offset_std")
        assert field is not None

    def test_has_utc_offset_dst(self):
        from siege_utilities.geo.django.models.timezone import TimezoneGeometry

        field = TimezoneGeometry._meta.get_field("utc_offset_dst")
        assert field is not None

    def test_has_observes_dst(self):
        from siege_utilities.geo.django.models.timezone import TimezoneGeometry

        field = TimezoneGeometry._meta.get_field("observes_dst")
        assert field is not None

    def test_inherits_temporal_boundary(self):
        from siege_utilities.geo.django.models.base import TemporalBoundary
        from siege_utilities.geo.django.models.timezone import TimezoneGeometry

        assert issubclass(TimezoneGeometry, TemporalBoundary)

    def test_unique_together(self):
        from siege_utilities.geo.django.models.timezone import TimezoneGeometry

        unique = TimezoneGeometry._meta.unique_together
        assert ("timezone_id", "vintage_year") in unique

    def test_str_representation(self):
        from siege_utilities.geo.django.models.timezone import TimezoneGeometry
        from decimal import Decimal

        tz = TimezoneGeometry(
            timezone_id="America/New_York",
            utc_offset_std=Decimal("-5.0"),
            vintage_year=2024,
        )
        result = str(tz)
        assert "America/New_York" in result


@pytest.mark.skipif(not _DJANGO_AVAILABLE, reason="GeoDjango/GDAL not available")
class TestTimezonePopulationService:
    """Tests for TimezonePopulationService."""

    def test_import(self):
        from siege_utilities.geo.django.services.timezone_service import (
            TimezonePopulationService,
        )

        assert TimezonePopulationService is not None

    def test_population_result(self):
        from siege_utilities.geo.django.services.timezone_service import (
            TimezonePopulationResult,
        )

        result = TimezonePopulationResult(records_created=10)
        assert result.success is True
        assert result.records_created == 10

    def test_population_result_with_errors(self):
        from siege_utilities.geo.django.services.timezone_service import (
            TimezonePopulationResult,
        )

        result = TimezonePopulationResult(errors=["file not found"])
        assert result.success is False

    def test_populate_nonexistent_file(self):
        from siege_utilities.geo.django.services.timezone_service import (
            TimezonePopulationService,
        )

        svc = TimezonePopulationService()
        result = svc.populate_from_geojson("/nonexistent/path.geojson")
        assert not result.success
        assert len(result.errors) > 0

    def test_timezone_offsets_data(self):
        from siege_utilities.geo.django.services.timezone_service import (
            TIMEZONE_OFFSETS,
        )

        assert "America/New_York" in TIMEZONE_OFFSETS
        std, dst, obs = TIMEZONE_OFFSETS["America/New_York"]
        assert std == -5.0
        assert dst == -4.0
        assert obs is True

    def test_phoenix_no_dst(self):
        from siege_utilities.geo.django.services.timezone_service import (
            TIMEZONE_OFFSETS,
        )

        std, dst, obs = TIMEZONE_OFFSETS["America/Phoenix"]
        assert std == -7.0
        assert dst == -7.0
        assert obs is False

    def test_lookup_unknown_timezone_raises(self):
        from siege_utilities.geo.django.services.timezone_service import (
            TimezonePopulationService,
        )

        with pytest.raises(ValueError, match="timezone"):
            TimezonePopulationService()._lookup_offset("Invalid/Nowhere")

    def test_lookup_offset_fallback(self):
        from siege_utilities.geo.django.services.timezone_service import (
            TimezonePopulationService,
        )

        svc = TimezonePopulationService()
        std, dst, obs = svc._lookup_offset("America/New_York")
        assert std == -5.0
        assert dst == -4.0
        assert obs is True


@pytest.mark.skipif(not _DJANGO_AVAILABLE, reason="GeoDjango/GDAL not available")
class TestTimezoneManagementCommand:
    """Tests for populate_timezones management command."""

    def test_command_import(self):
        from siege_utilities.geo.django.management.commands.populate_timezones import (
            Command,
        )

        assert Command is not None

    def test_command_has_help(self):
        from siege_utilities.geo.django.management.commands.populate_timezones import (
            Command,
        )

        cmd = Command()
        assert cmd.help is not None
        assert len(cmd.help) > 0


@pytest.mark.postgis
@pytest.mark.skipif(
    not _DJANGO_AVAILABLE or os.environ.get("SIEGE_TEST_POSTGIS") != "1",
    reason=(
        "Set SIEGE_TEST_POSTGIS=1 and SIEGE_TEST_DB_* for a PostGIS test "
        "database; see docs/testing/postgis.md."
    ),
)
class TestTimezonePopulationServicePostGIS:
    """#1628/#1624: run populate_from_geojson end to end against PostGIS and
    assert the persisted offsets, instead of only checking the signature."""

    def test_populate_from_geojson_persists_correct_std_and_dst_offsets(self, db, tmp_path):
        import json

        from siege_utilities.geo.django.models import TimezoneGeometry
        from siege_utilities.geo.django.services.timezone_service import (
            TimezonePopulationService,
        )

        geojson = {
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature",
                "properties": {"tzid": "America/New_York"},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[-75, 40], [-74, 40], [-74, 41], [-75, 41], [-75, 40]]],
                },
            }],
        }
        path = tmp_path / "timezones.geojson"
        path.write_text(json.dumps(geojson))

        result = TimezonePopulationService().populate_from_geojson(str(path), vintage_year=2024)

        assert result.records_created == 1
        tz = TimezoneGeometry.objects.get(timezone_id="America/New_York", vintage_year=2024)
        # #1624: standard time is EST (UTC-5) and DST is EDT (UTC-4). The old
        # Jan=std / Jul=dst heuristic swapped them (std would be -4). Pin the
        # correct, un-swapped orientation.
        assert float(tz.utc_offset_std) == -5.0
        assert float(tz.utc_offset_dst) == -4.0
        assert tz.observes_dst is True
        assert tz.geometry is not None
