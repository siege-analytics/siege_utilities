"""Densification resolution policy + convergence for areal interpolation (#1952 item 1).

Supported pairs are measured after densifying boundaries to at most
``_DEFAULT_DENSIFY_DEGREES`` of arc in EPSG:4326 before the equal-area
projection (#2188), so a straight lon/lat edge's chord hugs the curve it maps
to and area/overlap conserve on any PROJ. This pins the policy:

- extensive totals conserve exactly at every resolution;
- extensive allocations and intensive averages CONVERGE as the resolution
  refines, and the default 0.05 deg is already within a tight tolerance of a
  much finer pass (so the default is an adequately-converged, not arbitrary,
  choice);
- the converged result is independent of the input vertex layout and the input
  CRS (densification normalises both); and
- zero-area pair support (a touch-only pair contributes nothing) is decided in
  the working CRS and is therefore independent of the densification accuracy.
"""

from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

gpd = pytest.importorskip("geopandas")
pytest.importorskip("shapely")
from shapely.geometry import Polygon, box  # noqa: E402
from shapely.ops import unary_union  # noqa: E402

from siege_utilities.geo.interpolation import areal  # noqa: E402

_DEFAULT = areal._DEFAULT_DENSIFY_DEGREES  # 0.05


@pytest.fixture(params=["shapely", "duckdb", "tobler"])
def area_backend(request, monkeypatch):
    if request.param == "tobler":
        pytest.importorskip("tobler")
    monkeypatch.setattr(areal, "_TOBLER_AVAILABLE", request.param == "tobler")
    monkeypatch.setattr(areal, "_DUCKDB_AVAILABLE", request.param == "duckdb")
    if request.param == "duckdb":
        duckdb = pytest.importorskip("duckdb")
        connection = duckdb.connect(config={
            "autoinstall_known_extensions": False,
            "autoload_known_extensions": False,
        })
        try:
            connection.execute("LOAD spatial")
        except duckdb.IOException:
            connection.close()
            pytest.skip("DuckDB spatial extension is not installed locally")
        proxy = Mock(wraps=connection)
        proxy.execute.side_effect = lambda sql: connection.execute(
            "LOAD spatial" if sql == "INSTALL spatial; LOAD spatial;" else sql
        )
        proxy.close = Mock()
        monkeypatch.setattr(areal, "_duckdb", SimpleNamespace(connect=lambda: proxy))
        request.addfinalizer(connection.close)
    return areal


def _rtol(result):
    return 1e-6 if result.backend == "tobler" else 1e-8


# The #2188 tiling case: a tall source band and the two latitude targets that
# exactly tile it (long straight lon/lat edges, so the projection-chord error is
# what densification controls).
_CELLS = [box(-1, 30, 1, 37.5), box(-1, 37.5, 1, 45)]


def _source(crs="EPSG:4326"):
    return gpd.GeoDataFrame(
        {"population": [1000.0]}, geometry=[unary_union(_CELLS)], crs="EPSG:4326",
    ).to_crs(crs)


def _target(crs="EPSG:4326"):
    return gpd.GeoDataFrame(
        {"name": ["south", "north"]}, geometry=_CELLS, crs="EPSG:4326",
    ).to_crs(crs)


def _south(result):
    return result.data.set_index("name").loc["south", "population"]


@pytest.mark.parametrize("densify", [0.5, 0.1, _DEFAULT, 0.01])
def test_extensive_total_is_conserved_at_every_resolution(area_backend, densify):
    # Conservation is exact regardless of densification resolution.
    result = area_backend.interpolate_areal(
        _source(), _target(), extensive_variables=["population"], densify_degrees=densify,
    )
    assert result.data["population"].sum() == pytest.approx(1000.0, rel=_rtol(result))


