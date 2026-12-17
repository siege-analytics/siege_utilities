"""Schematic frames for the schematic choropleth geom.

A **schematic choropleth** shades a set of named regions by a quantity. Unlike
a geographic choropleth, the regions are not geographic boundaries — they come
from a *frame*: any user-defined set of named regions. A retail cooler
(doors × shelves), a store floor plan, a building elevation, a sports field, a
boxing ring — each is a different frame over the same geom.

This module is the frame layer, and it is deliberately **matplotlib-free**: a
frame is pure geometry (named polygons), so it can be built, inspected and
tested without a plotting backend. The rendering lives in
:mod:`siege_utilities.reporting.engines.schematic_engine`.

Two ways to supply a frame:

* **A layout grammar** for grid-like schematics — :func:`shelf_frame` (rows of
  variably sized cells), :func:`grid_frame` (a uniform ``rows × cols`` grid)
  and :func:`planogram_frame` (the reference instance: shelves of products
  whose width is proportional to facings).
* **Explicit polygons** for arbitrary schematics — :func:`polygon_frame`, or a
  :class:`FrameSpec` built directly from :class:`Region` objects. This is the
  custom-frame extension point: supply your own named regions and you have a
  new domain with zero new geom code.

The built-in frame library ships the cooler/planogram frame as the reference
instance plus the trivial grid frame. Further frames (building elevation,
field, court, ring) are future work and need no changes to the geom — only a
new frame builder or a set of polygons.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Mapping, Optional, Sequence, Tuple, Union

__all__ = [
    "Region",
    "FrameSpec",
    "polygon_frame",
    "grid_frame",
    "shelf_frame",
    "planogram_frame",
    "BUILTIN_FRAME_BUILDERS",
]

#: A polygon vertex in frame coordinates.
Vertex = Tuple[float, float]


def _as_vertices(vertices: Sequence[Sequence[float]]) -> Tuple[Vertex, ...]:
    out: List[Vertex] = []
    for v in vertices:
        pair = tuple(float(c) for c in v)
        if len(pair) != 2:
            raise ValueError(f"each vertex must be an (x, y) pair; got {v!r}")
        out.append(pair)  # type: ignore[arg-type]
    if len(out) < 3:
        raise ValueError("a region polygon needs at least three vertices")
    return tuple(out)


def _polygon_centroid(vertices: Tuple[Vertex, ...]) -> Vertex:
    """Area-weighted polygon centroid (shoelace); falls back to the vertex
    mean for a degenerate (zero-area) polygon."""
    n = len(vertices)
    a2 = 0.0
    cx = 0.0
    cy = 0.0
    for i in range(n):
        x0, y0 = vertices[i]
        x1, y1 = vertices[(i + 1) % n]
        cross = x0 * y1 - x1 * y0
        a2 += cross
        cx += (x0 + x1) * cross
        cy += (y0 + y1) * cross
    if a2 == 0.0:
        mx = sum(x for x, _ in vertices) / n
        my = sum(y for _, y in vertices) / n
        return (mx, my)
    area = a2 / 2.0
    return (cx / (6.0 * area), cy / (6.0 * area))


@dataclass(frozen=True)
class Region:
    """A named region of a frame — a polygon in frame coordinates.

    Args:
        name: Unique region name; the key the value map joins on.
        vertices: Polygon vertices as ``(x, y)`` pairs (≥ 3).
        label_anchor: Optional ``(x, y)`` for the in-region label; defaults to
            the polygon centroid.
        weight: Optional non-negative weight carried for provenance (e.g. the
            facings a cell was sized by). Not used for rendering.
    """

    name: str
    vertices: Tuple[Vertex, ...]
    label_anchor: Optional[Vertex] = None
    weight: Optional[float] = None

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("region name must be non-empty")
        object.__setattr__(self, "vertices", _as_vertices(self.vertices))
        if self.label_anchor is not None:
            ax, ay = self.label_anchor
            object.__setattr__(self, "label_anchor", (float(ax), float(ay)))
        if self.weight is not None and self.weight < 0:
            raise ValueError("region weight must be non-negative")

    @property
    def anchor(self) -> Vertex:
        """The label anchor, defaulting to the polygon centroid."""
        return self.label_anchor if self.label_anchor is not None else _polygon_centroid(self.vertices)


@dataclass(frozen=True)
class FrameSpec:
    """A named set of regions — the "map" a schematic choropleth shades.

    Args:
        name: Frame name (e.g. ``"planogram"``), for titles/provenance.
        regions: The regions; names must be unique.
    """

    name: str
    regions: Tuple[Region, ...]

    def __post_init__(self) -> None:
        regions = tuple(self.regions)
        if not regions:
            raise ValueError("a frame needs at least one region")
        names = [r.name for r in regions]
        dupes = sorted({n for n in names if names.count(n) > 1})
        if dupes:
            raise ValueError(f"frame region names must be unique; duplicates: {dupes}")
        object.__setattr__(self, "regions", regions)

    def region_names(self) -> Tuple[str, ...]:
        return tuple(r.name for r in self.regions)

    def bounds(self) -> Tuple[float, float, float, float]:
        """``(xmin, ymin, xmax, ymax)`` enclosing every region."""
        xs = [x for r in self.regions for x, _ in r.vertices]
        ys = [y for r in self.regions for _, y in r.vertices]
        return (min(xs), min(ys), max(xs), max(ys))


# --------------------------------------------------------------------------- #
# Custom-frame API: explicit polygons
# --------------------------------------------------------------------------- #
def polygon_frame(regions: Union[Mapping[str, Sequence[Sequence[float]]], Sequence[Region]],
                  *, name: str = "custom") -> FrameSpec:
    """Build a frame from explicit polygons — the custom-frame extension point.

    Args:
        regions: Either a mapping ``{region_name: [(x, y), ...]}`` or a sequence
            of :class:`Region` objects.
        name: Frame name.

    Returns:
        A :class:`FrameSpec`.
    """
    if isinstance(regions, Mapping):
        built = tuple(Region(name=k, vertices=v) for k, v in regions.items())
    else:
        built = tuple(regions)
    return FrameSpec(name=name, regions=built)


# --------------------------------------------------------------------------- #
# Layout grammar: rows of cells
# --------------------------------------------------------------------------- #
def shelf_frame(rows: Sequence[Sequence[Union[str, Tuple[str, float]]]],
                *, name: str = "frame", gap: float = 0.01) -> FrameSpec:
    """Build a frame of rectangular cells laid out in rows ("shelves").

    Each row is a sequence of cells; a cell is either a ``name`` (equal width)
    or a ``(name, weight)`` pair (width proportional to the weight within its
    row). Rows stack top-first and each spans the full unit width; the frame
    occupies ``[0, 1] × [0, n_rows]``.

    Args:
        rows: Rows of cells, top shelf first. Cells may have different widths
            per row (jagged rows are fine).
        name: Frame name.
        gap: Fractional inter-cell gap within a row (0 disables).

    Returns:
        A :class:`FrameSpec` of rectangular regions.
    """
    if not rows:
        raise ValueError("shelf_frame needs at least one row")
    n_rows = len(rows)
    regions: List[Region] = []
    for ridx, row in enumerate(rows):
        cells = list(row)
        if not cells:
            raise ValueError(f"row {ridx} has no cells")
        names: List[str] = []
        weights: List[float] = []
        for cell in cells:
            if isinstance(cell, str):
                names.append(cell)
                weights.append(1.0)
            else:
                cname, cweight = cell
                names.append(str(cname))
                weights.append(float(cweight))
        if any(w < 0 for w in weights):
            raise ValueError(f"row {ridx} has a negative cell weight")
        total = sum(weights)
        if total <= 0:
            weights = [1.0] * len(cells)
            total = float(len(cells))
        # Top row at the top of the frame.
        y = float(n_rows - 1 - ridx)
        usable = 1.0 - gap * max(len(cells) - 1, 0)
        x = 0.0
        for cname, w in zip(names, weights):
            cw = usable * (w / total)
            verts = ((x, y), (x + cw, y), (x + cw, y + 1.0), (x, y + 1.0))
            regions.append(Region(name=cname, vertices=verts, weight=w))
            x += cw + gap
    return FrameSpec(name=name, regions=tuple(regions))


def grid_frame(rows: int, cols: int,
               *, names: Optional[Sequence[Sequence[str]]] = None,
               row_labels: Optional[Sequence[str]] = None,
               col_labels: Optional[Sequence[str]] = None,
               name: str = "grid") -> FrameSpec:
    """Build a uniform ``rows × cols`` grid frame (equal-sized cells).

    Cell names come from ``names[r][c]`` if given, else from
    ``f"{row_labels[r]}/{col_labels[c]}"`` when labels are supplied, else
    ``f"r{r}c{c}"``.

    Args:
        rows: Number of rows (top row is row 0).
        cols: Number of columns.
        names: Optional explicit ``rows × cols`` names.
        row_labels: Optional per-row labels (length ``rows``).
        col_labels: Optional per-column labels (length ``cols``).
        name: Frame name.

    Returns:
        A :class:`FrameSpec`.
    """
    if rows < 1 or cols < 1:
        raise ValueError("grid_frame needs rows >= 1 and cols >= 1")
    if names is not None and (len(names) != rows or any(len(r) != cols for r in names)):
        raise ValueError("names must be a rows x cols nested sequence")
    if row_labels is not None and len(row_labels) != rows:
        raise ValueError("row_labels must have length == rows")
    if col_labels is not None and len(col_labels) != cols:
        raise ValueError("col_labels must have length == cols")

    built_rows: List[List[str]] = []
    for r in range(rows):
        row_cells: List[str] = []
        for c in range(cols):
            if names is not None:
                cell_name = str(names[r][c])
            elif row_labels is not None and col_labels is not None:
                cell_name = f"{row_labels[r]}/{col_labels[c]}"
            else:
                cell_name = f"r{r}c{c}"
            row_cells.append(cell_name)
        built_rows.append(row_cells)
    # Equal widths, no gap → a clean grid.
    return shelf_frame(built_rows, name=name, gap=0.0)


def planogram_frame(shelves: Sequence[Sequence[Union[Tuple[str, float], Mapping[str, object]]]],
                    *, name: str = "planogram") -> FrameSpec:
    """Build the reference cooler/planogram frame: shelves of product cells.

    Each shelf is a sequence of products; a product is a ``(product_name,
    facings)`` pair or a mapping with ``product``/``name`` and ``facings``
    keys. Cell width is proportional to facings within the shelf; shelves stack
    top-first.

    This frame is a *rendering* layout only — it carries the planogram
    geometry the caller supplies. It does not assert that any planogram data
    exists.

    Args:
        shelves: Shelves (top first); each a sequence of products.
        name: Frame name.

    Returns:
        A :class:`FrameSpec` whose region names are the product names.
    """
    rows: List[List[Tuple[str, float]]] = []
    for shelf in shelves:
        cells: List[Tuple[str, float]] = []
        for product in shelf:
            if isinstance(product, Mapping):
                pname = product.get("product", product.get("name"))
                facings = product.get("facings", 1.0)
            else:
                pname, facings = product
            if pname is None:
                raise ValueError("each planogram product needs a name")
            cells.append((str(pname), float(facings)))
        rows.append(cells)
    return shelf_frame(rows, name=name)


#: The built-in frame library — layout-grammar builders keyed by name. The
#: planogram/cooler frame is the reference instance; ``grid`` and ``shelf`` are
#: the trivial generic frames. Custom frames come from :func:`polygon_frame` or
#: a :class:`FrameSpec` built directly from :class:`Region` objects.
BUILTIN_FRAME_BUILDERS: Dict[str, object] = {
    "planogram": planogram_frame,
    "grid": grid_frame,
    "shelf": shelf_frame,
}
