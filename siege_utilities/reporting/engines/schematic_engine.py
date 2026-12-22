"""Schematic choropleth mixin.

A **schematic choropleth** shades a set of named regions — a *frame* — by a
quantity, using a sequential colour ramp and a mandatory legend. The frame is
any user-defined set of named regions (see
:mod:`siege_utilities.reporting.schematic_frames`): a retail cooler/planogram,
a store floor plan, a building elevation, a sports field, a boxing ring. The
cooler/planogram is just the first frame; the geom is the same for all of
them.

This generalises the geographic choropleth in :mod:`map_engine` to
non-geographic, user-defined region sets. The public entry points are:

* :meth:`SchematicChartMixin.create_schematic_choropleth` — the general,
  frame-first geom: ``(FrameSpec, {region: value}, …)``.
* :meth:`SchematicChartMixin.create_region_choropleth` — a DataFrame-first
  convenience that builds a row/weight frame from tabular regions.
* :meth:`SchematicChartMixin.create_planogram_choropleth` — a DataFrame-first
  convenience for the reference planogram domain (product tiles sized by
  facings, laid out on shelves).

Design laws applied (all opt-in, additive — nothing here changes an existing
geom's defaults):

* **Sequential ramp**, resolved from an explicit ``sequential_colors`` list,
  the branding config's ``chart_sequential`` stops, a ramp built from the
  branding primary colour, an explicit ``cmap`` name, or the ``YlOrRd``
  default already used by the other value-shaded geoms.
* **Mandatory legend** — a colour bar is always drawn; a region with no datum
  adds a "no data" key.
* **Absence is neither zero nor a gap** — a frame region with no value is
  drawn as a distinct neutral, hatched "no data" region (never omitted, never
  shaded as the ramp minimum) and is excluded from the colour scale.
* **Direct labels** — each region is labelled in place at its anchor rather
  than relying on the legend alone.

No network, tile host, CDN or web font is used: the figure is pure matplotlib
with the ambient font, so it renders offline / first-party-only.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

from ..schematic_frames import FrameSpec, shelf_frame

# Core plotting libraries. matplotlib is required to render; its absence
# yields a warned placeholder (#2041). seaborn is not used here.
try:
    import matplotlib.pyplot as plt
    from matplotlib.cm import ScalarMappable
    from matplotlib.colors import LinearSegmentedColormap, Normalize, to_rgba
    from matplotlib.patches import Polygon as MplPolygon
    MATPLOTLIB_AVAILABLE = True
except ImportError:
    MATPLOTLIB_AVAILABLE = False
    plt = None
    ScalarMappable = None
    LinearSegmentedColormap = Normalize = to_rgba = None
    MplPolygon = None

# Data processing
try:
    import pandas as pd
    import numpy as np
    PANDAS_AVAILABLE = True
except ImportError:
    PANDAS_AVAILABLE = False
    pd = None
    np = None

try:
    from reportlab.platypus import Image
    REPORTLAB_AVAILABLE = True
except ImportError:
    REPORTLAB_AVAILABLE = False
    Image = None

log = logging.getLogger(__name__)

__all__ = [
    "SchematicChartMixin",
]

#: Default sequential ramp — matches the ``YlOrRd`` used by the heatmap and
#: geographic choropleth so the value-shaded geoms stay visually coherent.
_DEFAULT_SEQUENTIAL_CMAP = "YlOrRd"

#: Neutral fill + hatch for regions with no datum (absence ≠ zero ≠ gap).
_NO_DATA_FACE = "#eeeeee"
_NO_DATA_HATCH = "///"
_NO_DATA_EDGE = "#999999"

#: Sentinel distinguishing "region absent from the value map" from an explicit
#: ``None`` value — both render as no-data, but the distinction keeps intent
#: explicit.
_MISSING = object()


from .base_engine import _styled

class SchematicChartMixin:
    """Schematic (frame-based) choropleth methods — non-geographic value shading."""

    # ------------------------------------------------------------------ #
    # Colour-ramp resolution
    # ------------------------------------------------------------------ #
    def _resolve_sequential_cmap(self,
                                 sequential_colors: Optional[Sequence[str]] = None,
                                 cmap: Optional[str] = None):
        """Resolve the sequential colormap for a schematic choropleth.

        Resolution order: explicit ``sequential_colors`` → branding
        ``chart_sequential`` stops → a ramp from the branding primary colour →
        an explicit named ``cmap`` → the ``YlOrRd`` default. The result is a
        matplotlib colormap object.
        """
        stops = list(sequential_colors) if sequential_colors else None

        if not stops:
            brand = getattr(self, "branding_config", None)
            brand_stops = None
            if isinstance(brand, dict):
                brand_stops = brand.get("chart_sequential")
            elif brand is not None:
                brand_stops = getattr(brand, "chart_sequential", None)
            if brand_stops:
                stops = list(brand_stops)

        if stops:
            if len(stops) < 2:
                raise ValueError(
                    "sequential_colors needs at least two colour stops; "
                    f"got {stops!r}"
                )
            return LinearSegmentedColormap.from_list("siege_sequential", stops)

        if cmap:
            return plt.get_cmap(cmap)

        primary = None
        default_colors = getattr(self, "default_colors", None)
        if isinstance(default_colors, dict):
            primary = default_colors.get("primary")
        if primary and primary.lower() != "#0077cc":
            return LinearSegmentedColormap.from_list(
                "siege_brand_sequential", ["#f7f7f7", primary]
            )

        return plt.get_cmap(_DEFAULT_SEQUENTIAL_CMAP)

    # ------------------------------------------------------------------ #
    # Figure builder (used by the public methods and by tests)
    # ------------------------------------------------------------------ #
    def _build_schematic_figure(self,
                                frame: FrameSpec,
                                values: Mapping[str, Optional[float]],
                                outline_names: Optional[Iterable[str]] = None,
                                *,
                                title: str = "",
                                width: float = 10.0,
                                height: float = 6.0,
                                sequential_colors: Optional[Sequence[str]] = None,
                                cmap: Optional[str] = None,
                                legend_label: str = "",
                                value_format: str = "{:.0f}",
                                show_values: bool = True,
                                na_label: str = "no data",
                                vmin: Optional[float] = None,
                                vmax: Optional[float] = None) -> Tuple[Any, Any, List[Dict[str, Any]]]:
        """Build the schematic-choropleth matplotlib figure.

        Returns ``(fig, ax, placements)`` where *placements* is a list of
        per-region dicts (``name``, ``value``, ``is_na``, ``facecolor``,
        ``outlined``, ``anchor``). The figure is **not** closed, so callers
        (and tests) can inspect it; the public methods convert it to a
        ReportLab image, which closes it.
        """
        region_names = set(frame.region_names())
        unknown = [k for k in values if k not in region_names]
        if unknown:
            raise ValueError(
                f"values reference regions not in the frame: {sorted(unknown)}"
            )

        outline_set = set(outline_names or ())
        bad_outline = [o for o in outline_set if o not in region_names]
        if bad_outline:
            raise ValueError(
                f"outline references regions not in the frame: {sorted(bad_outline)}"
            )

        # Numeric values with NaN for absent data (absence ≠ zero ≠ gap).
        resolved: List[Tuple[str, float, bool]] = []  # (name, numeric, is_na)
        for region in frame.regions:
            raw = values.get(region.name, _MISSING)
            if raw is _MISSING or raw is None or (isinstance(raw, float) and np.isnan(raw)):
                resolved.append((region.name, np.nan, True))
            else:
                resolved.append((region.name, float(raw), False))

        finite = [v for _n, v, na in resolved if not na]
        lo = vmin if vmin is not None else (min(finite) if finite else 0.0)
        hi = vmax if vmax is not None else (max(finite) if finite else 1.0)
        if hi == lo:
            hi = lo + 1.0  # keep the ramp usable when every value is equal
        norm = Normalize(vmin=lo, vmax=hi)
        colormap = self._resolve_sequential_cmap(sequential_colors, cmap)

        fig, ax = plt.subplots(figsize=(width, height), dpi=getattr(self, "default_dpi", 150))

        placements: List[Dict[str, Any]] = []
        any_na = False
        numeric_by_name = {n: (v, na) for n, v, na in resolved}

        for region in frame.regions:
            value, is_na = numeric_by_name[region.name]
            if is_na:
                face = _NO_DATA_FACE
                any_na = True
            else:
                face = to_rgba(colormap(norm(value)))
            outlined = region.name in outline_set

            patch = MplPolygon(
                region.vertices,
                closed=True,
                facecolor=face,
                edgecolor=(_NO_DATA_EDGE if is_na else "#ffffff"),
                hatch=(_NO_DATA_HATCH if is_na else None),
                linewidth=1.0,
                zorder=2,
            )
            ax.add_patch(patch)

            if outlined:
                ax.add_patch(MplPolygon(
                    region.vertices, closed=True, facecolor="none",
                    edgecolor="#111111", linewidth=2.5, zorder=4,
                ))

            if show_values:
                ax_x, ax_y = region.anchor
                if is_na:
                    label_text = f"{region.name}\n{na_label}"
                    text_color = "#444444"
                else:
                    label_text = f"{region.name}\n{value_format.format(value)}"
                    text_color = _contrast_text_color(face)
                ax.text(ax_x, ax_y, label_text, ha="center", va="center",
                        fontsize=8, color=text_color, zorder=5)

            placements.append({
                "name": region.name,
                "value": None if is_na else value,
                "is_na": is_na,
                "facecolor": face,
                "outlined": outlined,
                "anchor": region.anchor,
            })

        xmin, ymin, xmax, ymax = frame.bounds()
        pad_x = (xmax - xmin) * 0.02 or 0.02
        pad_y = (ymax - ymin) * 0.02 or 0.02
        ax.set_xlim(xmin - pad_x, xmax + pad_x)
        ax.set_ylim(ymin - pad_y, ymax + pad_y)
        ax.set_aspect("auto")
        ax.set_xticks([])
        ax.set_yticks([])
        for spine in ax.spines.values():
            spine.set_visible(False)
        ax.set_title(title or f"{frame.name.title()} Choropleth")

        # Mandatory legend: a colour bar, always.
        mappable = ScalarMappable(norm=norm, cmap=colormap)
        mappable.set_array([])
        cbar = fig.colorbar(mappable, ax=ax, fraction=0.046, pad=0.04)
        cbar.set_label(legend_label or "value")

        if any_na:
            na_patch = MplPolygon(
                [(0, 0), (1, 0), (1, 1)], closed=True,
                facecolor=_NO_DATA_FACE, edgecolor=_NO_DATA_EDGE,
                hatch=_NO_DATA_HATCH,
            )
            ax.legend(
                [na_patch], [na_label],
                loc="upper center", bbox_to_anchor=(0.5, -0.02),
                frameon=True, fontsize=8, ncol=1,
            )

        fig.tight_layout()
        return fig, ax, placements

    # ------------------------------------------------------------------ #
    # Public: general schematic choropleth (frame-first)
    # ------------------------------------------------------------------ #
    @_styled
    def create_schematic_choropleth(self,
                                    frame: FrameSpec,
                                    values: Mapping[str, Optional[float]],
                                    *,
                                    outline: Optional[Iterable[str]] = None,
                                    title: str = "",
                                    width: float = 10.0,
                                    height: float = 6.0,
                                    sequential_colors: Optional[Sequence[str]] = None,
                                    cmap: Optional[str] = None,
                                    legend_label: str = "",
                                    value_format: str = "{:.0f}",
                                    show_values: bool = True,
                                    na_label: str = "no data",
                                    vmin: Optional[float] = None,
                                    vmax: Optional[float] = None) -> "Image":
        """Shade a schematic *frame* of named regions by a quantity.

        The general, frame-first geom. The frame is any set of named regions
        (see :mod:`siege_utilities.reporting.schematic_frames`): a planogram, a
        floor plan, a field, a court — the geom is identical for all of them.

        Args:
            frame: The :class:`~siege_utilities.reporting.schematic_frames.FrameSpec`
                to shade.
            values: Mapping ``{region_name: value}``. A region absent from the
                mapping, or mapped to ``None``/``NaN``, is drawn as a hatched
                "no data" region — never omitted and never shaded as zero. A
                value for a name not in the frame is an error (typo guard).
            outline: Optional region names to draw with a heavy outline (e.g. a
                highlighted subset / portfolio).
            title: Chart title.
            width: Figure width in inches.
            height: Figure height in inches.
            sequential_colors: Explicit ordered hex stops for the ramp
                (overrides branding and ``cmap``); needs at least two stops.
            cmap: Named matplotlib sequential colormap fallback.
            legend_label: Colour-bar label.
            value_format: ``str.format`` spec for the in-region value label.
            show_values: Draw the region name and value in each region.
            na_label: Text/legend label for regions with no datum.
            vmin: Lower bound of the colour scale (default: data minimum).
            vmax: Upper bound of the colour scale (default: data maximum).

        Returns:
            ReportLab Image object (a warned placeholder if matplotlib or
            pandas is unavailable). Rendering errors propagate to the caller.
        """
        gap_missing = _missing(matplotlib=MATPLOTLIB_AVAILABLE, pandas=PANDAS_AVAILABLE)
        if gap_missing:
            return self._create_placeholder_chart(width, height, missing=gap_missing)

        try:
            fig, _ax, _pl = self._build_schematic_figure(
                frame, values, outline_names=outline,
                title=title, width=width, height=height,
                sequential_colors=sequential_colors, cmap=cmap,
                legend_label=legend_label, value_format=value_format,
                show_values=show_values, na_label=na_label, vmin=vmin, vmax=vmax,
            )
            return self._matplotlib_to_reportlab_image(fig, width, height)
        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
            raise RuntimeError(f"Schematic Choropleth Error: {e}") from e

    # ------------------------------------------------------------------ #
    # Public: DataFrame-first convenience — generic tabular regions
    # ------------------------------------------------------------------ #
    def create_region_choropleth(self,
                                 data: Union["pd.DataFrame", Dict[str, Any]],
                                 region_column: str = None,
                                 value_column: str = None,
                                 *,
                                 weight_column: Optional[str] = None,
                                 row_column: Optional[str] = None,
                                 outline_column: Optional[str] = None,
                                 title: str = "",
                                 width: float = 10.0,
                                 height: float = 6.0,
                                 sequential_colors: Optional[Sequence[str]] = None,
                                 cmap: Optional[str] = None,
                                 legend_label: str = "",
                                 value_format: str = "{:.0f}",
                                 show_values: bool = True,
                                 na_label: str = "no data",
                                 vmin: Optional[float] = None,
                                 vmax: Optional[float] = None) -> "Image":
        """Shade tabular regions laid out as weighted tiles in rows.

        A DataFrame-first convenience over :meth:`create_schematic_choropleth`:
        it builds a row/weight frame (one tile per region, width proportional
        to ``weight_column`` within each ``row_column`` group) and shades it.

        Args:
            data: DataFrame or column-dict of regions (one row per region).
            region_column: Column of region labels.
            value_column: Column of the metric to shade by (``None``/``NaN`` →
                a hatched "no data" region, never zero).
            weight_column: Optional column; tile width ∝ weight within the row.
            row_column: Optional column grouping regions into stacked rows.
            outline_column: Optional boolean column; truthy regions are outlined.
            title: Chart title.
            width: Figure width in inches.
            height: Figure height in inches.
            sequential_colors: Explicit ordered hex stops for the ramp.
            cmap: Named matplotlib sequential colormap fallback.
            legend_label: Colour-bar label (defaults to ``value_column``).
            value_format: ``str.format`` spec for the in-region value label.
            show_values: Draw the region label and value in each tile.
            na_label: Text/legend label for regions with no datum.
            vmin: Lower bound of the colour scale.
            vmax: Upper bound of the colour scale.

        Returns:
            ReportLab Image object (placeholder if a dependency is missing).
        """
        gap_missing = _missing(matplotlib=MATPLOTLIB_AVAILABLE, pandas=PANDAS_AVAILABLE)
        if gap_missing:
            return self._create_placeholder_chart(width, height, missing=gap_missing)

        try:
            df = pd.DataFrame(data) if isinstance(data, dict) else data.copy()
            if not region_column or not value_column:
                raise ValueError("region_column and value_column are required")

            frame, values, outline = _frame_and_values_from_dataframe(
                df, region_column, value_column,
                weight_column=weight_column, row_column=row_column,
                outline_column=outline_column, frame_name="region",
            )
            return self.create_schematic_choropleth(
                frame, values, outline=outline, title=title,
                width=width, height=height,
                sequential_colors=sequential_colors, cmap=cmap,
                legend_label=legend_label or value_column,
                value_format=value_format, show_values=show_values,
                na_label=na_label, vmin=vmin, vmax=vmax,
            )
        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
            raise RuntimeError(f"Region Choropleth Error: {e}") from e

    # ------------------------------------------------------------------ #
    # Public: DataFrame-first convenience — reference planogram domain
    # ------------------------------------------------------------------ #
    def create_planogram_choropleth(self,
                                    data: Union["pd.DataFrame", Dict[str, Any]],
                                    product_column: str = None,
                                    metric_column: str = None,
                                    *,
                                    facings_column: Optional[str] = None,
                                    shelf_column: Optional[str] = None,
                                    portfolio_column: Optional[str] = None,
                                    title: str = "",
                                    width: float = 12.0,
                                    height: float = 6.0,
                                    legend_label: str = "",
                                    value_format: str = "{:.0f}",
                                    show_values: bool = True,
                                    na_label: str = "no data",
                                    sequential_colors: Optional[Sequence[str]] = None,
                                    cmap: Optional[str] = None,
                                    vmin: Optional[float] = None,
                                    vmax: Optional[float] = None) -> "Image":
        """Shade a planogram — the reference frame for the schematic geom.

        A DataFrame-first convenience over :meth:`create_schematic_choropleth`
        for retail planograms: each product is a tile whose width is
        proportional to its facings, laid out on shelf rows, shaded by a
        per-product metric, with an optional portfolio outline.

        This is a **rendering capability**, not a product claim — the caller
        supplies the planogram layout and the metric; the geom only shades and
        lays out what it is given.

        Args:
            data: DataFrame or column-dict of products.
            product_column: Column of product labels.
            metric_column: Column of the shading metric (``None``/``NaN`` → a
                hatched "no data" tile, never zero).
            facings_column: Optional column; tile width ∝ facings within shelf.
            shelf_column: Optional column grouping products onto shelf rows.
            portfolio_column: Optional boolean column; truthy products outlined.
            title: Chart title.
            width: Figure width in inches.
            height: Figure height in inches.
            legend_label: Colour-bar label (defaults to ``metric_column``).
            value_format: ``str.format`` spec for the in-tile value label.
            show_values: Draw the product label and metric in each tile.
            na_label: Text/legend label for products with no metric.
            sequential_colors: Explicit ordered hex stops for the ramp.
            cmap: Named matplotlib sequential colormap fallback.
            vmin: Lower bound of the colour scale.
            vmax: Upper bound of the colour scale.

        Returns:
            ReportLab Image object (placeholder if a dependency is missing).
        """
        gap_missing = _missing(matplotlib=MATPLOTLIB_AVAILABLE, pandas=PANDAS_AVAILABLE)
        if gap_missing:
            return self._create_placeholder_chart(width, height, missing=gap_missing)

        try:
            df = pd.DataFrame(data) if isinstance(data, dict) else data.copy()
            if not product_column or not metric_column:
                raise ValueError("product_column and metric_column are required")

            frame, values, outline = _frame_and_values_from_dataframe(
                df, product_column, metric_column,
                weight_column=facings_column, row_column=shelf_column,
                outline_column=portfolio_column, frame_name="planogram",
            )
            return self.create_schematic_choropleth(
                frame, values, outline=outline,
                title=title or "Planogram Choropleth",
                width=width, height=height,
                sequential_colors=sequential_colors, cmap=cmap,
                legend_label=legend_label or metric_column,
                value_format=value_format, show_values=show_values,
                na_label=na_label, vmin=vmin, vmax=vmax,
            )
        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
            raise RuntimeError(f"Planogram Choropleth Error: {e}") from e


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _frame_and_values_from_dataframe(df, region_column, value_column, *,
                                     weight_column, row_column, outline_column,
                                     frame_name):
    """Build a (FrameSpec, values, outline) triple from a tabular DataFrame.

    Regions are laid out as tiles in rows (``row_column`` groups, first-seen
    order), width proportional to ``weight_column``. Returns the frame plus the
    value map and the outline name list for the schematic renderer.
    """
    labels = [str(v) for v in df[region_column].tolist()]
    raw_values = df[value_column].tolist()
    weights = df[weight_column].tolist() if weight_column else [1.0] * len(labels)
    rows_key = df[row_column].tolist() if row_column else [0] * len(labels)
    outline_flags = (
        [bool(v) for v in df[outline_column].tolist()] if outline_column
        else [False] * len(labels)
    )

    # Group into first-seen rows, preserving order.
    row_order: List[Any] = []
    for r in rows_key:
        if r not in row_order:
            row_order.append(r)
    shelves: List[List[Tuple[str, float]]] = []
    for r in row_order:
        cells = [
            (labels[i], float(weights[i]) if weights[i] is not None else 0.0)
            for i in range(len(labels)) if rows_key[i] == r
        ]
        shelves.append(cells)

    frame = shelf_frame(shelves, name=frame_name)

    values: Dict[str, Optional[float]] = {}
    outline: List[str] = []
    for i, label in enumerate(labels):
        values[label] = raw_values[i]
        if outline_flags[i]:
            outline.append(label)
    return frame, values, outline


def _missing(**available: bool) -> Optional[str]:
    """Name the unavailable required modules, or ``None`` when all present."""
    names = [name for name, ok in available.items() if not ok]
    return " and ".join(names) if names else None


def _contrast_text_color(face) -> str:
    """Pick black or white text for legibility against *face* (any mpl colour)."""
    r, g, b, _a = to_rgba(face)
    luminance = 0.299 * r + 0.587 * g + 0.114 * b
    return "#111111" if luminance > 0.55 else "#ffffff"
