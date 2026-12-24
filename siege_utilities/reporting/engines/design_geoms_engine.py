"""Design-language geoms that Siege lacked entirely (sparkline, Cleveland dot
plot, stacked bar mode, first-class histogram, status panel, status strip).

These carry the StoreMinder chart design language into Siege's ``ChartGenerator``
as **additive, opt-in** methods — nothing here changes an existing chart or
signature. The shared thread across every geom is **absence is not zero**: a
``None``/``NaN`` observation is a *gap* (not instrumented, no data), never a
plotted zero. A sparkline breaks its line at a gap, a dot plot and a histogram
drop the gap from the data rather than counting it as 0, a stacked bar skips a
missing segment, and the status strip has a dedicated *unknown* cell colour that
is never the up/down colour.

Implements the geoms specced in ``storeminder-ai/storeminder#3777`` (part of
epic #3775). The ``chart_type="stacked"`` mode of ``create_bar_chart`` dispatches
to :meth:`DesignGeomsMixin._render_stacked_bar` here.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

if TYPE_CHECKING:
    from matplotlib.artist import Artist
    from matplotlib.figure import Figure

# Core plotting libraries. seaborn is optional and guarded separately so a
# missing seaborn never disables matplotlib (#2041).
try:
    import matplotlib.pyplot as plt
    MATPLOTLIB_AVAILABLE = True
except ImportError:
    MATPLOTLIB_AVAILABLE = False
    plt = None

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
    "OKABE_ITO",
    "STATUS_STRIP_LEGEND",
    "DesignGeomsMixin",
]

# Okabe-Ito qualitative palette — colour-blind-safe, used for stacked-bar
# composition so adjacent segments stay distinguishable (design language §5).
OKABE_ITO = [
    "#0072B2",  # blue
    "#E69F00",  # orange
    "#009E73",  # bluish green
    "#CC79A7",  # reddish purple
    "#56B4E9",  # sky blue
    "#D55E00",  # vermillion
    "#F0E442",  # yellow
    "#999999",  # grey
]

# Default legend for the availability/status strip: ``(code, label, colour)``.
# ``?`` (unknown) is its OWN pale colour — never red or green — so an
# un-instrumented slot never reads as a good or bad state (absence != zero).
STATUS_STRIP_LEGEND: Tuple[Tuple[str, str, str], ...] = (
    ("U", "up", "#38A169"),
    ("D", "down", "#E53E3E"),
    ("M", "maintenance", "#D69E2E"),
    ("?", "unknown", "#E2E8F0"),
)


def _mpl(text: Any) -> str:
    """Escape ``$`` so matplotlib renders it literally instead of as mathtext.

    An unescaped ``$...$`` pair is parsed as mathtext (italicises the span and
    drops the dollar signs), which mangles currency labels like ``$1,685.95``.
    """
    return str(text).replace("$", r"\$")


from .base_engine import _styled

class DesignGeomsMixin:
    """Sparkline, Cleveland dot plot, stacked bar, histogram, status panel/strip.

    All methods return a ReportLab :class:`~reportlab.platypus.Image` (or a
    dependency placeholder) exactly like the other chart mixins, and reuse the
    base engine's ``_matplotlib_to_reportlab_image`` / ``_create_placeholder_chart``
    helpers. They are mixed into ``ChartGenerator`` alongside the existing engines.
    """

    # ---- shared helpers --------------------------------------------------

    @staticmethod
    def _coerce_floats(values: Sequence[Any]) -> List[Optional[float]]:
        """Coerce a sequence to floats, mapping anything non-finite or
        non-numeric (``None``, ``NaN``, ``""``) to ``None`` — a GAP, never 0.

        Uses ``pandas.to_numeric(..., errors="coerce")`` so a non-numeric entry
        becomes ``NaN`` (then ``None``) without swallowing an exception."""
        coerced = pd.to_numeric(pd.Series(list(values), dtype="object"), errors="coerce")
        return [float(v) if (v is not None and np.isfinite(v)) else None
                for v in coerced.tolist()]

    def _series_from(self, data: Union["pd.DataFrame", Dict[str, Any]],
                     value_column: Optional[str]) -> Tuple[List[Optional[float]], str]:
        """Return ``(coerced values, resolved column name)`` for one numeric series.

        With no ``value_column`` the first numeric column is used (same rule as
        ``create_bar_chart``). ``None``/``NaN`` entries are preserved as gaps.
        """
        df = pd.DataFrame(data) if isinstance(data, dict) else data.copy()
        if value_column is None:
            numeric_cols = df.select_dtypes(include=[np.number]).columns
            if len(numeric_cols) == 0:
                raise ValueError("No numeric columns found in data")
            value_column = numeric_cols[0]
        return self._coerce_floats(df[value_column].tolist()), str(value_column)

    def _fmt(self, value: float, value_format: Optional[str]) -> str:
        """Format one value, defaulting to the bar engine's label rule."""
        if value_format is None:
            # BarChartMixin._default_value_format is present on ChartGenerator.
            value_format = self._default_value_format([value])
        return format(value, value_format)

    def _image_with_visible_artists(self, fig: Figure, width: float, height: float,
                                    *artists: Optional[Artist]) -> Image:
        """Extend the PNG bounds only for artists that would be clipped."""
        visible = [artist for artist in artists if artist is not None]
        if visible:
            from matplotlib.transforms import Bbox

            fig.draw_without_rendering()
            extent = Bbox.union([artist.get_window_extent() for artist in visible])
            extent = extent.transformed(fig.dpi_scale_trans.inverted())
            canvas = fig.bbox_inches
            if (extent.x0 < canvas.x0 or extent.x1 > canvas.x1
                    or extent.y0 < canvas.y0 or extent.y1 > canvas.y1):
                bounds = Bbox.union([canvas, extent.padded(0.05)])
                # Pad to the requested aspect ratio so ReportLab can keep both
                # display dimensions without stretching the PNG.
                scale = max(bounds.width / width, bounds.height / height)
                bounds = bounds.expanded(width * scale / bounds.width,
                                         height * scale / bounds.height)
                return self._matplotlib_to_reportlab_image(fig, width, height, bbox_inches=bounds)
        return self._matplotlib_to_reportlab_image(fig, width, height)

    # ---- sparkline -------------------------------------------------------

    @_styled
    def create_sparkline(self, data: Union["pd.DataFrame", Dict[str, Any]],
                         value_column: Optional[str] = None, title: str = "",
                         width: float = 4.0, height: float = 1.0,
                         value_format: Optional[str] = None,
                         show_last_label: bool = True) -> Image:
        """Create an axis-free micro-trend sparkline from one numeric series.

        No axes, ticks, or spines — just the trend line (primary colour) with an
        accent marker on the last real point and, by default, its value label.
        A ``None``/``NaN`` entry is a GAP: the line breaks there (absence is not
        a zero dip).

        Args:
            data: DataFrame or dictionary with data.
            value_column: Column to plot (first numeric column if omitted).
            title: Optional small title.
            width: Chart width in inches.
            height: Chart height in inches.
            value_format: Optional Python format spec for the last-point label
                (defaults to the bar engine's label rule).
            show_last_label: Label the last real point when ``True``.

        Returns:
            ReportLab Image object.

        Raises:
            RuntimeError: "Chart generation failed" for invalid data, chained
                from the underlying error.
        """
        if not MATPLOTLIB_AVAILABLE:
            return self._create_placeholder_chart(width, height, missing="matplotlib")
        if not PANDAS_AVAILABLE:
            return self._create_placeholder_chart(width, height, missing="pandas")

        fig = None
        try:
            values, _ = self._series_from(data, value_column)
            fig, ax = plt.subplots(figsize=(width, height), dpi=self.default_dpi)
            primary = self.default_colors['primary']
            accent = self.default_colors['accent']

            x = list(range(len(values)))
            ys = [v if v is not None else float("nan") for v in values]
            ax.plot(x, ys, linewidth=1.4, color=primary)

            value_label = None
            real = [(i, v) for i, v in enumerate(values) if v is not None]
            if real:
                li, lv = real[-1]
                ax.plot(li, lv, marker="o", markersize=3.0, color=accent)
                if show_last_label:
                    value_label = ax.text(li, lv, f" {_mpl(self._fmt(lv, value_format))}",
                                          va="center", ha="left", fontsize=7, color="#1a202c")

            ax.set_xticks([])
            ax.set_yticks([])
            for spine in ax.spines.values():
                spine.set_visible(False)
            ax.margins(x=0.02, y=0.15)
            title_artist = ax.set_title(_mpl(title), fontsize=9) if title else None

            return self._image_with_visible_artists(fig, width, height, value_label, title_artist)
        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
            raise RuntimeError("Chart generation failed") from e
        finally:
            if fig is not None:
                plt.close(fig)

    # ---- Cleveland dot plot ---------------------------------------------

    @_styled
    def create_dot_plot(self, data: Union["pd.DataFrame", Dict[str, Any]],
                        label_column: Optional[str] = None, value_column: Optional[str] = None,
                        title: str = "", width: float = 6.0, height: float = 4.0,
                        value_format: Optional[str] = None, sort: bool = True,
                        direct_labels: bool = True) -> Image:
        """Create a Cleveland dot plot: sorted categories, a leader line to a
        dot, and a direct value label (distinct from ``create_scatter_plot``,
        which plots two numeric axes).

        Lower data-ink than a bar chart for the same "which category is highest"
        read (Tufte). A ``None``/``NaN`` value is a GAP: that category is dropped
        rather than drawn as a zero-length row.

        Args:
            data: DataFrame or dictionary with data.
            label_column: Column of category labels (first non-value column if
                omitted).
            value_column: Column of magnitudes (first numeric column if omitted).
            title: Chart title.
            width: Chart width in inches.
            height: Chart height in inches.
            value_format: Optional Python format spec for labels.
            sort: Sort by descending value so the largest reads at the top
                after the y-axis is inverted.
            direct_labels: Place the value beside each dot.

        Returns:
            ReportLab Image object.

        Raises:
            RuntimeError: "Chart generation failed" for invalid data, chained
                from the underlying error.
        """
        if not MATPLOTLIB_AVAILABLE:
            return self._create_placeholder_chart(width, height, missing="matplotlib")
        if not PANDAS_AVAILABLE:
            return self._create_placeholder_chart(width, height, missing="pandas")

        fig = None
        try:
            df = pd.DataFrame(data) if isinstance(data, dict) else data.copy()
            values, value_column = self._series_from(df, value_column)
            if label_column is None:
                non_value = [c for c in df.columns if str(c) != value_column]
                labels = (df[non_value[0]].tolist() if non_value
                          else [str(i) for i in range(len(df))])
            else:
                labels = df[label_column].tolist()

            # Drop gaps: a None value is a category we cannot place, never a 0.
            pairs = [(str(lbl), val) for lbl, val in zip(labels, values) if val is not None]
            if not pairs:
                return self._create_placeholder_chart(
                    width, height, text="No data to plot")
            if sort:
                pairs.sort(key=lambda p: p[1], reverse=True)

            fig, ax = plt.subplots(figsize=(width, height), dpi=self.default_dpi)
            primary = self.default_colors['primary']
            cat_labels = [p[0] for p in pairs]
            vals = [p[1] for p in pairs]
            y = list(range(len(pairs)))
            base = min(vals + [0.0])
            for yi, v in zip(y, vals):
                ax.plot([base, v], [yi, yi], color="#CBD5E0", linewidth=1.0, zorder=1)
            ax.scatter(vals, y, color=primary, s=36, zorder=2)
            if direct_labels:
                for yi, v in zip(y, vals):
                    ax.text(v, yi, f" {_mpl(self._fmt(v, value_format))}",
                            va="center", ha="left", fontsize=7.5, color="#1a202c")
            ax.set_yticks(y)
            ax.set_yticklabels([_mpl(c) for c in cat_labels], fontsize=8)
            ax.invert_yaxis()
            ax.tick_params(axis="x", labelsize=8)
            ax.xaxis.grid(True, color="#E2E8F0", linewidth=0.7)
            ax.set_axisbelow(True)
            for spine in ("top", "right"):
                ax.spines[spine].set_visible(False)
            ax.margins(x=0.18)
            if title:
                ax.set_title(_mpl(title), fontsize=10)

            return self._matplotlib_to_reportlab_image(fig, width, height)
        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
            raise RuntimeError("Chart generation failed") from e
        finally:
            if fig is not None:
                plt.close(fig)

    # ---- histogram -------------------------------------------------------

    @_styled
    def create_histogram(self, data: Union["pd.DataFrame", Dict[str, Any]],
                        value_column: Optional[str] = None, title: str = "",
                        width: float = 6.0, height: float = 4.0,
                        bins: Optional[int] = None, percentiles: Sequence[int] = (50, 90),
                        value_format: Optional[str] = None) -> Image:
        """Create a first-class histogram of one raw numeric series, with
        optional percentile markers (p50/p90 by default).

        ``value_column`` holds *observations* (not label->value pairs). A
        ``None``/``NaN`` observation is a GAP: it is excluded from the
        distribution, never binned as a 0. The percentile markers are dashed
        vertical lines (p50 in ink, later percentiles in the accent colour).

        Args:
            data: DataFrame or dictionary with data.
            value_column: Column of observations (first numeric column if omitted).
            title: Chart title.
            width: Chart width in inches.
            height: Chart height in inches.
            bins: Number of bins (defaults to a sqrt-of-n rule, 5..20).
            percentiles: Percentile markers to draw (empty disables them).
            value_format: Optional Python format spec for marker labels.

        Returns:
            ReportLab Image object.

        Raises:
            RuntimeError: "Chart generation failed" for invalid data, chained
                from the underlying error.
        """
        if not MATPLOTLIB_AVAILABLE:
            return self._create_placeholder_chart(width, height, missing="matplotlib")

        fig = None
        try:
            raw, _ = self._series_from(data, value_column)
            observations = [v for v in raw if v is not None]
            if len(observations) < 2:
                return self._create_placeholder_chart(
                    width, height, text="Not enough observations")

            fig, ax = plt.subplots(figsize=(width, height), dpi=self.default_dpi)
            primary = self.default_colors['primary']
            accent = self.default_colors['accent']
            if bins is None:
                bins = min(20, max(5, round(len(observations) ** 0.5)))
            ax.hist(observations, bins=bins, color=primary,
                    edgecolor="white", linewidth=0.5)

            for p in percentiles or ():
                colour = "#1a202c" if p <= 50 else accent
                pos = float(np.percentile(observations, p, method="linear"))
                ax.axvline(pos, color=colour, linewidth=2.2, linestyle="--")
                ax.text(pos, ax.get_ylim()[1],
                        f" p{p} {_mpl(self._fmt(pos, value_format))}",
                        va="top", ha="left", fontsize=7, color=colour)

            ax.tick_params(labelsize=8)
            ax.yaxis.grid(True, color="#E2E8F0", linewidth=0.7)
            ax.set_axisbelow(True)
            for spine in ("top", "right"):
                ax.spines[spine].set_visible(False)
            if title:
                ax.set_title(_mpl(title), fontsize=10)

            return self._matplotlib_to_reportlab_image(fig, width, height)
        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
            raise RuntimeError("Chart generation failed") from e
        finally:
            if fig is not None:
                plt.close(fig)

    # ---- status panel ----------------------------------------------------

    @_styled
    def create_status_panel(self, title: str, message: str,
                           width: float = 6.0, height: float = 1.4) -> Image:
        """Create a captioned placeholder for a section with nothing to plot —
        not instrumented, not applicable, unavailable, or a real zero-event day.

        This is the explicit **absence is not zero** geom: it always renders, so
        a report's chart set stays stable and the *reason* there is no chart is
        visible rather than being silently shown as an empty or zero chart.

        Args:
            title: Bold heading (e.g. the section name).
            message: Caption explaining why there is nothing to plot.
            width: Chart width in inches.
            height: Chart height in inches.

        Returns:
            ReportLab Image object.
        """
        if not MATPLOTLIB_AVAILABLE:
            return self._create_placeholder_chart(
                width, height, text=f"{title}: {message}", missing="matplotlib")

        fig = None
        try:
            fig, ax = plt.subplots(figsize=(width, height), dpi=self.default_dpi)
            ax.axis("off")
            ax.text(0.5, 0.68, _mpl(title), ha="center", va="center",
                    fontsize=10, weight="bold")
            ax.text(0.5, 0.3, _mpl(message), ha="center", va="center",
                    fontsize=8.5, color="#4A5568", wrap=True)
            fig.patch.set_facecolor("#F7FAFC")
            return self._matplotlib_to_reportlab_image(fig, width, height)
        except (ValueError, TypeError, AttributeError, OSError) as e:
            raise RuntimeError("Chart generation failed") from e
        finally:
            if fig is not None:
                plt.close(fig)

    # ---- availability / status strip ------------------------------------

    @_styled
    def create_status_strip(self, rows: Sequence[Mapping[str, Any]],
                           ticks: Sequence[Tuple[int, str]] = (),
                           title: Optional[str] = None,
                           legend: Optional[Sequence[Tuple[str, str, str]]] = None,
                           width: float = 7.5, height: Optional[float] = None) -> Image:
        """Create a categorical state strip: one horizontal lane per entity, each
        cell a coloured state over time, with a legend.

        Each row is a mapping with ``name`` (lane label), ``slots`` (a string of
        one-character state codes, one per time slot), and optional ``note``
        (right-margin annotation). Rows are padded with the unknown code to the
        longest ``slots``. The default legend maps ``U``/``D``/``M``/``?`` to
        up/down/maintenance/unknown; ``?`` has its OWN pale colour and is never
        red or green, so an un-instrumented slot never reads as a state
        (absence is not zero). A custom ``legend`` must include ``?``.

        Args:
            rows: Sequence of ``{"name", "slots", "note"}`` mappings.
            ticks: ``(slot index, label)`` pairs for the x axis.
            title: Optional title.
            legend: ``(code, label, colour)`` triples; defaults to
                :data:`STATUS_STRIP_LEGEND`.
            width: Chart width in inches.
            height: Chart height in inches (auto-sized from row count if omitted).

        Returns:
            ReportLab Image object, or a placeholder when there are no rows.
        """
        kept = [r for r in (rows or []) if r]
        slot_values = [str(r.get("slots") or "") for r in kept]
        strip_width = max((len(slots) for slots in slot_values), default=0)
        if not strip_width:
            return self._create_placeholder_chart(
                width, height or 1.4, text="No rows to plot")
        if not MATPLOTLIB_AVAILABLE:
            return self._create_placeholder_chart(
                width, height or 1.4, missing="matplotlib")

        fig = None
        try:
            from matplotlib.colors import ListedColormap
            from matplotlib.patches import Patch

            palette = list(legend) if legend else list(STATUS_STRIP_LEGEND)
            codes = [c for c, _, _ in palette]
            if "?" not in codes:
                raise ValueError("status strip legend must include the '?' (unknown) code")
            colours = {c: col for c, _, col in palette}
            unknown = codes.index("?")
            grid = [[codes.index(c) if c in codes else unknown
                     for c in slots.ljust(strip_width, "?")]
                    for slots in slot_values]

            if height is None:
                height = 0.24 * len(kept) + 1.3
            fig, ax = plt.subplots(figsize=(width, height), dpi=self.default_dpi)
            ax.imshow(grid, aspect="auto", interpolation="nearest",
                      vmin=0, vmax=len(codes) - 1,
                      cmap=ListedColormap([colours[c] for c in codes]))
            ax.set_yticks(range(len(kept)))
            ax.set_yticklabels([_mpl(r.get("name") or "") for r in kept], fontsize=6.5)
            ax.set_xticks([i for i, _ in ticks])
            ax.set_xticklabels([_mpl(lab) for _, lab in ticks], fontsize=7)
            ax.set_xlim(-0.5, strip_width - 0.5)
            for i in range(len(kept) + 1):
                ax.axhline(i - 0.5, color="white", linewidth=0.8)

            if any((r.get("note") for r in kept)):
                ax2 = ax.twinx()
                ax2.set_ylim(ax.get_ylim())
                ax2.set_yticks(range(len(kept)))
                ax2.set_yticklabels([_mpl(r.get("note") or "") for r in kept], fontsize=6.5)
                for spine in ax2.spines.values():
                    spine.set_visible(False)
                ax2.tick_params(axis="y", length=0)
            for spine in ax.spines.values():
                spine.set_visible(False)
            ax.tick_params(axis="y", length=0)

            fig.subplots_adjust(bottom=0.3)
            ax.legend(handles=[Patch(color=col, label=_mpl(lab)) for _c, lab, col in palette],
                      loc="upper center", bbox_to_anchor=(0.5, -0.16),
                      ncol=len(palette), fontsize=7, frameon=False)
            if title:
                ax.set_title(_mpl(title), fontsize=10)

            return self._matplotlib_to_reportlab_image(fig, width, height)
        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
            raise RuntimeError("Chart generation failed") from e
        finally:
            if fig is not None:
                plt.close(fig)

    # ---- stacked bar (chart_type="stacked" on create_bar_chart) ----------

    def _render_stacked_bar(self, data: Union["pd.DataFrame", Dict[str, Any]],
                           x_column: Optional[str] = None, y_column: Optional[str] = None,
                           group_by: Optional[str] = None, title: str = "",
                           width: float = 6.0, height: float = 4.0,
                           show_legend: bool = True, legend_position: str = "best",
                           value_format: Optional[str] = None) -> Image:
        """Render a stacked bar chart (the ``chart_type="stacked"`` mode of
        ``create_bar_chart``).

        Segments stack per category, one colour per series (Okabe-Ito), with
        positive and negative values accumulated from separate zero baselines.
        The column net *total* is labelled above the positive stack (or below an
        all-negative stack). A missing (``None``/``NaN``) category/series value
        contributes nothing — a gap, not a zero segment — and a category with
        no data at all is not labelled.

        Requires ``group_by`` (the series dimension), mirroring the grouped-bar
        data model of ``create_bar_chart``.
        """
        from ..chart_types import ChartParameterError

        fig = None
        try:
            df = pd.DataFrame(data) if isinstance(data, dict) else data.copy()
            if group_by is None:
                raise ValueError(
                    "create_bar_chart(chart_type='stacked') requires group_by "
                    "to name the series column to stack")
            if group_by not in df.columns:
                raise ChartParameterError(
                    f"create_bar_chart: group_by column {group_by!r} not found "
                    f"in data; available columns: {[str(c) for c in df.columns]}"
                )

            if x_column == 'index':
                x_values = df.index.tolist()
            elif x_column:
                x_values = df[x_column].tolist()
            else:
                x_values = list(range(len(df)))

            if y_column:
                y_values = df[y_column].tolist()
            else:
                numeric_cols = df.select_dtypes(include=[np.number]).columns
                if len(numeric_cols) == 0:
                    raise ValueError("No numeric columns found in data for bar chart")
                y_values = df[numeric_cols[0]].tolist()

            observations = pd.DataFrame({
                'category': x_values, 'group': df[group_by].tolist(), 'value': y_values,
            })
            for name in ('category', 'group'):
                keys = observations[name].astype(object)
                observations[name] = keys.where(keys.notna(), np.nan)
            values = pd.to_numeric(observations['value'])
            observations['value'] = values.where(np.isfinite(values))
            grouped = observations.groupby(['category', 'group'], sort=False,
                                           dropna=False, observed=True)['value']
            grouped = grouped.sum(min_count=1).unstack('group').reindex(
                index=observations['category'].unique(), columns=observations['group'].unique())
            if grouped.empty:
                raise ValueError("No grouped values found in data for bar chart")

            fig, ax = plt.subplots(figsize=(width, height), dpi=self.default_dpi)
            fig.subplots_adjust(left=0.1, right=0.9, top=0.9, bottom=0.1)
            positions = np.arange(len(grouped))
            positive_bottom = np.zeros(len(grouped))
            negative_bottom = np.zeros(len(grouped))
            any_value = np.zeros(len(grouped), dtype=bool)
            for i, group in enumerate(grouped.columns):
                values = grouped[group].to_numpy(dtype=float)
                present = np.isfinite(values)       # NaN = gap, never a 0 segment
                heights = np.where(present, values, 0.0)
                bottoms = np.where(heights >= 0, positive_bottom, negative_bottom)
                ax.bar(positions, heights, width=0.6, bottom=bottoms,
                       color=OKABE_ITO[i % len(OKABE_ITO)], label=str(group))
                positive_bottom = positive_bottom + np.where(heights > 0, heights, 0.0)
                negative_bottom = negative_bottom + np.where(heights < 0, heights, 0.0)
                any_value = any_value | present

            label_values = positive_bottom + negative_bottom
            if value_format is None:
                value_format = self._default_value_format(
                    [b for b, ok in zip(label_values, any_value) if ok] or [0.0])
            for xi, total, positive, negative, ok in zip(
                    positions, label_values, positive_bottom, negative_bottom, any_value):
                if ok:
                    label_y = positive if positive > 0 else negative
                    va = "bottom" if positive > 0 else "top"
                    ax.text(xi, label_y, _mpl(format(total, value_format)),
                            ha="center", va=va, fontsize=7.5, color="#1a202c")

            ax.set_xticks(positions)
            ax.set_xticklabels([_mpl(c) for c in grouped.index],
                               rotation=45 if len(grouped) > 5 else 0,
                               ha='right' if len(grouped) > 5 else 'center')
            ax.set_xlabel(_mpl(x_column) if x_column and x_column != 'index' else 'Index')
            ax.set_ylabel(_mpl(y_column) if y_column else 'Value')
            ax.set_title(_mpl(title) if title else "Composition by category")
            ax.grid(True, axis="y", alpha=0.3)
            ax.set_axisbelow(True)

            external_legend = None
            if show_legend:
                handles, labels = ax.get_legend_handles_labels()
                labels = [_mpl(label) for label in labels]
                if legend_position == "outside":
                    fig.subplots_adjust(right=0.68)
                    external_legend = fig.legend(
                        handles, labels, bbox_to_anchor=(0.72, 0.5),
                        loc='center left', frameon=False)
                elif legend_position == "bottom":
                    fig.subplots_adjust(bottom=0.25)
                    external_legend = fig.legend(
                        handles, labels, bbox_to_anchor=(0.5, 0.02),
                        loc='lower center', ncol=min(3, len(labels)), frameon=False)
                else:
                    ax.legend(handles, labels, loc='best')

            return self._image_with_visible_artists(fig, width, height, external_legend)
        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
            raise RuntimeError("Chart generation failed") from e
        finally:
            if fig is not None:
                plt.close(fig)
