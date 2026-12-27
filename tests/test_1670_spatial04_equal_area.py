"""Equal-area compactness guard for spatial/04 redistricting (#1670).

`notebooks/spatial/04_redistricting.ipynb` computed area, perimeter and
Polsby-Popper compactness from EPSG:4326 polygons in angular degrees (and the
synthetic geometry sat at the origin, not Texas). Degrees are anisotropic — a
degree of longitude and a degree of latitude are different ground distances —
so degree "area" is meaningless and degree-based compactness is simply wrong.

The notebook now positions the synthetic districts over TX-32 (Dallas County)
and reprojects to EPSG:5070 (CONUS Albers equal-area, metres) before any
area/perimeter/compactness. This file:
- a behavioural red-first CRS check proving the degree computation and the
  equal-area computation genuinely differ (so the projection is load-bearing,
  not cosmetic); and
- static decay guards (mirroring test_2567_* / test_1666_* / test_1668_*)
  pinning that the notebook projects to the equal-area CRS and asserts the
  projected metrics. The assertions themselves execute in the geo notebook lane.
"""
from __future__ import annotations

from math import pi
from pathlib import Path

import geopandas as gpd
import nbformat
import pytest
from shapely.geometry import Polygon

NOTEBOOK = (
    Path(__file__).resolve().parents[1] / "notebooks/spatial/04_redistricting.ipynb"
)


def _polsby_popper(geom) -> float:
    return 4 * pi * geom.area / (geom.length ** 2)


# ---- Behavioural: EPSG:4326 degrees vs EPSG:5070 metres genuinely differ --- #
def test_degree_and_equal_area_compactness_differ():
    # The notebook's TX-32 (116th) synthetic rectangle.
    poly = Polygon([(-97.00, 32.60), (-96.60, 32.60), (-96.60, 33.00), (-97.00, 33.00)])
    deg = gpd.GeoSeries([poly], crs="EPSG:4326")
    proj = deg.to_crs("EPSG:5070")

    pp_degrees = _polsby_popper(deg.iloc[0])
    pp_equal_area = _polsby_popper(proj.iloc[0])

    # A degree "square" is π/4 compact; on the ground it is a lon/lat rectangle,
    # strictly less compact — so the CRS choice changes the answer.
    assert pp_degrees > pp_equal_area
    assert abs(pp_degrees - pp_equal_area) > 0.003
    assert 0.74 < pp_equal_area < 0.80

    # Degree "area" (~0.16 deg^2) is meaningless; the projected area is real km^2.
    assert deg.iloc[0].area < 1.0
    assert 1000 < proj.iloc[0].area / 1e6 < 3000


# ---- Static decay guards over the notebook source ------------------------- #
@pytest.fixture(scope="module")
def code() -> str:
    if not NOTEBOOK.exists():
        pytest.skip(f"{NOTEBOOK} not present")
    nb = nbformat.read(NOTEBOOK, as_version=4)
    nbformat.validate(nb)
    return "\n".join(c.source for c in nb.cells if c.cell_type == "code")


@pytest.fixture(scope="module")
def markdown() -> str:
    nb = nbformat.read(NOTEBOOK, as_version=4)
    return "\n".join(c.source for c in nb.cells if c.cell_type == "markdown")


def test_notebook_reprojects_to_equal_area(code: str) -> None:
    assert "EQUAL_AREA_CRS = 'EPSG:5070'" in code
    assert "tx32_116.to_crs(EQUAL_AREA_CRS)" in code
    assert "tx32_118.to_crs(EQUAL_AREA_CRS)" in code


def test_geometry_in_texas_is_asserted(code: str) -> None:
    assert "-97.5 < minx and maxx < -96.0" in code
    assert "32.0 < miny and maxy < 33.5" in code


def test_projected_compactness_is_asserted(code: str) -> None:
    assert "0.74 < row['polsby_popper'] < 0.80" in code
    # The projected score must be pinned as strictly below the raw-degree value.
    assert "row['polsby_popper'] < row['polsby_popper_degrees_wrong']" in code
    # Areas are reported/asserted in km^2, not degree units.
    assert "1000 < area_116_km2 < 3000" in code


def test_markdown_names_equal_area_crs(markdown: str) -> None:
    assert "EPSG:5070" in markdown
    assert "equal-area" in markdown
