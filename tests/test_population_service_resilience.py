"""Exercise real CHECK failures and savepoints without a PostGIS server.

The test model stores geometry as text. All queries, inserts, updates,
constraints, and transactions use Django's real SQLite backend; only the
download and model selection are replaced. No spatial SQL is exercised.
"""

import logging

import pytest

gpd = pytest.importorskip("geopandas", reason="Install siege-utilities[geo] to run loader tests.")
pytest.importorskip("django", reason="Install siege-utilities[geodjango] to run loader tests.")
from django.core.exceptions import ImproperlyConfigured

try:
    from django.contrib.gis.db import models as gis_models  # noqa: F401
except (ImportError, ImproperlyConfigured, OSError):
    pytest.skip(
        "Install GDAL/GEOS and configure GDAL_LIBRARY_PATH/GEOS_LIBRARY_PATH to run loader tests.",
        allow_module_level=True,
    )

from django.db import connections, models
from django.db.utils import ConnectionHandler
from django.test.utils import CaptureQueriesContext, isolate_apps
from shapely.geometry import Polygon

from siege_utilities.geo.django.models import StateLegislativeLower
from siege_utilities.geo.django.services.population_service import BoundaryPopulationService

# A deliberate non-PostGIS DB test: the boundary_table fixture drives Django's
# real in-memory SQLite backend via django_db_blocker, not a live PostGIS
# server. Mark it local_db so the root conftest's PostGIS routing guard treats
# it as an intentional non-PostGIS DB contract rather than an unmarked one (#1680).
pytestmark = pytest.mark.local_db


@pytest.fixture
def boundary_table(django_db_blocker):
    original = connections["default"]
    local = ConnectionHandler({
        "default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"},
    })["default"]
    with isolate_apps(), django_db_blocker.unblock():
        class Boundary(models.Model):
            geoid = models.CharField(max_length=5)
            vintage_year = models.PositiveSmallIntegerField()
            name = models.CharField(max_length=255)
            geometry = models.TextField()
            state_fips = models.CharField(max_length=2)
            district_number = models.CharField(max_length=3)
            area_land = models.BigIntegerField(null=True)
            area_water = models.BigIntegerField(null=True)

            parse_geoid = staticmethod(StateLegislativeLower.parse_geoid)

            def prepare_for_bulk(self):
                # The loader's bulk contract (#1539); this stand-in derives nothing.
                return self

            class Meta:
                app_label = "population_tests"
                unique_together = [("geoid", "vintage_year")]
                constraints = [
                    *StateLegislativeLower._meta.constraints,
                    models.CheckConstraint(
                        condition=models.Q(area_land__gte=0), name="nonnegative_land"
                    ),
                ]

        connections["default"] = local
        try:
            with local.schema_editor() as editor:
                editor.create_model(Boundary)
            yield Boundary
        finally:
            local.close()
            connections["default"] = original


@pytest.fixture
def service(boundary_table, monkeypatch):
    service = BoundaryPopulationService()
    monkeypatch.setattr(service, "_get_model", lambda geography_type: boundary_table)
    return service


def _supply_rows(service, monkeypatch, geoids, land=None):
    frame = gpd.GeoDataFrame(
        {
            "GEOID": geoids,
            "NAME": ["District " + geoid for geoid in geoids],
            "ALAND": land if land is not None else [1] * len(geoids),
            "AWATER": [0] * len(geoids),
        },
        geometry=[Polygon([(0, 0), (1, 0), (1, 1), (0, 0)])] * len(geoids),
        crs="EPSG:4326",
    )
    monkeypatch.setattr(service, "_download_boundaries", lambda *args: frame)


