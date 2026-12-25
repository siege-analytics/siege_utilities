"""
Base engine mixin — ``__init__``, scaling, placeholder, and conversion helpers.
"""

import logging
import io
import base64
import functools
import warnings
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4
from typing import TYPE_CHECKING, Dict, List, Any, Optional, Union

from .._markup import _escape_paragraph

if TYPE_CHECKING:
    import geopandas as gpd
    from matplotlib.transforms import BboxBase

# Core plotting libraries. seaborn is optional styling only: it is guarded
# separately so a missing seaborn never disables matplotlib (#2041).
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

# Geographic plotting
try:
    import folium
    FOLIUM_AVAILABLE = True
except ImportError:
    FOLIUM_AVAILABLE = False
    folium = None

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
    from reportlab.platypus import Image, Paragraph, Spacer
    from reportlab.lib.units import inch
    from reportlab.lib.styles import getSampleStyleSheet
    REPORTLAB_AVAILABLE = True
except ImportError:
    REPORTLAB_AVAILABLE = False
    Image = Paragraph = Spacer = None
    inch = None
    getSampleStyleSheet = None

log = logging.getLogger(__name__)


def _require_reportlab() -> None:
    if not REPORTLAB_AVAILABLE:
        raise ImportError(
            "reportlab is required for PDF chart generation but is not installed. "
            "Install it with: pip install reportlab"
        )


def _rl_image_from_data_uri(data_uri: str, width_pts: float, height_pts: float) -> "Image":
    """Build a ReportLab Image from a base64 ``data:`` URI.

    ReportLab 5 cannot construct an Image directly from a data: URI (its
    open_for_read gates the data scheme behind trustedHosts and raises at
    construction). Decode the URI to an in-memory buffer for rendering, then
    keep the URI on ``.filename`` so image_utils can still extract the PNG.
    """
    b64 = data_uri.split(",", 1)[1]
    buffer = io.BytesIO(base64.b64decode(b64))
    image = Image(buffer, width=width_pts, height=height_pts)
    image.filename = data_uri
    return image


def _styled(method):
    """Run a figure-producing engine method inside ``self._chart_style()``.

    Scopes this generator's matplotlib styling to the single method call —
    figure creation, plotting and render — and restores the host's global
    rcParams afterwards, instead of the old construct-time global mutation
    (#2270, #1615). Nesting is harmless (idempotent re-application), so a
    decorated method may call another.
    """
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        # The chart mixins are also used standalone (test harnesses subclass a
        # mixin and stub the converter, without BaseChartEngine). Those have no
        # _chart_style and never had construction-time styling either, so run
        # unstyled rather than requiring the base class.
        style = getattr(self, "_chart_style", None)
        if style is None:
            return method(self, *args, **kwargs)
        with style():
            return method(self, *args, **kwargs)
    return wrapper


def _missing_modules(**available: bool) -> str:
    """Name the unavailable modules, e.g. ``_missing_modules(matplotlib=True,
    geopandas=False)`` -> ``"geopandas"``. Used for placeholder warnings so
    the message names what is actually missing (#2041)."""
    return " and ".join(name for name, ok in available.items() if not ok)


_BLANK_PNG_DATA_URI = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)

__all__ = [
    "BaseChartEngine",
]


