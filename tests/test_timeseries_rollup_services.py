"""
Unit tests for TimeseriesService and DemographicRollupService.

Tests service class structure, statistics helpers, and configuration
without requiring a full Django database.
"""


import os

import pytest

# Skip entire module if GDAL is not available (CI without geospatial libs)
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


@pytest.mark.skipif(
    not _DJANGO_AVAILABLE,
    reason="GeoDjango/GDAL not available",
)
class TestTimeseriesService:
    """Tests for TimeseriesService."""

    def test_import(self):
        from siege_utilities.geo.django.services.timeseries_service import TimeseriesService

        assert TimeseriesService is not None

    def test_init_default_dataset(self):
        from siege_utilities.geo.django.services.timeseries_service import TimeseriesService

        svc = TimeseriesService()
        assert svc.dataset == "acs5"

    def test_init_custom_dataset(self):
        from siege_utilities.geo.django.services.timeseries_service import TimeseriesService

        svc = TimeseriesService(dataset="acs1")
        assert svc.dataset == "acs1"

    def test_std_dev(self):
        from siege_utilities.geo.django.services.timeseries_service import TimeseriesService

        values = [10, 20, 30]
        mean = 20
        sd = TimeseriesService._std_dev(values, mean)
        assert abs(sd - 8.1649658) < 0.001

    def test_cagr_positive_growth(self):
        from siege_utilities.geo.django.services.timeseries_service import TimeseriesService

        # 100 → 200 over 5 periods ≈ 14.87% CAGR
        cagr = TimeseriesService._cagr(100, 200, 5)
        assert cagr is not None
        assert abs(cagr - 0.1487) < 0.001

    def test_cagr_zero_start_raises(self):
        from siege_utilities.geo.django.services.timeseries_service import TimeseriesService

        # SU-1: CAGR is undefined for a zero start value; _cagr raises ValueError
        # (its return type is float) rather than returning None.
        with pytest.raises(ValueError):
            TimeseriesService._cagr(0, 100, 5)

    @pytest.mark.parametrize("periods", [1, 2, 10])
    @pytest.mark.parametrize("end_value", [-666666666, -999999999, -1])
    def test_cagr_negative_end_raises(self, end_value, periods):
        from siege_utilities.geo.django.services.timeseries_service import TimeseriesService

        # A raw Census sentinel kept as the last value gives a negative
        # end/start ratio. Its fractional power is a complex number, which the
        # cagr FloatField cannot store, so the helper must report the CAGR as
        # undefined (ValueError) for the caller to store None (#1622).
        with pytest.raises(ValueError, match="negative"):
            TimeseriesService._cagr(1000, end_value, periods)

    def test_cagr_zero_end_is_total_decline(self):
        from siege_utilities.geo.django.services.timeseries_service import TimeseriesService

        # A zero end is a real -100% rate, not undefined.
        assert TimeseriesService._cagr(1000, 0, 10) == -1.0

    def test_trend_direction_increasing(self):
        from siege_utilities.geo.django.services.timeseries_service import TimeseriesService

        assert TimeseriesService._trend_direction([10, 20, 30, 40]) == "increasing"

    def test_trend_direction_decreasing(self):
        from siege_utilities.geo.django.services.timeseries_service import TimeseriesService

        assert TimeseriesService._trend_direction([40, 30, 20, 10]) == "decreasing"

    def test_trend_direction_stable(self):
        from siege_utilities.geo.django.services.timeseries_service import TimeseriesService

        assert TimeseriesService._trend_direction([100, 100, 100, 100]) == "stable"

    def test_resolve_model_known_level(self):
        from siege_utilities.geo.django.services.timeseries_service import TimeseriesService
        from siege_utilities.geo.django.models import Tract

        svc = TimeseriesService()
        model = svc._resolve_model("tract")
        assert model is Tract

    def test_resolve_model_unknown_level_raises(self):
        from siege_utilities.geo.django.services.timeseries_service import TimeseriesService

        # SU-1: an unknown geography level is invalid input; _resolve_model
        # raises ValueError rather than returning None.
        svc = TimeseriesService()
        with pytest.raises(ValueError):
            svc._resolve_model("galaxy")