@pytest.mark.parametrize("batch_size", [2, 100], ids=["full-batch", "final-batch"])
def test_populate_keeps_valid_rows_after_check_failure(
    service, boundary_table, monkeypatch, caplog, batch_size
):
    """A malformed GEOID raises IntegrityError, without losing earlier/later rows."""
    _supply_rows(service, monkeypatch, ["27001", "27002", "27003", "27!04", "27005"])
    with caplog.at_level(logging.WARNING):
        result = service.populate("sldl", 2024, "27", batch_size=batch_size)

    assert list(boundary_table.objects.order_by("geoid").values_list("geoid", flat=True)) == [
        "27001", "27002", "27003", "27005",
    ]
    assert (result.records_created, result.records_skipped, result.total_processed) == (4, 1, 5)
    assert not result.success
    assert len(result.errors) == 1
    assert "27!04" in result.errors[0]
    assert len(caplog.records) == 1
    assert caplog.records[0].levelno == logging.WARNING
    assert "27!04" in caplog.text


def test_populate_reports_each_invalid_row(service, boundary_table, monkeypatch, caplog):
    """Both GEOID and land-area CHECK constraints raise real IntegrityError."""
    _supply_rows(service, monkeypatch, ["27!01", "27002", "27003"], [1, -1, 1])
    with caplog.at_level(logging.WARNING):
        result = service.populate("sldl", 2024, "27")

    assert list(boundary_table.objects.values_list("geoid", flat=True)) == ["27003"]
    assert (result.records_created, result.records_skipped) == (1, 2)
    assert len(result.errors) == len(caplog.records) == 2
    assert "27!01" in caplog.text and "27002" in caplog.text
    assert all(record.levelno == logging.WARNING for record in caplog.records)


def test_populate_reports_duplicate_in_batch(service, boundary_table, monkeypatch, caplog):
    """A UNIQUE IntegrityError is reported rather than counted as a created row."""
    _supply_rows(service, monkeypatch, ["27001", "27001", "27002"])
    with caplog.at_level(logging.WARNING):
        result = service.populate("sldl", 2024, "27")

    assert boundary_table.objects.count() == 2
    assert (result.records_created, result.records_skipped) == (2, 1)
    assert len(result.errors) == len(caplog.records) == 1
    assert "27001" in caplog.text


def test_populate_keeps_valid_rows_after_update_check_failure(
    service, boundary_table, monkeypatch, caplog
):
    """An UPDATE IntegrityError must roll back before the next row's query."""
    _supply_rows(service, monkeypatch, ["27001"])
    service.populate("sldl", 2024, "27")
    # Exclude the seed call's summary from the update assertion.
    caplog.clear()
    _supply_rows(service, monkeypatch, ["27001", "27002"], [-1, 2])
    with caplog.at_level(logging.WARNING):
        result = service.populate("sldl", 2024, "27", update_existing=True)

    assert boundary_table.objects.get(geoid="27001").area_land == 1
    assert boundary_table.objects.get(geoid="27002").area_land == 2
    assert (result.records_created, result.records_updated, result.records_skipped) == (1, 0, 1)
    assert len(result.errors) == len(caplog.records) == 1
    assert caplog.records[0].levelno == logging.WARNING
    assert "27001" in caplog.text


def test_populate_healthy_rows_use_bulk_insert(service, boundary_table, monkeypatch):
    _supply_rows(service, monkeypatch, ["27001", "27002", "27003"])
    with CaptureQueriesContext(connections["default"]) as queries:
        result = service.populate("sldl", 2024, "27")

    assert boundary_table.objects.count() == result.records_created == 3
    assert result.success and result.records_skipped == 0
    assert len([query for query in queries if query["sql"].startswith("INSERT")]) == 1


def test_command_exits_nonzero_and_counts_per_record_errors(
    service, boundary_table, monkeypatch
):
    from io import StringIO
    from siege_utilities.geo.django.management.commands import populate_boundaries

    _supply_rows(service, monkeypatch, ["27001", "bad"])
    monkeypatch.setattr(populate_boundaries, "BoundaryPopulationService", lambda: service)
    output, error = StringIO(), StringIO()
    command = populate_boundaries.Command(stdout=output, stderr=error)
    with pytest.raises(SystemExit) as exc:
        command.run_from_argv([
            "manage.py", "populate_boundaries", "--year", "2024",
            "--type", "sldl", "--state", "27",
        ])
    assert exc.value.code == 1
    assert "Total errors: 1" in output.getvalue()
    assert "1 created, 0 updated, 1 skipped" in output.getvalue()
    assert "1 errors" in error.getvalue()
    assert list(boundary_table.objects.values_list("geoid", flat=True)) == ["27001"]