class BaseChartEngine:
    """Core infrastructure: init, colors, styling, scaling, save helpers."""

    #: Output modes for matplotlib charts. ``"reportlab"`` (default) returns a
    #: ReportLab ``Image`` for PDF embedding and needs reportlab; the others
    #: return the chart without reportlab (#1147).
    IMAGE_OUTPUTS = ("reportlab", "png", "data_url", "figure")

    #: PNG byte ceiling above which the figure is re-rendered at a lower DPI to
    #: shrink the embedded raster (#1615).
    _PNG_SIZE_LIMIT = 5 * 1024 * 1024

    def __init__(self, branding_config: Optional[Dict[str, Any]] = None,
                 output_dir: Optional[Path] = None,
                 max_chart_width: Optional[float] = None,
                 max_chart_height: Optional[float] = None,
                 image_output: str = "reportlab"):
        """
        Initialize the chart generator.

        Args:
            branding_config: Branding configuration for chart colors and styling
            output_dir: Directory for saving Folium HTML map files.
                        Defaults to ``~/.siege_utilities`` for backward compatibility.
            max_chart_width: Maximum chart width in inches for ReportLab output.
                             When set, charts wider than this are uniformly scaled
                             down to fit.  ``None`` disables width clamping.
            max_chart_height: Maximum chart height in inches for ReportLab output.
                              When set, charts taller than this are uniformly scaled
                              down to fit.  ``None`` disables height clamping.
            image_output: How matplotlib charts are returned (#1147). ``"reportlab"``
                          (default) returns a ReportLab ``Image`` and requires
                          reportlab; ``"png"`` returns raw PNG bytes, ``"data_url"``
                          a ``data:image/png;base64,...`` string, and ``"figure"`` the
                          live matplotlib ``Figure`` (caller closes it). The last
                          three never import reportlab, so a web/non-PDF consumer
                          can render charts without the PDF dependency.
        """
        if image_output not in self.IMAGE_OUTPUTS:
            raise ValueError(
                f"image_output must be one of {self.IMAGE_OUTPUTS}, got {image_output!r}"
            )
        self.image_output = image_output
        self.branding_config = branding_config or {}
        self.output_dir = Path(output_dir) if output_dir is not None else Path.home() / ".siege_utilities"
        self.max_chart_width = max_chart_width
        self.max_chart_height = max_chart_height
        self.styles = getSampleStyleSheet() if REPORTLAB_AVAILABLE else None
        self._setup_default_colors()
        self._setup_plotting_style()

        # Set default figure size and DPI for professional quality
        self.default_figsize = (8, 5)
        self.default_dpi = 150

    def _setup_default_colors(self):
        """Setup default color scheme for charts."""
        self.default_colors = {
            'primary': self.branding_config.get('colors', {}).get('primary', '#0077CC'),
            'secondary': self.branding_config.get('colors', {}).get('secondary', '#EEEEEE'),
            'accent': self.branding_config.get('colors', {}).get('accent', '#FF6B35'),
            'success': '#28a745',
            'warning': '#ffc107',
            'danger': '#dc3545',
            'info': '#17a2b8',
            'light': '#f8f9fa',
            'dark': '#343a40'
        }

        # Color palette for multiple series
        self.color_palette = [
            self.default_colors['primary'],
            self.default_colors['accent'],
            self.default_colors['success'],
            self.default_colors['warning'],
            self.default_colors['info']
        ]

    #: Non-palette rcParams applied for the duration of each figure. Palette and
    #: white-grid come from seaborn (or a matplotlib fallback) inside
    #: ``_chart_style``, matching the previous construction-time styling exactly.
    _EXPLICIT_RC = {
        'figure.dpi': 150,
        'savefig.dpi': 150,
        'font.size': 10,
        'axes.titlesize': 12,
        'axes.labelsize': 10,
        'xtick.labelsize': 9,
        'ytick.labelsize': 9,
        'legend.fontsize': 9,
        'figure.titlesize': 14,
        # Enhanced legend settings to prevent label collisions
        'legend.frameon': True,
        'legend.fancybox': True,
        'legend.shadow': True,
        'legend.framealpha': 0.9,
        'legend.edgecolor': 'black',
        'legend.facecolor': 'white',
    }

    def _setup_plotting_style(self):
        """Prepare per-figure styling WITHOUT mutating global matplotlib state.

        Styling used to be written into the process-global ``plt.rcParams`` here
        (and in ``__init__``), so constructing a ``ChartGenerator`` silently
        replaced whatever style the host notebook had set, and two differently
        branded generators shared one global palette — last constructed won
        (#2270, #1615). It is now applied per figure inside ``_chart_style`` /
        ``plt.style.context`` and reverted afterwards. This method only records
        the fallback flag; the actual values live in ``_EXPLICIT_RC`` and are
        applied, with the branded palette, at render time.
        """
        # Kept as an instance attribute so subclasses/tests can introspect it;
        # no global state is touched.
        self._chart_style_enabled = MATPLOTLIB_AVAILABLE

    @contextmanager
    def _chart_style(self):
        """Apply this generator's styling for the duration of a figure, then
        restore the host's matplotlib state.

        Reproduces the exact sequence the old ``_setup_plotting_style`` applied
        globally — ``style.use('default')`` → seaborn palette/whitegrid (or the
        matplotlib fallback) → the ``_EXPLICIT_RC`` overrides — but scoped:
        ``plt.style.context('default')`` snapshots and restores *all* rcParams on
        exit, so neither seaborn's mutations nor the explicit overrides leak into
        the process (#2270, #1615). A no-op when matplotlib is unavailable.
        """
        if not MATPLOTLIB_AVAILABLE:
            yield
            return
        with plt.style.context('default'):
            if SEABORN_AVAILABLE:
                sns.set_palette(self.color_palette)
                sns.set_style("whitegrid")
            else:
                from matplotlib import cycler
                plt.rcParams['axes.prop_cycle'] = cycler(color=self.color_palette)
                plt.rcParams['axes.grid'] = True
                plt.rcParams['axes.axisbelow'] = True
                plt.rcParams['grid.color'] = '0.8'
            for key, value in self._EXPLICIT_RC.items():
                plt.rcParams[key] = value
            yield

    def _scale_dimensions(self, width: float, height: float,
                          max_width: Optional[float] = None,
                          max_height: Optional[float] = None) -> tuple:
        """Return ``(width, height)`` uniformly scaled to fit within max bounds.

        Resolves effective maximums from instance-level defaults
        (``self.max_chart_width``/``self.max_chart_height``) and per-call
        overrides.  When both are set the *tighter* (smaller) limit wins.

        If no maximum is active, the original dimensions are returned
        unchanged.  Aspect ratio is always preserved.

        Args:
            width: Original width in inches.
            height: Original height in inches.
            max_width: Per-call maximum width override (``None`` → use instance default).
            max_height: Per-call maximum height override (``None`` → use instance default).

        Returns:
            ``(scaled_width, scaled_height)`` tuple.
        """
        # Resolve effective max — tighter of instance-level and per-call
        eff_max_w = self.max_chart_width
        if max_width is not None:
            eff_max_w = min(max_width, eff_max_w) if eff_max_w is not None else max_width

        eff_max_h = self.max_chart_height
        if max_height is not None:
            eff_max_h = min(max_height, eff_max_h) if eff_max_h is not None else max_height

        # No limits → nothing to do
        if eff_max_w is None and eff_max_h is None:
            return width, height

        scale = 1.0
        if eff_max_w is not None and width > eff_max_w:
            scale = min(scale, eff_max_w / width)
        if eff_max_h is not None and height > eff_max_h:
            scale = min(scale, eff_max_h / height)

        if scale < 1.0:
            new_w = width * scale
            new_h = height * scale
            log.info(
                "Auto-scaling chart from %.2f×%.2f to %.2f×%.2f in "
                "(max %.1s×%.1s, scale=%.3f)",
                width, height, new_w, new_h,
                eff_max_w, eff_max_h, scale,
            )
            return new_w, new_h

        return width, height

    def _save_folium_map(self, folium_map, filename: str, label: str,
                         width: float, height: float) -> Image:
        """Save a Folium map to *self.output_dir* and return a placeholder chart.

        Consolidates the identical mkdir → save → log → placeholder pattern
        used by every Folium-based method. Folium maps are interactive HTML, so
        a static report (PDF/slides) cannot embed the map itself; the returned
        image is a labelled placeholder that points a reader at the saved HTML
        file. The placeholder is detectable so callers can tell it from a real
        map (#1937): ``img.su_is_placeholder`` is ``True``, ``img.su_interactive_map``
        holds the file name and ``img.su_interactive_map_path`` the full path.
        The label shown to a reader names the file only, never an absolute local
        path (which is meaningless in a shared report).

        Args:
            folium_map: A ``folium.Map`` instance.
            filename: Base file name (e.g. ``"temp_choropleth_map.html"``). A
                short unique fragment is inserted before the extension so
                concurrent or repeated calls never overwrite one another.
            label: Human-readable label shown in the placeholder image.
            width: Placeholder chart width (inches).
            height: Placeholder chart height (inches).

        Returns:
            ReportLab Image placeholder pointing at the saved interactive HTML
            map; its caption names the actual (unique) path the map was written
            to, and it is detectable via ``img.su_is_placeholder`` (#1937).
        """
        # Callers pass constant names (``temp_choropleth_map.html``), so every
        # map of a given type used to overwrite the previous one — including
        # maps from other reports and other processes sharing ``output_dir``
        # (default ``~/.siege_utilities``). Insert a unique fragment so each
        # saved map gets its own path and the returned caption is accurate
        # (#1597).
        base = Path(filename)
        unique_name = f"{base.stem}_{uuid4().hex}{base.suffix}"
        map_path = self.output_dir / unique_name
        map_path.parent.mkdir(parents=True, exist_ok=True)
        folium_map.save(str(map_path))
        log.info(f"{label}: interactive map saved to {map_path}; "
                 f"the report shows a placeholder pointing at {unique_name}")
        # Name the ACTUAL (unique) file the reader can open, not the base name
        # — the base file is never written once the unique fragment is inserted
        # (#1597), so the placeholder and its label must reference unique_name.
        placeholder = self._create_placeholder_chart(
            width, height, f"{label}\nInteractive map - open {unique_name}")
        placeholder.su_is_placeholder = True
        placeholder.su_interactive_map = unique_name
        placeholder.su_interactive_map_path = str(map_path)
        return placeholder

    def save_figure_as_vector(self, fig, output_path: Union[str, Path],
                              fmt: str = 'svg') -> Path:
        """Save a matplotlib figure as a vector file (SVG, EPS, or PDF).

        Args:
            fig: Matplotlib figure.
            output_path: Destination file path (extension is overridden by *fmt*).
            fmt: Vector format — ``'svg'``, ``'eps'``, or ``'pdf'``.

        Returns:
            Path to the saved file.

        Raises:
            ValueError: If *fmt* is not a supported vector format.
            OSError: If the file cannot be written.
        """
        allowed = {'svg', 'eps', 'pdf'}
        if fmt not in allowed:
            raise ValueError(
                f"Unsupported vector format {fmt!r}; expected one of {sorted(allowed)}"
            )

        out = Path(output_path).with_suffix(f'.{fmt}')
        out.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(str(out), format=fmt, bbox_inches='tight',
                    facecolor='white', edgecolor='none', pad_inches=0.1)
        log.info(f"Saved vector chart: {out}")
        return out

    def _matplotlib_to_reportlab_image(self, fig, width: float, height: float,
                                       max_width: Optional[float] = None,
                                       max_height: Optional[float] = None,
                                       vector_export_path: Optional[Union[str, Path]] = None,
                                       vector_format: str = 'svg',
                                       *, bbox_inches: Optional['BboxBase'] = None) -> Image:
        """
        Convert matplotlib figure to ReportLab Image with size optimization.

        Optionally saves a vector copy (SVG/EPS/PDF) alongside the raster
        PDF embed.  The vector file is intended for designer handoff —
        InDesign and Illustrator can import SVG/EPS directly.

        Args:
            fig: Matplotlib figure
            width: Image width in inches
            height: Image height in inches
            max_width: Per-call max width override for ``_scale_dimensions``.
            max_height: Per-call max height override for ``_scale_dimensions``.
            vector_export_path: If provided, save a vector copy to this path.
            vector_format: Format for vector export (``'svg'``, ``'eps'``, ``'pdf'``).
            bbox_inches: Optional explicit PNG export bounds in figure inches.

        Returns:
            By default a ReportLab ``Image``. When this engine's ``image_output``
            is ``"png"`` the raw PNG bytes are returned, ``"data_url"`` a
            ``data:image/png;base64,...`` string, and ``"figure"`` the live
            matplotlib ``Figure`` (the caller owns and closes it). Only the
            default ``"reportlab"`` path imports reportlab (#1147).
        """
        output = getattr(self, "image_output", "reportlab")
        try:
            # Save vector copy if requested (before closing the figure)
            if vector_export_path is not None:
                self.save_figure_as_vector(fig, vector_export_path, fmt=vector_format)

            # "figure" mode hands back the live Figure without rendering or
            # closing it, and never needs reportlab.
            if output == "figure":
                return fig

            # Use high DPI for crisp, professional quality
            optimal_dpi = self.default_dpi

            # Save figure to bytes buffer with optimized settings
            img_buffer = io.BytesIO()
            fig.savefig(img_buffer, format='png', dpi=optimal_dpi,
                       facecolor='white', edgecolor='none', pad_inches=0.1,
                       bbox_inches=bbox_inches)
            img_buffer.seek(0)

            # Check if image is still too large
            img_size = len(img_buffer.getvalue())
            if img_size > self._PNG_SIZE_LIMIT:
                log.warning(f"Image size {img_size/1024/1024:.1f}MB exceeds limit, reducing quality")
                # Re-render into a FRESH buffer. Rewriting img_buffer in place
                # without truncating left the shorter low-DPI PNG followed by
                # the tail of the original, so getvalue() returned a corrupt
                # double-PNG that was never smaller (#1615). Keep the reduced
                # render only when it is genuinely smaller.
                reduced = io.BytesIO()
                fig.savefig(reduced, format='png', dpi=100,
                           facecolor='white', edgecolor='none', pad_inches=0.1,
                           bbox_inches=bbox_inches)
                if reduced.tell() < img_size:
                    img_buffer = reduced
                else:
                    log.warning("Reduced-quality render was not smaller; keeping the original")

            img_buffer.seek(0)
            png_bytes = img_buffer.getvalue()

            # Encode as base64
            img_data = base64.b64encode(png_bytes).decode()

            # Create data URL
            data_url = f"data:image/png;base64,{img_data}"

            # Close the figure to free memory
            plt.close(fig)

            # Raster-only output modes return here without importing reportlab,
            # so a web/non-PDF consumer can render charts without reportlab.
            if output == "png":
                return png_bytes
            if output == "data_url":
                return data_url

            # Default "reportlab" path: wrap the rendered PNG in a ReportLab
            # Image for PDF embedding.
            _require_reportlab()

            # Auto-scale to fit within max bounds (if configured)
            scaled_w, scaled_h = self._scale_dimensions(
                width, height, max_width=max_width, max_height=max_height,
            )

            # ReportLab 5 cannot construct an Image from a data: URI -- its
            # open_for_read gates the data scheme behind trustedHosts and fails
            # at construction. Build the Image from the in-memory PNG buffer
            # (which renders correctly), then keep the data URI on .filename so
            # image_utils can still extract/save the embedded PNG. Width and
            # height are set explicitly so ReportLab does not size from raw
            # pixels (800px would otherwise become 800pt = 11.1in).
            img_buffer.seek(0)
            rl_image = Image(img_buffer, width=scaled_w * inch,
                             height=scaled_h * inch)
            rl_image.filename = data_url

            return rl_image

        except (ValueError, TypeError, KeyError, IndexError, AttributeError, OSError) as e:
            raise RuntimeError(
                f"Image Conversion Error: {e}"
            ) from e

    def _create_placeholder_chart(self, width: float, height: float,
                                text: Optional[str] = None,
                                missing: Optional[str] = None) -> Image:
        """
        Create a placeholder image in place of a chart.

        A placeholder is never silent when it stands in for a chart that
        could not be drawn (#2041): when ``missing`` names an unavailable
        module, or when matplotlib itself is unavailable (the placeholder is
        then a blank 1x1 image), a ``UserWarning`` naming the missing module
        is emitted and logged. Informational placeholders (``missing=None``
        with matplotlib present, e.g. the saved-map notice) do not warn.

        Args:
            width: Chart width in inches
            height: Chart height in inches
            text: Text to display in placeholder. Defaults to
                ``"<missing> not available"`` or ``"Chart Placeholder"``.
            missing: Name(s) of the module(s) whose absence prevented the
                requested chart, e.g. ``"matplotlib"`` or ``"folium"``.

        Returns:
            ReportLab Image object
        """
        _require_reportlab()
        if text is None:
            text = f"{missing} not available" if missing else "Chart Placeholder"
        if missing or not MATPLOTLIB_AVAILABLE:
            if not MATPLOTLIB_AVAILABLE and (not missing or "matplotlib" not in missing):
                missing = f"{missing} and matplotlib" if missing else "matplotlib"
            shape = ("a blank 1x1 placeholder image" if not MATPLOTLIB_AVAILABLE
                     else "a placeholder image")
            verb = "are" if " and " in missing else "is"
            message = (
                f"{missing} {verb} not installed; returning {shape} instead of the "
                f"requested chart ({text!r}). Install {missing} to render it."
            )
            log.warning(message)
            warnings.warn(message, UserWarning, stacklevel=3)
        try:
            # Create a simple placeholder using matplotlib
            if MATPLOTLIB_AVAILABLE:
                fig, ax = plt.subplots(figsize=(width, height), dpi=self.default_dpi)
                ax.text(0.5, 0.5, text, ha='center', va='center', transform=ax.transAxes,
                       fontsize=12, bbox=dict(boxstyle="round,pad=0.3", facecolor="lightgray"))
                ax.set_xlim(0, 1)
                ax.set_ylim(0, 1)
                ax.axis('off')

                # Convert to ReportLab Image (inherits auto-scaling)
                return self._matplotlib_to_reportlab_image(fig, width, height)
            else:
                # Blank 1x1 image (warned above) — still honour auto-scaling
                sw, sh = self._scale_dimensions(width, height)
                return _rl_image_from_data_uri(_BLANK_PNG_DATA_URI, sw * inch, sh * inch)
        except (ValueError, TypeError, AttributeError, OSError) as e:
            message = (
                f"placeholder chart rendering failed ({e}); returning a blank "
                f"1x1 placeholder image instead of {text!r}"
            )
            log.error(message)
            warnings.warn(message, UserWarning, stacklevel=3)
            # Return a minimal image — still honour auto-scaling
            sw, sh = self._scale_dimensions(width, height)
            return _rl_image_from_data_uri(_BLANK_PNG_DATA_URI, sw * inch, sh * inch)

    def create_chart_with_caption(self, chart: Image, caption: str,
                                caption_style: Optional[str] = None) -> List:
        """
        Create a chart with a caption below it.

        Args:
            chart: The chart image
            caption: Caption text
            caption_style: Style name for the caption

        Returns:
            List containing chart and caption
        """
        _require_reportlab()
        if caption_style is None:
            caption_style = 'Caption' if 'Caption' in self.styles else 'Normal'

        return [chart, Paragraph(_escape_paragraph(caption), self.styles[caption_style]), Spacer(1, 0.2 * inch)]

    def create_chart_section(self, title: str, charts: List[Image],
                           description: str = "", width: float = 6.0) -> List:
        """
        Create a complete chart section with title, description, and charts.

        Args:
            title: Section title
            charts: List of chart images
            description: Section description
            width: Maximum section width in inches. Charts exceeding this
                width are scaled down proportionally.

        Returns:
            List of flowables for the section
        """
        _require_reportlab()
        section = []

        # Add title
        if title:
            section.append(Paragraph(_escape_paragraph(title), self.styles['h2']))
            section.append(Spacer(1, 0.1 * inch))

        # Add description
        if description:
            section.append(Paragraph(_escape_paragraph(description), self.styles['BodyText']))
            section.append(Spacer(1, 0.2 * inch))

        # Add charts, scaling to fit width constraint
        max_width = width * inch
        for chart in charts:
            if hasattr(chart, 'drawWidth') and chart.drawWidth > max_width:
                scale = max_width / chart.drawWidth
                chart.drawWidth = max_width
                chart.drawHeight = chart.drawHeight * scale
            section.append(chart)
            section.append(Spacer(1, 0.2 * inch))

        return section

    def generate_chart_from_dataframe(self, df, chart_type: str = "bar",
                                    x_column: str = None, y_columns: List[str] = None,
                                    title: str = "", width: float = 6.0,
                                    height: float = 4.0, *,
                                    geo_data: Union['gpd.GeoDataFrame', str, Path, Dict, None] = None,
                                    key_on: str = None,
                                    x_label: str = None, y_label: str = None,
                                    x_tick_format: Any = None, y_tick_format: Any = None,
                                    value_labels: Any = "auto",
                                    max_xticks: int = None) -> Image:
        """
        Generate a chart from a pandas DataFrame.

        Args:
            df: Pandas DataFrame
            chart_type: Type of chart to create
            x_column: Column to use for X-axis labels
            y_columns: Columns to use for Y-axis data
            title: Chart title
            width: Chart width in inches
            height: Chart height in inches
            geo_data: Geometry for choropleth maps (GeoDataFrame, GeoJSON path
                or dictionary). Bivariate GeoDataFrames can supply their own geometry.
            key_on: GeoJSON feature property that a choropleth joins the data on
                (default ``feature.properties.geoid``); ignored for other chart
                types. ``None`` keeps ``create_choropleth_map``'s own default.
            x_label, y_label, x_tick_format, y_tick_format, value_labels,
                max_xticks: Presentation-standard options (#2044) forwarded to
                bar and line charts only (ignored for other chart types);
                ``value_labels`` applies to bar charts. All are opt-in with
                back-compatible defaults — see ``create_bar_chart`` /
                ``create_line_chart``.

        Returns:
            ReportLab Image object
        """
        try:
            common = dict(data=df, title=title, width=width, height=height)
            # Axis/tick options shared by bar and line; value_labels is bar-only.
            axis_opts = dict(x_label=x_label, y_label=y_label,
                             x_tick_format=x_tick_format, y_tick_format=y_tick_format,
                             max_xticks=max_xticks)
            value_column = y_columns[0] if y_columns else None
            if chart_type == "bar":
                return self.create_bar_chart(x_column=x_column, y_column=value_column,
                                             value_labels=value_labels, **axis_opts, **common)
            elif chart_type == "line":
                return self.create_line_chart(x_column=x_column, y_columns=y_columns,
                                              **axis_opts, **common)
            elif chart_type == "pie":
                return self.create_pie_chart(labels_column=x_column, values_column=value_column, **common)
            elif chart_type == "scatter":
                return self.create_scatter_plot(x_column=x_column, y_column=value_column, **common)
            elif chart_type == "heatmap":
                return self.create_heatmap(**common)
            elif chart_type == "choropleth":
                key_on_opt = {} if key_on is None else {"key_on": key_on}
                return self.create_choropleth_map(
                    geo_data=geo_data, location_column=x_column, value_column=value_column,
                    **key_on_opt, **common
                )
            elif chart_type == "bivariate_choropleth":
                if y_columns and len(y_columns) >= 2:
                    return self.create_bivariate_choropleth(
                        geo_data=geo_data, location_column=x_column,
                        value_column1=y_columns[0], value_column2=y_columns[1], **common
                    )
                else:
                    raise ValueError("Bivariate choropleth requires at least 2 value columns")
            else:
                return self.create_bar_chart(x_column=x_column, y_column=value_column,
                                             value_labels=value_labels, **axis_opts, **common)

        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
            raise RuntimeError(
                f"DataFrame Chart Error: {e}"
            ) from e

    def create_custom_chart(self, chart_config: Dict[str, Any],
                           width: float = 6.0, height: float = 4.0) -> Image:
        """
        Create a custom chart based on configuration.

        Args:
            chart_config: Chart type, data, title, and engine column names.
                Choropleth maps use geo_data, location_column and value_column,
                plus an optional key_on GeoJSON join selector;
                bivariate maps use geo_data, location_column and value_columns
                (a list of two column names). Line charts use y_columns (a list).
            width: Chart width in inches
            height: Chart height in inches

        Returns:
            ReportLab Image object
        """
        try:
            # Validate chart configuration
            required_keys = ['type', 'data']
            if not all(key in chart_config for key in required_keys):
                raise ValueError(f"Chart configuration missing required keys: {required_keys}")

            chart_type = chart_config['type']
            common = dict(data=chart_config['data'], title=chart_config.get('title', ''),
                          width=width, height=height)

            if chart_type == 'bar':
                return self.create_bar_chart(
                    x_column=chart_config.get('x_column'), y_column=chart_config.get('y_column'), **common
                )
            elif chart_type == 'line':
                return self.create_line_chart(
                    x_column=chart_config.get('x_column'), y_columns=chart_config.get('y_columns'), **common
                )
            elif chart_type == 'pie':
                return self.create_pie_chart(
                    labels_column=chart_config.get('labels_column'),
                    values_column=chart_config.get('values_column'), **common
                )
            elif chart_type == 'scatter':
                return self.create_scatter_plot(
                    x_column=chart_config.get('x_column'), y_column=chart_config.get('y_column'),
                    color_column=chart_config.get('color_column'), **common
                )
            elif chart_type == 'heatmap':
                return self.create_heatmap(
                    x_column=chart_config.get('x_column'), y_column=chart_config.get('y_column'),
                    value_column=chart_config.get('value_column'), **common
                )
            elif chart_type == 'choropleth':
                key_on_opt = ({} if chart_config.get('key_on') is None
                              else {"key_on": chart_config['key_on']})
                return self.create_choropleth_map(
                    geo_data=chart_config.get('geo_data'),
                    location_column=chart_config.get('location_column'),
                    value_column=chart_config.get('value_column'), **key_on_opt, **common
                )
            elif chart_type == 'bivariate_choropleth':
                if 'location_column' in chart_config and 'value_columns' in chart_config and len(chart_config['value_columns']) >= 2:
                    return self.create_bivariate_choropleth(
                        geo_data=chart_config.get('geo_data'),
                        location_column=chart_config['location_column'],
                        value_column1=chart_config['value_columns'][0],
                        value_column2=chart_config['value_columns'][1], **common
                    )
                else:
                    raise ValueError("Bivariate choropleth requires location_column and value_columns configuration")
            else:
                return self.create_bar_chart(
                    x_column=chart_config.get('x_column'), y_column=chart_config.get('y_column'), **common
                )

        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
            raise RuntimeError(
                f"Custom Chart Error: {e}"
            ) from e
