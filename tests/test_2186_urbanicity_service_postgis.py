"""NCES-correct UrbanicityClassificationService over PostGIS (#2186).

Runnable spatial fixtures for the tract service (issue #1443/#2186 subject):
membership (UA / principal city / UC) computed by PostGIS point-in-polygon and
distance, City/Suburb sized by principal-city / Urbanized-Area population — not
by the tract's own population or distance to a UA.

Live-PostGIS lane only (gated on SIEGE_TEST_POSTGIS like the other postgis
tests); the no-GDAL lane skips the whole module at collection.

Population numbers are REAL 2020 Census values:
  * Los Angeles city (place 0644000) 2020 population: 3,898,747.
  * Los Angeles--Long Beach--Anaheim, CA UA (2020 UACE 51445): 12,237,376.
"""

import os

import pytest

if os.environ.get("SIEGE_TEST_POSTGIS") != "1":
    pytest.skip(
        "Set SIEGE_TEST_POSTGIS=1 and SIEGE_TEST_DB_* for live PostGIS tests.",
        allow_module_level=True,
    )

from django.contrib.contenttypes.models import ContentType  # noqa: E402
from django.contrib.gis.geos import MultiPolygon, Point, Polygon  # noqa: E402

from siege_utilities.geo.django.models import Place, Tract, UrbanArea  # noqa: E402
from siege_utilities.geo.django.models.demographics import DemographicSnapshot  # noqa: E402
from siege_utilities.geo.django.services.urbanicity_service import (  # noqa: E402
    UrbanicityClassificationService,
)

pytestmark = pytest.mark.postgis

LA_CITY_GEOID = "0644000"
LA_CITY_POP = 3_898_747
LA_UA_UACE = "51445"
LA_UA_POP = 12_237_376


def _bbox(x0, y0, x1, y1):
    return MultiPolygon(Polygon.from_bbox((x0, y0, x1, y1)), srid=4326)


@pytest.fixture
def seeded(db):
    """One UA, one principal city inside it, three tracts (city / suburb /
    rural), with real populations wired the NCES-correct way."""
    UrbanArea.objects.create(
        geoid=LA_UA_UACE, state_fips="06", vintage_year=2020, ua_type="UA",
        geometry=_bbox(-119.0, 33.0, -117.0, 35.0), population=LA_UA_POP,
    )
    city = Place.objects.create(
        geoid=LA_CITY_GEOID, state_fips="06", place_fips="44000",
        vintage_year=2020, geometry=_bbox(-118.5, 33.8, -118.0, 34.3),
    )
    DemographicSnapshot.objects.create(
        content_type=ContentType.objects.get_for_model(Place),
        object_id=city.geoid, dataset="acs5", year=2020,
        total_population=LA_CITY_POP,
    )

    def _tract(geoid, point, bbox):
        return Tract.objects.create(
            geoid=geoid, name=f"tract {geoid}", state_fips="06",
            county_fips="037", tract_code=geoid[5:], vintage_year=2020,
            geometry=_bbox(*bbox), internal_point=Point(*point, srid=4326),
        )

    city_tract = _tract("06037000100", (-118.25, 34.05), (-118.3, 34.0, -118.2, 34.1))
    suburb_tract = _tract("06037000200", (-117.3, 33.3), (-117.35, 33.25, -117.25, 33.35))
    rural_tract = _tract("06037000300", (-110.0, 40.0), (-110.1, 39.9, -109.9, 40.1))
    return city_tract, suburb_tract, rural_tract


def test_membership_classification_is_nces_correct(seeded):
    city_tract, suburb_tract, rural_tract = seeded
    service = UrbanicityClassificationService(
        principal_city_geoids={LA_CITY_GEOID},
    )
    result = service.classify(year=2020, state_fips="06", urban_area_year=2020)

    assert result.classified == 3
    for tract in (city_tract, suburb_tract, rural_tract):
        tract.refresh_from_db()

    # In a principal city of a UA, sized by the city's 3.9M pop -> City-Large.
    assert city_tract.urbanicity_code == 11
    # In the UA but not a principal city, sized by the UA's 12.2M -> Suburb-Large.
    # (#1443 regression: this must NOT be a town_/rural_ code.)
    assert suburb_tract.urbanicity_code == 21
    # Far from any UA -> Rural (distance-based).
    assert rural_tract.urbanicity_code in {41, 42, 43}


def test_missing_ua_population_is_skipped_not_guessed(seeded):
    """A suburb tract whose UA carries no population is left unclassified and
    counted — never sized from a substitute population."""
    UrbanArea.objects.filter(geoid=LA_UA_UACE).update(population=None)
    _, suburb_tract, _ = seeded
    service = UrbanicityClassificationService(principal_city_geoids={LA_CITY_GEOID})
    result = service.classify(year=2020, state_fips="06", urban_area_year=2020)

    suburb_tract.refresh_from_db()
    assert suburb_tract.urbanicity_code is None
    assert result.skipped_no_ua_population >= 1


def test_no_urban_area_boundaries_raises(db):
    """Whole-run precondition: no UA boundaries for the vintage -> fail loud."""
    service = UrbanicityClassificationService(principal_city_geoids={LA_CITY_GEOID})
    with pytest.raises(ValueError, match="UrbanArea boundaries"):
        service.classify(year=2020, state_fips="06", urban_area_year=2020)
