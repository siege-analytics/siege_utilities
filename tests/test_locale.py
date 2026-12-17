"""Tests for NCES locale classifier module."""

from unittest.mock import patch

import pytest
import geopandas as gpd
import pandas as pd
from shapely.geometry import Point, box

from siege_utilities.geo.locale import (
    ALL_LOCALE_CODES,
    CITY_LARGE,
    CITY_MIDSIZE,
    CITY_SMALL,
    RURAL_DISTANT,
    RURAL_FRINGE,
    RURAL_REMOTE,
    SUBURB_LARGE,
    SUBURB_MIDSIZE,
    SUBURB_SMALL,
    TOWN_DISTANT,
    TOWN_FRINGE,
    TOWN_REMOTE,
    LocaleCode,
    LocaleIndex,
    LocaleType,
    NCESLocaleClassifier,
    locale_from_code,
)


# ─── LocaleCode dataclass ─────────────────────────────────────────────────

class TestLocaleCode:
    """Tests for the LocaleCode dataclass."""

    def test_from_code_all_twelve(self):
        """All 12 valid codes should round-trip correctly."""
        expected_codes = [11, 12, 13, 21, 22, 23, 31, 32, 33, 41, 42, 43]
        for code in expected_codes:
            lc = LocaleCode.from_code(code)
            assert lc.code == code

    def test_from_code_invalid_raises(self):
        """Invalid codes should raise ValueError."""
        for code in [0, 10, 14, 20, 24, 30, 34, 40, 44, 50, -1, 99]:
            with pytest.raises(ValueError):
                LocaleCode.from_code(code)

    def test_categories(self):
        """Each code should map to the correct category."""
        assert CITY_LARGE.category == "city"
        assert CITY_MIDSIZE.category == "city"
        assert CITY_SMALL.category == "city"
        assert SUBURB_LARGE.category == "suburban"
        assert SUBURB_MIDSIZE.category == "suburban"
        assert SUBURB_SMALL.category == "suburban"
        assert TOWN_FRINGE.category == "town"
        assert TOWN_DISTANT.category == "town"
        assert TOWN_REMOTE.category == "town"
        assert RURAL_FRINGE.category == "rural"
        assert RURAL_DISTANT.category == "rural"
        assert RURAL_REMOTE.category == "rural"

    def test_subcategories(self):
        """Subcategory should match the NCES constant string."""
        assert CITY_LARGE.subcategory == "city_large"
        assert SUBURB_MIDSIZE.subcategory == "suburb_midsize"
        assert TOWN_FRINGE.subcategory == "town_fringe"
        assert RURAL_REMOTE.subcategory == "rural_remote"

    def test_labels(self):
        """Labels should be human-readable Title-Case."""
        assert CITY_LARGE.label == "City-Large"
        assert SUBURB_SMALL.label == "Suburb-Small"
        assert TOWN_DISTANT.label == "Town-Distant"
        assert RURAL_REMOTE.label == "Rural-Remote"

    def test_frozen(self):
        """LocaleCode should be immutable."""
        with pytest.raises(AttributeError):
            CITY_LARGE.code = 99

    def test_all_locale_codes_length(self):
        """ALL_LOCALE_CODES should contain exactly 12 entries."""
        assert len(ALL_LOCALE_CODES) == 12


class TestLocaleType:
    """Tests for the LocaleType enum."""

    def test_values(self):
        assert LocaleType.CITY == 1
        assert LocaleType.SUBURB == 2
        assert LocaleType.TOWN == 3
        assert LocaleType.RURAL == 4

    def test_names(self):
        assert LocaleType(1).name == "CITY"
        assert LocaleType(4).name == "RURAL"


class TestLocaleFromCode:
    """Tests for the locale_from_code fast lookup."""

    def test_returns_prebuilt_constant(self):
        result = locale_from_code(11)
        assert result is CITY_LARGE

    def test_returns_all_twelve(self):
        for code in [11, 12, 13, 21, 22, 23, 31, 32, 33, 41, 42, 43]:
            result = locale_from_code(code)
            assert result.code == code

    def test_invalid_falls_through(self):
        with pytest.raises(ValueError):
            locale_from_code(99)


