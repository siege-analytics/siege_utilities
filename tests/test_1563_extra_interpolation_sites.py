"""#1563: the two additional interpolation sites named in the issue comment.

* ``distributed.spark_utils.reproject_geom_columns`` interpolates each geometry
  column name into a Spark ``expr()``; it must validate the name as a safe
  identifier present on the DataFrame.
* ``geo.gazetteers.census_gazetteer.CensusGazetteer._fetch_polygon`` interpolates
  a GEOID into an ArcGIS ``where`` clause; it must reject a non-alphanumeric
  GEOID before building the query.
"""

import pytest

from siege_utilities.distributed.spark_utils import reproject_geom_columns
from siege_utilities.geo.gazetteers.census_gazetteer import CensusGazetteer


class _FakeDF:
    """Minimal stand-in exposing only ``.columns`` (validation runs first)."""

    def __init__(self, columns):
        self.columns = list(columns)

    def withColumn(self, *a, **k):  # pragma: no cover - must not be reached
        raise AssertionError("withColumn reached despite an invalid geom column")


class TestReprojectGeomColumnValidation:
    @pytest.mark.parametrize(
        "bad_col",
        [
            "geom; DROP TABLE t",
            "geom) THEN 1 ELSE ST_Transform(x",
            "ST_SRID(secret)",
            "geom'",
        ],
    )
    def test_rejects_unsafe_geom_column(self, bad_col):
        df = _FakeDF(["geom"])
        with pytest.raises(ValueError):
            reproject_geom_columns(df, [bad_col], "EPSG:4326", "EPSG:3857")

    def test_rejects_geom_column_absent_from_dataframe(self):
        df = _FakeDF(["geom"])
        with pytest.raises(ValueError, match="geometry column"):
            reproject_geom_columns(df, ["not_a_column"], "EPSG:4326", "EPSG:3857")

    def test_still_validates_srids(self):
        df = _FakeDF(["geom"])
        with pytest.raises(ValueError, match="source_srid"):
            reproject_geom_columns(df, ["geom"], "not-epsg", "EPSG:3857")


class TestCensusGeoidValidation:
    @pytest.mark.parametrize(
        "bad_geoid",
        [
            "06075' OR '1'='1",
            "1'; DROP TABLE x--",
            "06 075",
            "",
            "0x",  # ok actually alphanumeric -> keep below in good set
        ],
    )
    def test_rejects_unsafe_geoid(self, bad_geoid):
        if bad_geoid == "0x":
            pytest.skip("alphanumeric, allowed")
        gaz = object.__new__(CensusGazetteer)  # bypass shapely-gated __init__
        with pytest.raises(ValueError, match="Unsafe TIGERWeb GEOID"):
            gaz._fetch_polygon(5, bad_geoid)

    @pytest.mark.parametrize("good_geoid", ["06075", "48", "0600000", "ZZ12"])
    def test_accepts_alphanumeric_geoid_past_validation(self, good_geoid):
        """A valid GEOID must NOT raise the 'Unsafe' ValueError; it proceeds
        past validation (and then fails on the missing shapely dep / network,
        which is a different error)."""
        gaz = object.__new__(CensusGazetteer)
        try:
            gaz._fetch_polygon(5, good_geoid)
        except ValueError as e:
            assert "Unsafe TIGERWeb GEOID" not in str(e)
        except Exception:
            pass  # ImportError/network/etc. -> validation was passed
