"""
Tests for NLRB region model and population service.
"""

import logging
import os
from io import StringIO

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
class TestNLRBRegionModel:
    """Tests for the NLRBRegion model definition."""

    def test_import(self):
        from siege_utilities.geo.django.models.federal import NLRBRegion

        assert NLRBRegion is not None

    def test_has_region_number(self):
        from siege_utilities.geo.django.models.federal import NLRBRegion

        field = NLRBRegion._meta.get_field("region_number")
        assert field is not None

    def test_has_region_office(self):
        from siege_utilities.geo.django.models.federal import NLRBRegion

        field = NLRBRegion._meta.get_field("region_office")
        assert field is not None

    def test_has_states_covered(self):
        from siege_utilities.geo.django.models.federal import NLRBRegion

        field = NLRBRegion._meta.get_field("states_covered")
        assert field is not None

    def test_feature_id_auto_set(self):
        from siege_utilities.geo.django.models.federal import NLRBRegion

        region = NLRBRegion(region_number=5, vintage_year=2024)
        # save() would auto-set feature_id, but we can't save without DB
        # Just verify the model accepts the fields
        assert region.region_number == 5

    def test_str_representation(self):
        from siege_utilities.geo.django.models.federal import NLRBRegion

        region = NLRBRegion(
            region_number=5,
            region_office="Baltimore",
            vintage_year=2024,
        )
        assert "5" in str(region)
        assert "Baltimore" in str(region)


@pytest.mark.skipif(not _DJANGO_AVAILABLE, reason="GeoDjango/GDAL not available")
class TestNLRBPopulationService:
    """Tests for NLRBPopulationService."""

    def test_import(self):
        from siege_utilities.geo.django.services.nlrb_service import (
            NLRBPopulationService,
        )

        assert NLRBPopulationService is not None

    def test_nlrb_regions_data(self):
        from siege_utilities.geo.django.services.nlrb_service import NLRB_REGIONS

        assert len(NLRB_REGIONS) > 20
        assert 1 in NLRB_REGIONS
        assert NLRB_REGIONS[1]["office"] == "Boston"
        assert "MA" in NLRB_REGIONS[1]["states"]

    def test_phoenix_and_oakland_registry_entries(self):
        from siege_utilities.geo.django.services.nlrb_service import NLRB_REGIONS

        assert NLRB_REGIONS[28] == {"office": "Phoenix", "states": ["AZ", "NM", "NV"]}
        assert NLRB_REGIONS[32] == {"office": "Oakland", "states": ["CA", "NV"]}

    def test_service_and_provider_share_registry(self):
        from siege_utilities.geo.django.services.nlrb_service import NLRB_REGIONS
        from siege_utilities.geo.providers.nlrb_regions import NLRB_REGIONS as provider_regions

        assert NLRB_REGIONS is provider_regions

    # test_service_instantiation (hasattr populate) removed in #2538: vacuous
    # presence check whose real behaviour is already covered by
    # TestNLRBPopulationPostGIS.test_default_command_on_empty_database (drives
    # populate via the management command and asserts NLRBRegion.objects.count()
    # == len(NLRB_REGIONS), region_office values, and without_geometry counts).
    # populate() is ORM-only (needs PostGIS); a mocked-DB rewrite would re-hollow.

    def test_populate_method_signature(self):
        import inspect
        from siege_utilities.geo.django.services.nlrb_service import (
            NLRBPopulationService,
        )

        sig = inspect.signature(NLRBPopulationService.populate)
        assert "vintage_year" in sig.parameters
        assert "update_existing" in sig.parameters
        assert "dissolve_counties" in sig.parameters

    def test_nlrb_population_result(self):
        from siege_utilities.geo.django.services.nlrb_service import (
            NLRBPopulationResult,
        )

        result = NLRBPopulationResult(records_created=5, records_skipped=3)
        assert result.success is True
        assert result.records_created == 5

    def test_nlrb_population_result_with_errors(self):
        from siege_utilities.geo.django.services.nlrb_service import (
            NLRBPopulationResult,
        )

        result = NLRBPopulationResult(errors=["something broke"])
        assert result.success is False

    def test_all_regions_have_office(self):
        from siege_utilities.geo.django.services.nlrb_service import NLRB_REGIONS

        for num, info in NLRB_REGIONS.items():
            assert "office" in info, f"Region {num} missing office"
            assert "states" in info, f"Region {num} missing states"
            assert len(info["states"]) > 0, f"Region {num} has no states"

    def test_region_numbers_are_positive(self):
        from siege_utilities.geo.django.services.nlrb_service import NLRB_REGIONS

        for num in NLRB_REGIONS:
            assert num > 0
            assert num <= 34