# ─── Helper: build test classifier ────────────────────────────────────────

def _make_ua(bounds, pop=500_000, ua_id="00001"):
    """Create custom UA data with an externally joined population count."""
    return gpd.GeoDataFrame(
        {"UACE20": [ua_id], "POP20": [pop]},
        geometry=[box(*bounds)],
        crs="EPSG:4269",
    )


def _make_uc(bounds, uc_id="99001"):
    """Create a UC GeoDataFrame from a bounding box."""
    return gpd.GeoDataFrame(
        {"UACE20": [uc_id]},
        geometry=[box(*bounds)],
        crs="EPSG:4269",
    )


def _make_principal_cities(bounds, place_id="00100", pop=300_000):
    """Create custom principal-city data with an externally joined population."""
    return gpd.GeoDataFrame(
        {"STATEFP": ["24"], "PLACEFP": [place_id], "GEOID": ["24" + place_id], "POP20": [pop]},
        geometry=[box(*bounds)],
        crs="EPSG:4269",
    )


def _empty_gdf():
    """Return an empty GeoDataFrame."""
    return gpd.GeoDataFrame(geometry=[], crs="EPSG:4269")


# ─── NCESLocaleClassifier ─────────────────────────────────────────────────

class TestClassifyPointCity:
    """Test city classification for points inside UA + principal city."""

    def test_city_large(self):
        """Point inside UA and principal city with pop >= 250k → City-Large."""
        ua = _make_ua((-78, 38, -76, 40), pop=500_000)
        pc = _make_principal_cities((-78, 38, -76, 40), pop=300_000)
        classifier = NCESLocaleClassifier(
            urbanized_areas=ua,
            urban_clusters=None,
            principal_cities=pc,
            place_populations={"2400100": 300_000},
        )
        result = classifier.classify_point(-77.0, 39.0)
        assert result.code == 11
        assert result.category == "city"

    def test_city_midsize(self):
        """Principal city pop 100k-249k → City-Midsize."""
        ua = _make_ua((-78, 38, -76, 40), pop=200_000)
        pc = _make_principal_cities((-78, 38, -76, 40), pop=150_000)
        classifier = NCESLocaleClassifier(
            urbanized_areas=ua,
            urban_clusters=None,
            principal_cities=pc,
            place_populations={"2400100": 150_000},
        )
        result = classifier.classify_point(-77.0, 39.0)
        assert result.code == 12

    def test_city_small(self):
        """Principal city pop < 100k → City-Small."""
        ua = _make_ua((-78, 38, -76, 40), pop=80_000)
        pc = _make_principal_cities((-78, 38, -76, 40), pop=50_000)
        classifier = NCESLocaleClassifier(
            urbanized_areas=ua,
            urban_clusters=None,
            principal_cities=pc,
            place_populations={"2400100": 50_000},
        )
        result = classifier.classify_point(-77.0, 39.0)
        assert result.code == 13


