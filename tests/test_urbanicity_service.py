"""
Unit tests for UrbanicityClassificationService and classify_urbanicity command.

Tests service class structure, classification logic, and result dataclass
without requiring a full Django database.
"""

import pytest

# Skip Django-dependent tests if GDAL is not available (CI without geospatial libs)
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


# ---- Tests that don't require Django ----


class TestClassifyUrbanicityFunction:
    """Test the pure classify_urbanicity function against the NCES EDGE locale
    rules (issue #1443).

    NCES rules encoded here (NOT the pre-#1443 distance-based substitute):
      - City (11-13) = inside a principal city of a UA, sized by the
        PRINCIPAL-CITY population.
      - Suburb (21-23) = inside a UA but not a principal city, sized by the
        URBANIZED-AREA population.
      - Town (31-33) = inside an Urban Cluster, by distance to the nearest UA
        (<=10 fringe, <=35 distant, else remote).
      - Rural (41-43) = neither, by distance to the nearest UA (<=5, <=25) or
        UC (<=2.5, <=10).
    City/Suburb size uses only the 250k (Large) and 100k (Midsize) cuts; Small
    is any principal city/UA under 100k, with no lower bound.
    """

    def test_large_city(self):
        from siege_utilities.config.nces_constants import classify_urbanicity

        result = classify_urbanicity(
            in_urbanized_area=True,
            in_principal_city=True,
            principal_city_population=300000,
        )
        assert result == "city_large"

    def test_large_suburb(self):
        """In a large UA but outside its principal city -> Suburb-Large,
        regardless of distance (membership, not distance, decides city vs
        suburb)."""
        from siege_utilities.config.nces_constants import classify_urbanicity

        result = classify_urbanicity(
            in_urbanized_area=True,
            in_principal_city=False,
            urbanized_area_population=300000,
        )
        assert result == "suburb_large"

    def test_midsize_city(self):
        from siege_utilities.config.nces_constants import classify_urbanicity

        result = classify_urbanicity(
            in_urbanized_area=True,
            in_principal_city=True,
            principal_city_population=150000,
        )
        assert result == "city_midsize"

    def test_midsize_suburb(self):
        from siege_utilities.config.nces_constants import classify_urbanicity

        result = classify_urbanicity(
            in_urbanized_area=True,
            in_principal_city=False,
            urbanized_area_population=150000,
        )
        assert result == "suburb_midsize"

    def test_small_city(self):
        from siege_utilities.config.nces_constants import classify_urbanicity

        result = classify_urbanicity(
            in_urbanized_area=True,
            in_principal_city=True,
            principal_city_population=30000,
        )
        assert result == "city_small"

    def test_small_city_just_under_100k(self):
        """NCES Small City = any principal city under 100k (no lower bound);
        99,999 is Small, not the removed 25k 'small city' rule."""
        from siege_utilities.config.nces_constants import classify_urbanicity

        result = classify_urbanicity(
            in_urbanized_area=True,
            in_principal_city=True,
            principal_city_population=99999,
        )
        assert result == "city_small"

    def test_small_suburb(self):
        from siege_utilities.config.nces_constants import classify_urbanicity

        result = classify_urbanicity(
            in_urbanized_area=True,
            in_principal_city=False,
            urbanized_area_population=30000,
        )
        assert result == "suburb_small"

    def test_town_fringe(self):
        """Town 8 mi from a UA -> Town-Fringe (NCES: <=10 mi). Issue #1443
        Done-when example."""
        from siege_utilities.config.nces_constants import classify_urbanicity

        result = classify_urbanicity(
            in_urbanized_area=False,
            in_urban_cluster=True,
            distance_to_ua_miles=8.0,
        )
        assert result == "town_fringe"

    def test_town_distant(self):
        """20 mi from a UA is Town-Distant (NCES town band 10-35), not Remote
        (the pre-#1443 code used the 25 mi rural cut here)."""
        from siege_utilities.config.nces_constants import classify_urbanicity

        result = classify_urbanicity(
            in_urbanized_area=False,
            in_urban_cluster=True,
            distance_to_ua_miles=20.0,
        )
        assert result == "town_distant"

    def test_town_remote(self):
        from siege_utilities.config.nces_constants import classify_urbanicity

        result = classify_urbanicity(
            in_urbanized_area=False,
            in_urban_cluster=True,
            distance_to_ua_miles=40.0,
        )
        assert result == "town_remote"

    def test_rural_fringe_by_ua(self):
        from siege_utilities.config.nces_constants import classify_urbanicity

        result = classify_urbanicity(
            in_urbanized_area=False,
            in_urban_cluster=False,
            distance_to_ua_miles=3.0,
        )
        assert result == "rural_fringe"

    def test_rural_fringe_by_uc(self):
        """Rural-Fringe also applies within 2.5 mi of an Urban Cluster even
        when the nearest UA is far."""
        from siege_utilities.config.nces_constants import classify_urbanicity

        result = classify_urbanicity(
            in_urbanized_area=False,
            in_urban_cluster=False,
            distance_to_ua_miles=100.0,
            distance_to_uc_miles=2.0,
        )
        assert result == "rural_fringe"

    def test_rural_distant(self):
        from siege_utilities.config.nces_constants import classify_urbanicity

        result = classify_urbanicity(
            in_urbanized_area=False,
            in_urban_cluster=False,
            distance_to_ua_miles=20.0,
        )
        assert result == "rural_distant"

    def test_rural_remote(self):
        from siege_utilities.config.nces_constants import classify_urbanicity

        result = classify_urbanicity(
            in_urbanized_area=False,
            in_urban_cluster=False,
            distance_to_ua_miles=40.0,
            distance_to_uc_miles=50.0,
        )
        assert result == "rural_remote"

    def test_boundary_large_city_threshold(self):
        """250,000 is the Large City/Suburb threshold (inclusive)."""
        from siege_utilities.config.nces_constants import classify_urbanicity

        assert (
            classify_urbanicity(
                in_urbanized_area=True,
                in_principal_city=True,
                principal_city_population=250000,
            )
            == "city_large"
        )
        assert (
            classify_urbanicity(
                in_urbanized_area=True,
                in_principal_city=False,
                urbanized_area_population=250000,
            )
            == "suburb_large"
        )

    def test_boundary_midsize_threshold(self):
        """100,000 is the Midsize threshold (inclusive)."""
        from siege_utilities.config.nces_constants import classify_urbanicity

        assert (
            classify_urbanicity(
                in_urbanized_area=True,
                in_principal_city=True,
                principal_city_population=100000,
            )
            == "city_midsize"
        )

    def test_boundary_town_fringe_distant_10mi(self):
        """10 mi is the Town-Fringe/Distant boundary (inclusive fringe)."""
        from siege_utilities.config.nces_constants import classify_urbanicity

        assert (
            classify_urbanicity(
                in_urbanized_area=False,
                in_urban_cluster=True,
                distance_to_ua_miles=10.0,
            )
            == "town_fringe"
        )
        assert (
            classify_urbanicity(
                in_urbanized_area=False,
                in_urban_cluster=True,
                distance_to_ua_miles=35.0,
            )
            == "town_distant"
        )

    def test_manhattan_regression(self):
        """Issue #1443 headline: a dense tract inside a large principal city
        is City-Large (11), NOT Town-Fringe (31)."""
        from siege_utilities.config.nces_constants import (
            LOCALE_CODE_TO_NUMERIC,
            classify_urbanicity,
        )

        subcategory = classify_urbanicity(
            in_urbanized_area=True,
            in_principal_city=True,
            principal_city_population=1_600_000,
        )
        assert subcategory == "city_large"
        assert LOCALE_CODE_TO_NUMERIC[subcategory] == 11

    def test_done_when_codes(self):
        """Issue #1443 Done-when: principal city of a UA with pop>=250k -> 11,
        and a town 8 mi from a UA -> 31."""
        from siege_utilities.config.nces_constants import (
            LOCALE_CODE_TO_NUMERIC,
            classify_urbanicity,
        )

        city = classify_urbanicity(
            in_urbanized_area=True,
            in_principal_city=True,
            principal_city_population=250000,
        )
        assert LOCALE_CODE_TO_NUMERIC[city] == 11

        town = classify_urbanicity(
            in_urbanized_area=False,
            in_urban_cluster=True,
            distance_to_ua_miles=8.0,
        )
        assert LOCALE_CODE_TO_NUMERIC[town] == 31

    def test_city_requires_principal_city_population(self):
        """City classification cannot be sized without a principal-city
        population; the function raises rather than inventing a subtype."""
        import pytest

        from siege_utilities.config.nces_constants import classify_urbanicity

        with pytest.raises(ValueError, match="principal_city_population"):
            classify_urbanicity(in_urbanized_area=True, in_principal_city=True)

    def test_suburb_requires_ua_population(self):
        import pytest

        from siege_utilities.config.nces_constants import classify_urbanicity

        with pytest.raises(ValueError, match="urbanized_area_population"):
            classify_urbanicity(in_urbanized_area=True, in_principal_city=False)

    def test_town_requires_ua_distance(self):
        import pytest

        from siege_utilities.config.nces_constants import classify_urbanicity

        with pytest.raises(ValueError, match="distance_to_ua_miles"):
            classify_urbanicity(in_urbanized_area=False, in_urban_cluster=True)

    def test_agrees_with_locale_classifier_thresholds(self):
        """classify_urbanicity reproduces the thresholds used by the spatial
        classifier in geo/locale.py (they must not drift apart)."""
        from siege_utilities.config.nces_constants import (
            DISTANCE_THRESHOLDS,
            POPULATION_THRESHOLDS,
            TOWN_DISTANCE_THRESHOLDS,
        )

        # geo/locale.py uses POPULATION_THRESHOLDS large/midsize for City and
        # Suburb size, literal 10/35 for Town, and DISTANCE_THRESHOLDS 5/25 for
        # rural-by-UA. Lock those values here.
        assert POPULATION_THRESHOLDS["large_city"] == 250000
        assert POPULATION_THRESHOLDS["midsize_city"] == 100000
        assert TOWN_DISTANCE_THRESHOLDS["fringe_max"] == 10
        assert TOWN_DISTANCE_THRESHOLDS["distant_max"] == 35
        assert DISTANCE_THRESHOLDS["fringe_max"] == 5
        assert DISTANCE_THRESHOLDS["distant_max"] == 25


