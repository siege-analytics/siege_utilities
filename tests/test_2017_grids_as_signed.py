"""#2017 - signed S2 cell IDs reachable through the unified grid API.

Follow-up to #1473/#1802: the signed (int64) S2 cell-ID form existed in
``s2_utils`` but could not be reached through ``grids.index_points`` /
``grids.index_polygon`` or the engine ``index_points`` — ``as_signed=True``
raised ``TypeError: unexpected keyword argument``. These assert the S2
passthrough and the clear rejection for grids with no signed form (H3).

Tamper check: drop ``as_signed`` from the forwarded kwargs in
``engines.dataframe_engine.index_points`` or ``geo.grids.index_polygon`` and the
S2 passthrough tests go RED; remove either H3 ``as_signed`` guard and the
matching rejection test goes RED.
"""

from __future__ import annotations

import pandas as pd
import pytest

from siege_utilities.geo import grids
from siege_utilities.geo.grids import _AS_SIGNED_NON_S2_MESSAGE

pytestmark = pytest.mark.unit

_INT64_MIN, _INT64_MAX = -(2 ** 63), 2 ** 63 - 1


@pytest.fixture
def points():
    return pd.DataFrame({"lat": [37.7749, 40.7128], "lon": [-122.4194, -74.0060]})


@pytest.fixture
def polygon():
    shapely = pytest.importorskip("shapely.geometry")
    return shapely.box(-122.5, 37.7, -122.3, 37.9)


def _engine():
    from siege_utilities.engines.dataframe_engine import PandasEngine
    return PandasEngine()


# --- S2 passthrough: as_signed yields two's-complement int64 ids ----------------

def test_grids_index_points_s2_as_signed(points):
    pytest.importorskip("s2sphere")
    from siege_utilities.geo.s2_utils import s2_index_points

    got = grids.index_points(
        points, "lat", "lon", grid="s2", level=10, as_token=False, as_signed=True,
    )
    assert str(got.dtype) == "int64"
    assert got.min() >= _INT64_MIN and got.max() <= _INT64_MAX
    # Same result as dropping to the S2 helper directly.
    expected = s2_index_points(points, "lat", "lon", 10, as_token=False, as_signed=True)
    assert list(got) == list(expected)


def test_engine_index_points_s2_as_signed(points):
    pytest.importorskip("s2sphere")
    out = _engine().index_points(
        points, "lat", "lon", grid="s2", level=10, as_token=False, as_signed=True,
    )
    assert str(out["s2_index"].dtype) == "int64"
    assert out["s2_index"].min() >= _INT64_MIN and out["s2_index"].max() <= _INT64_MAX


def test_grids_index_points_via_engine_s2_as_signed(points):
    pytest.importorskip("s2sphere")
    out = grids.index_points(
        points, "lat", "lon", engine=_engine(),
        grid="s2", level=10, as_token=False, as_signed=True,
    )
    assert str(out["s2_index"].dtype) == "int64"


def test_grids_index_polygon_s2_as_signed_single_level(polygon):
    pytest.importorskip("s2sphere")
    cells = grids.index_polygon(polygon, grid="s2", level=10, as_signed=True)
    assert cells and all(isinstance(c, int) for c in cells)
    assert all(_INT64_MIN <= c <= _INT64_MAX for c in cells)


def test_grids_index_polygon_s2_as_signed_region_cover(polygon):
    pytest.importorskip("s2sphere")
    cells = grids.index_polygon(polygon, grid="s2", max_cells=16, as_signed=True)
    # region_cover returns a list; all ids fit signed int64.
    assert cells and all(isinstance(c, int) for c in cells)
    assert all(_INT64_MIN <= c <= _INT64_MAX for c in cells)


# --- non-S2 rejection with a clear message (no h3 extra required) ---------------

def test_grids_index_points_h3_rejects_as_signed(points):
    with pytest.raises(TypeError) as caught:
        grids.index_points(points, "lat", "lon", grid="h3", resolution=7, as_signed=True)
    assert str(caught.value) == _AS_SIGNED_NON_S2_MESSAGE


def test_engine_index_points_h3_rejects_as_signed(points):
    with pytest.raises(TypeError) as caught:
        _engine().index_points(points, "lat", "lon", grid="h3", resolution=7, as_signed=True)
    assert str(caught.value) == _AS_SIGNED_NON_S2_MESSAGE


def test_grids_index_polygon_h3_rejects_as_signed(polygon):
    with pytest.raises(TypeError) as caught:
        grids.index_polygon(polygon, grid="h3", resolution=7, as_signed=True)
    assert str(caught.value) == _AS_SIGNED_NON_S2_MESSAGE


def test_rejection_message_names_s2_and_the_remedy():
    assert "S2" in _AS_SIGNED_NON_S2_MESSAGE
    assert "as_signed" in _AS_SIGNED_NON_S2_MESSAGE