@pytest.mark.skipif(not _DJANGO_AVAILABLE, reason="GeoDjango/GDAL not available")
class TestNLRBManagementCommand:
    """Tests for populate_nlrb_regions management command."""

    def test_command_import(self):
        from siege_utilities.geo.django.management.commands.populate_nlrb_regions import (
            Command,
        )

        assert Command is not None

    def test_command_has_help(self):
        from siege_utilities.geo.django.management.commands.populate_nlrb_regions import (
            Command,
        )

        cmd = Command()
        assert cmd.help is not None
        assert len(cmd.help) > 0


@pytest.mark.postgis
@pytest.mark.django_db(transaction=True)
@pytest.mark.skipif(
    not _DJANGO_AVAILABLE or os.environ.get("SIEGE_TEST_POSTGIS") != "1",
    reason="Requires SIEGE_TEST_POSTGIS=1 and PostGIS; see docs/testing/postgis.md",
)
class TestNLRBPopulationPostGIS:
    """Exercise the migrated schema and population command on real PostGIS."""

    def test_default_command_on_empty_database(self):
        from django.core.management import call_command

        from siege_utilities.geo.django.models import County, NLRBRegion
        from siege_utilities.geo.django.services.nlrb_service import NLRB_REGIONS

        assert not County.objects.exists()
        assert not NLRBRegion.objects.exists()
        output = StringIO()
        call_command("populate_nlrb_regions", stdout=output)

        assert NLRBRegion.objects.count() == len(NLRB_REGIONS)
        assert NLRBRegion.objects.filter(geometry__isnull=True).count() == len(NLRB_REGIONS)
        assert f"created={len(NLRB_REGIONS)}" in output.getvalue()
        assert f"without_geometry={len(NLRB_REGIONS)}" in output.getvalue()
        assert "stale_registry_rows=0" in output.getvalue()
        assert "Done." not in output.getvalue()
        assert NLRBRegion.objects.get(region_number=28).region_office == "Phoenix"
        assert NLRBRegion.objects.get(region_number=32).region_office == "Oakland"

    @pytest.mark.parametrize("update_existing", [False, True], ids=["skip", "update"])
    def test_command_reports_stale_registry_rows_without_deleting(self, update_existing):
        from django.core.management import call_command

        from siege_utilities.geo.django.models import NLRBRegion
        from siege_utilities.geo.providers.nlrb_regions import NLRB_REGIONS

        # Include another vintage and an unverified prefix: count rows, not just
        # distinct region numbers, and report every number outside the registry.
        for number, year in [(11, 2024), (17, 2024), (24, 2024), (26, 2024), (17, 2023), (33, 2023)]:
            NLRBRegion.objects.create(
                region_number=number, region_office="Historical office", vintage_year=year,
            )
        current = NLRBRegion.objects.create(
            region_number=14, region_office="St. Louis", vintage_year=2024,
            states_covered=["IL", "MO"],
        )
        stale = NLRBRegion.objects.exclude(region_number__in=NLRB_REGIONS).order_by("pk")
        before = list(stale.values())

        output = StringIO()
        call_command("populate_nlrb_regions", update=update_existing, stdout=output)

        assert "stale_registry_rows=6" in output.getvalue()
        assert "region_numbers=[11, 17, 24, 26, 33]" in output.getvalue()
        assert list(stale.values()) == before
        current.refresh_from_db()
        expected_states = NLRB_REGIONS[14]["states"] if update_existing else ["IL", "MO"]
        assert current.states_covered == expected_states

    @pytest.mark.parametrize("dissolve_counties", [False, True])
    def test_missing_geometry_is_created_and_reported(self, dissolve_counties, caplog):
        from siege_utilities.geo.django.models import NLRBRegion
        from siege_utilities.geo.django.services.nlrb_service import (
            NLRB_REGIONS,
            NLRBPopulationService,
        )

        service = NLRBPopulationService()
        with caplog.at_level(logging.WARNING):
            result = service.populate(dissolve_counties=dissolve_counties)
        assert result.success
        assert result.records_created == len(NLRB_REGIONS)
        assert result.records_without_geometry == len(NLRB_REGIONS)
        assert NLRBRegion.objects.get(region_number=28).geometry is None
        assert f"{len(NLRB_REGIONS)} regions have no geometry" in caplog.text

        skipped = service.populate()
        assert skipped.records_skipped == len(NLRB_REGIONS)
        assert skipped.records_without_geometry == len(NLRB_REGIONS)
        updated = service.populate(update_existing=True)
        assert updated.records_updated == len(NLRB_REGIONS)
        assert updated.records_without_geometry == len(NLRB_REGIONS)

    @pytest.mark.parametrize("update_existing", [False, True], ids=["create", "update"])
    def test_partial_dissolve_is_null_and_reported(self, monkeypatch, update_existing):
        from django.contrib.gis.geos import MultiPolygon, Polygon
        from django.core.management import call_command

        from siege_utilities.geo.django.models import County, NLRBRegion
        from siege_utilities.geo.django.services import nlrb_service

        monkeypatch.setattr(nlrb_service, "NLRB_REGIONS", {
            28: nlrb_service.NLRB_REGIONS[28],
        })
        geometry = MultiPolygon(Polygon.from_bbox((0, 0, 1, 1)), srid=4326)
        # AZ/NV exist at the requested vintage; NM exists only at another one.
        for geoid, year in [("04001", 2025), ("32001", 2025), ("35001", 2024)]:
            County.objects.create(
                geoid=geoid, vintage_year=year, state_fips=geoid[:2],
                county_fips=geoid[2:], name=geoid, geometry=geometry,
            )
        if update_existing:
            NLRBRegion.objects.create(
                region_number=28, region_office="Phoenix", vintage_year=2025,
                geometry=geometry,
            )

        output = StringIO()
        call_command(
            "populate_nlrb_regions", year=2025, dissolve_counties=True,
            update=update_existing, stdout=output, force_color=True,
        )

        assert NLRBRegion.objects.get(region_number=28).geometry is None
        assert "without_geometry=1" in output.getvalue()
        assert "Incomplete geometry" in output.getvalue()
        assert "Done." not in output.getvalue()
        skipped = nlrb_service.NLRBPopulationService().populate(vintage_year=2025)
        assert skipped.records_without_geometry == 1

    @pytest.mark.parametrize("second_x", [1, 3], ids=["polygon", "multipolygon"])
    def test_dissolve_uses_one_vintage_and_database_union(self, second_x):
        from django.contrib.gis.geos import MultiPolygon, Polygon
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from siege_utilities.geo.django.models import County, NLRBRegion
        from siege_utilities.geo.django.services.nlrb_service import (
            NLRB_REGIONS,
            NLRBPopulationService,
        )

        def square(x):
            return MultiPolygon(Polygon.from_bbox((x, 0, x + 1, 1)), srid=4326)

        for geoid, year, x in [
            ("04001", 2025, 0), ("04003", 2025, second_x),
            ("04001", 2024, 10), ("06001", 2025, 20),
            ("35001", 2025, 30), ("32001", 2025, 40),
        ]:
            County.objects.create(
                geoid=geoid, vintage_year=year, state_fips=geoid[:2],
                county_fips=geoid[2:], name=geoid, geometry=square(x),
            )

        service = NLRBPopulationService()
        with CaptureQueriesContext(connection) as queries:
            dissolved = service._dissolve_county_geometry(["AZ"], vintage_year=2025)
        assert len(queries) == 1
        assert "ST_UNION(" in queries[0]["sql"].upper()
        assert isinstance(dissolved, MultiPolygon)
        assert dissolved.srid == 4326
        assert dissolved.equals(square(0).union(square(second_x)))
        assert service._dissolve_county_geometry(["AZ"], vintage_year=2023) is None
        assert service._dissolve_county_geometry(["XX"], vintage_year=2025) is None
        assert service._dissolve_county_geometry(["AZ", "XX"], vintage_year=2025) is None

        az_nm = service._dissolve_county_geometry(["AZ", "NM"], vintage_year=2025)
        assert az_nm.equals(dissolved.union(square(30)))

        result = service.populate(vintage_year=2025, dissolve_counties=True)
        phoenix = NLRBRegion.objects.get(region_number=28, vintage_year=2025)
        # Phoenix now includes NV too; every listed state must contribute.
        expected_phoenix = az_nm.union(square(40))
        assert phoenix.geometry.equals(expected_phoenix)
        assert result.records_without_geometry == NLRBRegion.objects.filter(geometry__isnull=True).count()
        assert 0 < result.records_without_geometry < len(NLRB_REGIONS)

        # Metadata-only updates retain geometry and report the persisted state.
        updated = service.populate(vintage_year=2025, update_existing=True)
        phoenix.refresh_from_db()
        assert phoenix.geometry.equals(expected_phoenix)
        assert updated.records_without_geometry == result.records_without_geometry
