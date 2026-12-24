"""Projected-CRS geocode-validation follow-ups (#1949 items 2, 3, 5).

item 2: projected (0, 0) in a world projection inverse-projects to geographic
        (0, 0) -- the Null Island sentinel -- and must be rejected.
item 3: the 0.01-degree area-of-use margin and the foot/metre unit scaling of
        the round-trip tolerance are pinned by tests (so a much larger margin,
        a huge round-trip tolerance, or a unit factor of 1.0 for foot CRSs
        would be caught).
item 5: a few CRSs reject a tiny fraction of genuinely interior points because
        the bundled datum round-trip exceeds tolerance near an operation edge;
        the claim is narrowed to what is guaranteed and rejected rows are
        logged. (The same-operation option is not achievable to <1 km with the
        bundled PROJ data -- residuals stay ~1.6 km either way.)
"""

import logging

import pandas as pd
import pytest

pytest.importorskip("pyproj")
from pyproj import CRS, Transformer

from siege_utilities.geo.geocoding import (
    _metres_per_crs_unit,
    mark_valid_geocode_data_pandas,
)


def _mark(df, crs):
    return mark_valid_geocode_data_pandas(df, "lat", "lon", crs=crs).is_valid.tolist()


# --- item 2: Null Island in world projections ------------------------------

@pytest.mark.parametrize("epsg", [3857, 3395])  # Web Mercator, World Mercator
def test_world_projection_origin_is_null_island_rejected(epsg):
    # Projected (0, 0) == geographic (0, 0) sentinel -> invalid. A real point
    # (New York, ~ -74, 40.7) in the same CRS stays valid.
    x_ny, y_ny = Transformer.from_crs(4326, epsg, always_xy=True).transform(-74.0, 40.7)
    df = pd.DataFrame({"lat": [0.0, y_ny], "lon": [0.0, x_ny]})
    assert _mark(df, epsg) == [False, True]


def test_projected_origin_not_null_island_stays_valid():
    # A projected point whose x/y is (0, 0) only matters if its INVERSE is
    # geographic (0, 0). EPSG:3857 at a non-origin point near (0,0) projected
    # but not geographic-zero must remain valid.
    # 1 metre east/north in 3857 inverse-projects to ~(9e-6 deg, 9e-6 deg): not
    # the exact sentinel, so valid.
    df = pd.DataFrame({"lat": [1.0], "lon": [1.0]})
    assert _mark(df, 3857) == [True]


# --- item 3: margin and unit-scaling are pinned ----------------------------

@pytest.mark.parametrize("epsg", [5070, 2263, 32615])
def test_area_of_use_margin_is_about_one_hundredth_degree(epsg):
    # A point 0.005 deg beyond the published east edge is inside the 0.01 deg
    # margin (valid); 0.02 deg beyond is outside it (invalid). This fails if the
    # margin were ~0 (rejects +0.005) or much larger (accepts +0.02).
    crs = CRS.from_epsg(epsg)
    aou = crs.area_of_use
    lat = (aou.south + aou.north) / 2.0
    fwd = Transformer.from_crs(4326, epsg, always_xy=True)
    xs, ys = fwd.transform([aou.east + 0.005, aou.east + 0.02], [lat, lat], errcheck=False)
    assert _mark(pd.DataFrame({"lat": ys, "lon": xs}), epsg) == [True, False]


def test_round_trip_tolerance_uses_foot_unit_scaling():
    # 2263 is US survey feet: metres-per-unit must be ~0.3048, not 1.0, so the
    # 1 km round-trip tolerance scales to ~3281 CRS feet. Metre CRSs are ~1.0.
    assert _metres_per_crs_unit(CRS.from_epsg(2263)) == pytest.approx(0.3048006, abs=1e-6)
    assert _metres_per_crs_unit(CRS.from_epsg(5070)) == pytest.approx(1.0, abs=1e-9)
    assert _metres_per_crs_unit(CRS.from_epsg(32615)) == pytest.approx(1.0, abs=1e-9)


# --- item 5: narrowed claim + rejected rows are logged ---------------------

def test_rejected_rows_are_logged(monkeypatch, caplog):
    # A point well outside the area of use is rejected, and the count is logged
    # so rejections are observable (part of the narrowed-claim fix).
    logger = logging.getLogger("siege_utilities.geo.geocoding")
    monkeypatch.setattr(logger, "disabled", False)
    caplog.set_level(logging.INFO, logger="siege_utilities.geo.geocoding")

    fwd = Transformer.from_crs(4326, 5070, always_xy=True)
    good = fwd.transform(-96.0, 39.0)          # central CONUS: valid
    far = (good[0] + 5_000_000.0, good[1])     # 5000 km east: outside, rejected
    df = pd.DataFrame({"lat": [good[1], far[1]], "lon": [good[0], far[0]]})
    assert _mark(df, 5070) == [True, False]
    assert any("rejected" in r.message and "candidate row" in r.message
               for r in caplog.records)


def test_epsg_6316_interior_rejection_rate_stays_small():
    # EPSG:6316 (MGI 1901) rejects a tiny fraction of interior points under the
    # bundled PROJ datum round-trip. Pin that it does not regress to rejecting a
    # large share of valid interior points (guard, not a demand that the bug
    # exist -- a future PROJ fix making it 0 still passes).
    import numpy as np

    crs = CRS.from_epsg(6316)
    aou = crs.area_of_use
    rng = np.random.RandomState(0)
    n = 4000
    lons = rng.uniform(aou.west, aou.east, n)
    lats = rng.uniform(aou.south, aou.north, n)
    xs, ys = Transformer.from_crs(4326, 6316, always_xy=True).transform(lons, lats)
    valid = _mark(pd.DataFrame({"lat": ys, "lon": xs}), 6316)
    rejected_rate = valid.count(False) / len(valid)
    assert rejected_rate <= 0.005  # observed ~0.1%; guard against a blow-up