class TestLocaleCodeMapping:
    """Test subcategory string ↔ numeric code round-trip."""

    def test_all_subcategories_have_numeric_codes(self):
        from siege_utilities.config.nces_constants import (
            LOCALE_CODE_TO_NUMERIC,
            LOCALE_NUMERIC_CODES,
        )

        for code, subcategory in LOCALE_NUMERIC_CODES.items():
            assert LOCALE_CODE_TO_NUMERIC[subcategory] == code

    def test_classify_all_produce_valid_codes(self):
        """Every classify_urbanicity result maps to a valid numeric code."""
        from siege_utilities.config.nces_constants import (
            LOCALE_CODE_TO_NUMERIC,
            classify_urbanicity,
        )

        cases = [
            dict(in_urbanized_area=True, in_principal_city=True,
                 principal_city_population=300000),
            dict(in_urbanized_area=True, in_principal_city=True,
                 principal_city_population=150000),
            dict(in_urbanized_area=True, in_principal_city=True,
                 principal_city_population=30000),
            dict(in_urbanized_area=True, in_principal_city=False,
                 urbanized_area_population=300000),
            dict(in_urbanized_area=True, in_principal_city=False,
                 urbanized_area_population=150000),
            dict(in_urbanized_area=True, in_principal_city=False,
                 urbanized_area_population=30000),
            dict(in_urbanized_area=False, in_urban_cluster=True,
                 distance_to_ua_miles=5.0),
            dict(in_urbanized_area=False, in_urban_cluster=True,
                 distance_to_ua_miles=20.0),
            dict(in_urbanized_area=False, in_urban_cluster=True,
                 distance_to_ua_miles=40.0),
            dict(in_urbanized_area=False, in_urban_cluster=False,
                 distance_to_ua_miles=3.0),
            dict(in_urbanized_area=False, in_urban_cluster=False,
                 distance_to_ua_miles=20.0),
            dict(in_urbanized_area=False, in_urban_cluster=False,
                 distance_to_ua_miles=40.0),
        ]
        for kwargs in cases:
            subcategory = classify_urbanicity(**kwargs)
            assert subcategory in LOCALE_CODE_TO_NUMERIC, (
                f"classify_urbanicity({kwargs}) = '{subcategory}' "
                f"has no numeric code"
            )
            code = LOCALE_CODE_TO_NUMERIC[subcategory]
            assert 11 <= code <= 43