@pytest.mark.skipif(
    not _DJANGO_AVAILABLE,
    reason="GeoDjango/GDAL not available",
)
class TestDemographicRollupService:
    """Tests for DemographicRollupService."""

    def test_import(self):
        from siege_utilities.geo.django.services.rollup_service import DemographicRollupService

        assert DemographicRollupService is not None

    def test_init_default_dataset(self):
        from siege_utilities.geo.django.services.rollup_service import DemographicRollupService

        svc = DemographicRollupService()
        assert svc.dataset == "acs5"

    def test_geoid_prefix_lengths(self):
        from siege_utilities.geo.django.services.rollup_service import DemographicRollupService

        assert DemographicRollupService.GEOID_PREFIX_LENGTHS["state"] == 2
        assert DemographicRollupService.GEOID_PREFIX_LENGTHS["county"] == 5
        assert DemographicRollupService.GEOID_PREFIX_LENGTHS["tract"] == 11

    def test_resolve_model_county(self):
        from siege_utilities.geo.django.services.rollup_service import DemographicRollupService
        from siege_utilities.geo.django.models import County

        svc = DemographicRollupService()
        assert svc._resolve_model("county") is County

    def test_resolve_model_unknown(self):
        from siege_utilities.geo.django.services.rollup_service import DemographicRollupService

        svc = DemographicRollupService()
        assert svc._resolve_model("galaxy") is None

    def test_rollup_result_has_coverage_ratio(self):
        from siege_utilities.geo.django.services.rollup_service import RollupResult

        r = RollupResult(
            source_level="tract",
            target_level="county",
            variable_code="B01001_001E",
        )
        assert r.coverage_ratio == 1.0

    def test_rollup_result_custom_coverage(self):
        from siege_utilities.geo.django.services.rollup_service import RollupResult

        r = RollupResult(
            source_level="tract",
            target_level="county",
            variable_code="B01001_001E",
            coverage_ratio=0.75,
        )
        assert r.coverage_ratio == 0.75

    def test_rollup_accepts_crosswalk_year(self):
        """Verify the rollup method signature accepts crosswalk_year."""
        import inspect
        from siege_utilities.geo.django.services.rollup_service import DemographicRollupService

        sig = inspect.signature(DemographicRollupService.rollup)
        assert "crosswalk_year" in sig.parameters
        assert sig.parameters["crosswalk_year"].default is None

    def test_rollup_accepts_min_coverage(self):
        """Verify the rollup method signature accepts min_coverage."""
        import inspect
        from siege_utilities.geo.django.services.rollup_service import DemographicRollupService

        sig = inspect.signature(DemographicRollupService.rollup)
        assert "min_coverage" in sig.parameters
        assert sig.parameters["min_coverage"].default == 0.5

    # test_build_crosswalk_map behaviour (grouping of real TemporalCrosswalk
    # rows) moved to TestDemographicRollupCrosswalkMapPostGIS below (#2538):
    # _build_crosswalk_map hits the ORM, so it needs a live PostGIS DB and the
    # @pytest.mark.postgis gate — a presence check here was vacuous.


@pytest.mark.skipif(
    not _DJANGO_AVAILABLE,
    reason="GeoDjango/GDAL not available",
)
class TestServiceExports:
    """Tests for service module exports."""

    def test_timeseries_service_exported(self):
        from siege_utilities.geo.django.services import TimeseriesService

        assert TimeseriesService is not None

    def test_rollup_service_exported(self):
        from siege_utilities.geo.django.services import DemographicRollupService

        assert DemographicRollupService is not None


@pytest.mark.postgis
@pytest.mark.django_db(transaction=True)
@pytest.mark.skipif(
    not _DJANGO_AVAILABLE or os.environ.get("SIEGE_TEST_POSTGIS") != "1",
    reason="Requires SIEGE_TEST_POSTGIS=1 and PostGIS; see docs/testing/postgis.md",
)
class TestDemographicRollupCrosswalkMapPostGIS:
    """Exercise _build_crosswalk_map against real TemporalCrosswalk rows (#2538).

    _build_crosswalk_map queries the ORM, so it needs a live PostGIS lane; the
    old presence check (hasattr/callable) proved nothing about the grouping.
    """

    def test_build_crosswalk_map_groups_targets_by_source(self):
        from decimal import Decimal

        from siege_utilities.geo.django.models.crosswalks import TemporalCrosswalk
        from siege_utilities.geo.django.services.rollup_service import (
            DemographicRollupService,
        )

        base = dict(
            source_type="block_group",
            target_type="block_group",
            source_vintage_year=2010,
            target_vintage_year=2020,
            weight_type="population",
        )
        TemporalCrosswalk.objects.create(
            source_boundary_id="A", target_boundary_id="X",
            weight=Decimal("0.6"), relationship="SPLIT", **base,
        )
        TemporalCrosswalk.objects.create(
            source_boundary_id="A", target_boundary_id="Y",
            weight=Decimal("0.4"), relationship="SPLIT", **base,
        )
        TemporalCrosswalk.objects.create(
            source_boundary_id="B", target_boundary_id="Z",
            weight=Decimal("1.0"), relationship="IDENTICAL", **base,
        )
        # A different-vintage row that must be excluded by the filter.
        TemporalCrosswalk.objects.create(
            source_boundary_id="A", target_boundary_id="OLD",
            weight=Decimal("1.0"), relationship="IDENTICAL",
            source_type="block_group", target_type="block_group",
            source_vintage_year=2000, target_vintage_year=2010,
            weight_type="population",
        )

        mapping = DemographicRollupService()._build_crosswalk_map(
            "block_group", 2010, 2020,
        )

        assert set(mapping) == {"A", "B"}  # 2000->2010 row excluded
        assert sorted((t, float(w)) for t, w in mapping["A"]) == [
            ("X", 0.6), ("Y", 0.4),
        ]
        assert [(t, float(w)) for t, w in mapping["B"]] == [("Z", 1.0)]
