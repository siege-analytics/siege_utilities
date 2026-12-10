"""Region / planogram choropleth mixin.

A *region choropleth* shades a set of labelled rectangular regions (tiles)
by a quantity, using a sequential colour ramp and a mandatory legend. Unlike
the geographic choropleth in :mod:`map_engine`, the regions carry no
geographic geometry — their placement comes from an explicit layout (an
optional row/shelf grouping, with per-tile width optionally proportional to a
weight). This is the general, non-geographic "value-shaded regions" geom.

A *planogram choropleth* is the motivating specialisation: product/facing
tiles laid out on shelves, tile width proportional to facings, shaded by a
per-product metric, with an optional portfolio outline. It delegates to the
region renderer with planogram-friendly argument names.

Design laws applied (all opt-in, additive — nothing here changes an existing
geom's defaults):

* **Sequential ramp.** Values map through a sequential colour map resolved
  from (in order) an explicit ``sequential_colors`` list, the branding
  config's ``chart_sequential`` stops, a ramp built from the branding primary
  colour, an explicit ``cmap`` name, or the ``YlOrRd`` default already used by
  the other value-shaded geoms. A sequential ramp spans the data range rather
  than diverging around a midpoint, so all-positive quantities use the whole
  ramp.
* **Mandatory legend.** A colour bar is always drawn; a region with no datum
  adds a "no data" key.
* **Absence is not zero.** A region whose metric is ``None``/``NaN`` is drawn
  in a distinct neutral, hatched fill — never shaded as the ramp minimum — and
  is excluded from the colour-scale range.
* **Direct labels.** Each tile is labelled in place (region name and value)
  rather than relying on the legend alone.

No network, tile host, CDN or web-font is used: the figure is pure matplotlib
with the ambient font, so the geom renders in an offline / first-party-only
environment.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

# Core plotting libraries. matplotlib is required to render; its absence
# yields a warned placeholder (#2041). seaborn is not used here.
try:
    import matplotlib.pyplot as plt
    from matplotlib.cm import ScalarMappable
    from matplotlib.colors import LinearSegmentedColormap, Normalize, to_rgba
    from matplotlib.patches import Rectangle
    MATPLOTLIB_AVAILABLE = True
except ImportError:
    MATPLOTLIB_AVAILABLE = False
    plt = None
    ScalarMappable = None
    LinearSegmentedColormap = Normalize = to_rgba = None
    Rectangle = None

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
    "PlanogramChartMixin",
]

#: Default sequential ramp — matches the ``YlOrRd`` used by the heatmap and
#: geographic choropleth so the value-shaded geoms stay visually coherent.
_DEFAULT_SEQUENTIAL_CMAP = "YlOrRd"

#: Neutral fill + hatch for regions with no datum (absence ≠ zero).
_NO_DATA_FACE = "#eeeeee"
_NO_DATA_HATCH = "///"
_NO_DATA_EDGE = "#999999"


class PlanogramChartMixin:
    """Region and planogram choropleth methods (non-geographic, value-shaded tiles)."""

    # ------------------------------------------------------------------ #
    # Colour-ramp resolution
    # ------------------------------------------------------------------ #
    def _resolve_sequential_cmap(self,
                                 sequential_colors: Optional[Sequence[str]] = None,
                                 cmap: Optional[str] = None):
        """Resolve the sequential colormap for a region choropleth.

        Resolution order: explicit ``sequential_colors`` → branding
        ``chart_sequential`` stops → a ramp from the branding primary colour →
        an explicit named ``cmap`` → the ``YlOrRd`` default. The result is a
        matplotlib colormap object.
        """
        # 1. Explicit list of hex stops.
        stops = list(sequential_colors) if sequential_colors else None

        # 2. Branding sequential stops (dict- or model-shaped branding config).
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

        # 3. Named cmap override.
        if cmap:
            return plt.get_cmap(cmap)

        # 4. Ramp built from the branding primary colour (near-white → primary).
        primary = None
        default_colors = getattr(self, "default_colors", None)
        if isinstance(default_colors, dict):
            primary = default_colors.get("primary")
        # Only use the primary if it is not the generic base-engine fallback.
        if primary and primary.lower() != "#0077cc":
            return LinearSegmentedColormap.from_list(
                "siege_brand_sequential", ["#f7f7f7", primary]
            )

        # 5. Default sequential ramp.
        return plt.get_cmap(_DEFAULT_SEQUENTIAL_CMAP)

    # ------------------------------------------------------------------ #
    # Figure builder (used by the public methods and by tests)
    # ------------------------------------------------------------------ #
    def _build_region_choropleth_figure(self,
                                         labels: Sequence[str],
                                         values: Sequence[Optional[float]],
                                         weights: Optional[Sequence[float]] = None,
                                         rows: Optional[Sequence[Any]] = None,
                                         outline_mask: Optional[Sequence[bool]] = None,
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
        """Build the region-choropleth matplotlib figure.

        Returns ``(fig, ax, placements)`` where *placements* is a list of
        per-tile dicts (``label``, ``value``, ``row``, ``x``, ``y``, ``width``,
        ``height``, ``facecolor``, ``is_na``, ``outlined``). The figure is
        **not** closed, so callers (and tests) can inspect it; the public
        methods convert it to a ReportLab image, which closes it.
        """
        n = len(labels)
        if n == 0:
            raise ValueError("region choropleth needs at least one region")
        if len(values) != n:
            raise ValueError("labels and values must be the same length")

        if weights is None:
            weights = [1.0] * n
        elif len(weights) != n:
            raise ValueError("weights must match the number of regions")
        weights = [float(w) if w is not None else 0.0 for w in weights]
        if any(w < 0 for w in weights):
            raise ValueError("region weights must be non-negative")

        if rows is None:
            rows = [0] * n
        elif len(rows) != n:
            raise ValueError("rows must match the number of regions")

        if outline_mask is None:
            outline_mask = [False] * n
        elif len(outline_mask) != n:
            raise ValueError("outline_mask must match the number of regions")

        # Numeric values with NaN for absent data (absence ≠ zero).
        numeric: List[float] = []
        is_na: List[bool] = []
        for v in values:
            if v is None or (isinstance(v, float) and np.isnan(v)):
                numeric.append(np.nan)
                is_na.append(True)
            else:
                numeric.append(float(v))
                is_na.append(False)

        finite = [v for v in numeric if not np.isnan(v)]
        lo = vmin if vmin is not None else (min(finite) if finite else 0.0)
        hi = vmax if vmax is not None else (max(finite) if finite else 1.0)
        if hi == lo:
            hi = lo + 1.0  # keep the ramp usable when every value is equal
        norm = Normalize(vmin=lo, vmax=hi)
        colormap = self._resolve_sequential_cmap(sequential_colors, cmap)

        # Preserve first-seen row order (top shelf first).
        row_order: List[Any] = []
        for r in rows:
            if r not in row_order:
                row_order.append(r)
        n_rows = len(row_order)

        fig, ax = plt.subplots(figsize=(width, height), dpi=getattr(self, "default_dpi", 150))

        placements: List[Dict[str, Any]] = []
        any_na = False
        row_height = 1.0
        gap = 0.01  # small inter-tile gap in normalised row width

        for ridx, r in enumerate(row_order):
            members = [i for i in range(n) if rows[i] == r]
            total_w = sum(weights[i] for i in members)
            # Equal widths when every weight in the row is zero.
            if total_w <= 0:
                eff = [1.0 for _ in members]
                total_w = float(len(members))
            else:
                eff = [weights[i] for i in members]
            # y: top row at the top of the axis.
            y = (n_rows - 1 - ridx) * row_height
            x = 0.0
            usable = 1.0 - gap * max(len(members) - 1, 0)
            for w_eff, i in zip(eff, members):
                tile_w = usable * (w_eff / total_w)
                if is_na[i]:
                    face = _NO_DATA_FACE
                    any_na = True
                else:
                    face = to_rgba(colormap(norm(numeric[i])))
                rect = Rectangle(
                    (x, y), tile_w, row_height,
                    facecolor=face,
                    edgecolor=(_NO_DATA_EDGE if is_na[i] else "#ffffff"),
                    hatch=(_NO_DATA_HATCH if is_na[i] else None),
                    linewidth=1.0,
                    zorder=2,
                )
                ax.add_patch(rect)

                if outline_mask[i]:
                    outline = Rectangle(
                        (x, y), tile_w, row_height,
                        facecolor="none",
                        edgecolor="#111111",
                        linewidth=2.5,
                        zorder=4,
                    )
                    ax.add_patch(outline)

                if show_values and tile_w > 0:
                    if is_na[i]:
                        label_text = f"{labels[i]}\n{na_label}"
                        text_color = "#444444"
                    else:
                        label_text = f"{labels[i]}\n{value_format.format(numeric[i])}"
                        text_color = _contrast_text_color(face)
                    ax.text(
                        x + tile_w / 2.0, y + row_height / 2.0, label_text,
                        ha="center", va="center", fontsize=8,
                        color=text_color, zorder=5,
                    )

                placements.append({
                    "label": labels[i],
                    "value": None if is_na[i] else numeric[i],
                    "row": r,
                    "x": x,
                    "y": y,
                    "width": tile_w,
                    "height": row_height,
                    "facecolor": face,
                    "is_na": is_na[i],
                    "outlined": bool(outline_mask[i]),
                })
                x += tile_w + gap

        ax.set_xlim(0, 1)
        ax.set_ylim(0, n_rows * row_height)
        ax.set_xticks([])
        ax.set_yticks([])
        for spine in ax.spines.values():
            spine.set_visible(False)
        ax.set_title(title or "Region Choropleth")

        # Mandatory legend: a colour bar, always.
        mappable = ScalarMappable(norm=norm, cmap=colormap)
        mappable.set_array([])
        cbar = fig.colorbar(mappable, ax=ax, fraction=0.046, pad=0.04)
        cbar.set_label(legend_label or "value")

        # "No data" key when any region is absent.
        if any_na:
            na_patch = Rectangle(
                (0, 0), 1, 1,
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
    # Public: general region choropleth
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
        """Create a value-shaded region (tile) choropleth.

        Shades a set of labelled rectangular regions by a quantity, with a
        sequential colour ramp and a mandatory colour-bar legend. Regions carry
        no geographic geometry; their layout comes from an optional row grouping
        and an optional per-region width weight.

        Args:
            data: DataFrame or column-dict of regions.
            region_column: Column of region labels (one row per region).
            value_column: Column of the metric to shade by. ``None``/``NaN``
                values are drawn as a hatched "no data" tile, never as zero.
            weight_column: Optional column; tile width is proportional to this
                weight within each row (default: equal widths).
            row_column: Optional column grouping regions into stacked rows
                (first-seen value is the top row).
            outline_column: Optional boolean column; truthy regions get a heavy
                outline (e.g. a highlighted subset).
            title: Chart title.
            width: Figure width in inches.
            height: Figure height in inches.
            sequential_colors: Explicit ordered hex stops for the ramp
                (overrides branding and ``cmap``). Needs at least two stops.
            cmap: Named matplotlib sequential colormap, used when no explicit
                or branding ramp is set.
            legend_label: Colour-bar label (defaults to ``value_column``).
            value_format: ``str.format`` spec for the in-tile value label.
            show_values: Draw the region label and value in each tile.
            na_label: Text/legend label for regions with no datum.
            vmin: Lower bound of the colour scale (default: data minimum).
            vmax: Upper bound of the colour scale (default: data maximum).

        Returns:
            ReportLab Image object (a warned placeholder if matplotlib or
            pandas is unavailable). Rendering errors propagate to the caller.
        """
        missing = _missing(matplotlib=MATPLOTLIB_AVAILABLE, pandas=PANDAS_AVAILABLE)
        if missing:
            return self._create_placeholder_chart(width, height, missing=missing)

        try:
            df = pd.DataFrame(data) if isinstance(data, dict) else data.copy()
            if not region_column or not value_column:
                raise ValueError("region_column and value_column are required")

            labels = [str(v) for v in df[region_column].tolist()]
            values = df[value_column].tolist()
            weights = df[weight_column].tolist() if weight_column else None
            rows = df[row_column].tolist() if row_column else None
            outline = (
                [bool(v) for v in df[outline_column].tolist()]
                if outline_column else None
            )

            fig, _ax, _placements = self._build_region_choropleth_figure(
                labels, values, weights=weights, rows=rows, outline_mask=outline,
                title=title, width=width, height=height,
                sequential_colors=sequential_colors, cmap=cmap,
                legend_label=legend_label or value_column,
                value_format=value_format, show_values=show_values,
                na_label=na_label, vmin=vmin, vmax=vmax,
            )
            return self._matplotlib_to_reportlab_image(fig, width, height)

        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
            raise RuntimeError(f"Region Choropleth Error: {e}") from e

    # ------------------------------------------------------------------ #
    # Public: planogram choropleth (specialisation)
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
        """Create a planogram choropleth — product/facing tiles shaded by a metric.

        A specialisation of :meth:`create_region_choropleth` for retail
        planograms: each product is a tile whose width is proportional to its
        number of facings, laid out on shelf rows, and shaded by a per-product
        metric (e.g. a share or an index). An optional portfolio column
        outlines a highlighted subset of products.

        This is a **rendering capability**, not a product claim — the caller
        supplies the planogram layout and the metric; the geom only shades and
        lays out what it is given.

        Args:
            data: DataFrame or column-dict of products.
            product_column: Column of product labels.
            metric_column: Column of the shading metric. ``None``/``NaN`` is
                drawn as a hatched "no data" tile, never as zero.
            facings_column: Optional column; tile width is proportional to
                facings within each shelf (default: equal widths).
            shelf_column: Optional column grouping products onto shelf rows
                (first-seen shelf is the top row).
            portfolio_column: Optional boolean column; truthy products get a
                heavy portfolio outline.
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
            ReportLab Image object (a warned placeholder if matplotlib or
            pandas is unavailable). Rendering errors propagate to the caller.
        """
        return self.create_region_choropleth(
            data,
            region_column=product_column,
            value_column=metric_column,
            weight_column=facings_column,
            row_column=shelf_column,
            outline_column=portfolio_column,
            title=title or "Planogram Choropleth",
            width=width,
            height=height,
            sequential_colors=sequential_colors,
            cmap=cmap,
            legend_label=legend_label or metric_column,
            value_format=value_format,
            show_values=show_values,
            na_label=na_label,
            vmin=vmin,
            vmax=vmax,
        )


def _missing(**available: bool) -> Optional[str]:
    """Name the unavailable required modules, or ``None`` when all present."""
    names = [name for name, ok in available.items() if not ok]
    return " and ".join(names) if names else None


def _contrast_text_color(face) -> str:
    """Pick black or white text for legibility against *face* (any mpl colour)."""
    r, g, b, _a = to_rgba(face)
    luminance = 0.299 * r + 0.587 * g + 0.114 * b
    return "#111111" if luminance > 0.55 else "#ffffff"