# ---- Tests that require Django ----


@pytest.mark.skipif(
    not _DJANGO_AVAILABLE,
    reason="GeoDjango/GDAL not available",
)
class TestUrbanicityClassificationService:
    """Tests for UrbanicityClassificationService (structure and config)."""

    def test_import(self):
        from siege_utilities.geo.django.services.urbanicity_service import (
            UrbanicityClassificationService,
        )

        assert UrbanicityClassificationService is not None

    def test_import_from_init(self):
        from siege_utilities.geo.django.services import (
            UrbanicityClassificationService,
        )

        assert UrbanicityClassificationService is not None

    # test_instantiation (hasattr classify) removed in #2538: vacuous presence
    # check whose real behaviour is already covered by
    # test_2186_urbanicity_service_postgis.py, the test_2186_urbanicity_membership
    # `classifier` fixture (point-in-principal-city / suburb / outside), and the
    # sibling test_accepts_injected_principal_city_geoids below (offline
    # _resolve_principal_city_geoids). classify() is ORM-heavy (needs PostGIS);
    # a mocked-DB rewrite would re-hollow.

    def test_classify_method_signature(self):
        """classify() accepts year, state_fips, and other kwargs."""
        import inspect

        from siege_utilities.geo.django.services.urbanicity_service import (
            UrbanicityClassificationService,
        )

        sig = inspect.signature(UrbanicityClassificationService.classify)
        params = list(sig.parameters.keys())
        assert "year" in params
        assert "state_fips" in params
        assert "urban_area_year" in params
        assert "dataset" in params
        assert "batch_size" in params
        assert "overwrite" in params
        assert "srid" in params

    def test_accepts_injected_principal_city_geoids(self):
        """#2186: the service takes an explicit principal-city set (keeping
        tests offline) or fetches the OMB list when none is given."""
        from siege_utilities.geo.django.services.urbanicity_service import (
            UrbanicityClassificationService,
        )

        svc = UrbanicityClassificationService(
            principal_city_geoids={"0644000", "3651000"},
        )
        # Resolution returns the injected set without any network fetch.
        assert svc._resolve_principal_city_geoids() == frozenset(
            {"0644000", "3651000"}
        )