class TestClassifyPointSuburb:
    """Test suburb classification for points inside UA but outside principal city."""

    def test_suburb_large(self):
        """Inside UA, outside principal city, UA pop >= 250k → Suburb-Large."""
        ua = _make_ua((-78, 38, -76, 40), pop=500_000)
        # Principal city is a small box that does NOT contain the test point
        pc = _make_principal_cities((-78, 38, -77.5, 38.5), pop=300_000)
        classifier = NCESLocaleClassifier(
            urbanized_areas=ua,
            urban_clusters=None,
            principal_cities=pc,
            place_populations={"2400100": 300_000},
            ua_populations={"00001": 500_000},
        )
        # Point at (-77, 39) is inside UA but outside the small PC box
        result = classifier.classify_point(-77.0, 39.0)
        assert result.code == 21
        assert result.category == "suburban"

    def test_suburb_midsize(self):
        """UA pop 100k-249k → Suburb-Midsize."""
        ua = _make_ua((-78, 38, -76, 40), pop=150_000)
        pc = _make_principal_cities((-78, 38, -77.5, 38.5), pop=60_000)
        classifier = NCESLocaleClassifier(
            urbanized_areas=ua,
            urban_clusters=None,
            principal_cities=pc,
            place_populations={},
            ua_populations={"00001": 150_000},
        )
        result = classifier.classify_point(-77.0, 39.0)
        assert result.code == 22

    def test_suburb_small(self):
        """UA pop < 100k → Suburb-Small."""
        ua = _make_ua((-78, 38, -76, 40), pop=60_000)
        pc = _make_principal_cities((-78, 38, -77.5, 38.5), pop=30_000)
        classifier = NCESLocaleClassifier(
            urbanized_areas=ua,
            urban_clusters=None,
            principal_cities=pc,
            place_populations={},
            ua_populations={"00001": 60_000},
        )
        result = classifier.classify_point(-77.0, 39.0)
        assert result.code == 23


class TestClassifyPointTown:
    """Test town classification for points inside UC."""

    def test_town_fringe(self):
        """Inside UC, very close to UA → Town-Fringe."""
        # UC contains the test point at (-77, 39)
        uc = _make_uc((-78, 38, -76, 40))
        # UA is just outside the test point but very close — ~0.02 degrees
        # from point edge ≈ ~1.7 km ≈ ~1 mile → well within 10-mile fringe
        # Place the UA adjacent but not overlapping the UC
        ua = _make_ua((-76, 38.9, -75.98, 39.1), pop=500_000)
        classifier = NCESLocaleClassifier(
            urbanized_areas=ua,
            urban_clusters=uc,
            principal_cities=_empty_gdf(),
            place_populations={},
        )
        # Point is at (-77, 39) — inside UC, with UA edge at ~(-76, 39) which
        # is about 85 km ≈ 53 miles in projection... that's too far for fringe.
        # Instead test a point near the UC edge, close to the UA.
        result = classifier.classify_point(-76.01, 39.0)
        assert result.code == 31

    def test_town_remote(self):
        """Inside UC, very far from UA → Town-Remote."""
        # UC contains the test point
        uc = _make_uc((-78, 38, -76, 40))
        # UA is very far away (10 degrees ≈ ~600 miles)
        ua = _make_ua((-68, 48, -66, 50), pop=500_000)
        classifier = NCESLocaleClassifier(
            urbanized_areas=ua,
            urban_clusters=uc,
            principal_cities=_empty_gdf(),
            place_populations={},
        )
        result = classifier.classify_point(-77.0, 39.0)
        assert result.code == 33


class TestClassifyPointRural:
    """Test rural classification for points outside both UA and UC."""

    def test_rural_remote_no_ua_no_uc(self):
        """No UA or UC anywhere → Rural-Remote."""
        classifier = NCESLocaleClassifier(
            urbanized_areas=_empty_gdf(),
            urban_clusters=_empty_gdf(),
            principal_cities=_empty_gdf(),
            place_populations={},
        )
        result = classifier.classify_point(-105.0, 42.0)
        assert result.code == 43
        assert result.category == "rural"

    def test_rural_remote_far_from_everything(self):
        """Far from both UA and UC → Rural-Remote."""
        ua = _make_ua((-74, 40, -73, 41), pop=500_000)
        uc = _make_uc((-74, 40, -73, 41))
        classifier = NCESLocaleClassifier(
            urbanized_areas=ua,
            urban_clusters=uc,
            principal_cities=_empty_gdf(),
            place_populations={},
        )
        # Point in Wyoming, far from NYC-area UA/UC
        result = classifier.classify_point(-108.0, 43.0)
        assert result.code == 43


