"""#2407 — s2/h3 point indexing validates lat/lon range.

The polygon/GeoSeries entry points reject out-of-range coordinates via
_geographic_crs._validate_geographic; the point-indexing paths fed values
straight to the backend, so an out-of-range or transposed lat/lon was
accepted and silently mislocated. Both point paths now range-validate.
"""
import pandas as pd
import pytest

s2sphere = pytest.importorskip("s2sphere")
h3 = pytest.importorskip("h3")

from siege_utilities.geo.s2_utils import s2_index_points  # noqa: E402
from siege_utilities.geo.h3_utils import h3_index_points  # noqa: E402


def test_s2_rejects_out_of_range_latitude():
    df = pd.DataFrame({"lat": [1000.0], "lon": [-97.0]})
    with pytest.raises(ValueError, match="latitude"):
        s2_index_points(df, "lat", "lon")


def test_s2_rejects_out_of_range_longitude():
    df = pd.DataFrame({"lat": [30.0], "lon": [360.0]})
    with pytest.raises(ValueError, match="longitude"):
        s2_index_points(df, "lat", "lon")


def test_h3_rejects_out_of_range_latitude():
    df = pd.DataFrame({"lat": [1000.0], "lon": [-97.0]})
    with pytest.raises(ValueError, match="latitude"):
        h3_index_points(df, "lat", "lon")


def test_h3_rejects_out_of_range_longitude():
    df = pd.DataFrame({"lat": [30.0], "lon": [360.0]})
    with pytest.raises(ValueError, match="longitude"):
        h3_index_points(df, "lat", "lon")


def test_valid_coordinates_still_index():
    df = pd.DataFrame({"lat": [30.27, 29.76], "lon": [-97.74, -95.37]})
    s2 = s2_index_points(df, "lat", "lon")
    assert len(s2) == 2 and s2.notna().all()
    hx = h3_index_points(df, "lat", "lon")
    assert len(hx) == 2 and hx.notna().all()
