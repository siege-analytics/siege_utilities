"""NCES City/Suburb membership classification — runnable spatial fixture (#2186).

This is the correctness regression for #1443: a dense point inside an Urbanized
Area must classify as **City** when it is inside a principal city (sized by the
principal-city population) and as **Suburb** otherwise (sized by the
Urbanized-Area population) — never ``town_*``/``rural_*`` from substituting the
local area's own population or its distance to the UA.

Runs on the shapely/GEOS path only (in-memory GeoDataFrames, spatial joins,
distance) — no shapefile I/O, so it passes in the "geo without GDAL" CI leg.

Population numbers are REAL 2020 Census values, not invented:
  * Los Angeles city (place GEOID 0644000) 2020 population: 3,898,747.
  * Los Angeles--Long Beach--Anaheim, CA Urban Area (2020 UACE 51445)
    population: 12,237,376.
Both exceed the NCES large-city/suburb threshold (250,000), so the principal
city resolves to City-Large (11) and the surrounding UA to Suburb-Large (21).
"""

import pytest

gpd = pytest.importorskip("geopandas")
from shapely.geometry import box  # noqa: E402

from siege_utilities.geo.locale import (  # noqa: E402
    CITY_LARGE,
    SUBURB_LARGE,
    NCESLocaleClassifier,
)

# Real 2020 Census populations (see module docstring).
LA_CITY_GEOID = "0644000"
LA_CITY_POP_2020 = 3_898_747
LA_UA_UACE_2020 = "51445"
LA_UA_POP_2020 = 12_237_376


@pytest.fixture
def classifier():
    # UA: large box. Principal city: inner box fully inside the UA.
    ua = gpd.GeoDataFrame(
        {"GEOID": [LA_UA_UACE_2020]},
        geometry=[box(-119.0, 33.0, -117.0, 35.0)],
        crs="EPSG:4269",
    )
    principal_cities = gpd.GeoDataFrame(
        {"GEOID": [LA_CITY_GEOID]},
        geometry=[box(-118.5, 33.8, -118.0, 34.3)],
        crs="EPSG:4269",
    )
    return NCESLocaleClassifier(
        urbanized_areas=ua,
        urban_clusters=None,
        principal_cities=principal_cities,
        place_populations={LA_CITY_GEOID: LA_CITY_POP_2020},
        ua_populations={LA_UA_UACE_2020: LA_UA_POP_2020},
    )


def test_point_in_principal_city_is_city_large(classifier):
    # Inside the principal-city box → City, sized by the city's 3.9M pop.
    result = classifier.classify_point(-118.25, 34.05)
    assert result == CITY_LARGE
    assert result.code == 11


def test_point_in_ua_outside_principal_city_is_suburb_large(classifier):
    # Inside the UA but outside the principal city → Suburb, sized by the
    # UA's 12.2M pop. This is the point #1443 mis-sent to town/rural.
    result = classifier.classify_point(-117.3, 33.3)
    assert result == SUBURB_LARGE
    assert result.code == 21


def test_point_outside_all_urban_area_is_not_city_or_suburb(classifier):
    # Far from the UA → Town/Rural (distance-based), never City/Suburb.
    result = classifier.classify_point(-110.0, 40.0)
    assert result.category in {"town", "rural"}
