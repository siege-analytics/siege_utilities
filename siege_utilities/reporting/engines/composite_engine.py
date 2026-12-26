"""
Composite chart mixins — convergence diagrams, dashboards, and subplot helpers.
"""

import logging
import math
from typing import Dict, List, Any, Optional, Union

from .base_engine import _missing_modules, _styled
from ..render_spec import RenderSpec

# Core plotting libraries. seaborn is optional and guarded separately so a
# missing seaborn never disables matplotlib (#2041).
try:
    import matplotlib.pyplot as plt
    import matplotlib.patches as mpatches
    import matplotlib.dates as mdates
    MATPLOTLIB_AVAILABLE = True
except ImportError:
    MATPLOTLIB_AVAILABLE = False
    plt = None
    mpatches = None
    mdates = None

try:
    import seaborn as sns
    SEABORN_AVAILABLE = True
except ImportError:
    SEABORN_AVAILABLE = False
    sns = None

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
    "CompositeChartMixin",
]


class CompositeChartMixin:
    """Composite chart methods (convergence diagram, dashboard, summary charts, subplots)."""

    @_styled
    def create_convergence_diagram(self,
                                   sources: List[Dict[str, Any]],
                                   hub_label: str = "Unified Hub",
                                   outputs: Optional[List[Dict[str, Any]]] = None,
                                   title: str = "Convergence Diagram",
                                   width: float = 10.0,
                                   height: float = 6.0,
                                   arrow_style: str = "curved",
                                   arrow_count: Optional[int] = None,
                                   arrow_color: Optional[str] = None,
                                   show_magnitudes: bool = False,
                                   magnitude_key: str = "magnitude") -> Image:
        """
        Create a stylized convergence diagram with arrows into a labeled origin.

        Args:
            sources: Source node dictionaries; supports keys:
                ``label`` (required), ``color`` (optional), and optional magnitude key.
            hub_label: Center node label.
            outputs: Optional output node dictionaries (same schema as sources).
            title: Diagram title.
            width: Figure width in inches.
            height: Figure height in inches.
            arrow_style: One of ``curved``, ``radial``, ``orthogonal``.
            arrow_count: Optional max number of source arrows to render.
            arrow_color: Optional color override for arrows.
            show_magnitudes: If True, append magnitudes to source labels when present.
            magnitude_key: Dict key to read magnitude from.

        Returns:
            ReportLab Image object. When matplotlib or numpy is unavailable,
            the placeholder chart naming the missing package is returned
            instead (the diagram needs ``numpy.linspace`` to lay out nodes), as
            the other chart paths do; it never raises on a missing dependency.
        """
        if not MATPLOTLIB_AVAILABLE:
            return self._create_placeholder_chart(width, height, missing="matplotlib")
        if np is None:
            # numpy is imported under the pandas guard; without it np.linspace
            # below would raise AttributeError on None (#2079).
            return self._create_placeholder_chart(width, height, missing="numpy")

        fig = None
        try:
            if not sources:
                raise ValueError("No sources provided for convergence diagram")

            out_nodes = outputs or []
            src_nodes = sources[:arrow_count] if arrow_count else sources

            primary = self.default_colors.get('primary', '#1f3a5f')
            secondary = self.default_colors.get('secondary', '#2f5b89')
            accent = self.default_colors.get('accent', '#ed8936')
            a_color = arrow_color or '#4a5568'

            fig, ax = plt.subplots(figsize=(width, height), dpi=self.default_dpi)
            ax.set_xlim(0, 12)
            ax.set_ylim(0, 8)
            ax.axis('off')

            hub_x, hub_y, hub_r = 6.0, 4.0, 1.2
            hub = mpatches.Circle((hub_x, hub_y), hub_r, facecolor=primary, edgecolor='white', linewidth=2)
            ax.add_patch(hub)
            ax.text(hub_x, hub_y, hub_label, color='white', ha='center', va='center',
                    fontsize=10, fontweight='bold', wrap=True)

            # Left-side source nodes and inbound arrows
            src_y = np.linspace(7.0, 1.0, len(src_nodes))
            sx, sw, sh = 0.8, 2.9, 0.82

            for src, y in zip(src_nodes, src_y):
                label = str(src.get('label', 'Source'))
                mag = src.get(magnitude_key)
                if show_magnitudes and mag is not None:
                    label = f"{label}\n({mag})"

                fill = src.get('color', secondary)
                node = mpatches.FancyBboxPatch(
                    (sx, y - (sh / 2)),
                    sw,
                    sh,
                    boxstyle="round,pad=0.02,rounding_size=0.12",
                    linewidth=1.4,
                    facecolor=fill,
                    edgecolor='white',
                )
                ax.add_patch(node)
                ax.text(sx + (sw / 2), y, label, color='white', ha='center', va='center',
                        fontsize=8, fontweight='bold')

                if arrow_style == "radial":
                    conn = "arc3,rad=0.0"
                elif arrow_style == "orthogonal":
                    conn = "angle3,angleA=0,angleB=90"
                else:
                    conn = "arc3,rad=0.15"

                lw = 2.0
                if show_magnitudes and mag is not None:
                    try:
                        lw = max(1.4, min(4.2, 1.2 + float(mag)))
                    except (ValueError, TypeError):
                        lw = 2.0

                ax.annotate(
                    "",
                    xy=(hub_x - (hub_r * 0.94), hub_y),
                    xytext=(sx + sw, y),
                    arrowprops=dict(
                        arrowstyle="-|>",
                        lw=lw,
                        color=a_color,
                        connectionstyle=conn,
                    ),
                )

            # Optional right-side output nodes
            if out_nodes:
                out_y = np.linspace(6.3, 1.7, len(out_nodes))
                ox, ow, oh = 8.5, 2.7, 0.82
                for dst, y in zip(out_nodes, out_y):
                    label = str(dst.get('label', 'Output'))
                    fill = dst.get('color', accent)
                    node = mpatches.FancyBboxPatch(
                        (ox, y - (oh / 2)),
                        ow,
                        oh,
                        boxstyle="round,pad=0.02,rounding_size=0.12",
                        linewidth=1.4,
                        facecolor=fill,
                        edgecolor='white',
                    )
                    ax.add_patch(node)
                    ax.text(ox + (ow / 2), y, label, color='white', ha='center', va='center',
                            fontsize=8, fontweight='bold')

                    if arrow_style == "radial":
                        out_conn = "arc3,rad=0.0"
                    elif arrow_style == "orthogonal":
                        out_conn = "angle3,angleA=180,angleB=90"
                    else:
                        out_conn = "arc3,rad=-0.12"

                    ax.annotate(
                        "",
                        xy=(ox, y),
                        xytext=(hub_x + (hub_r * 0.94), hub_y),
                        arrowprops=dict(
                            arrowstyle="-|>",
                            lw=2.0,
                            color=a_color,
                            connectionstyle=out_conn,
                        ),
                    )

            ax.set_title(title, fontsize=13, fontweight='bold')
            return self._matplotlib_to_reportlab_image(fig, width, height)

        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
            if fig is not None:
                plt.close(fig)


            raise RuntimeError(


                f"Convergence Diagram Error: {e}"


            ) from e

    @_styled
    def create_sankey_diagram(self,
                              data: Union['pd.DataFrame', Dict[str, Any]],
                              source_column: str,
                              target_column: str,
                              value_column: str,
                              title: str = "Sankey Diagram",
                              width: float = 10.0,
                              height: float = 6.0,
                              node_gap: float = 0.6) -> Image:
        """
        Create a sankey / flow diagram from an edge list.

        Each row of *data* is one flow ``source -> target`` of magnitude
        ``value``. Nodes are laid out in left-to-right layers — a node's layer
        is the longest source->target path reaching it, so a chain A->B->C
        strides across three columns. Within a layer nodes stack vertically
        with a gap; a node's height is the larger of its total inflow and
        outflow, and each link is a band whose thickness *equals* its value
        (axis units are value units), so the flow structure is read directly
        off the geometry rather than a colour legend.

        This is the non-geographic data sankey; the geographic
        origin->destination flow *map* is ``create_flow_map`` (Folium).

        Args:
            data: DataFrame or dict with one row per flow.
            source_column: Column naming each flow's source node.
            target_column: Column naming each flow's target node.
            value_column: Column holding each flow's non-negative magnitude.
            title: Diagram title.
            width: Figure width in inches.
            height: Figure height in inches.
            node_gap: Vertical gap between stacked nodes, in value units.

        Returns:
            ReportLab Image object. Returns the missing-package placeholder
            when matplotlib or numpy is unavailable, as the other chart paths
            do; it never returns an empty-but-valid figure on failure.

        Raises:
            RuntimeError: If the diagram cannot be built (missing column,
                empty data, a non-finite/negative value, or a cycle — a sankey
                needs a DAG). The underlying cause is chained via ``__cause__``.
        """
        if not MATPLOTLIB_AVAILABLE:
            return self._create_placeholder_chart(width, height, missing="matplotlib")
        if np is None:
            return self._create_placeholder_chart(width, height, missing="numpy")

        fig = None
        try:
            df = pd.DataFrame(data) if isinstance(data, dict) else data.copy()
            for col in (source_column, target_column, value_column):
                if col not in df.columns:
                    raise ValueError(f"column {col!r} not in data")

            edges = []
            for s, t, v in zip(df[source_column], df[target_column],
                               df[value_column].to_numpy(dtype=float)):
                if not np.isfinite(v):
                    raise ValueError(f"flow {s!r}->{t!r} has a non-finite value")
                if v < 0:
                    raise ValueError(
                        f"flow {s!r}->{t!r} is negative; a sankey encodes "
                        f"non-negative magnitudes"
                    )
                edges.append((str(s), str(t), float(v)))
            if not edges:
                raise ValueError("sankey needs at least one flow")

            # Node order: first appearance, sources before targets.
            nodes = list(dict.fromkeys(
                [s for s, _, _ in edges] + [t for _, t, _ in edges]))

            # Longest-path layering (DAG). Relax layer[t] = max(layer[s] + 1);
            # if an edge still violates after len(nodes) passes, there's a cycle.
            layer = {n: 0 for n in nodes}
            for _ in range(len(nodes)):
                changed = False
                for s, t, _v in edges:
                    if layer[t] < layer[s] + 1:
                        layer[t] = layer[s] + 1
                        changed = True
                if not changed:
                    break
            else:
                for s, t, _v in edges:
                    if layer[t] < layer[s] + 1:
                        raise ValueError(
                            "sankey requires an acyclic flow graph; a cycle was found"
                        )

            # Node throughput (height) and per-layer membership.
            out_sum = {n: 0.0 for n in nodes}
            in_sum = {n: 0.0 for n in nodes}
            for s, t, v in edges:
                out_sum[s] += v
                in_sum[t] += v
            node_h = {n: max(out_sum[n], in_sum[n]) for n in nodes}
            # A node with throughput on only one side still shows; a stub keeps
            # a zero-throughput node visible rather than collapsing it to a line.
            busiest = max(node_h.values())
            stub = busiest * 0.02 if busiest > 0 else 1.0
            node_h = {n: (h if h > 0 else stub) for n, h in node_h.items()}

            layers: Dict[int, List[str]] = {}
            for n in nodes:
                layers.setdefault(layer[n], []).append(n)
            n_layers = max(layers) + 1

            # Top-align every layer at the tallest stack so columns line up.
            ymax = max(
                sum(node_h[n] for n in members) + node_gap * (len(members) - 1)
                for members in layers.values()
            )

            node_w = 0.3
            x_gap = (10.0 - node_w) / (n_layers - 1) if n_layers > 1 else 0.0
            node_x, node_bottom = {}, {}
            for lyr, members in layers.items():
                x = 0.5 + lyr * x_gap
                y = ymax
                for n in members:
                    node_x[n] = x
                    y -= node_h[n]
                    node_bottom[n] = y
                    y -= node_gap

            fig, ax = plt.subplots(figsize=(width, height), dpi=self.default_dpi)
            ax.axis('off')

            primary = self.default_colors.get('primary', '#1f3a5f')
            palette = self.color_palette

            # Nodes first (rectangles), so later links overlay their edges.
            for n in nodes:
                ax.add_patch(mpatches.Rectangle(
                    (node_x[n], node_bottom[n]), node_w, node_h[n],
                    facecolor=primary, edgecolor='white', linewidth=1.0))
                ax.text(node_x[n] + node_w / 2.0, node_bottom[n] + node_h[n] / 2.0,
                        n, color='white', ha='center', va='center',
                        fontsize=8, rotation=90)

            # Links: a band per flow, thickness == value on both ends. Out-slots
            # fill top-down on the source's right edge; in-slots on the target's
            # left edge. Vertex order is fixed (src_bottom, tgt_bottom, tgt_top,
            # src_top) so the source-side thickness is read as y[3] - y[0].
            out_off = {n: 0.0 for n in nodes}
            in_off = {n: 0.0 for n in nodes}
            for i, (s, t, v) in enumerate(edges):
                s_top = node_bottom[s] + node_h[s] - out_off[s]
                s_bot = s_top - v
                out_off[s] += v
                t_top = node_bottom[t] + node_h[t] - in_off[t]
                t_bot = t_top - v
                in_off[t] += v
                xs = node_x[s] + node_w   # source right edge
                xt = node_x[t]            # target left edge
                ax.add_patch(mpatches.Polygon(
                    [(xs, s_bot), (xt, t_bot), (xt, t_top), (xs, s_top)],
                    closed=True, facecolor=palette[i % len(palette)],
                    edgecolor='none', alpha=0.6))

            ax.set_xlim(0, 11)
            ax.set_ylim(-0.05 * ymax, ymax * 1.05)
            ax.set_title(title, fontsize=13, fontweight='bold')
            return self._matplotlib_to_reportlab_image(fig, width, height)

        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
            if fig is not None:
                plt.close(fig)
            raise RuntimeError(f"Sankey Diagram Error: {e}") from e

    @_styled
    def create_timeline_chart(self,
                              data: Union['pd.DataFrame', Dict[str, Any]],
                              time_column: str,
                              label_column: Optional[str] = None,
                              category_column: Optional[str] = None,
                              title: str = "Timeline",
                              width: float = 10.0,
                              height: float = 5.0) -> Image:
        """
        Create a timeline / temporal-event chart.

        Each row of *data* is one dated event. Events are parsed to datetimes,
        ordered chronologically, and plotted along a real time axis — one mark
        per event at its moment. Without *category_column* the marks alternate
        above and below a baseline (a classic event timeline) so labels do not
        collide; with it, each category gets its own horizontal lane. This is
        the ordinary temporal-event timeline (natural inputs: geo place-history
        ``LineageStep`` and ``geo/temporal/`` series), not the transit/"tube"
        style tracked separately in #2590.

        Args:
            data: DataFrame or dict with one row per event.
            time_column: Column of dates/timestamps (anything pandas parses).
            label_column: Optional column labelling each event mark.
            category_column: Optional column; each value becomes a lane.
            title: Chart title.
            width: Figure width in inches.
            height: Figure height in inches.

        Returns:
            ReportLab Image object. Returns the missing-package placeholder
            when matplotlib or numpy is unavailable, as the other chart paths
            do; it never returns an empty-but-valid figure on failure.

        Raises:
            RuntimeError: If the chart cannot be built (missing column, empty
                data, or unparseable times). The underlying cause is chained
                via ``__cause__``.
        """
        if not MATPLOTLIB_AVAILABLE:
            return self._create_placeholder_chart(width, height, missing="matplotlib")
        if np is None:
            return self._create_placeholder_chart(width, height, missing="numpy")

        fig = None
        try:
            df = pd.DataFrame(data) if isinstance(data, dict) else data.copy()
            if time_column not in df.columns:
                raise ValueError(f"column {time_column!r} not in data")
            times = pd.to_datetime(df[time_column], errors="raise")
            if len(times) == 0:
                raise ValueError("timeline needs at least one event")

            # Order events chronologically; carry labels/categories along.
            order = np.argsort(times.to_numpy())
            times = times.iloc[order].reset_index(drop=True)
            labels = (df[label_column].iloc[order].reset_index(drop=True).tolist()
                      if label_column is not None else None)
            cats = (df[category_column].iloc[order].reset_index(drop=True).tolist()
                    if category_column is not None else None)

            x = mdates.date2num(times.to_numpy())

            fig, ax = plt.subplots(figsize=(width, height), dpi=self.default_dpi)
            primary = self.default_colors.get('primary', '#1f3a5f')
            palette = self.color_palette

            if cats is not None:
                uniq = list(dict.fromkeys(cats))
                lane = {c: i for i, c in enumerate(uniq)}
                y = np.array([lane[c] for c in cats], dtype=float)
                colours = [palette[lane[c] % len(palette)] for c in cats]
                ax.hlines(range(len(uniq)), x.min(), x.max(),
                          color=primary, alpha=0.15, zorder=1)
                ax.scatter(x, y, c=colours, s=80, zorder=3, edgecolor='white')
                ax.set_yticks(range(len(uniq)))
                ax.set_yticklabels(uniq)
                ax.set_ylim(-0.5, len(uniq) - 0.5)
            else:
                # Alternating stem heights keep event labels from colliding.
                pattern = np.array([1, -1, 2, -2, 3, -3], dtype=float)
                levels = np.tile(pattern, int(np.ceil(len(x) / len(pattern))))[:len(x)]
                ax.axhline(0, color=primary, lw=1.0, zorder=1)
                ax.vlines(x, 0, levels, color=primary, alpha=0.4, zorder=2)
                ax.scatter(x, levels, c=primary, s=60, zorder=3, edgecolor='white')
                if labels is not None:
                    for xi, lv, lab in zip(x, levels, labels):
                        ax.text(xi, lv, f"  {lab}", va='center', ha='left', fontsize=8)
                ax.get_yaxis().set_visible(False)

            # Real date axis so ticks read as time, not plain floats.
            ax.xaxis.set_major_locator(mdates.AutoDateLocator())
            ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m-%d"))
            fig.autofmt_xdate()
            ax.set_title(title, fontsize=13, fontweight='bold')
            return self._matplotlib_to_reportlab_image(fig, width, height)

        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
            if fig is not None:
                plt.close(fig)
            raise RuntimeError(f"Timeline Chart Error: {e}") from e

    @_styled
    def create_dashboard(self, charts: List[Dict[str, Any]],
                        layout: str = "2x2", width: float = 12.0, height: float = 8.0) -> Image:
        """
        Create a dashboard with multiple charts.

        Every chart uses ``{'type': 'bar'|'line'|'pie'|'scatter', 'title': ...,
        'data': {'labels': [...], 'datasets': [{'label': 'Series',
        'data': [...]}]}}``. Each dataset has one numeric value per label;
        omitted series labels default to "Dataset N". Scatter labels supply
        x coordinates. Multiple pie datasets are concentric rings, ordered
        from outside to inside, with series/category entries in the legend.
        Unsupported types, non-positive layouts and grid overflow raise
        RuntimeError, with or without matplotlib. Invalid data raises
        RuntimeError only when matplotlib is installed; without it the
        placeholder is returned before the data is checked.

        Args:
            charts: List of chart configurations
            layout: Columns x rows (e.g., "2x2", "3x1"). As before, any
                value without a lowercase ``x`` (such as ``"4"``, ``"2X2"`` or
                ``(2, 2)``) gives a 2x2 grid.
            width: Total dashboard width in inches
            height: Total dashboard height in inches

        Returns:
            ReportLab Image object
        """
        fig = None
        try:
            # Parse layout: "<columns>x<rows>"; anything else is 2x2, as on develop.
            if 'x' in layout:
                cols, rows = map(int, layout.split('x'))
            else:
                cols, rows = 2, 2
            if cols < 1 or rows < 1:
                raise ValueError("Dashboard layout dimensions must be positive")
            if len(charts) > cols * rows:
                overflow = [chart.get('title', f'Chart {i + 1}')
                            for i, chart in enumerate(charts) if i >= cols * rows]
                raise ValueError(f"Dashboard overflow for layout {layout}: {overflow}")
            for i, chart in enumerate(charts):
                chart_type = chart.get('type', 'bar')
                if chart_type not in ('bar', 'line', 'pie', 'scatter'):
                    name = chart.get('title', f'Chart {i + 1}')
                    raise ValueError(f"Unknown chart type {chart_type!r} for {name!r}")

            if not MATPLOTLIB_AVAILABLE:
                return self._create_placeholder_chart(width, height, missing="matplotlib")

            # Create subplot grid with very conservative sizing to prevent ReportLab crashes
            fig, axes = plt.subplots(rows, cols, figsize=(width, height), dpi=self.default_dpi)

            # Handle single subplot case
            if rows == 1 and cols == 1:
                axes = [axes]
            elif rows == 1 or cols == 1:
                axes = axes.flatten()
            else:
                axes = axes.flatten()

            # Create each chart
            for i, chart_config in enumerate(charts):
                ax = axes[i]
                chart_type = chart_config.get('type', 'bar')
                chart_title = chart_config.get('title', f'Chart {i+1}')

                # Create chart based on type
                if chart_type == 'bar':
                    self._create_bar_subplot(ax, chart_config, chart_title)
                elif chart_type == 'line':
                    self._create_line_subplot(ax, chart_config, chart_title)
                elif chart_type == 'pie':
                    self._create_pie_subplot(ax, chart_config, chart_title)
                elif chart_type == 'scatter':
                    self._create_scatter_subplot(ax, chart_config, chart_title)

            # Hide empty subplots
            for i in range(len(charts), len(axes)):
                axes[i].set_visible(False)

            plt.tight_layout()

            # Convert to ReportLab Image
            return self._matplotlib_to_reportlab_image(fig, width, height)

        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
            if fig is not None:
                plt.close(fig)
            raise RuntimeError(f"Dashboard Error: {e}") from e

    @_styled
    def create_dataframe_summary_charts(self, df: 'pd.DataFrame',
                                     title: str = "", width: float = 8.0, height: float = 6.0) -> Image:
        """
        Create summary charts from a pandas DataFrame.

        Args:
            df: Pandas DataFrame
            title: Chart title
            width: Chart width in inches
            height: Chart height in inches

        Returns:
            ReportLab Image object
        """
        if not MATPLOTLIB_AVAILABLE or not PANDAS_AVAILABLE:
            return self._create_placeholder_chart(
                width, height,
                missing=_missing_modules(matplotlib=MATPLOTLIB_AVAILABLE, pandas=PANDAS_AVAILABLE),
            )

        fig = None
        try:
            # Get numeric columns
            numeric_cols = df.select_dtypes(include=[np.number]).columns

            if len(numeric_cols) == 0:
                raise ValueError("No numeric columns found for summary charts")

            # Create subplots
            fig, axes = plt.subplots(2, 2, figsize=(width, height), dpi=self.default_dpi)
            axes = axes.flatten()

            # Distribution plots
            for i, col in enumerate(numeric_cols[:4]):
                if i < len(axes):
                    ax = axes[i]
                    ax.hist(df[col].dropna(), bins=20, alpha=0.7, color=self.color_palette[i % len(self.color_palette)])
                    ax.set_title(f'{col} Distribution')
                    ax.set_xlabel(col)
                    ax.set_ylabel('Frequency')
                    ax.grid(True, alpha=0.3)

            # Hide empty subplots
            for i in range(len(numeric_cols[:4]), len(axes)):
                axes[i].set_visible(False)

            plt.suptitle(title or "DataFrame Summary Charts")
            plt.tight_layout()

            # Convert to ReportLab Image
            return self._matplotlib_to_reportlab_image(fig, width, height)

        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
            if fig is not None:
                plt.close(fig)


            raise RuntimeError(


                f"Summary Charts Error: {e}"


            ) from e

    def _dashboard_data(self, chart_config: Dict[str, Any], title: str = None):
        """Validate and normalize the shared labels/datasets schema without mutating it.

        ``title`` names the chart in error messages (the dashboard passes
        "Chart N" for an untitled chart).
        """
        data = chart_config.get('data', {})
        labels = data.get('labels', [])
        datasets = data.get('datasets', [])
        title = title or chart_config.get('title', 'Chart')
        if not len(labels) or not len(datasets):
            raise ValueError(f"{title!r} requires non-empty labels and datasets")
        normalized = []
        for i, dataset in enumerate(datasets):
            label = dataset.get('label') or f'Dataset {i + 1}'
            values = np.asarray(dataset.get('data', []), dtype=float)
            if values.ndim != 1 or len(values) != len(labels):
                raise ValueError(f"{title!r}, dataset {label!r}: one value per label required")
            if not np.isfinite(values).all():
                raise ValueError(f"{title!r}, dataset {label!r}: values must be finite")
            normalized.append({'label': str(label), 'data': values})
        return labels, normalized

    def _create_bar_subplot(self, ax, chart_config: Dict[str, Any], title: str):
        """Plot every dataset as a labelled, side-by-side bar series."""
        labels, datasets = self._dashboard_data(chart_config, title)
        positions = np.arange(len(labels))
        bar_width = 0.8 / len(datasets)
        for i, dataset in enumerate(datasets):
            offsets = positions + (i - (len(datasets) - 1) / 2) * bar_width
            ax.bar(offsets, dataset['data'], width=bar_width, label=dataset['label'],
                   color=self.color_palette[i % len(self.color_palette)])
        ax.set_xticks(positions, labels=labels)
        ax.set_title(title)
        ax.legend()
        ax.grid(True, alpha=0.3)

    def _create_line_subplot(self, ax, chart_config: Dict[str, Any], title: str):
        """Create a line chart in a subplot."""
        labels, datasets = self._dashboard_data(chart_config, title)
        for i, dataset in enumerate(datasets):
            color = self.color_palette[i % len(self.color_palette)]
            ax.plot(labels, dataset['data'], label=dataset['label'], color=color, marker='o')
        ax.set_title(title)
        ax.legend()
        ax.grid(True, alpha=0.3)

    def _create_pie_subplot(self, ax, chart_config: Dict[str, Any], title: str):
        """Plot each dataset as a pie or concentric ring with a series/category legend."""
        labels, datasets = self._dashboard_data(chart_config, title)
        handles, legend_labels = [], []
        ring_width = 0.8 / len(datasets)
        for i, dataset in enumerate(datasets):
            values = dataset['data']
            if (values < 0).any() or values.sum() <= 0:
                raise ValueError(f"{title!r}, dataset {dataset['label']!r}: "
                                 "pie values must be non-negative with a positive total")
            wedges, _, _ = ax.pie(
                values, autopct='%1.1f%%', colors=self.color_palette,
                radius=1 - i * ring_width,
                wedgeprops={'width': ring_width} if len(datasets) > 1 else None,
            )
            handles.extend(wedges)
            legend_labels.extend(f"{dataset['label']}: {label}" for label in labels)
        ax.legend(handles, legend_labels)
        ax.set_title(title)

    def _create_scatter_subplot(self, ax, chart_config: Dict[str, Any], title: str):
        """Create a scatter plot in a subplot."""
        labels, datasets = self._dashboard_data(chart_config, title)
        for i, dataset in enumerate(datasets):
            ax.scatter(labels, dataset['data'], label=dataset['label'], alpha=0.6,
                       color=self.color_palette[i % len(self.color_palette)])
        ax.set_title(title)
        ax.legend()
        ax.grid(True, alpha=0.3)

    # ── Honest facet grid (shared-order small multiples) ─────────────────────

    def _facet_normalize(self, panel: Dict[str, Any], index: int):
        """Validate one facet panel into ``(title, labels, datasets)``.

        Unlike ``_dashboard_data`` this keeps a ``None`` value as a gap (it is
        not an error and is never zero-filled — absence ≠ zero), and each
        dataset is returned as a ``{label -> value|None}`` map keyed by
        category so panels can be re-indexed onto a shared order.
        """
        title = panel.get('title', f'Panel {index + 1}')
        data = panel.get('data', {})
        labels = list(data.get('labels', []))
        datasets = data.get('datasets', [])
        if not labels or not datasets:
            raise ValueError(f"{title!r} requires non-empty labels and datasets")
        normalized = []
        for j, dataset in enumerate(datasets):
            label = str(dataset.get('label') or f'Dataset {j + 1}')
            values = list(dataset.get('data', []))
            if len(values) != len(labels):
                raise ValueError(
                    f"{title!r}, dataset {label!r}: one value per label required")
            value_map = {}
            for cat, raw in zip(labels, values):
                value_map[cat] = self._facet_value(raw)
            normalized.append({'label': label, 'values': value_map})
        return title, labels, normalized

    @staticmethod
    def _facet_value(raw):
        """Coerce one datum to ``float`` or ``None`` (gap). Non-finite is a gap."""
        if raw is None:
            return None
        try:
            val = float(raw)
        except (TypeError, ValueError):
            return None
        return None if (math.isnan(val) or math.isinf(val)) else val

    def _facet_order(self, panels, order_by, category_order):
        """Return the single category order shared by every panel.

        ``category_order`` (explicit) wins; otherwise ``order_by`` of
        ``"worst_first"`` / ``"best_first"`` sorts the union of categories by
        the aggregate of each category's first-dataset values across panels
        (ascending / descending); otherwise the union is kept in first-seen
        order. Every panel is drawn against this one order, so the same
        category sits in the same slot in all panels.
        """
        seen = []
        for _title, labels, _datasets in panels:
            for cat in labels:
                if cat not in seen:
                    seen.append(cat)

        if category_order is not None:
            ordered = [c for c in category_order if c in seen]
            # Categories present in the data but absent from an explicit order
            # are appended (first-seen) rather than silently dropped.
            ordered += [c for c in seen if c not in ordered]
            return ordered

        if order_by in ('worst_first', 'best_first'):
            totals = {}
            for _title, _labels, datasets in panels:
                if not datasets:
                    continue
                for cat, val in datasets[0]['values'].items():
                    if val is not None:
                        totals[cat] = totals.get(cat, 0.0) + val
            # Stable sort on (has-aggregate, value); categories with no finite
            # value anywhere keep first-seen order at the end.
            reverse = order_by == 'best_first'
            return sorted(
                seen,
                key=lambda c: (c not in totals, totals.get(c, 0.0) if not reverse
                               else -totals.get(c, 0.0)),
            )

        return seen

    def _draw_facet_panel(self, ax, title, datasets, order, orientation):
        """Draw one panel's datasets against the shared ``order``.

        Returns ``True`` if anything was plotted, ``False`` if the panel has no
        finite value for any category (it should be dropped, not blank-boxed).
        Missing / ``None`` categories are left as gaps, never zero bars.

        Deliberately matplotlib-only (no numpy): positions are a plain range and
        gaps are ``float('nan')`` — matplotlib skips a NaN bar, which is exactly
        the gap we want (absence ≠ zero).
        """
        positions = list(range(len(order)))
        n = len(datasets)
        drew = False
        for i, dataset in enumerate(datasets):
            values = [dataset['values'].get(cat) for cat in order]
            if all(v is None for v in values):
                continue
            plot_vals = [float('nan') if v is None else v for v in values]
            offsets = [p + (i - (n - 1) / 2) * (0.8 / n) for p in positions]
            color = self.color_palette[i % len(self.color_palette)]
            if orientation == 'horizontal':
                ax.barh(offsets, plot_vals, height=0.8 / n,
                        color=color, label=dataset['label'])
            else:
                ax.bar(offsets, plot_vals, width=0.8 / n,
                       color=color, label=dataset['label'])
            drew = True

        if not drew:
            return False

        if orientation == 'horizontal':
            ax.set_yticks(positions)
            ax.set_yticklabels(order)
            ax.invert_yaxis()   # first category (e.g. worst) reads at the top
        else:
            ax.set_xticks(positions)
            ax.set_xticklabels(order, rotation=45, ha='right')
        ax.set_title(title)
        if n > 1:
            ax.legend()
        ax.grid(True, alpha=0.3)
        return True

    @_styled
    def create_facet_grid(self, panels: List[Dict[str, Any]], *,
                          order_by: Optional[str] = None,
                          category_order: Optional[List[Any]] = None,
                          orientation: str = "vertical",
                          layout: Optional[str] = None,
                          width: float = 12.0, height: float = 4.0,
                          suptitle: Optional[str] = None,
                          render_spec: Optional[RenderSpec] = None,
                          output_path: Optional[str] = None):
        """Render small multiples that share ONE category order (honest facets).

        Unlike :meth:`create_dashboard` — a free composite where every panel
        keeps its own axis and order — a facet grid draws each panel against a
        single shared category order, so the same category sits in the same
        slot across all panels (the motivating case is a digest whose Inside
        and Fuel panels list the same stores in the same worst-first order). A
        panel with no finite value for any category is **dropped** (hidden),
        not drawn as a blank box, and a ``None`` datum is a gap, never a zero
        bar (absence ≠ zero).

        Each panel uses the dashboard schema ``{'title': ..., 'data':
        {'labels': [...], 'datasets': [{'label': ..., 'data': [...]}]}}``; the
        chart is always a bar (facets compare one axis, so a bar is the honest
        geom). Panels need not share the same categories — each is re-indexed
        onto the shared order and missing categories become gaps.

        Args:
            panels: Facet panel configs (dashboard schema; ``None`` data = gap).
            order_by: ``"worst_first"`` or ``"best_first"`` to derive the
                shared order from the aggregate of each category's first-dataset
                values across panels. Ignored when ``category_order`` is given.
            category_order: Explicit shared category order (wins over
                ``order_by``); categories present in the data but absent here
                are appended in first-seen order, and entries that appear in no
                panel are ignored (the order never invents an empty column).
            orientation: ``"vertical"`` (bars) or ``"horizontal"`` (bars with
                the first category at the top).
            layout: ``"<cols>x<rows>"``; defaults to ``1 x N`` (all panels in a
                row). Overflowing the grid raises ``RuntimeError``.
            width: Total figure width in inches (ignored when ``render_spec`` is
                given — the spec's per-panel figsize is scaled by the columns).
            height: Total figure height in inches (ignored when ``render_spec``
                is given).
            suptitle: Optional figure-level title.
            render_spec: Optional :class:`RenderSpec`. When given **together
                with** ``output_path`` the figure is saved through the spec's
                byte-aware path (degrade-DPI-once-then-drop) and the method
                returns the saved path, or ``None`` if nothing could be
                rendered / the result stayed over the byte cap.
            output_path: Destination path for the ``render_spec`` save path.

        Returns:
            When ``render_spec`` and ``output_path`` are both given: the saved
            path as ``str``, or ``None`` (nothing plottable, or over the byte
            cap after one degrade). Otherwise a ReportLab ``Image`` — a visible
            placeholder when matplotlib is missing or no panel is plottable.
        """
        save_mode = render_spec is not None and output_path is not None

        if not panels:
            raise RuntimeError("Facet Grid Error: no panels provided")

        if not MATPLOTLIB_AVAILABLE:
            if save_mode:
                return None
            return self._create_placeholder_chart(width, height, missing="matplotlib")

        if orientation not in ('vertical', 'horizontal'):
            raise RuntimeError(
                f"Facet Grid Error: unknown orientation {orientation!r}")

        fig = None
        try:
            normalized = [self._facet_normalize(panel, i)
                          for i, panel in enumerate(panels)]
            order = self._facet_order(normalized, order_by, category_order)
            if not order:
                raise ValueError("no categories to plot")

            n = len(normalized)
            if layout and 'x' in layout:
                cols, rows = map(int, layout.split('x'))
                if cols < 1 or rows < 1:
                    raise ValueError("Facet layout dimensions must be positive")
                if n > cols * rows:
                    raise ValueError(
                        f"Facet overflow for layout {layout}: {n} panels")
            else:
                cols, rows = n, 1

            if render_spec is not None:
                figsize = (render_spec.figsize[0] * cols,
                           render_spec.figsize[1] * rows)
                dpi = render_spec.dpi
            else:
                figsize = (width, height)
                dpi = self.default_dpi

            fig, axes = plt.subplots(rows, cols, figsize=figsize, dpi=dpi,
                                     squeeze=False)
            flat_axes = [ax for row in axes for ax in row]

            drawn = 0
            for ax, (title, _labels, datasets) in zip(flat_axes, normalized):
                if self._draw_facet_panel(ax, title, datasets, order, orientation):
                    drawn += 1
                else:
                    ax.set_visible(False)   # dropped: hidden, not blank-boxed
            for ax in flat_axes[n:]:
                ax.set_visible(False)       # unused grid cells

            if drawn == 0:
                plt.close(fig)
                if save_mode:
                    return None
                return self._create_placeholder_chart(
                    width, height, text="No facet panels had plottable data")

            if suptitle:
                fig.suptitle(suptitle, fontweight='bold')
            plt.tight_layout()

            if save_mode:
                saved = render_spec.save_figure(fig, output_path)
                plt.close(fig)
                return saved
            return self._matplotlib_to_reportlab_image(fig, *figsize)

        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
            if fig is not None:
                plt.close(fig)
            raise RuntimeError(f"Facet Grid Error: {e}") from e
