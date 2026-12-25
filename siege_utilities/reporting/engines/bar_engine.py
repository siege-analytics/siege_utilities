"""
Bar, line, pie, and proportional text bar chart mixins.
"""

from __future__ import annotations

import logging
import numbers
from math import ceil, floor, isfinite, log10
from typing import Dict, List, Any, Union

from .._markup import _escape_paragraph
from ..chart_types import ChartParameterError

# Core plotting libraries. seaborn is optional and guarded separately so a
# missing seaborn never disables matplotlib (#2041).
try:
    import matplotlib.pyplot as plt
    MATPLOTLIB_AVAILABLE = True
except ImportError:
    MATPLOTLIB_AVAILABLE = False
    plt = None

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


def _label_float(value):
    """Coerce a value to float for label-decimal minimisation (#2038).

    A ``numpy.float32`` carries ~7 significant digits; widening it with plain
    ``float()`` surfaces its rounding error (``float(np.float32(12.4))`` is
    ``12.399999618530273``), which the decimal-minimisation would then "show"
    with a spurious extra digit (``12.40`` where float64 gives ``12.4``).
    Round through its shortest round-tripping decimal so the label reflects the
    intended value. float64 and plain floats are used as-is.
    """
    if np is not None and isinstance(value, np.float32):
        return float(str(value))
    return float(value)


def _legend_value_text(value):
    """Pie-legend text for a value, keeping large whole numbers out of
    scientific notation (#2024 item 2).

    ``f"{v:,}"`` renders a whole-number float too large for fixed point in
    exponent form (``f"{float(2**63):,}"`` is ``'9.223...e+18'``). Show grouped
    digits instead, so a large integer value is not printed in scientific
    notation. Floats with a fractional part (e.g. ``88.0`` -> ``"88.0"``) and
    ints are left unchanged.
    """
    text = f"{value:,}"
    if isinstance(value, numbers.Real):
        as_float = float(value)
        if isfinite(as_float) and as_float.is_integer() and "e" in text.lower():
            return f"{as_float:,.0f}"
    return text


# ── Presentation-standard helpers (#2044 items 2–5; additive, opt-in) ─────────
# Auto-mode thresholds. At or below these counts the generic behaviour is
# unchanged: every value label is drawn and every category tick is labelled.
# Above them the 'auto'/default paths de-clutter — value labels defer to the
# axis and category tick labels are thinned to roughly this many — which is
# the requested presentation default, not a hard requirement on any caller.
_VALUE_LABEL_AUTO_MAX = 15
_DEFAULT_MAX_XTICKS = 15


def _resolve_tick_formatter(fmt):
    """Build a matplotlib tick ``Formatter`` from a caller ``fmt``, or ``None``.

    ``fmt`` may be a callable ``value -> str``, a Python format-spec string
    (e.g. ``',.0f'`` or ``'.1%'``, applied as ``format(value, fmt)``), or
    ``None`` (no explicit formatter — the caller may still apply a default).
    A non-finite tick renders empty so a padded axis never shows ``nan``.
    """
    if fmt is None:
        return None
    from matplotlib.ticker import FuncFormatter
    if callable(fmt):
        return FuncFormatter(lambda value, _pos: "" if not isfinite(value) else str(fmt(value)))
    if isinstance(fmt, str):
        return FuncFormatter(lambda value, _pos: "" if not isfinite(value) else format(value, fmt))
    raise ChartParameterError(
        "chart tick format must be a callable or a Python format-spec string"
    )


def _default_big_number_formatter(values):
    """Thousands-separator tick ``Formatter`` when ``values`` are large, else
    ``None``.

    Returns a formatter only when the largest finite magnitude is at least
    1000, so small-number axes keep matplotlib's default ticks (behaviour
    unchanged for them). Whole ticks group without decimals (``38,000``);
    fractional ticks keep two (``1,234.50``). Never exponent notation.
    """
    finite = [abs(float(value)) for value in values
              if isinstance(value, numbers.Real) and not isinstance(value, bool)
              and isfinite(value)]
    if not finite or max(finite) < 1000:
        return None
    from matplotlib.ticker import FuncFormatter

    def _format(value, _pos):
        if not isfinite(value):
            return ""
        if float(value).is_integer():
            return f"{value:,.0f}"
        return f"{value:,.2f}"
    return FuncFormatter(_format)


def _should_draw_value_labels(value_labels, n_labels):
    """Decide whether per-datum value labels are drawn.

    ``True`` always draws, ``False`` never, ``'auto'`` draws only when there
    are at most ``_VALUE_LABEL_AUTO_MAX`` labels (above that they overlap, so
    the axis carries the reading instead). ``'auto'`` is the default and keeps
    the generic behaviour for the small charts that already read cleanly.
    """
    if value_labels is True:
        return True
    if value_labels is False:
        return False
    if value_labels == "auto":
        return n_labels <= _VALUE_LABEL_AUTO_MAX
    raise ChartParameterError(
        "value_labels must be True, False, or 'auto'"
    )


def _thin_tick_labels(labels, max_ticks):
    """Return ``labels`` with all but every ``step``-th blanked when there are
    more than ``max_ticks`` of them.

    Tick positions and the axis extent are untouched; only roughly
    ``max_ticks`` labels remain, evenly spaced and including the first, so a
    dense categorical axis stays readable. At or below the cap the labels are
    returned unchanged.
    """
    n = len(labels)
    if not max_ticks or n <= max_ticks:
        return list(labels)
    step = ceil(n / max_ticks)
    return [label if (index % step == 0) else "" for index, label in enumerate(labels)]


def _apply_value_axis_format(axis, fmt_param, values):
    """Format a numeric (value) axis: an explicit ``fmt_param`` wins, else a
    thousands-separator default is applied when ``values`` are large."""
    formatter = _resolve_tick_formatter(fmt_param)
    if formatter is None:
        formatter = _default_big_number_formatter(values)
    if formatter is not None:
        axis.set_major_formatter(formatter)