class TestClassifyPoints:
    """Test bulk point classification."""

    def test_bulk_adds_columns(self):
        """classify_points should add locale_code/category/subcategory/label."""
        ua = _make_ua((-78, 38, -76, 40), pop=500_000)
        pc = _make_principal_cities((-78, 38, -76, 40), pop=300_000)
        classifier = NCESLocaleClassifier(
            urbanized_areas=ua,
            urban_clusters=None,
            principal_cities=pc,
            place_populations={"2400100": 300_000},
        )
        points = gpd.GeoDataFrame(
            {"name": ["A", "B"]},
            geometry=[Point(-77.0, 39.0), Point(-77.0, 39.0)],
            crs="EPSG:4269",
        )
        result = classifier.classify_points(points)
        assert "locale_code" in result.columns
        assert "locale_category" in result.columns
        assert "locale_subcategory" in result.columns
        assert "locale_label" in result.columns
        assert list(result["locale_code"]) == [11, 11]


class TestClassifyPolygon:
    """Test polygon classification."""

    def test_majority_method(self):
        """classify_polygon with majority should return single code."""
        ua = _make_ua((-78, 38, -76, 40), pop=500_000)
        classifier = NCESLocaleClassifier(
            urbanized_areas=ua,
            urban_clusters=None,
            principal_cities=_empty_gdf(),
            place_populations={},
            ua_populations={"00001": 500_000},
        )
        # Polygon fully inside UA
        poly = box(-77.5, 38.5, -76.5, 39.5)
        result = classifier.classify_polygon(poly, method="majority")
        assert "locale_code" in result
        assert "locale_label" in result

    def test_distribution_method(self):
        """classify_polygon with distribution should return dict of fractions."""
        ua = _make_ua((-78, 38, -77, 39), pop=500_000)
        classifier = NCESLocaleClassifier(
            urbanized_areas=ua,
            urban_clusters=None,
            principal_cities=_empty_gdf(),
            place_populations={},
        )
        # Polygon partially overlaps UA
        poly = box(-77.5, 38.5, -76.5, 39.5)
        result = classifier.classify_polygon(poly, method="distribution")
        assert isinstance(result, dict)
        total = sum(result.values())
        assert abs(total - 1.0) < 0.01  # fractions sum to ~1


