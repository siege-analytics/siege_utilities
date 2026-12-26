"""Query-count regression for the loader N+1 existence checks (#1630).

BoundaryPopulationService.populate ran one SELECT per input row (geoid lookup)
inside a single transaction — hundreds of thousands of round-trips at block
scale. It now prefetches existing identities once, so the query count is
O(N / batch_size), not O(N).

Runs against a real in-memory SQLite backend (no PostGIS needed), so the query
count is exact and verifiable locally.
"""

import pytest

gpd = pytest.importorskip("geopandas", reason="Install siege-utilities[geo].")
pytest.importorskip("django", reason="Install siege-utilities[geodjango].")
from django.core.exceptions import ImproperlyConfigured

try:
    from django.contrib.gis.db import models as gis_models  # noqa: F401
except (ImportError, ImproperlyConfigured, OSError):
    pytest.skip(
        "Install GDAL/GEOS to run loader tests.", allow_module_level=True
    )

from django.db import connections, models
from django.db.utils import ConnectionHandler
from django.test.utils import CaptureQueriesContext, isolate_apps
from shapely.geometry import Polygon

from siege_utilities.geo.django.models import StateLegislativeLower
from siege_utilities.geo.django.services.population_service import BoundaryPopulationService

# A deliberate non-PostGIS DB test: boundary_table drives Django's real
# in-memory SQLite backend via django_db_blocker (see module docstring), not a
# live PostGIS server. Mark it local_db so the root conftest's PostGIS routing
# guard treats it as an intentional non-PostGIS DB contract (#1680).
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
                return self

            class Meta:
                app_label = "population_qcount_tests"
                unique_together = [("geoid", "vintage_year")]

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
    svc = BoundaryPopulationService()
    monkeypatch.setattr(svc, "_get_model", lambda geography_type: boundary_table)
    return svc


def _supply(service, monkeypatch, n):
    geoids = [f"27{i:03d}" for i in range(n)]
    frame = gpd.GeoDataFrame(
        {
            "GEOID": geoids,
            "NAME": [f"District {g}" for g in geoids],
            "ALAND": [1] * n,
            "AWATER": [0] * n,
        },
        geometry=[Polygon([(0, 0), (1, 0), (1, 1), (0, 0)])] * n,
        crs="EPSG:4326",
    )
    monkeypatch.setattr(service, "_download_boundaries", lambda *args: frame)


def _count_queries(service, monkeypatch, n, batch_size, year):
    # A distinct vintage_year per call keeps runs independent in the shared
    # in-memory DB (the prefetch + unique key are scoped by vintage_year).
    _supply(service, monkeypatch, n)
    with CaptureQueriesContext(connections["default"]) as ctx:
        result = service.populate("sldl", year, "27", batch_size=batch_size)
    assert result.records_created == n, result.errors[:3]
    return len(ctx.captured_queries)


def test_populate_is_not_n_plus_one(service, monkeypatch):
    # 1000 rows must not cost ~1000 per-row SELECTs. Pre-fix this was >1000.
    n = 1000
    queries = _count_queries(service, monkeypatch, n, batch_size=500, year=2024)
    assert queries < 20, f"populate({n}) used {queries} queries — looks like N+1"


def test_query_count_scales_with_batches_not_rows(service, monkeypatch):
    # Same batch_size, 10x the rows → only the extra INSERT batches add queries,
    # NOT one-per-row. With batch_size=100: 100 rows = 1 batch, 1000 = 10 batches.
    # (An exact pin is avoided on purpose: the per-batch savepoint SQL count can
    # differ by backend/Django version, which would flake green-local/red-CI.
    # The structural property — growth is O(batches), not O(rows) — is what
    # proves the N+1 is gone.)
    q_small = _count_queries(service, monkeypatch, 100, batch_size=100, year=2024)
    q_large = _count_queries(service, monkeypatch, 1000, batch_size=100, year=2022)
    # 9 extra batches add a small constant each (~3), nowhere near the ~900
    # per-row SELECTs the pre-fix code issued. Headroom for savepoint variance.
    assert q_large - q_small <= 9 * 6, (
        f"query growth {q_large - q_small} for 9 extra batches looks per-row"
    )