def _apply_explicit_axis_format(axis, fmt_param):
    """Format an axis only when the caller gave an explicit ``fmt_param`` (no
    default — used for the categorical axis, whose ticks are not numeric)."""
    formatter = _resolve_tick_formatter(fmt_param)
    if formatter is not None:
        axis.set_major_formatter(formatter)


def _thin_category_axis(axis, max_xticks):
    """Thin a categorical axis's tick labels in place to roughly ``max_xticks``.

    ``None`` uses ``_DEFAULT_MAX_XTICKS``. A no-op when the axis has no text
    labels yet (a numeric axis matplotlib formats only at draw time) or when
    there are already few enough labels, so the generic behaviour is unchanged
    below the cap.
    """
    cap = max_xticks if max_xticks is not None else _DEFAULT_MAX_XTICKS
    labels = [tick.get_text() for tick in axis.get_ticklabels()]
    if not any(labels):
        return
    thinned = _thin_tick_labels(labels, cap)
    if thinned == labels:
        return
    axis.set_ticks(axis.get_ticklocs(), labels=thinned)


__all__ = [
    "BarChartMixin",
]


from .base_engine import _styled

class BarChartMixin:
    """Bar chart, line chart, pie chart, and proportional text bar chart methods."""

    @_styled
    def create_bar_chart(self, data: Union[pd.DataFrame, Dict[str, Any]],
                        x_column: str = None, y_column: str = None,
                        title: str = "", width: float = 6.0, height: float = 4.0,
                        chart_type: str = "bar", group_by: str = None,
                        show_legend: bool = True, legend_position: str = "best",
                        value_format: str = None,
                        direct_labels: bool = False,
                        gap_policy: str = "keep",
                        categorical_palette: List[str] = None,
                        deltas: List[Any] = None,
                        per_datum_colors: List[Any] = None,
                        glyphs: Any = None,
                        sort: str = None,
                        up_color: str = None,
                        down_color: str = None,
                        neutral_color: str = None,
                        x_label: str = None,
                        y_label: str = None,
                        x_tick_format: Any = None,
                        y_tick_format: Any = None,
                        value_labels: Any = "auto",
                        max_xticks: int = None) -> Image:
        """
        Create a bar chart from data.

        Args:
            data: DataFrame or dictionary with data
            x_column: Column name for X-axis (or 'index' for DataFrame index)
            y_column: Column name for Y-axis
            title: Chart title
            width: Chart width in inches
            height: Chart height in inches
            chart_type: Type of chart ('bar', 'horizontal', 'stacked'). The
                'stacked' mode stacks one segment per ``group_by`` series
                (Okabe-Ito colours) with the column total labelled; a missing
                series value is a gap, never a zero segment.
            group_by: Column for side-by-side series: one bar per category
                and group value, in first-seen order, with a legend entry per
                group. Repeated category/group pairs are summed; missing
                pairs are not plotted. Works with ``x_column='index'`` and
                with ``x_column`` omitted (one category per row).
            value_format: Optional Python format specifier (e.g. ',.2f' or
                '.1%'). By default labels are fixed-point with thousands
                separators, never exponent notation: whole numbers when every
                value is whole, otherwise the fewest decimals that show every
                value, up to 2 (or up to two significant digits of the smallest
                non-zero value when it is below 0.1). Values are compared to
                their rounding with a relative tolerance of one billionth, so
                cents on values from about 10,000,000 upward may be dropped and
                values below 1e-9 show as 0.

        Opt-in design-language options (additive; defaults keep the generic
        behaviour unchanged):
            direct_labels: When True, suppress the legend so the bars rely on
                their in-place value labels alone (direct labels over a legend).
                Default False keeps the existing legend behaviour.
            gap_policy: ``"keep"`` (default) plots values as given. ``"nan"``
                treats a ``None`` value as a gap (absence ≠ zero): it becomes
                NaN, so no bar is drawn and no label is placed for it — it is
                never zero-filled.
            categorical_palette: An explicit ordered list of hex colours to use
                for this chart in place of the built-in palette (e.g. an
                Okabe–Ito list). The first entry colours a single-series chart;
                grouped series cycle through the list. ``None`` uses the
                generator's palette.
            deltas: For ``chart_type='horizontal'`` only — a per-bar signed
                change aligned to the bars. Each bar is coloured by the SIGN of
                its own delta (up/down/neutral), the bar length still comes from
                the plotted value. A ``None`` delta is neutral.
            per_datum_colors: For ``chart_type='horizontal'`` only — an explicit
                per-bar colour list, taking precedence over ``deltas`` colouring.
            glyphs: A ``(up, down)`` pair of strings (e.g. ``("▲", "▼")``)
                prefixed to each diverging bar's label by the sign of its delta,
                so the up/down encoding is not colour-only. Requires ``deltas``.
            sort: ``"worst_first"`` reorders a diverging horizontal chart so the
                bar with the smallest delta (or value) is first and inverts the
                y-axis so it reads at the top. ``None`` keeps input order.
            up_color / down_color / neutral_color: Override the diverging
                colours. Unset channels fall back to the branding config
                (``chart_up`` / ``chart_down`` / ``chart_neutral``) and then to
                built-in defaults.

        Presentation-standard options (#2044; additive, back-compatible —
        omitting them keeps every existing caller working unchanged):
            x_label / y_label: Explicit axis titles for the visual x- and
                y-axis. ``None`` keeps the column-name default (the value
                column on the value axis, the category column on the other).
            x_tick_format / y_tick_format: A callable ``value -> str`` or a
                Python format-spec string (e.g. ``',.0f'``, ``'.1%'``) applied
                to that axis's tick labels. ``None`` leaves the category axis
                alone and, on the value axis, applies a thousands-separator
                default only when the values are large (max magnitude ≥ 1000),
                so ``38000`` reads ``38,000``; small-number axes are untouched.
            value_labels: ``True`` always draws per-bar value labels, ``False``
                never, ``'auto'`` (default) draws them only up to 15 bars and
                otherwise defers to the axis so dense charts don't collide.
            max_xticks: Cap on labelled category ticks; above it, labels are
                thinned to roughly this many (every Nth), tick marks kept.
                ``None`` uses a sane default (15); fewer categories are
                unchanged.

        Returns:
            ReportLab Image object

        Raises:
            RuntimeError: "Chart generation failed" for invalid data, chained
                from the underlying error. When ``group_by`` is not a column
                of ``data`` the cause is a ``ChartParameterError`` naming the
                argument, the missing column and the available columns. Invalid
                design-language options (e.g. ``deltas`` without
                ``chart_type='horizontal'``) are also chained
                ``ChartParameterError``s.
        """
        if not MATPLOTLIB_AVAILABLE:
            return self._create_placeholder_chart(width, height, missing="matplotlib")
        if not PANDAS_AVAILABLE:
            return self._create_placeholder_chart(width, height, missing="pandas")

        # Stacked composition mode is implemented in DesignGeomsMixin so the
        # existing bar/horizontal paths below are untouched (additive, #3777).
        if chart_type == "stacked":
            return self._render_stacked_bar(
                data, x_column=x_column, y_column=y_column, group_by=group_by,
                title=title, width=width, height=height,
                show_legend=show_legend, legend_position=legend_position,
                value_format=value_format)

        fig = None
        try:
            # Convert data to DataFrame if needed
            if isinstance(data, dict):
                df = pd.DataFrame(data)
            else:
                df = data.copy()

            if group_by is not None and group_by not in df.columns:
                raise ChartParameterError(
                    f"create_bar_chart: group_by column {group_by!r} not found "
                    f"in data; available columns: {[str(c) for c in df.columns]}"
                )

            # Handle different data formats
            if x_column == 'index':
                x_values = df.index.tolist()
            elif x_column:
                x_values = df[x_column].tolist()
            else:
                x_values = range(len(df))

            if y_column:
                y_values = df[y_column].tolist()
            else:
                # Use first numeric column
                numeric_cols = df.select_dtypes(include=[np.number]).columns
                if len(numeric_cols) > 0:
                    y_column = numeric_cols[0]
                    y_values = df[y_column].tolist()
                else:
                    raise ValueError("No numeric columns found in data for bar chart")

            # ── StoreMinder design-language options (additive, opt-in; #3776) ──
            palette, primary_color = self._resolve_categorical_palette(categorical_palette)
            y_values = self._apply_gap_policy(y_values, gap_policy)

            diverging = deltas is not None or per_datum_colors is not None
            if diverging and chart_type != 'horizontal':
                raise ChartParameterError(
                    "create_bar_chart: deltas/per_datum_colors require "
                    "chart_type='horizontal'"
                )
            if diverging and group_by is not None:
                raise ChartParameterError(
                    "create_bar_chart: deltas/per_datum_colors are not supported "
                    "with group_by"
                )
            # Per-bar label prefixes (diverging glyphs); aligned to bars once drawn.
            label_prefixes = None

            # Create figure with very conservative sizing to prevent ReportLab crashes
            fig, ax = plt.subplots(figsize=(width, height), dpi=self.default_dpi)
            fig.subplots_adjust(left=0.1, right=0.9, top=0.9, bottom=0.1)

            # Keep categories in input order and give each group its own slot.
            bars = []
            n_categories = len(x_values)
            if group_by is not None:
                grouped = pd.DataFrame({
                    'category': x_values, 'group': df[group_by].tolist(),
                    'value': y_values,
                }).groupby(['category', 'group'], sort=False, dropna=False,
                           observed=True)['value'].sum(min_count=1).unstack('group')
                grouped = grouped.reindex(index=pd.Index(x_values).unique(),
                                          columns=pd.unique(df[group_by]))
                if grouped.empty:
                    raise ValueError("No grouped values found in data for bar chart")
                n_categories = len(grouped)
                positions = np.arange(len(grouped))
                bar_width = 0.8 / len(grouped.columns)
                for i, group in enumerate(grouped.columns):
                    values = grouped[group]
                    present = values.notna().to_numpy()
                    offsets = positions + (i - (len(grouped.columns) - 1) / 2) * bar_width
                    options = {'label': str(group),
                               'color': palette[i % len(palette)]}
                    if chart_type == 'horizontal':
                        bars.extend(ax.barh(offsets[present], values[present],
                                            height=bar_width, **options))
                    else:
                        bars.extend(ax.bar(offsets[present], values[present],
                                           width=bar_width, **options))
                if chart_type == 'horizontal':
                    ax.set_yticks(positions, labels=grouped.index)
                else:
                    ax.set_xticks(positions, labels=grouped.index)
            elif chart_type == 'horizontal':
                if diverging:
                    x_values, y_values, bar_deltas = self._apply_worst_first(
                        x_values, y_values, deltas, sort)
                    colors = self._per_datum_bar_colors(
                        y_values, bar_deltas, per_datum_colors,
                        up_color, down_color, neutral_color)
                    bars = ax.barh(x_values, y_values, color=colors)
                    if sort == 'worst_first':
                        ax.invert_yaxis()
                    label_prefixes = self._diverging_label_prefixes(bar_deltas, glyphs)
                else:
                    bars = ax.barh(x_values, y_values, color=primary_color)
            else:
                bars = ax.bar(x_values, y_values, color=primary_color)

            # Axis titles: x_label/y_label name the VISUAL axes and win when
            # given; otherwise keep the column-name default (#2044 item 2).
            if chart_type == "horizontal":
                ax.set_xlabel(x_label if x_label is not None else y_column)
                ax.set_ylabel(y_label if y_label is not None
                              else (x_column if x_column != 'index' else 'Index'))
            else:
                ax.set_xlabel(x_label if x_label is not None
                              else (x_column if x_column != 'index' else 'Index'))
                ax.set_ylabel(y_label if y_label is not None else y_column)

            # Customize chart
            ax.set_title(title or f"{y_column} by {x_column if x_column != 'index' else 'Index'}")
            ax.grid(True, alpha=0.3)

            # Add value labels on bars. value_labels gates whether they are
            # drawn at all: 'auto' (default) defers to the axis once a chart
            # has too many bars to label legibly (#2044 item 4).
            bar_values = [bar.get_width() if chart_type == 'horizontal'
                          else bar.get_height() for bar in bars]
            if value_format is None:
                value_format = self._default_value_format(bar_values)
            n_drawable = sum(1 for value in bar_values if isfinite(value))
            if _should_draw_value_labels(value_labels, n_drawable):
                for index, (bar, value) in enumerate(zip(bars, bar_values)):
                    # A gap (NaN, from gap_policy="nan") is not labelled —
                    # absence is not a zero and has no value to annotate.
                    if not isfinite(value):
                        continue
                    prefix = label_prefixes[index] if label_prefixes else ""
                    label = f"{prefix}{format(value, value_format)}"
                    if chart_type == 'horizontal':
                        ax.text(bar.get_x() + bar.get_width(),
                                bar.get_y() + bar.get_height() / 2,
                                label,
                                ha='left' if value >= 0 else 'right', va='center')
                    else:
                        ax.text(bar.get_x() + bar.get_width() / 2,
                                bar.get_y() + bar.get_height(),
                                label, ha='center',
                                va='bottom' if value >= 0 else 'top')

            # ── Presentation standards (#2044 items 3 & 5): format the numeric
            # (value) axis ticks (thousands-separator default for large values,
            # or an explicit format), honour an explicit format on the category
            # axis, thin a crowded category axis, and rotate the (possibly
            # thinned) vertical-chart category labels. Thinning precedes
            # rotation so the kept labels stay rotated. ──
            if chart_type == 'horizontal':
                _apply_value_axis_format(ax.xaxis, x_tick_format, bar_values)
                _apply_explicit_axis_format(ax.yaxis, y_tick_format)
                _thin_category_axis(ax.yaxis, max_xticks)
            else:
                _apply_value_axis_format(ax.yaxis, y_tick_format, bar_values)
                _apply_explicit_axis_format(ax.xaxis, x_tick_format)
                _thin_category_axis(ax.xaxis, max_xticks)
                # Count categories, not rows: grouped data has one row per series.
                if n_categories > 5:
                    plt.setp(ax.get_xticklabels(), rotation=45, ha='right')

            # Add legend with better positioning. Only grouped bars carry
            # labels. Draw the legend only when there are actually labeled
            # artists: a single (unlabeled) series must not produce an empty
            # legend box (#2044 item 6). The outer condition is a cheap
            # pre-filter -- `len(y_values)` counts data points, not series, so
            # it can be true for a single series -- and `if labels` is the real
            # guard against an empty legend / matplotlib's "No artists with
            # labels" warning.
            if (show_legend and not direct_labels
                    and (group_by is not None or len(y_values) > 1)):
                handles, labels = ax.get_legend_handles_labels()
                if labels:
                    if legend_position == "outside":
                        ax.legend(handles, labels, bbox_to_anchor=(1.05, 1), loc='upper left')
                    elif legend_position == "bottom":
                        ax.legend(handles, labels, bbox_to_anchor=(0.5, -0.15), loc='upper center', ncol=min(3, len(y_values) if len(y_values) > 1 else 1))
                    else:  # "best" or default
                        ax.legend(handles, labels, loc='best')

            # Convert to ReportLab Image
            return self._matplotlib_to_reportlab_image(fig, width, height)

        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
            if fig is not None:
                plt.close(fig)
            raise RuntimeError("Chart generation failed") from e

    # Default value labels: decimals allowed beyond whole numbers, and the
    # most decimals the rule can produce (the tolerance below means every
    # value already matches its nine-decimal rounding).
    _LABEL_MAX_DECIMALS = 2
    _LABEL_DECIMALS_LIMIT = 9

    @classmethod
    def _default_value_format(cls, values: List[float]) -> str:
        """Fixed-point label format with thousands separators for ``values``.

        Uses the fewest decimals (0 for whole numbers) that show every finite
        value, up to ``_LABEL_MAX_DECIMALS``, or up to two significant digits
        of the smallest non-zero value when it is below 0.1. A value counts
        as shown when it is within a relative tolerance of one billionth of
        its rounding, so cents on values from about 10,000,000 upward may be
        dropped and values below 1e-9 show as 0. Never switches to exponent
        notation, whatever the magnitude.
        """
        finite = [_label_float(value) for value in values if isfinite(value)]
        nonzero = [abs(value) for value in finite if value != 0]
        cap = cls._LABEL_MAX_DECIMALS
        if nonzero:
            cap = max(cap, 1 - floor(log10(min(nonzero))))
        cap = min(cap, cls._LABEL_DECIMALS_LIMIT)
        for decimals in range(cap + 1):
            if all(abs(value - round(value, decimals)) <= 1e-9 * max(1.0, abs(value))
                   for value in finite):
                return f',.{decimals}f'
        return f',.{cap}f'

    # ── StoreMinder design-language helpers (additive, opt-in; #3776) ─────────
    # Default diverging channel colours (brand-neutral, colour-blind-safe pair):
    # a green up, a red down, and a grey neutral/unknown.
    _DIVERGING_UP = "#2F855A"
    _DIVERGING_DOWN = "#C53030"
    _DIVERGING_NEUTRAL = "#999999"

    def _resolve_categorical_palette(self, categorical_palette):
        """Return ``(palette, primary_color)`` for this chart.

        ``categorical_palette`` is an explicit ordered list of hex colours that
        replaces the generator's palette for this call (its first entry colours
        a single-series chart). ``None`` keeps the generator's palette.
        """
        if categorical_palette is None:
            return self.color_palette, self.default_colors['primary']
        if not isinstance(categorical_palette, (list, tuple)) or len(categorical_palette) == 0:
            raise ChartParameterError(
                "create_bar_chart: categorical_palette must be a non-empty list of colours"
            )
        if not all(isinstance(colour, str) for colour in categorical_palette):
            raise ChartParameterError(
                "create_bar_chart: categorical_palette entries must be colour strings"
            )
        palette = list(categorical_palette)
        return palette, palette[0]

    @staticmethod
    def _apply_gap_policy(y_values, gap_policy):
        """Apply ``gap_policy`` to a value list.

        ``"keep"`` returns the values unchanged. ``"nan"`` turns each ``None``
        into NaN so it is drawn as a gap, never zero-filled (absence ≠ zero).
        """
        if gap_policy == "keep":
            return y_values
        if gap_policy == "nan":
            return [float('nan') if value is None else value for value in y_values]
        raise ChartParameterError(
            f"create_bar_chart: unknown gap_policy {gap_policy!r}; expected 'keep' or 'nan'"
        )

    def _diverging_channel_colors(self, up_color, down_color, neutral_color):
        """Resolve up/down/neutral colours: explicit arg → branding config
        (``chart_up`` / ``chart_down`` / ``chart_neutral``) → built-in default."""
        brand = self.branding_config if isinstance(self.branding_config, dict) else {}
        up = up_color or brand.get('chart_up') or self._DIVERGING_UP
        down = down_color or brand.get('chart_down') or self._DIVERGING_DOWN
        neutral = neutral_color or brand.get('chart_neutral') or self._DIVERGING_NEUTRAL
        return up, down, neutral

    @staticmethod
    def _as_finite_float(value):
        """Coerce a real number to a finite float, else ``None``.

        A type check (not exception handling) so a ``None``, a string, or a
        non-finite value is simply "not a number" — ``bool`` is excluded so a
        flag is never read as 1/0.
        """
        if isinstance(value, bool) or not isinstance(value, numbers.Real):
            return None
        numeric = float(value)
        return numeric if isfinite(numeric) else None

    @staticmethod
    def _delta_sign(delta):
        """+1 up, -1 down, 0 neutral/unknown (``None`` or non-finite or zero)."""
        numeric = BarChartMixin._as_finite_float(delta)
        if numeric is None or numeric == 0:
            return 0
        return 1 if numeric > 0 else -1

    def _apply_worst_first(self, x_values, y_values, deltas, sort):
        """Return ``(x, y, deltas)`` reordered for a diverging horizontal chart.

        ``sort="worst_first"`` orders by ascending delta (or value when no
        deltas) so the worst datum is first; the caller inverts the y-axis so it
        reads at the top. ``None`` keeps input order.
        """
        x = list(x_values)
        y = list(y_values)
        if deltas is not None and len(deltas) != len(y):
            raise ChartParameterError(
                f"create_bar_chart: deltas has {len(deltas)} values but there are "
                f"{len(y)} bars"
            )
        aligned_deltas = list(deltas) if deltas is not None else [None] * len(y)
        if sort is None:
            return x, y, aligned_deltas
        if sort != 'worst_first':
            raise ChartParameterError(
                f"create_bar_chart: unknown sort {sort!r}; expected 'worst_first'"
            )

        def rank(index):
            basis = aligned_deltas[index] if aligned_deltas[index] is not None else y[index]
            numeric = self._as_finite_float(basis)
            return numeric if numeric is not None else float('inf')

        order = sorted(range(len(y)), key=rank)
        return ([x[i] for i in order], [y[i] for i in order],
                [aligned_deltas[i] for i in order])

    def _per_datum_bar_colors(self, y_values, deltas, per_datum_colors,
                              up_color, down_color, neutral_color):
        """Per-bar colours for a diverging horizontal chart.

        ``per_datum_colors`` (an explicit list) wins; otherwise each bar is
        coloured by the sign of its own delta (up/down/neutral).
        """
        if per_datum_colors is not None:
            if len(per_datum_colors) != len(y_values):
                raise ChartParameterError(
                    f"create_bar_chart: per_datum_colors has {len(per_datum_colors)} "
                    f"values but there are {len(y_values)} bars"
                )
            return list(per_datum_colors)
        up, down, neutral = self._diverging_channel_colors(up_color, down_color, neutral_color)
        by_sign = {1: up, -1: down, 0: neutral}
        return [by_sign[self._delta_sign(delta)] for delta in deltas]

    def _diverging_label_prefixes(self, deltas, glyphs):
        """Per-bar label prefixes from ``glyphs=(up, down)`` by delta sign.

        Returns ``None`` when no glyphs are given (no prefix). The glyph makes
        the up/down encoding readable without colour (colour-blind-safe).
        """
        if glyphs is None:
            return None
        if not isinstance(glyphs, (list, tuple)) or len(glyphs) != 2:
            raise ChartParameterError(
                "create_bar_chart: glyphs must be a (up, down) pair of strings"
            )
        up_glyph, down_glyph = str(glyphs[0]), str(glyphs[1])
        by_sign = {1: f"{up_glyph} ", -1: f"{down_glyph} ", 0: ""}
        return [by_sign[self._delta_sign(delta)] for delta in deltas]

    @staticmethod
    def _label_line_end(ax, x_values, y_values, name, color):
        """Annotate a line's last plotted (finite) point with its series name.

        Used by ``create_line_chart(direct_labels=True)`` so a line is read
        from its own end label rather than a legend. A line with no finite point
        (e.g. all gaps) gets no label.
        """
        x_seq = list(x_values)
        for index in range(len(y_values) - 1, -1, -1):
            value = y_values[index]
            if value is None:
                continue
            try:
                numeric = float(value)
            except (TypeError, ValueError):
                continue
            if not isfinite(numeric):
                continue
            ax.text(x_seq[index], numeric, f"  {name}", va='center', ha='left',
                    color=color, fontsize=9)
            return

    @_styled
    def create_line_chart(self, data: Union[pd.DataFrame, Dict[str, Any]],
                         x_column: str = None, y_columns: List[str] = None,
                         title: str = "", width: float = 6.0, height: float = 4.0,
                         show_legend: bool = True, legend_position: str = "best",
                         direct_labels: bool = False,
                         gap_policy: str = "keep",
                         categorical_palette: List[str] = None,
                         x_label: str = None,
                         y_label: str = None,
                         x_tick_format: Any = None,
                         y_tick_format: Any = None,
                         max_xticks: int = None) -> Image:
        """
        Create a line chart from data.

        Args:
            data: DataFrame or dictionary with data
            x_column: Column name for X-axis
            y_columns: List of column names for Y-axis (multiple lines)
            title: Chart title
            width: Chart width in inches
            height: Chart height in inches

        Opt-in design-language options (additive; defaults keep the generic
        behaviour unchanged):
            direct_labels: When True, suppress the legend and instead label each
                line at its last plotted point (direct labels over a legend).
                Default False keeps the existing legend behaviour.
            gap_policy: ``"keep"`` (default) plots values as given. ``"nan"``
                turns a ``None`` value into a NaN gap so the line breaks there
                instead of being zero-filled (absence ≠ zero).
            categorical_palette: An explicit ordered list of hex colours to use
                for the lines in place of the built-in palette. ``None`` uses the
                generator's palette.

        Presentation-standard options (#2044; additive, back-compatible —
        omitting them keeps every existing caller working unchanged):
            x_label / y_label: Explicit axis titles. ``None`` keeps the
                defaults (the x column name on x, ``'Value'`` on y).
            x_tick_format / y_tick_format: A callable ``value -> str`` or a
                Python format-spec string applied to that axis's tick labels.
                ``None`` leaves the x (category) axis alone and, on the y
                (value) axis, applies a thousands-separator default only when
                the values are large (max magnitude ≥ 1000).
            max_xticks: Cap on labelled x ticks for a dense series (e.g. a
                30-day time axis); above it, labels are thinned to roughly this
                many. ``None`` uses a sane default (15).

        Returns:
            ReportLab Image object
        """
        if not MATPLOTLIB_AVAILABLE:
            return self._create_placeholder_chart(width, height, missing="matplotlib")
        if not PANDAS_AVAILABLE:
            return self._create_placeholder_chart(width, height, missing="pandas")

        fig = None
        try:
            # Convert data to DataFrame if needed
            if isinstance(data, dict):
                df = pd.DataFrame(data)
            else:
                df = data.copy()

            # Handle different data formats
            if x_column == 'index':
                x_values = df.index.tolist()
            elif x_column:
                x_values = df[x_column].tolist()
            else:
                x_values = range(len(df))

            if not y_columns:
                # Use all numeric columns except x_column
                numeric_cols = df.select_dtypes(include=[np.number]).columns.tolist()
                if x_column in numeric_cols:
                    numeric_cols.remove(x_column)
                y_columns = numeric_cols[:5]  # Limit to 5 columns

            # Create figure with very conservative sizing to prevent ReportLab crashes
            fig, ax = plt.subplots(figsize=(width, height), dpi=self.default_dpi)
            fig.subplots_adjust(left=0.1, right=0.9, top=0.9, bottom=0.1)

            palette, _primary = self._resolve_categorical_palette(categorical_palette)

            # Plot each line, gathering the plotted y-values so the value-axis
            # default formatter can judge their magnitude (#2044 item 3).
            all_y_values = []
            for i, col in enumerate(y_columns):
                if col in df.columns:
                    color = palette[i % len(palette)]
                    y_series = self._apply_gap_policy(df[col].tolist(), gap_policy)
                    all_y_values.extend(y_series)
                    ax.plot(x_values, y_series,
                           label=col, color=color, linewidth=2, marker='o')
                    if direct_labels:
                        self._label_line_end(ax, x_values, y_series, col, color)

            # Customize chart. x_label/y_label win when given; otherwise keep
            # the existing defaults (#2044 item 2).
            ax.set_title(title or "Trends over time")
            ax.set_xlabel(x_label if x_label is not None
                          else (x_column if x_column != 'index' else 'Index'))
            ax.set_ylabel(y_label if y_label is not None else 'Value')

            # Add legend with better positioning. direct_labels annotate the
            # lines in place, so the legend is suppressed when it is set.
            if show_legend and not direct_labels and len(y_columns) > 1:
                if legend_position == "outside":
                    ax.legend(bbox_to_anchor=(1.05, 1), loc='upper left')
                elif legend_position == "bottom":
                    ax.legend(bbox_to_anchor=(0.5, -0.15), loc='upper center', ncol=min(len(y_columns), 3))
                else:  # "best" or default
                    ax.legend(loc='best')
            elif show_legend and not direct_labels and len(y_columns) == 1:
                # Single line - add legend if title suggests it's needed
                if "vs" in title.lower() or "comparison" in title.lower():
                    ax.legend([y_columns[0]], loc='best')

            ax.grid(True, alpha=0.3)

            # ── Presentation standards (#2044 items 3 & 5): format the y
            # (value) axis ticks (thousands-separator default for large values,
            # or an explicit format), honour an explicit x-axis format, thin a
            # dense x axis, then rotate the (possibly thinned) x labels. ──
            _apply_value_axis_format(ax.yaxis, y_tick_format, all_y_values)
            _apply_explicit_axis_format(ax.xaxis, x_tick_format)
            _thin_category_axis(ax.xaxis, max_xticks)
            if len(x_values) > 5:
                plt.setp(ax.get_xticklabels(), rotation=45, ha='right')

            # Convert to ReportLab Image
            return self._matplotlib_to_reportlab_image(fig, width, height)

        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
            if fig is not None:
                plt.close(fig)
            raise RuntimeError("Chart generation failed") from e

    @_styled
    def create_pie_chart(self, data: Union[pd.DataFrame, Dict[str, Any]],
                        labels_column: str = None, values_column: str = None,
                        title: str = "", width: float = 6.0, height: float = 4.0,
                        show_legend: bool = True, legend_position: str = "right") -> Image:
        """
        Create a pie chart from data.

        Args:
            data: DataFrame or dictionary with data
            labels_column: Column name for labels
            values_column: Column name for values
            title: Chart title
            width: Chart width in inches
            height: Chart height in inches

        Returns:
            ReportLab Image object
        """
        if not MATPLOTLIB_AVAILABLE:
            return self._create_placeholder_chart(width, height, missing="matplotlib")
        if not PANDAS_AVAILABLE:
            return self._create_placeholder_chart(width, height, missing="pandas")

        fig = None
        try:
            # Convert data to DataFrame if needed
            if isinstance(data, dict):
                df = pd.DataFrame(data)
            else:
                df = data.copy()

            # Handle different data formats
            if labels_column and values_column:
                labels = df[labels_column].tolist()
                values = df[values_column].tolist()
            else:
                # Use first two columns
                cols = df.columns.tolist()
                if len(cols) >= 2:
                    labels = df[cols[0]].tolist()
                    values = df[cols[1]].tolist()
                else:
                    raise ValueError("Need at least 2 columns for pie chart")

            # Create figure with larger size for dominant appearance
            fig, ax = plt.subplots(figsize=(width, height), dpi=self.default_dpi)

            # A zero or non-finite total cannot define wedges or percentages.
            total = sum(values)
            if any(value < 0 for value in values):
                raise ValueError("Pie values must be non-negative")
            if isfinite(total) and total > 0:
                ax.pie(values, labels=None, autopct=None,
                       colors=self.color_palette[:len(values)],
                       startangle=90)
            else:
                notice = "No positive values" if total == 0 else "Total unavailable"
                ax.text(0.5, 0.5, notice, ha='center', va='center', transform=ax.transAxes)

            # Customize chart
            ax.set_title(title or "Data Distribution")

            # Add legend with configurable positioning to avoid collisions
            # Create legend table instead of matplotlib legend
            if show_legend:
                # Calculate percentages for the table
                percentages = [
                    f"{value / total * 100:.1f}%" if isfinite(total) and total > 0
                    else "0.0%" if total == 0 else "n/a" for value in values
                ]

                # Create legend table data
                legend_data = []
                for label, value, pct in zip(labels, values, percentages):
                    legend_data.append([
                        "■",  # Color indicator
                        "" if label is None else str(label),
                        _legend_value_text(value),
                        pct
                    ])

                self._draw_pie_legend_table(fig, ax, legend_data,
                                            self.color_palette[:len(values)],
                                            legend_position)
            elif legend_position == "bottom":
                fig.subplots_adjust(left=0.1, right=0.9, top=0.85, bottom=0.35)
            else:
                fig.subplots_adjust(left=0.1, right=0.6, top=0.9, bottom=0.1)

            # Convert to ReportLab Image
            return self._matplotlib_to_reportlab_image(fig, width, height)

        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
            if fig is not None:
                plt.close(fig)
            raise RuntimeError("Chart generation failed") from e

    # Pie legend table layout. Margins and shares are figure fractions; font
    # sizes are points; padding is per side, in multiples of the font size.
    _PIE_LEGEND_HEADER = ('', 'Label', 'Value', 'Percent')
    _PIE_LEGEND_FONT_PT = 8.0
    _PIE_LEGEND_MIN_FONT_PT = 5.0
    _PIE_LEGEND_ROW_SPACING = 1.6
    _PIE_LEGEND_CELL_PAD = 0.3
    _PIE_LEGEND_MARGIN = 0.02
    _PIE_MIN_AXES_SHARE = 0.35
    _PIE_BOTTOM_LEGEND_MAX_SHARE = 0.45
    _PIE_TITLE_MIN_FONT_PT = 7.0
    _ELLIPSIS = "…"

    def _place_pie_title(self, fig, ax, margin: float) -> float:
        """Move the pie's title to the top of the figure and fit it there.

        The title is centred on the whole figure rather than on the (shrunk)
        pie axes, so a wide legend cannot push it off the canvas or under the
        table. A title wider than the figure is drawn smaller, down to
        ``_PIE_TITLE_MIN_FONT_PT``, and then wrapped onto more lines.

        Returns:
            The figure fraction below which the rest of the chart must stay,
            never less than ``_PIE_MIN_AXES_SHARE`` so the geometry stays valid.
        """
        import textwrap

        text = ax.get_title()
        if not text:
            return 1.0 - margin
        font = ax.title.get_fontsize()
        ax.set_title("")
        title = fig.suptitle(text, x=0.5, y=1.0 - margin, ha='center', va='top',
                             fontsize=font)
        fig_px_w = fig.get_figwidth() * fig.dpi
        max_px = (1.0 - 2 * margin) * fig_px_w

        width = title.get_window_extent().width
        if width > max_px:
            font = max(self._PIE_TITLE_MIN_FONT_PT, font * max_px / width)
            title.set_fontsize(font)
            width = title.get_window_extent().width
        chars = len(text)
        while width > max_px and chars > 1:
            chars = max(1, int(chars * max_px / width) - 1)
            title.set_text(textwrap.fill(text, width=chars, break_long_words=True))
            width = title.get_window_extent().width
        height = title.get_window_extent().height / (fig.get_figheight() * fig.dpi)
        # Reserve space for the pie and its legend: a title tall enough to push
        # this below the pie's minimum share would yield a negative top margin
        # and invalid (negative) layout geometry downstream. The font is already
        # shrunk and wrapped by this point, so flooring here degrades to a small
        # title/pie overlap rather than a broken figure.
        return max(self._PIE_MIN_AXES_SHARE, 1.0 - 2 * margin - height)

    def _draw_pie_legend_table(self, fig, ax, rows: List[List[str]],
                               swatch_colors: List[str],
                               legend_position: str) -> None:
        """Draw the pie legend table so all of it lies inside the figure.

        The table gets its own axes sized in *figure* coordinates from the
        measured width of every column, and the pie axes are shrunk to leave
        room for it. If the table would still be too wide at the default font
        size the font is reduced (down to ``_PIE_LEGEND_MIN_FONT_PT``), and
        after that over-long labels are shortened with an ellipsis. Too many
        rows for the available height shrink the font further. The title is
        placed across the top of the figure, above both the pie and the
        table. The saved image is the figure canvas, so this keeps every
        column and the whole title visible (#1999).
        """
        margin = self._PIE_LEGEND_MARGIN
        base = self._PIE_LEGEND_FONT_PT
        pad = self._PIE_LEGEND_CELL_PAD
        header = list(self._PIE_LEGEND_HEADER)
        fig_w_pt = fig.get_figwidth() * 72.0
        fig_h_pt = fig.get_figheight() * 72.0
        n_rows = len(rows) + 1
        bottom = legend_position == "bottom"
        top = self._place_pie_title(fig, ax, margin)

        if bottom:
            avail_w = (1.0 - 2 * margin) * fig_w_pt
            avail_h = (min(self._PIE_BOTTOM_LEGEND_MAX_SHARE, top / 2)
                       - 2 * margin) * fig_h_pt
        else:
            avail_w = (1.0 - 3 * margin - self._PIE_MIN_AXES_SHARE) * fig_w_pt
            avail_h = (top - margin) * fig_h_pt

        def measure(text: str) -> float:
            """Width of ``text`` in points at the base font size (bold)."""
            probe = fig.text(0, 0, text, fontsize=base, weight='bold')
            try:
                extent = probe.get_window_extent()
            finally:
                probe.remove()
            return extent.width * 72.0 / fig.dpi

        # Natural (base-size) text width of each column.
        widths = [max(measure(row[col]) for row in [header] + rows)
                  for col in range(len(header))]

        def table_width(font: float, col_text_widths: List[float]) -> float:
            scale = font / base
            return sum(w * scale + 2 * pad * font for w in col_text_widths)

        font = min(base, avail_h / (n_rows * self._PIE_LEGEND_ROW_SPACING))
        width_fit = font * avail_w / table_width(font, widths)
        if width_fit < font:
            font = max(width_fit, min(self._PIE_LEGEND_MIN_FONT_PT, font))

        if table_width(font, widths) > avail_w:
            # Still too wide at the smallest font: shorten the labels.
            scale = font / base
            others = table_width(font, [w for i, w in enumerate(widths) if i != 1])
            label_budget = (avail_w - others - 2 * pad * font) / scale
            ellipsis_w = measure(self._ELLIPSIS)
            if label_budget < ellipsis_w:
                # Even the value/percent columns are too wide; size the
                # font to fit a one-character label column.
                fixed = [w if i != 1 else ellipsis_w for i, w in enumerate(widths)]
                font = font * avail_w / table_width(font, fixed)
                label_budget = ellipsis_w
            for row in rows:
                if measure(row[1]) > label_budget:
                    row[1] = self._truncate_to_width(row[1], label_budget, measure)
            widths[1] = max(measure(row[1]) for row in [header] + rows)

        scale = font / base
        col_pts = [w * scale + 2 * pad * font for w in widths]
        legend_w = sum(col_pts) / fig_w_pt
        legend_h = n_rows * font * self._PIE_LEGEND_ROW_SPACING / fig_h_pt

        if bottom:
            fig.subplots_adjust(left=0.1, right=0.9, top=top,
                                bottom=legend_h + 2 * margin)
            rect = [0.5 - legend_w / 2, margin, legend_w, legend_h]
        else:
            fig.subplots_adjust(left=0.05, right=1.0 - legend_w - 2 * margin,
                                top=top, bottom=0.05)
            rect = [1.0 - margin - legend_w, margin + (top - margin - legend_h) / 2,
                    legend_w, legend_h]

        legend_ax = fig.add_axes(rect)
        legend_ax.set_axis_off()
        total = sum(col_pts)
        table = legend_ax.table(cellText=rows,
                                colLabels=header,
                                colWidths=[w / total for w in col_pts],
                                cellLoc='center',
                                loc='center',
                                bbox=[0, 0, 1, 1])

        # Style the table
        table.auto_set_font_size(False)
        table.set_fontsize(font)

        # Color the first column with the actual colors
        for i, color in enumerate(swatch_colors):
            table[(i+1, 0)].set_facecolor(color)
            table[(i+1, 0)].set_text_props(weight='bold')

        # Style header
        for i in range(len(header)):
            table[(0, i)].set_facecolor('#40466e')
            table[(0, i)].set_text_props(weight='bold', color='white')

        # Remove table borders
        for i in range(n_rows):
            for j in range(len(header)):
                table[(i, j)].set_edgecolor('none')

    @classmethod
    def _truncate_to_width(cls, text: str, budget: float, measure) -> str:
        """Longest prefix of ``text`` plus an ellipsis whose width fits ``budget``."""
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if measure(text[:mid].rstrip() + cls._ELLIPSIS) <= budget:
                lo = mid
            else:
                hi = mid - 1
        return text[:lo].rstrip() + cls._ELLIPSIS

    def create_proportional_text_bar_chart(self,
                                         data: 'pd.DataFrame',
                                         labels_column: str,
                                         values_column: str,
                                         title: str = "Proportional Text Bar Chart",
                                         max_width: int = 50,
                                         bar_char: str = "\u2588",
                                         show_values: bool = True,
                                         sort_descending: bool = True) -> str:
        """
        Create a proportional text-based bar chart

        Args:
            data: DataFrame containing the data
            labels_column: Column name for labels
            values_column: Column name for values
            title: Chart title
            max_width: Maximum width of bars in characters
            bar_char: Character to use for bars
            show_values: Whether to show actual values
            sort_descending: Whether to sort by values descending

        Returns:
            Formatted text chart string
        """
        try:
            if data.empty:
                return f"<i>No data available for {_escape_paragraph(title)}</i>"

            # Sort data if requested
            if sort_descending:
                data = data.sort_values(values_column, ascending=False)

            # Get max value for proportional scaling
            max_value = data[values_column].max()

            # Create chart
            chart_lines = [f"<b>{_escape_paragraph(title)}</b>", "=" * len(title), ""]

            for _, row in data.iterrows():
                label = str(row[labels_column])
                value = row[values_column]

                # Calculate proportional bar length
                if max_value > 0:
                    bar_length = int((value / max_value) * max_width)
                else:
                    bar_length = 0

                # Create bar
                bar = bar_char * bar_length

                # Format the line
                if show_values:
                    chart_lines.append(_escape_paragraph(f"{label:<20} {bar} {value:,}"))
                else:
                    chart_lines.append(_escape_paragraph(f"{label:<20} {bar}"))

            return "<br/>".join(chart_lines)

        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
            raise RuntimeError("Chart generation failed") from e