class TestClassifyPolygonDecisionTree:
    """Polygon fragments must follow the same NCES decision tree as
    classify_point, not the hard-coded 21/31/43 of the pre-#1446 code.
    """

    def test_inside_principal_city_is_city_not_suburb(self):
        """Falsifier (#1446): a polygon wholly inside a principal city of a
        large UA is City-Large (11), not Suburb-Large (21)."""
        ua = _make_ua((-78, 38, -76, 40), pop=500_000)
        pc = _make_principal_cities((-78, 38, -76, 40), pop=300_000)
        classifier = NCESLocaleClassifier(
            urbanized_areas=ua,
            urban_clusters=None,
            principal_cities=pc,
            place_populations={"2400100": 300_000},
            ua_populations={"00001": 500_000},
        )
        poly = box(-77.5, 38.5, -76.5, 39.5)  # fully inside UA + principal city
        majority = classifier.classify_polygon(poly, method="majority")
        assert majority["locale_code"] == 11
        dist = classifier.classify_polygon(poly, method="distribution")
        assert dist.get(11, 0.0) > 0.99  # essentially all City-Large
        assert 21 not in dist

    def test_point_and_polygon_agree_in_city(self):
        """classify_point and classify_polygon must not disagree on the same
        city territory (they did: point 11, polygon 21)."""
        ua = _make_ua((-78, 38, -76, 40), pop=500_000)
        pc = _make_principal_cities((-78, 38, -76, 40), pop=300_000)
        classifier = NCESLocaleClassifier(
            urbanized_areas=ua,
            urban_clusters=None,
            principal_cities=pc,
            place_populations={"2400100": 300_000},
            ua_populations={"00001": 500_000},
        )
        point = classifier.classify_point(-77.0, 39.0)
        poly = box(-77.5, 38.5, -76.5, 39.5)
        majority = classifier.classify_polygon(poly, method="majority")
        assert point.code == 11
        assert majority["locale_code"] == point.code

    def test_suburb_when_in_ua_outside_principal_city(self):
        """In a large UA but outside its principal city -> Suburb-Large (21)."""
        ua = _make_ua((-78, 38, -76, 40), pop=500_000)
        pc = _make_principal_cities((-77.2, 39.2, -76.8, 39.8), pop=300_000)
        classifier = NCESLocaleClassifier(
            urbanized_areas=ua,
            urban_clusters=None,
            principal_cities=pc,
            place_populations={"2400100": 300_000},
            ua_populations={"00001": 500_000},
        )
        # Polygon inside the UA but clear of the principal-city box.
        poly = box(-77.9, 38.1, -77.5, 38.5)
        majority = classifier.classify_polygon(poly, method="majority")
        assert majority["locale_code"] == 21

    def test_one_mile_outside_ua_is_rural_fringe(self):
        """A polygon ~1 mile outside a UA (no UC) is Rural-Fringe (41),
        not Rural-Remote (43). NCES 5-mile rule."""
        ua = _make_ua((-78, 38, -76, 40), pop=500_000)
        classifier = NCESLocaleClassifier(
            urbanized_areas=ua,
            urban_clusters=None,
            principal_cities=_empty_gdf(),
            place_populations={},
            ua_populations={"00001": 500_000},
        )
        # ~1-1.5 mi east of the -76 edge at lat 39 (1 deg lon ~= 53 mi there).
        poly = box(-75.975, 38.95, -75.965, 39.05)
        point = classifier.classify_point(-75.97, 39.0)
        majority = classifier.classify_polygon(poly, method="majority")
        assert point.code == 41  # sanity: the point rule agrees
        assert majority["locale_code"] == 41

    def test_remote_town_is_town_remote_not_fringe(self):
        """A polygon inside a UC far (>35 mi) from any UA is Town-Remote (33),
        not Town-Fringe (31)."""
        ua = _make_ua((-78, 38, -76, 40), pop=500_000)
        uc = _make_uc((-60, 20, -59.9, 20.1))  # far from the UA
        classifier = NCESLocaleClassifier(
            urbanized_areas=ua,
            urban_clusters=uc,
            principal_cities=_empty_gdf(),
            place_populations={},
            ua_populations={"00001": 500_000},
        )
        poly = box(-59.97, 20.02, -59.93, 20.08)  # inside the UC
        point = classifier.classify_point(-59.95, 20.05)
        majority = classifier.classify_polygon(poly, method="majority")
        assert point.code == 33
        assert majority["locale_code"] == 33

    def test_overlapping_uas_fractions_do_not_exceed_one(self):
        """Overlapping UA layers must be dissolved; fractions must not sum to
        >1 (the pre-#1446 code summed overlaps and returned {21: 2.0})."""
        ua = gpd.GeoDataFrame(
            {"UACE20": ["00001", "00002"], "POP20": [500_000, 500_000]},
            geometry=[box(-78, 38, -76, 40), box(-77, 39, -75, 41)],
            crs="EPSG:4269",
        )
        classifier = NCESLocaleClassifier(
            urbanized_areas=ua,
            urban_clusters=None,
            principal_cities=_empty_gdf(),
            place_populations={},
            ua_populations={"00001": 500_000, "00002": 500_000},
        )
        poly = box(-77.0, 39.0, -76.0, 40.0)  # inside BOTH UA boxes
        dist = classifier.classify_polygon(poly, method="distribution")
        assert abs(sum(dist.values()) - 1.0) < 0.01
        assert all(v <= 1.0 + 1e-9 for v in dist.values())

    def test_zero_area_polygon_raises(self):
        """A zero-area polygon has no locale territory; classify_polygon
        raises instead of returning a majority-shaped dict for every method."""
        ua = _make_ua((-78, 38, -76, 40), pop=500_000)
        classifier = NCESLocaleClassifier(
            urbanized_areas=ua,
            urban_clusters=None,
            principal_cities=_empty_gdf(),
            place_populations={},
            ua_populations={"00001": 500_000},
        )
        degenerate = box(-77.0, 39.0, -77.0, 39.0)  # a point -> zero area
        for method in ("majority", "distribution", "area_weighted"):
            with pytest.raises(ValueError, match="zero-area"):
                classifier.classify_polygon(degenerate, method=method)