@pytest.fixture
def system_check_warning():
    """Register a Django system-check warning for the duration of a test.

    Hosted CI with GDAL < 3.9 emits ``gis.W001`` from Django's system checks
    on every command run. The stand-in makes that environment reproducible
    on any GDAL version.
    """
    from django.core import checks

    def _warn(app_configs, **kwargs):
        return [checks.Warning("stand-in system-check warning", id="tests.W001")]

    checks.register(_warn)
    yield
    checks.registry.registry.registered_checks.discard(_warn)


@pytest.mark.parametrize("state,abbreviation", [("06", "CA"), ("15", "HI"), ("41", "OR")])
def test_command_skips_unpublished_vtd_without_error(
    service, monkeypatch, system_check_warning, state, abbreviation
):
    from io import StringIO
    from unittest.mock import patch
    from siege_utilities.geo.django.management.commands import populate_boundaries

    monkeypatch.setattr(populate_boundaries, "BoundaryPopulationService", lambda: service)
    output, error = StringIO(), StringIO()
    command = populate_boundaries.Command(stdout=output, stderr=error)
    # --skip-checks keeps environment-dependent system-check warnings out of
    # the stderr this test asserts on; the command's own stderr stays strict.
    with patch("requests.sessions.Session.request", side_effect=AssertionError("unexpected network")):
        command.run_from_argv([
            "manage.py", "populate_boundaries", "--year", "2020",
            "--type", "vtd", "--state", state, "--skip-checks",
        ])
    assert error.getvalue() == ""
    assert f"VTD 2020 not published for {abbreviation} by Census" in output.getvalue()
    assert "0 created, 0 updated, 1 skipped, 0 errors" in output.getvalue()


def test_system_check_warning_reaches_stderr_without_skip_checks(service, monkeypatch, system_check_warning):
    # Control for #1868: without --skip-checks the stand-in warning does reach
    # the command's stderr, so the fixture reproduces the hosted gis.W001 case.
    from io import StringIO
    from unittest.mock import patch
    from siege_utilities.geo.django.management.commands import populate_boundaries

    monkeypatch.setattr(populate_boundaries, "BoundaryPopulationService", lambda: service)
    output, error = StringIO(), StringIO()
    command = populate_boundaries.Command(stdout=output, stderr=error)
    with patch("requests.sessions.Session.request", side_effect=AssertionError("unexpected network")):
        command.run_from_argv([
            "manage.py", "populate_boundaries", "--year", "2020",
            "--type", "vtd", "--state", "06",
        ])
    assert "tests.W001" in error.getvalue()


def test_skip_checks_still_surfaces_genuine_command_errors(
    service, boundary_table, monkeypatch, system_check_warning
):
    # Control for #1868: --skip-checks removes only system-check output. A
    # genuine command error still reaches stderr, so an empty-stderr assertion
    # would fail on it.
    from io import StringIO
    from siege_utilities.geo.django.management.commands import populate_boundaries

    _supply_rows(service, monkeypatch, ["27001", "bad"])
    monkeypatch.setattr(populate_boundaries, "BoundaryPopulationService", lambda: service)
    output, error = StringIO(), StringIO()
    command = populate_boundaries.Command(stdout=output, stderr=error)
    with pytest.raises(SystemExit) as exc:
        command.run_from_argv([
            "manage.py", "populate_boundaries", "--year", "2024",
            "--type", "sldl", "--state", "27", "--skip-checks",
        ])
    assert exc.value.code == 1
    assert "1 errors" in error.getvalue()
    assert "tests.W001" not in error.getvalue()