@pytest.mark.skipif(
    not _DJANGO_AVAILABLE,
    reason="GeoDjango/GDAL not available",
)
class TestClassificationResult:
    """Tests for the ClassificationResult dataclass."""

    def test_defaults(self):
        from siege_utilities.geo.django.services.urbanicity_service import (
            ClassificationResult,
        )

        result = ClassificationResult()
        assert result.classified == 0
        assert result.skipped_no_population == 0
        assert result.skipped_no_urban_area == 0
        assert result.skipped_no_point == 0
        assert result.errors == []

    def test_total_processed(self):
        from siege_utilities.geo.django.services.urbanicity_service import (
            ClassificationResult,
        )

        result = ClassificationResult(
            classified=10,
            skipped_no_population=3,
            skipped_no_urban_area=2,
            skipped_no_point=1,
            skipped_no_ua_population=4,
            skipped_no_city_population=5,
        )
        assert result.total_processed == 25

    def test_errors_list_independence(self):
        """Each result has its own errors list (no shared default)."""
        from siege_utilities.geo.django.services.urbanicity_service import (
            ClassificationResult,
        )

        r1 = ClassificationResult()
        r2 = ClassificationResult()
        r1.errors.append("test")
        assert len(r2.errors) == 0


@pytest.mark.skipif(
    not _DJANGO_AVAILABLE,
    reason="GeoDjango/GDAL not available",
)
class TestMetersPerMileConstant:
    """Verify the conversion constant is correct."""

    def test_meters_per_mile(self):
        from siege_utilities.geo.django.services.urbanicity_service import (
            _METERS_PER_MILE,
        )

        assert abs(_METERS_PER_MILE - 1609.344) < 0.001