class TestLocaleIndex:
    """Tests for the LocaleIndex precomputed mapping."""

    def test_add_and_get(self):
        idx = LocaleIndex()
        idx.add("48453001100", 11)
        result = idx.get("48453001100")
        assert result is not None
        assert result.code == 11

    def test_get_returns_none_for_missing(self):
        idx = LocaleIndex()
        assert idx.get("nonexistent") is None

    def test_add_bulk(self):
        idx = LocaleIndex()
        idx.add_bulk({"01001": 11, "01002": 43})
        assert len(idx) == 2
        assert idx.get("01001").code == 11
        assert idx.get("01002").code == 43

    def test_contains(self):
        idx = LocaleIndex({"01001": 11})
        assert "01001" in idx
        assert "99999" not in idx

    def test_from_dataframe(self):
        df = pd.DataFrame({
            "geoid": ["01001", "01002", "01003"],
            "locale_code": [11, 43, 21],
        })
        idx = LocaleIndex.from_dataframe(df)
        assert len(idx) == 3
        assert idx.get("01001").code == 11

    def test_from_dataframe_skips_invalid_codes(self):
        df = pd.DataFrame({
            "geoid": ["01001", "01002"],
            "locale_code": [11, 99],
        })
        idx = LocaleIndex.from_dataframe(df)
        assert len(idx) == 1

    def test_from_dataframe_custom_columns(self):
        df = pd.DataFrame({
            "tract_id": ["48453001100"],
            "nces_code": [21],
        })
        idx = LocaleIndex.from_dataframe(df, geoid_col="tract_id", locale_col="nces_code")
        assert idx.get("48453001100").code == 21


class TestClassifyGeoid:
    """Tests for GEOID-based classification."""

    def test_classify_geoid_with_index(self):
        classifier = NCESLocaleClassifier(
            urbanized_areas=_empty_gdf(),
            urban_clusters=_empty_gdf(),
            principal_cities=_empty_gdf(),
            place_populations={},
        )
        classifier.locale_index = LocaleIndex({"48453001100": 11})
        result = classifier.classify_geoid("48453001100")
        assert result is not None
        assert result.code == 11

    def test_classify_geoid_returns_none_without_index(self):
        classifier = NCESLocaleClassifier(
            urbanized_areas=_empty_gdf(),
            urban_clusters=_empty_gdf(),
            principal_cities=_empty_gdf(),
            place_populations={},
        )
        assert classifier.classify_geoid("48453001100") is None

    def test_classify_geoid_returns_none_for_missing(self):
        classifier = NCESLocaleClassifier(
            urbanized_areas=_empty_gdf(),
            urban_clusters=_empty_gdf(),
            principal_cities=_empty_gdf(),
            place_populations={},
        )
        classifier.locale_index = LocaleIndex({"48453001100": 11})
        assert classifier.classify_geoid("nonexistent") is None

    def test_classify_geoid_or_point_uses_index(self):
        ua = _make_ua((-78, 38, -76, 40), pop=500_000)
        pc = _make_principal_cities((-78, 38, -76, 40), pop=300_000)
        classifier = NCESLocaleClassifier(
            urbanized_areas=ua,
            urban_clusters=None,
            principal_cities=pc,
            place_populations={"2400100": 300_000},
        )
        classifier.locale_index = LocaleIndex({"48453001100": 43})
        # GEOID maps to Rural-Remote (43), but point would be City-Large (11)
        result = classifier.classify_geoid_or_point("48453001100", -77.0, 39.0)
        assert result.code == 43

    def test_classify_geoid_or_point_falls_back(self):
        ua = _make_ua((-78, 38, -76, 40), pop=500_000)
        pc = _make_principal_cities((-78, 38, -76, 40), pop=300_000)
        classifier = NCESLocaleClassifier(
            urbanized_areas=ua,
            urban_clusters=None,
            principal_cities=pc,
            place_populations={"2400100": 300_000},
        )
        classifier.locale_index = LocaleIndex({})
        # GEOID not in index → falls back to spatial → City-Large
        result = classifier.classify_geoid_or_point("nonexistent", -77.0, 39.0)
        assert result.code == 11


