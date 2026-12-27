"""Decay guards for spatial/03 choropleth honesty (#1668, #1669).

Two defects in `notebooks/spatial/03_choropleth_maps.ipynb`:

- #1668: the notebook claimed it "consumes"/"rebuilds" the precinct-keyed
  DataFrame from `spatial/05_multi_source_joins`, but it built an independent
  literal `unified` with different columns — the cross-notebook lineage was a
  claim, not a tested contract. It now labels the data honestly as an
  independent sample keyed on the same `TX32-NNN` precinct contract, and asserts
  the key-join actually attaches metrics to all 8 precincts.
- #1669: the polygons were built at longitude 0–4 / latitude 0–2 in EPSG:4326
  and titled "TX-32" — that point is off West Africa, not Texas. They are now
  positioned over TX-32 (Dallas County) and the notebook asserts the geometry's
  bounds fall inside Texas.

These static guards (mirroring test_2567_* / test_1666_*) pin those assertions
so the notebook cannot decay back to the unanchored grid or the untested
lineage claim. The assertions themselves execute in the pure/geo notebook lane.
"""
from __future__ import annotations

from pathlib import Path

import nbformat
import pytest
from shapely.geometry import Polygon

NOTEBOOK = (
    Path(__file__).resolve().parents[1]
    / "notebooks/spatial/03_choropleth_maps.ipynb"
)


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


# ---- #1669: geometry is in Texas, not at the origin ---------------------- #
def test_geometry_positioned_in_texas_is_asserted(code: str) -> None:
    assert "Dallas County, TX" in code
    # The notebook pins its bounds to Dallas-area longitudes/latitudes.
    assert "-97.5 < minx and maxx < -96.0" in code
    assert "32.0 < miny and maxy < 33.5" in code


def test_dallas_grid_formula_actually_lands_in_texas() -> None:
    # Behavioural check of the notebook's grid recipe: a 4x2 grid based at the
    # Dallas-County origin lands inside Texas; the old (col,row)-at-origin grid
    # (longitude 0-4, latitude 0-2) would not.
    BASE_LON, BASE_LAT, CELL = -96.90, 32.70, 0.08
    polys = []
    for i in range(8):
        col, row = i % 4, i // 4
        x0, y0 = BASE_LON + col * CELL, BASE_LAT + row * CELL
        polys.append(Polygon([(x0, y0), (x0 + CELL, y0),
                              (x0 + CELL, y0 + CELL), (x0, y0 + CELL)]))
    minx = min(p.bounds[0] for p in polys)
    maxx = max(p.bounds[2] for p in polys)
    miny = min(p.bounds[1] for p in polys)
    maxy = max(p.bounds[3] for p in polys)
    # Texas statewide bounding box.
    assert -106.65 < minx and maxx < -93.5, (minx, maxx)
    assert 25.8 < miny and maxy < 36.5, (miny, maxy)
    # And specifically not at the origin (the #1669 defect).
    assert not (minx <= 0 <= maxx and miny <= 0 <= maxy)


# ---- #1668: lineage is a tested key contract, not an unbacked claim ------ #
def test_precinct_key_contract_is_asserted(code: str) -> None:
    assert "assert len(gdf) == 8 and gdf['dem_pct'].notna().all()" in code
    assert "set(gdf['precinct_id']) == {f'TX32-{i:03d}' for i in range(1, 9)}" in code


def test_markdown_labels_data_as_independent_sample(markdown: str) -> None:
    # Honest framing present…
    assert "independent sample keyed on the same" in markdown
    assert "not a literal rebuild" in markdown
    # …and the old over-claims gone.
    assert "Rebuild the unified DataFrame from" not in markdown
    assert "Consumes the precinct-keyed DataFrame from" not in markdown