def test_extensive_allocation_converges_and_default_is_adequate(area_backend):
    coarse = _south(area_backend.interpolate_areal(
        _source(), _target(), extensive_variables=["population"], densify_degrees=0.5))
    default = _south(area_backend.interpolate_areal(
        _source(), _target(), extensive_variables=["population"], densify_degrees=_DEFAULT))
    fine = _south(area_backend.interpolate_areal(
        _source(), _target(), extensive_variables=["population"], densify_degrees=0.01))
    # The default resolution is already within a tight tolerance of a 5x-finer pass.
    assert default == pytest.approx(fine, rel=1e-4)
    # Refining reduces the error: the default is closer to the fine value than
    # the coarse pass is (so densification is doing real work, not a no-op).
    assert abs(default - fine) < abs(coarse - fine)


def test_intensive_average_converges_and_default_is_adequate(area_backend):
    src = gpd.GeoDataFrame({"rate": [100.0, 200.0]}, geometry=_CELLS, crs="EPSG:4326")
    whole = gpd.GeoDataFrame(
        {"name": ["whole"]}, geometry=[unary_union(_CELLS)], crs="EPSG:4326")

    def rate(dd):
        return area_backend.interpolate_areal(
            src, whole, intensive_variables=["rate"], densify_degrees=dd,
        ).data["rate"].iloc[0]

    coarse, default, fine = rate(0.5), rate(_DEFAULT), rate(0.01)
    # An area-weighted average of two differing rates must land strictly between.
    assert 100.0 < default < 200.0
    assert default == pytest.approx(fine, rel=1e-5)
    assert abs(default - fine) < abs(coarse - fine)


@pytest.mark.parametrize("input_crs", ["EPSG:4326", "EPSG:5070"])
def test_converged_result_is_independent_of_input_crs(area_backend, input_crs):
    # Densification normalises to lon/lat first, so a projected input gives the
    # same allocation as the geographic input.
    baseline = _south(area_backend.interpolate_areal(
        _source(), _target(), extensive_variables=["population"], densify_degrees=_DEFAULT))
    result = area_backend.interpolate_areal(
        _source(input_crs), _target(input_crs),
        extensive_variables=["population"], densify_degrees=_DEFAULT,
    )
    assert _south(result) == pytest.approx(baseline, rel=_rtol(result))


def test_converged_result_is_independent_of_input_vertex_layout(area_backend):
    # Same outline, different input vertices (4 corners vs an extra mid-edge
    # vertex at x=+/-1, lat 37.5): densification erases the layout difference.
    sparse = box(-1, 30, 1, 45)
    dense = Polygon([(-1, 30), (1, 30), (1, 37.5), (1, 45), (-1, 45), (-1, 37.5)])

    def south_for(geom):
        src = gpd.GeoDataFrame({"population": [1000.0]}, geometry=[geom], crs="EPSG:4326")
        return _south(area_backend.interpolate_areal(
            src, _target(), extensive_variables=["population"], densify_degrees=_DEFAULT))

    assert south_for(sparse) == pytest.approx(south_for(dense), rel=_rtol(area_backend.interpolate_areal(
        _source(), _target(), extensive_variables=["population"], densify_degrees=_DEFAULT)))


@pytest.mark.parametrize("densify", [0.5, _DEFAULT, 0.01])
def test_zero_area_pair_support_is_independent_of_densification(area_backend, densify):
    # A target that only touches source A (along x=1) and overlaps source B
    # (0, 0) gets [0, 0] at every densification resolution -- support is decided
    # in the working CRS, not from the projected sliver.
    source = gpd.GeoDataFrame(
        {"population": [1000.0, 0.0], "rate": [100.0, 0.0]},
        geometry=[unary_union(_CELLS), box(1, 30, 2, 45)], crs="EPSG:4326", index=[7, 8],
    )
    target = gpd.GeoDataFrame(
        {"name": ["south", "east"]},
        geometry=[box(-1, 30, 1, 37.5), box(1, 30, 2, 45)], crs="EPSG:4326",
    )
    result = area_backend.interpolate_areal(
        source, target, extensive_variables=["population"],
        intensive_variables=["rate"], densify_degrees=densify, allocate_total=True,
    )
    east = result.data.set_index("name").loc["east"]
    np.testing.assert_allclose(
        [float(east["population"]), float(east["rate"])], [0.0, 0.0], atol=1e-9, rtol=0,
    )