class TestClassifyPolygons:
    """Test bulk polygon classification."""

    def test_majority_adds_columns(self):
        """classify_polygons with majority adds locale_code/label/category/subcategory."""
        ua = _make_ua((-78, 38, -76, 40), pop=500_000)
        classifier = NCESLocaleClassifier(
            urbanized_areas=ua,
            urban_clusters=None,
            principal_cities=_empty_gdf(),
            place_populations={},
            ua_populations={"00001": 500_000},
        )
        polys = gpd.GeoDataFrame(
            {"name": ["A", "B"]},
            geometry=[box(-77.5, 38.5, -76.5, 39.5), box(-77.5, 38.5, -76.5, 39.5)],
            crs="EPSG:4269",
        )
        result = classifier.classify_polygons(polys, method="majority")
        assert "locale_code" in result.columns
        assert "locale_label" in result.columns
        assert "locale_category" in result.columns
        assert "locale_subcategory" in result.columns
        assert len(result) == 2

    def test_distribution_adds_column(self):
        """classify_polygons with distribution adds locale_distribution column."""
        ua = _make_ua((-78, 38, -77, 39), pop=500_000)
        classifier = NCESLocaleClassifier(
            urbanized_areas=ua,
            urban_clusters=None,
            principal_cities=_empty_gdf(),
            place_populations={},
        )
        polys = gpd.GeoDataFrame(
            {"name": ["A"]},
            geometry=[box(-77.5, 38.5, -76.5, 39.5)],
            crs="EPSG:4269",
        )
        result = classifier.classify_polygons(polys, method="distribution")
        assert "locale_distribution" in result.columns
        dist = result["locale_distribution"].iloc[0]
        assert isinstance(dist, dict)
        assert abs(sum(dist.values()) - 1.0) < 0.01

    def test_does_not_mutate_input(self):
        """classify_polygons should return a copy, not mutate the input."""
        ua = _make_ua((-78, 38, -76, 40), pop=500_000)
        classifier = NCESLocaleClassifier(
            urbanized_areas=ua,
            urban_clusters=None,
            principal_cities=_empty_gdf(),
            place_populations={},
        )
        polys = gpd.GeoDataFrame(
            {"name": ["A"]},
            geometry=[box(-77.5, 38.5, -76.5, 39.5)],
            crs="EPSG:4269",
        )
        original_cols = set(polys.columns)
        classifier.classify_polygons(polys, method="majority")
        assert set(polys.columns) == original_cols


class TestLocaleLabel:
    """Test the static locale_label helper."""

    def test_known_labels(self):
        assert NCESLocaleClassifier.locale_label(11) == "City-Large"
        assert NCESLocaleClassifier.locale_label(43) == "Rural-Remote"
        assert NCESLocaleClassifier.locale_label(31) == "Town-Fringe"

    def test_invalid_code(self):
        with pytest.raises(ValueError):
            NCESLocaleClassifier.locale_label(99)


class TestSettingsOverride:
    """Test that projection CRS can be overridden."""

    def test_custom_projection_crs(self):
        """Classifier should accept a custom projection CRS."""
        classifier = NCESLocaleClassifier(
            urbanized_areas=_empty_gdf(),
            urban_clusters=_empty_gdf(),
            principal_cities=_empty_gdf(),
            place_populations={},
            projection_crs=3338,  # Alaska Albers
        )
        assert classifier._projection_crs == 3338


class TestFromCensusYear:
    """TIGER geometry alone cannot supply population or principal-city status."""

    @pytest.mark.parametrize("year", [2010, 2020])
    @pytest.mark.parametrize("population_joined", [False, True])
    def test_missing_required_sources_raises(self, year, population_joined):
        suffix = str(year)[-2:]
        uac = gpd.GeoDataFrame(
            {f"UACE{suffix}": ["00001"]},
            geometry=[box(-78, 38, -76, 40)], crs="EPSG:4269",
        )
        if year == 2010:
            uac["UATYP10"] = "U"
        places = gpd.GeoDataFrame(
            {"STATEFP": ["24"], "PLACEFP": ["00100"], "GEOID": ["2400100"]},
            geometry=[box(-77.5, 38.5, -76.5, 39.5)], crs="EPSG:4269",
        )
        if population_joined:
            # Even an external population join cannot substitute for OMB's
            # principal-city designations; population thresholds are insufficient.
            uac["population"] = 500_000
            places["population"] = 300_000
        with patch("siege_utilities.geo.spatial_data.CensusDataSource") as source:
            source.return_value.get_geographic_boundaries.side_effect = [uac, places]
            with pytest.raises(ValueError) as exc:
                NCESLocaleClassifier.from_census_year(year=year)
        message = str(exc.value)
        for required in ("PL 94-171", "DHC", "PCICBSA", "OMB", "from_nces_boundaries"):
            assert required in message


class TestPlacePopulationGEOID:
    """Same PLACEFP in different states must retain different populations."""

    @pytest.mark.parametrize("suffix", ["", "10", "20"])
    @pytest.mark.parametrize("full_geoid", [False, True])
    def test_population_is_scoped_by_state(self, suffix, full_geoid):
        attributes = {
            f"STATEFP{suffix}": ["24", "51"],
            f"PLACEFP{suffix}": ["00100", "00100"],
        }
        if full_geoid:
            attributes[f"GEOID{suffix}"] = ["2400100", "5100100"]
        cities = gpd.GeoDataFrame(
            attributes,
            geometry=[box(-78, 38, -77, 39), box(-77, 38, -76, 39)],
            crs="EPSG:4269",
        )
        ua = gpd.GeoDataFrame(
            {"UACE20": ["00001"]},
            geometry=[box(-78, 38, -76, 40)], crs="EPSG:4269",
        )
        classifier = NCESLocaleClassifier(
            urbanized_areas=ua, urban_clusters=None, principal_cities=cities,
            place_populations={"2400100": 300_000, "5100100": 150_000},
            ua_populations={"00001": 500_000},
        )
        assert classifier.classify_point(-77.5, 38.5).code == 11
        assert classifier.classify_point(-76.5, 38.5).code == 12


class TestClassifyPolygonMethodValidation:
    """classify_polygon and classify_polygons reject invalid method strings (#867)."""

    @pytest.fixture()
    def classifier(self):
        ua = gpd.GeoDataFrame(
            {"UACE20": ["00001"]},
            geometry=[box(-98.5, 29.5, -97.5, 30.5)],
            crs="EPSG:4269",
        )
        empty = gpd.GeoDataFrame(columns=["geometry"], geometry="geometry", crs="EPSG:4269")
        return NCESLocaleClassifier(
            urbanized_areas=ua,
            urban_clusters=empty,
            principal_cities=empty,
            place_populations={},
            ua_populations={"00001": 500_000},
        )

    def test_classify_polygon_rejects_invalid(self, classifier):
        poly = box(-98.0, 30.0, -97.9, 30.1)
        with pytest.raises(ValueError, match="Invalid method"):
            classifier.classify_polygon(poly, method="invalid")

    def test_classify_polygon_rejects_typo(self, classifier):
        poly = box(-98.0, 30.0, -97.9, 30.1)
        with pytest.raises(ValueError, match="Invalid method"):
            classifier.classify_polygon(poly, method="majoriy")

    def test_classify_polygons_rejects_invalid(self, classifier):
        gdf = gpd.GeoDataFrame(
            {"id": [1]}, geometry=[box(-98.0, 30.0, -97.9, 30.1)], crs="EPSG:4326"
        )
        with pytest.raises(ValueError, match="Invalid method"):
            classifier.classify_polygons(gdf, method="mean")
