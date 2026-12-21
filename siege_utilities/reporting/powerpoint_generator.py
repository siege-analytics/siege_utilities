"""
PowerPoint generation utilities for siege_utilities reporting system.
Creates presentations from analytics data and report configurations.
"""

import io
import logging
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Dict, List, Any, Optional, Union
from datetime import datetime
import pandas as pd

from .client_branding import _slugify_client_name

try:
    from pptx import Presentation
    from pptx.util import Inches, Pt
    from pptx.enum.text import PP_ALIGN
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    PPTX_AVAILABLE = True
except ImportError:
    PPTX_AVAILABLE = False
    Presentation = None
    Inches = None
    Pt = None
    PP_ALIGN = None
    MSO_SHAPE_TYPE = None

# Data rows per table slide: at 0.4" per row, 12 rows plus the header fill the
# 5.5" the table may take below the title. Longer tables continue on
# "<title> (continued)" slides (#1607).
_TABLE_ROWS_PER_SLIDE = 12

log = logging.getLogger(__name__)

__all__ = [
    "PowerPointGenerator",
]


def _coerce_ppt_theme(theme: Any) -> Any:
    """Return a ``Theme`` from a ``Theme`` instance or a theme-name string.

    ``None`` passes through; a string is looked up with
    :func:`~siege_utilities.reporting.theming.get_theme`.
    """
    if theme is None:
        return None
    if isinstance(theme, str):
        from .theming import get_theme
        return get_theme(theme)
    return theme


# Chart positions for each chart slide layout, as (left, top, width, height)
# in inches. A layout holds as many charts as it has positions; further
# charts continue on "<title> (continued)" slides with the same layout.
_CHART_LAYOUT_POSITIONS = {
    'single_chart': [(1.0, 2.0, 8.0, 5.0)],
    'two_charts': [(0.5, 2.0, 4.0, 4.0), (5.5, 2.0, 4.0, 4.0)],
    'grid': [(0.5, 2.0, 3.5, 2.5), (4.5, 2.0, 3.5, 2.5),
             (0.5, 4.8, 3.5, 2.5), (4.5, 4.8, 3.5, 2.5)],
}


def _chart_layout_positions(layout: str) -> List[tuple]:
    """Return the chart positions for a chart slide layout.

    Raises:
        ValueError: the layout is not one of the chart slide layouts.
    """
    if not isinstance(layout, str) or layout not in _CHART_LAYOUT_POSITIONS:
        raise ValueError(
            f"Unknown chart slide layout {layout!r}; expected one of "
            f"{', '.join(repr(name) for name in _CHART_LAYOUT_POSITIONS)}"
        )
    return _CHART_LAYOUT_POSITIONS[layout]


def _chart_list(charts: Any, title: str) -> list:
    """Return a chart slide's charts as a list; None means no charts.

    A string, bytes or mapping is one item, not a list of charts, so it is
    rejected rather than split into characters or keys.

    Raises:
        ValueError: ``charts`` is not a list, tuple or None.
    """
    if charts is None:
        return []
    if not isinstance(charts, (list, tuple)):
        raise ValueError(
            f"Invalid content for chart slide {title!r}: expected a list, tuple or None "
            f"under 'charts', got {type(charts).__name__}"
        )
    return list(charts)


def _describe_item(item: Any) -> str:
    """Name an unexpected chart or map item for a log message.

    Gives a mapping's sorted keys, or any other object's type name, never
    their values, as report_generator.py does.
    """
    if isinstance(item, Mapping):
        return f"mapping with keys {sorted(str(key) for key in item)}"
    return f"{type(item).__name__} object"


class PowerPointGenerator:
    """
    Generates PowerPoint presentations from analytics data and report configurations.
    Requires python-pptx package for PowerPoint generation.

    Internal-helper convention (writing-code:11): private ``_add_*_slide``
    methods return the python-pptx ``Slide`` object they added. Public
    ``create_*_presentation`` methods log at INFO when the presentation
    is saved (floor (b) for the whole flow). The combination satisfies
    writing-code:11 floor for both the per-slide and the per-presentation
    observation level: a caller can confirm a specific slide was added
    by inspecting the return value, and an auditor can confirm a
    presentation was emitted by greping logs.
    """

    def __init__(self, client_name: str, output_dir: Optional[Path] = None,
                 theme: Optional[Any] = None, asset_registry: Optional[Any] = None):
        """
        Initialize the PowerPoint generator.

        Args:
            client_name: Name of the client for branding
            output_dir: Directory for output presentations
            theme: Optional :class:`~siege_utilities.reporting.theming.theme.Theme`
                or theme-name string. When given, its ``logo`` and
                ``brand_mark`` asset keys are resolved to local files through
                the design-asset registry and placed on the title slide.
            asset_registry: Optional
                :class:`~siege_utilities.reporting.theming.assets.AssetRegistry`
                used to resolve the theme's asset keys. Defaults to the bundled
                registry (configurable via ``SIEGE_DESIGN_ASSETS_*`` env vars).
        """
        if not PPTX_AVAILABLE:
            raise ImportError("python-pptx package is required for PowerPoint generation. Install with: pip install python-pptx")

        self.client_name = client_name
        # Slugify the client name once for use in output filenames. Builds
        # from raw ``client_name`` used to leave punctuation untouched, so a
        # name like "A/B Partners" produced a nested path (FileNotFoundError)
        # and could escape ``output_dir`` (#1597).
        self._client_slug = _slugify_client_name(client_name)
        self.output_dir = output_dir or Path.cwd() / "presentations"
        self.output_dir.mkdir(parents=True, exist_ok=True)

        # Resolve the theme's brand assets (logo / brand mark) to local files
        # once, up front; the title slide places the logo when present.
        self.theme = _coerce_ppt_theme(theme)
        self.theme_logo_path: Optional[Path] = None
        self.theme_brand_mark_path: Optional[Path] = None
        if self.theme is not None:
            from .theming.assets import resolve_theme_assets
            resolved = resolve_theme_assets(self.theme, registry=asset_registry)
            self.theme_logo_path = resolved.get("logo")
            self.theme_brand_mark_path = resolved.get("brand_mark")

        # Default slide layouts
        self.slide_layouts = {
            'title': 0,
            'content': 1,
            'section_header': 2,
            'two_content': 3,
            'comparison': 4,
            'title_only': 5,
            'blank': 6
        }

    def rebrand(self, *, theme: Optional[Any] = None,
                asset_registry: Optional[Any] = None) -> "PowerPointGenerator":
        """Re-apply the theme so this generator can emit ANOTHER branded
        presentation from the same authored content, without reconstruction
        (#2298).

        Mirrors :meth:`ReportGenerator.rebrand`: it makes ``theme`` a
        render-time choice for PowerPoint too. Build the content once, then
        ``gen.rebrand(theme=client_b)`` and re-run the same
        ``create_*_presentation`` call to get the client-B-branded version.
        The resolution is identical to construction (theme -> logo /
        brand-mark asset keys), so a rebranded generator matches a freshly
        constructed one. Passing ``theme=None`` clears any themed assets
        (an unbranded presentation). Returns ``self`` for chaining.
        """
        self.theme = _coerce_ppt_theme(theme)
        self.theme_logo_path = None
        self.theme_brand_mark_path = None
        if self.theme is not None:
            from .theming.assets import resolve_theme_assets
            resolved = resolve_theme_assets(self.theme, registry=asset_registry)
            self.theme_logo_path = resolved.get("logo")
            self.theme_brand_mark_path = resolved.get("brand_mark")
        return self

    def _presentation_path(self, kind: str) -> Path:
        """Build a collision-free output path for a ``.pptx`` presentation.

        The filename is ``{client_slug}_{kind}_presentation_{ts}_{uuid}.pptx``.
        Second-resolution timestamps alone collided when two presentations
        were generated in the same second (cron batches), silently
        overwriting the first; the uuid fragment makes the path unique at
        sub-second cadence while the timestamp keeps it sortable. ``kind``
        (which may be a caller-supplied presentation ``type``) is slugified so
        it cannot inject path separators or escape ``output_dir`` (#1597).
        """
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        suffix = uuid.uuid4().hex[:8]
        kind_slug = _slugify_client_name(kind) if kind else "custom"
        filename = f"{self._client_slug}_{kind_slug}_presentation_{timestamp}_{suffix}.pptx"
        return self.output_dir / filename

    def create_analytics_presentation(self, report_data: Dict[str, Any],
                                   presentation_title: str = "",
                                   include_charts: bool = True,
                                   include_tables: bool = True) -> Path:
        """
        Create a PowerPoint presentation from analytics data.
        
        Args:
            report_data: Dictionary containing report data
            presentation_title: Title of the presentation
            include_charts: Whether to include charts
            include_tables: Whether to include data tables
            
        Returns:
            Path to the generated PowerPoint file
        """
        try:
            output_path = self._presentation_path("analytics")
            
            # Create presentation
            prs = Presentation()
            
            # Add title slide
            self._add_title_slide(prs, presentation_title or f"{self.client_name} Analytics Report")
            
            # Add executive summary slide
            if 'executive_summary' in report_data:
                self._add_executive_summary_slide(prs, report_data['executive_summary'])
            
            # Add metrics slide
            if 'metrics' in report_data:
                self._add_metrics_slide(prs, report_data['metrics'])
            
            # Add charts slides
            if include_charts and 'charts' in report_data:
                self._add_charts_slides(prs, report_data['charts'])
            
            # Add tables slides
            if include_tables and 'tables' in report_data:
                self._add_tables_slides(prs, report_data['tables'])
            
            # Add insights slide
            if 'insights' in report_data:
                self._add_insights_slide(prs, report_data['insights'])
            
            # Save presentation
            prs.save(str(output_path))
            
            log.info(f"PowerPoint presentation created: {output_path}")
            return output_path
            
        except Exception as e:
            log.error(f"Error creating PowerPoint presentation: {e}")
            raise

    def create_performance_presentation(self, performance_data: Dict[str, Any],
                                     metrics: List[str],
                                     presentation_title: str = "") -> Path:
        """
        Create a performance metrics presentation.
        
        Args:
            performance_data: Dictionary containing performance metrics
            metrics: List of metrics to include
            presentation_title: Custom title for the presentation
            
        Returns:
            Path to the generated PowerPoint file
        """
        try:
            # Generate filename
            output_path = self._presentation_path("performance")
            
            # Create presentation
            prs = Presentation()
            
            # Add title slide
            title = presentation_title or f"{self.client_name} Performance Report"
            self._add_title_slide(prs, title)
            
            # Add performance overview slide
            if 'overview' in performance_data:
                self._add_performance_overview_slide(prs, performance_data['overview'])
            
            # Add metrics breakdown slide
            self._add_metrics_breakdown_slide(prs, performance_data, metrics)
            
            # Add trends slides
            if 'trends' in performance_data:
                self._add_trends_slides(prs, performance_data['trends'])
            
            # Add recommendations slide
            if 'recommendations' in performance_data:
                self._add_recommendations_slide(prs, performance_data['recommendations'])
            
            # Save presentation
            prs.save(str(output_path))
            
            log.info(f"Performance PowerPoint presentation created: {output_path}")
            return output_path
            
        except Exception as e:
            log.error(f"Error creating performance PowerPoint presentation: {e}")
            raise

    def create_custom_presentation(self, presentation_config: Dict[str, Any]) -> Path:
        """
        Create a custom PowerPoint presentation based on configuration.
        
        Args:
            presentation_config: Complete presentation configuration
            
        Returns:
            Path to the generated PowerPoint file
        """
        try:
            # Generate filename
            presentation_type = presentation_config.get('type', 'custom')
            output_path = self._presentation_path(presentation_type)
            
            # Create presentation
            prs = Presentation()
            
            # Add title slide
            title = presentation_config.get('title', f"{self.client_name} Presentation")
            self._add_title_slide(prs, title)
            
            # Add custom slides
            slides = presentation_config.get('slides', [])
            for slide_config in slides:
                slide_type = slide_config.get('type', 'content')
                
                if slide_type == 'content':
                    self._add_content_slide(prs, slide_config)
                elif slide_type == 'chart':
                    self._add_chart_slide(prs, slide_config)
                elif slide_type == 'table':
                    self._add_table_slide(prs, slide_config)
                elif slide_type == 'image':
                    self._add_image_slide(prs, slide_config)
                elif slide_type == 'comparison':
                    self._add_comparison_slide(prs, slide_config)
            
            # Save presentation
            prs.save(str(output_path))
            
            log.info(f"Custom PowerPoint presentation created: {output_path}")
            return output_path
            
        except Exception as e:
            log.error(f"Error creating custom PowerPoint presentation: {e}")
            raise

    def create_comprehensive_presentation(self, title: str, author: str = None,
                                        client: str = None, presentation_type: str = "analysis",
                                        sections: List[Dict] = None,
                                        slide_layouts: Dict[str, str] = None,
                                        include_toc: bool = True,
                                        include_agenda: bool = True) -> Dict[str, Any]:
        """
        Create a comprehensive PowerPoint presentation with full slide structure.
        
        Args:
            title: Presentation title
            author: Presentation author
            client: Client name
            presentation_type: Type of presentation
            sections: List of presentation sections. The table of contents
                and agenda slides list the titles of these sections, fixed
                when this method runs; slides added afterwards with the
                ``add_*_slide`` methods are not listed. A warning is logged
                when either slide is requested and no sections are given.
            slide_layouts: Custom slide layouts for different section types
            include_toc: Include table of contents slide
            include_agenda: Include agenda slide

        Returns:
            Dictionary containing complete presentation structure
        """
        sections = sections or []
        slide_layouts = slide_layouts or {}

        if not sections and (include_toc or include_agenda):
            requested = " and ".join(
                name for name, wanted in (("table of contents", include_toc), ("agenda", include_agenda)) if wanted
            )
            log.warning(
                f"Presentation {title!r}: no sections were given, so the {requested} will have no entries. "
                f"They list only the sections passed to create_comprehensive_presentation, "
                f"not slides added later with the add_*_slide methods."
            )

        presentation_structure = {
            'title': title,
            'type': 'comprehensive_presentation',
            'metadata': {
                'author': author or 'Siege Analytics',
                'client': client,
                'presentation_type': presentation_type,
                'created_date': datetime.now().isoformat(),
                'version': '1.0'
            },
            'slide_structure': {
                'include_toc': include_toc,
                'include_agenda': include_agenda,
                'slide_layouts': slide_layouts
            },
            'sections': [
                {
                    'type': 'title_slide',
                    'title': title,
                    'subtitle': f"{presentation_type.title()} Presentation",
                    'author': author or 'Siege Analytics',
                    'client': client,
                    'date': datetime.now().strftime('%B %d, %Y'),
                    'level': 0
                }
            ]
        }
        
        # Add table of contents if requested
        if include_toc:
            presentation_structure['sections'].append({
                'type': 'table_of_contents',
                'title': 'Table of Contents',
                'content': self._generate_toc_content(sections),
                'level': 0
            })
        
        # Add agenda if requested
        if include_agenda:
            presentation_structure['sections'].append({
                'type': 'agenda',
                'title': 'Agenda',
                'content': self._generate_agenda_content(sections),
                'level': 0
            })
        
        # Add main sections
        for section in sections:
            section['level'] = section.get('level', 1)
            presentation_structure['sections'].append(section)
        
        return presentation_structure

    def add_slide_section(self, presentation_content: Dict[str, Any], section_type: str,
                          title: str, content: Any, level: int = 1,
                          slide_layout: str = "default",
                          notes: str = None) -> Dict[str, Any]:
        """
        Add a new slide section to an existing presentation.
        
        Args:
            presentation_content: Existing presentation content
            section_type: Type of slide section
            title: Slide title
            content: Slide content
            level: Section level (0=main, 1=section, 2=subsection)
            slide_layout: Custom slide layout
            notes: Speaker notes for the slide
            
        Returns:
            Updated presentation content
        """
        new_section = {
            'type': section_type,
            'title': title,
            'content': content,
            'level': level,
            'slide_layout': slide_layout,
            'notes': notes
        }
        
        if 'sections' not in presentation_content:
            presentation_content['sections'] = []
        
        presentation_content['sections'].append(new_section)
        return presentation_content

    def add_text_slide(self, presentation_content: Dict[str, Any], title: str,
                        text_content: str, level: int = 1,
                        text_style: str = "body", bullet_points: bool = True) -> Dict[str, Any]:
        """
        Add a text slide to the presentation.
        
        Args:
            presentation_content: Existing presentation content
            title: Slide title
            text_content: Text content
            level: Section level
            text_style: Text styling
            bullet_points: Use bullet points for text
            
        Returns:
            Updated presentation content
        """
        content = {
            'text': text_content,
            'style': text_style,
            'bullet_points': bullet_points
        }

        return self.add_slide_section(presentation_content, 'text_slide', title, content, level)

    def add_chart_slide(self, presentation_content: Dict[str, Any], title: str,
                        charts: List[Any], description: str = "",
                        level: int = 1, layout: str = "single_chart") -> Dict[str, Any]:
        """
        Add a chart slide to the presentation.
        
        Args:
            presentation_content: Existing presentation content
            title: Slide title
            charts: List of chart images
            description: Slide description
            level: Section level
            layout: Chart layout: 'single_chart' (one chart), 'two_charts'
                (side by side) or 'grid' (2x2). Charts beyond what the
                layout holds continue on "<title> (continued)" slides.

        Returns:
            Updated presentation content

        Raises:
            ValueError: ``layout`` is not one of the chart slide layouts, or
                ``charts`` is not a list, tuple or None.
        """
        _chart_layout_positions(layout)
        _chart_list(charts, title)
        content = {
            'charts': charts,
            'description': description,
            'layout': layout
        }

        return self.add_slide_section(presentation_content, 'chart_slide', title, content, level)

    def add_map_slide(self, presentation_content: Dict[str, Any], title: str,
                      maps: List[Any], map_type: str = "choropleth",
                      description: str = "", level: int = 1) -> Dict[str, Any]:
        """
        Add a map slide to the presentation.
        
        Args:
            presentation_content: Existing presentation content
            title: Slide title
            maps: List of map images
            map_type: Type of maps
            description: Slide description
            level: Section level
            
        Returns:
            Updated presentation content
        """
        content = {
            'maps': maps,
            'map_type': map_type,
            'description': description
        }

        return self.add_slide_section(presentation_content, 'map_slide', title, content, level)

    def add_table_slide(self, presentation_content: Dict[str, Any], title: str,
                        table_data: Union[List[List], pd.DataFrame],
                        headers: List[str] = None, level: int = 1,
                        table_style: str = "default",
                        sort_by: Optional[Union[int, str]] = None,
                        sort_order: str = "asc") -> Dict[str, Any]:
        """
        Add a table slide to the presentation.

        Args:
            presentation_content: Existing presentation content
            title: Slide title
            table_data: Table data (list of lists or DataFrame)
            headers: Column headers
            level: Section level
            table_style: Table styling
            sort_by: Column index or header name to sort by.
                None preserves existing order.
            sort_order: ``'asc'`` or ``'desc'``.

        Returns:
            Updated presentation content
        """
        from siege_utilities.reporting.table_utils import sort_table_data

        # Convert DataFrame to list format if needed
        if hasattr(table_data, 'to_dict'):
            if headers is None:
                headers = table_data.columns.tolist()
            table_data = [headers] + table_data.values.tolist()
        elif headers and table_data:
            table_data = [headers] + table_data

        if sort_by is not None:
            # As in ReportGenerator.add_table_section: a header row was
            # prepended exactly when headers is set (#1602).
            table_data = sort_table_data(
                table_data, sort_by=sort_by, sort_order=sort_order,
                has_header=bool(headers),
            )

        content = {
            'data': table_data,
            'headers': headers,
            'style': table_style
        }

        return self.add_slide_section(presentation_content, 'table_slide', title, content, level)

    def add_comparison_slide(self, presentation_content: Dict[str, Any], title: str,
                            comparison_data: Dict[str, Any], level: int = 1) -> Dict[str, Any]:
        """
        Add a comparison slide to the presentation.
        
        Args:
            presentation_content: Existing presentation content
            title: Slide title
            comparison_data: Data for comparison (before/after, options, etc.)
            level: Section level
            
        Returns:
            Updated presentation content
        """
        return self.add_slide_section(presentation_content, 'comparison_slide', title, comparison_data, level)

    def add_summary_slide(self, presentation_content: Dict[str, Any], title: str,
                          key_points: List[str], level: int = 1) -> Dict[str, Any]:
        """
        Add a summary slide to the presentation.
        
        Args:
            presentation_content: Existing presentation content
            title: Slide title
            key_points: List of key points to summarize
            level: Section level
            
        Returns:
            Updated presentation content
        """
        content = {
            'key_points': key_points
        }

        return self.add_slide_section(presentation_content, 'summary_slide', title, content, level)

    def generate_powerpoint_presentation(self, presentation_content: Dict[str, Any],
                                       output_path: str) -> Path:
        """
        Generate a comprehensive PowerPoint presentation from a structure dict.

        Consistent with sibling ``create_*_presentation`` methods (per
        writing-code:13): returns ``Path`` on success and raises on
        failure. The previous bool-return contract conflicted with the
        sibling family's raise-on-failure contract and forced callers
        of the PowerPointGenerator class to handle two failure-indication
        mechanisms across methods that looked similar.

        Args:
            presentation_content: Presentation content structure (a Dict
                produced by ``create_comprehensive_presentation`` + the
                ``add_*_slide`` builders).
            output_path: Output PowerPoint file path.

        Returns:
            Path to the saved .pptx file.

        Raises:
            Exception: any python-pptx or filesystem error during slide
                construction or save. Caller pattern-matches on the
                exception type, not on a boolean.
        """
        try:
            prs = Presentation()

            # Apply template if specified
            template_path = presentation_content.get('template_path')
            if template_path and Path(template_path).exists():
                prs = Presentation(template_path)

            # Process each section
            for section in presentation_content.get('sections', []):
                slide = self._create_slide_from_section(section, prs)
                if section.get('notes'):
                    notes_slide = slide.notes_slide
                    notes_slide.notes_text_frame.text = section['notes']

            prs.save(output_path)
            log.info(f"PowerPoint presentation generated successfully: {output_path}")
            return Path(output_path)

        except Exception as e:
            log.error(f"Error generating PowerPoint presentation: {e}")
            raise

    def _add_title_slide(self, prs: Presentation, title: str) -> Any:
        """Add a title slide. Returns the added Slide for caller inspection."""
        slide_layout = prs.slide_layouts[self.slide_layouts['title']]
        slide = prs.slides.add_slide(slide_layout)

        # Set title
        title_shape = slide.shapes.title
        title_shape.text = title

        # Set subtitle
        subtitle_shape = slide.placeholders[1]
        subtitle_shape.text = f"Generated on {datetime.now().strftime('%B %d, %Y')}\n{self.client_name}"

        # Place the themed brand logo (top-left) when a theme resolved one.
        if self.theme_logo_path is not None and Inches is not None:
            logo = Path(self.theme_logo_path)
            if logo.is_file():
                slide.shapes.add_picture(
                    str(logo), Inches(0.4), Inches(0.3), height=Inches(0.8)
                )

        # Apply formatting
        self._format_title_slide(slide)
        return slide

    def _add_executive_summary_slide(self, prs: Presentation, summary: str) -> Any:
        """Add an executive summary slide. Returns the added Slide."""
        slide_layout = prs.slide_layouts[self.slide_layouts['content']]
        slide = prs.slides.add_slide(slide_layout)

        # Set title
        title_shape = slide.shapes.title
        title_shape.text = "Executive Summary"

        # Set content
        content_shape = slide.placeholders[1]
        content_shape.text = summary

        # Apply formatting
        self._format_content_slide(slide)
        return slide

    def _add_metrics_slide(self, prs: Presentation, metrics: Dict[str, Any]) -> Any:
        """Add a metrics slide with key performance indicators. Returns the Slide."""
        slide_layout = prs.slide_layouts[self.slide_layouts['two_content']]
        slide = prs.slides.add_slide(slide_layout)
        
        # Set title
        title_shape = slide.shapes.title
        title_shape.text = "Key Performance Indicators"
        
        # Add metrics to left content area
        left_content = slide.placeholders[1]
        metrics_text = ""
        
        for metric_name, metric_data in list(metrics.items())[:5]:  # Limit to 5 metrics
            if isinstance(metric_data, dict):
                value = metric_data.get('value', 'N/A')
                status = metric_data.get('status', 'N/A')
                metrics_text += f"• {metric_name}: {value} ({status})\n"
            else:
                metrics_text += f"• {metric_name}: {metric_data}\n"
        
        left_content.text = metrics_text
        
        # Add additional metrics to right content area if available
        if len(metrics) > 5:
            right_content = slide.placeholders[2]
            additional_metrics_text = ""
            
            for metric_name, metric_data in list(metrics.items())[5:]:
                if isinstance(metric_data, dict):
                    value = metric_data.get('value', 'N/A')
                    status = metric_data.get('status', 'N/A')
                    additional_metrics_text += f"• {metric_name}: {value} ({status})\n"
                else:
                    additional_metrics_text += f"• {metric_name}: {metric_data}\n"
            
            right_content.text = additional_metrics_text

        # Apply formatting
        self._format_content_slide(slide)
        return slide

    def _add_image_content_slide(self, prs: Presentation, title: str, image: Any,
                                 kind: str, caption: Optional[str] = None) -> Any:
        """Add a slide holding one embedded image, and an optional caption.

        The image goes through ``_add_chart_to_slide``, so it may be a mapping
        with ``image_path`` (or ``path``), an image path, or a chart engine
        image. If nothing can be embedded (no image was given, the file does
        not exist, or the object is not an image), raises ``ValueError``
        naming the slide, instead of showing a placeholder (#1607).

        Returns:
            The added Slide.
        """
        slide = prs.slides.add_slide(prs.slide_layouts[self.slide_layouts['title_only']])
        slide.shapes.title.text = title
        picture_height = Inches(4.6) if caption else Inches(5.3)
        shape = self._add_chart_to_slide(image, slide, Inches(0.5), Inches(1.6),
                                         Inches(9.0), picture_height, kind=kind)
        if shape.shape_type != MSO_SHAPE_TYPE.PICTURE:
            raise ValueError(
                f"{kind} slide {title!r} has no image to embed: give an existing "
                f"image file as 'image_path' (or an image path, or a chart engine "
                f"image); placeholder slides are not generated"
            )
        if caption:
            box = slide.shapes.add_textbox(Inches(0.5), Inches(6.4), Inches(9.0), Inches(0.6))
            box.text_frame.word_wrap = True
            box.text_frame.text = str(caption)
            for paragraph in box.text_frame.paragraphs:
                paragraph.font.size = Pt(14)
        return slide

    def _add_charts_slides(self, prs: Presentation, charts: List[Dict[str, Any]]) -> List[Any]:
        """Add one slide per chart, embedding its ``image_path``.

        Raises ``ValueError`` for a chart with no image to embed (#1607).
        Returns the list of added Slides.
        """
        return [
            self._add_image_content_slide(prs, chart_config.get('title', f'Chart {i+1}'),
                                          chart_config, "Chart")
            for i, chart_config in enumerate(charts)
        ]

    def _add_paginated_table(self, prs: Presentation, title: str,
                             headers: List[Any], data: List[Any]) -> List[Any]:
        """Add a table, continuing on ``"<title> (continued)"`` slides.

        Each slide holds the header row and up to ``_TABLE_ROWS_PER_SLIDE``
        data rows, so a long table never runs off the slide (#1607). With
        no headers or no data, adds a title-only slide.

        Returns:
            The list of added Slides, in order.

        Raises:
            ValueError: A row has more values than there are headers; the
                extra values used to be dropped silently.
        """
        for row_number, row_data in enumerate(data, 1):
            if len(row_data) > len(headers):
                raise ValueError(
                    f"Table {title!r}: row {row_number} has {len(row_data)} values "
                    f"but there are {len(headers)} headers"
                )

        layout = prs.slide_layouts[self.slide_layouts['title_only']]
        if not headers or not data:
            slide = prs.slides.add_slide(layout)
            slide.shapes.title.text = title
            return [slide]

        added: List[Any] = []
        for start in range(0, len(data), _TABLE_ROWS_PER_SLIDE):
            page = data[start:start + _TABLE_ROWS_PER_SLIDE]
            slide = prs.slides.add_slide(layout)
            slide.shapes.title.text = title if start == 0 else f"{title} (continued)"

            rows = len(page) + 1
            table_shape = slide.shapes.add_table(
                rows, len(headers),
                Inches(0.5), Inches(1.8),
                Inches(9.0), Inches(0.4 * rows),
            ).table

            for col_idx, header in enumerate(headers):
                cell = table_shape.cell(0, col_idx)
                cell.text = str(header)
                for paragraph in cell.text_frame.paragraphs:
                    paragraph.font.size = Pt(11)
                    paragraph.font.bold = True

            for row_idx, row_data in enumerate(page):
                for col_idx, value in enumerate(row_data):
                    cell = table_shape.cell(row_idx + 1, col_idx)
                    cell.text = str(value)
                    for paragraph in cell.text_frame.paragraphs:
                        paragraph.font.size = Pt(10)
            added.append(slide)
        return added

    def _add_tables_slides(self, prs: Presentation, tables: List[Dict[str, Any]]) -> List[Any]:
        """Add slides with rendered data tables. Returns the list of added Slides.

        A long table continues on further slides; see ``_add_paginated_table``.
        """
        added: List[Any] = []
        for i, table_config in enumerate(tables):
            added.extend(self._add_paginated_table(
                prs, table_config.get('title', f'Table {i+1}'),
                table_config.get('headers', []), table_config.get('data', []),
            ))
        return added

    def _add_insights_slide(self, prs: Presentation, insights: List[str]) -> Any:
        """Add an insights and recommendations slide. Returns the Slide."""
        slide_layout = prs.slide_layouts[self.slide_layouts['content']]
        slide = prs.slides.add_slide(slide_layout)

        # Set title
        title_shape = slide.shapes.title
        title_shape.text = "Key Insights & Recommendations"

        # Set content
        content_shape = slide.placeholders[1]
        insights_text = ""

        for i, insight in enumerate(insights, 1):
            insights_text += f"{i}. {insight}\n\n"

        content_shape.text = insights_text

        # Apply formatting
        self._format_content_slide(slide)
        return slide

    def _add_performance_overview_slide(self, prs: Presentation, overview: str) -> Any:
        """Add a performance overview slide. Returns the added Slide."""
        slide_layout = prs.slide_layouts[self.slide_layouts['content']]
        slide = prs.slides.add_slide(slide_layout)
        
        # Set title
        title_shape = slide.shapes.title
        title_shape.text = "Performance Overview"
        
        # Set content
        content_shape = slide.placeholders[1]
        content_shape.text = overview

        # Apply formatting
        self._format_content_slide(slide)
        return slide

    def _add_metrics_breakdown_slide(self, prs: Presentation, performance_data: Dict[str, Any], metrics: List[str]) -> Any:
        """Add a metrics breakdown slide. Returns the added Slide."""
        slide_layout = prs.slide_layouts[self.slide_layouts['comparison']]
        slide = prs.slides.add_slide(slide_layout)
        
        # Set title
        title_shape = slide.shapes.title
        title_shape.text = "Metrics Breakdown"
        
        # Add metrics to left content area
        left_content = slide.placeholders[1]
        left_metrics_text = ""
        
        for metric in metrics[:len(metrics)//2]:
            if metric in performance_data:
                metric_data = performance_data[metric]
                if isinstance(metric_data, dict):
                    current = metric_data.get('current', 'N/A')
                    target = metric_data.get('target', 'N/A')
                    left_metrics_text += f"• {metric}:\n  Current: {current}\n  Target: {target}\n\n"
                else:
                    left_metrics_text += f"• {metric}: {metric_data}\n\n"
        
        left_content.text = left_metrics_text
        
        # Add remaining metrics to right content area
        right_content = slide.placeholders[2]
        right_metrics_text = ""
        
        for metric in metrics[len(metrics)//2:]:
            if metric in performance_data:
                metric_data = performance_data[metric]
                if isinstance(metric_data, dict):
                    current = metric_data.get('current', 'N/A')
                    target = metric_data.get('target', 'N/A')
                    right_metrics_text += f"• {metric}:\n  Current: {current}\n  Target: {target}\n\n"
                else:
                    right_metrics_text += f"• {metric}: {metric_data}\n\n"
        
        right_content.text = right_metrics_text

        # Apply formatting
        self._format_content_slide(slide)
        return slide

    def _add_trends_slides(self, prs: Presentation, trends: Dict[str, Any]) -> List[Any]:
        """Add one ``"<name> Trend"`` slide per trend, embedding its chart image.

        Each value is the trend's chart: an image path, a mapping with
        ``image_path``, or a chart engine image. A value with no image to
        embed raises ``ValueError`` (#1607). Returns the list of added Slides.
        """
        return [
            self._add_image_content_slide(prs, f"{trend_name} Trend", trend_data, "Trend")
            for trend_name, trend_data in trends.items()
        ]

    def _add_recommendations_slide(self, prs: Presentation, recommendations: List[str]) -> Any:
        """Add a recommendations slide. Returns the added Slide."""
        slide_layout = prs.slide_layouts[self.slide_layouts['content']]
        slide = prs.slides.add_slide(slide_layout)
        
        # Set title
        title_shape = slide.shapes.title
        title_shape.text = "Recommendations"
        
        # Set content
        content_shape = slide.placeholders[1]
        recommendations_text = ""
        
        for i, recommendation in enumerate(recommendations, 1):
            recommendations_text += f"{i}. {recommendation}\n\n"
        
        content_shape.text = recommendations_text

        # Apply formatting
        self._format_content_slide(slide)
        return slide

    def _add_content_slide(self, prs: Presentation, slide_config: Dict[str, Any]) -> Any:
        """Add a content slide. Returns the added Slide.

        Raises ``ValueError`` when the config has no ``content``, instead of
        writing placeholder text (#1607).
        """
        title = slide_config.get('title', 'Content Slide')
        if slide_config.get('content') is None:
            raise ValueError(f"Content slide {title!r} has no 'content'")
        slide_layout = prs.slide_layouts[self.slide_layouts['content']]
        slide = prs.slides.add_slide(slide_layout)

        # Set title
        title_shape = slide.shapes.title
        title_shape.text = title

        # Set content
        content_shape = slide.placeholders[1]
        content_shape.text = slide_config['content']

        # Apply formatting
        self._format_content_slide(slide)
        return slide

    def _add_chart_slide(self, prs: Presentation, slide_config: Dict[str, Any]) -> Any:
        """Add a chart slide embedding ``image_path``, with its ``caption``.

        Raises ``ValueError`` when there is no image to embed (#1607).
        Returns the added Slide.
        """
        return self._add_image_content_slide(
            prs, slide_config.get('title', 'Chart Slide'), slide_config, "Chart",
            caption=slide_config.get('caption'),
        )

    def _add_table_slide(self, prs: Presentation, slide_config: Dict[str, Any]) -> Any:
        """Add a table slide with an actual rendered table.

        A long table continues on further slides; see ``_add_paginated_table``.
        Returns the first added Slide.
        """
        return self._add_paginated_table(
            prs, slide_config.get('title', 'Table Slide'),
            slide_config.get('headers', []), slide_config.get('data', []),
        )[0]

    def _add_image_slide(self, prs: Presentation, slide_config: Dict[str, Any]) -> Any:
        """Add an image slide embedding ``image_path``, with its ``caption``.

        Raises ``ValueError`` when there is no image to embed (#1607).
        Returns the added Slide.
        """
        return self._add_image_content_slide(
            prs, slide_config.get('title', 'Image Slide'), slide_config, "Image",
            caption=slide_config.get('caption'),
        )

    def _add_comparison_slide(self, prs: Presentation, slide_config: Dict[str, Any]) -> Any:
        """Add a comparison slide with two-column layout using textboxes. Returns the added Slide."""
        slide_layout = prs.slide_layouts[self.slide_layouts['title_only']]
        slide = prs.slides.add_slide(slide_layout)

        # Set title
        title_shape = slide.shapes.title
        title_shape.text = slide_config.get('title', 'Comparison Slide')

        left_text = slide_config.get('left_content', 'Left content')
        right_text = slide_config.get('right_content', 'Right content')

        # Left column textbox
        left_box = slide.shapes.add_textbox(
            Inches(0.5), Inches(2.0), Inches(4.0), Inches(4.5),
        )
        left_tf = left_box.text_frame
        left_tf.word_wrap = True
        left_tf.text = left_text
        for paragraph in left_tf.paragraphs:
            paragraph.font.size = Pt(14)

        # Right column textbox
        right_box = slide.shapes.add_textbox(
            Inches(5.5), Inches(2.0), Inches(4.0), Inches(4.5),
        )
        right_tf = right_box.text_frame
        right_tf.word_wrap = True
        right_tf.text = right_text
        for paragraph in right_tf.paragraphs:
            paragraph.font.size = Pt(14)
        return slide

    def _add_chart_to_slide(self, chart_config, slide, left, top, width, height,
                            kind: str = "Chart") -> Any:
        """Add a chart or map to a slide, either as an embedded image or text description.

        A dict with only 'title'/'type' keys is described in a labeled
        textbox. Anything else that cannot be embedded, such as an image
        path that does not exist, a dict whose 'image_path' or 'path' is
        empty, a ReportLab Image without embedded image data, or an object
        that is none of these, also gets the labeled textbox, and a warning
        naming the slide title is logged so the placeholder is never silent.
        The warning names a missing path; for anything else it gives the
        type name, or a mapping's sorted keys, never the values.

        Args:
            chart_config: dict with 'image_path' (str/Path) or 'title'/'type'
                keys, an image path (str/Path), or a ReportLab Image as
                returned by the chart and map engines, whose ``filename``
                holds the PNG as a base64 data URI
            slide: pptx Slide object
            left, top, width, height: position/size in EMU or Inches
            kind: label for the placeholder textbox, e.g. "Chart" or "Map"

        Returns:
            The added shape (python-pptx Picture when an image was embedded,
            else the fallback textbox). Per writing-code:11 floor (a):
            distinguishes 'embedded image' from 'fallback textbox' for the
            caller without requiring a separate side-channel.

        Raises:
            OSError: the image file exists but cannot be opened (the original
                error, which names the file) or decoded (the original type,
                e.g. PIL's UnidentifiedImageError, with the file and the
                slide title added to the message).
            ValueError: the image is in a format PowerPoint does not accept,
                or a ReportLab Image's data URI is not valid base64; the
                message names the file, if any, and the slide title. When raised
                while generating a presentation, ``_create_slide_from_section``
                wraps it in a RuntimeError that keeps the message.
        """
        image_path = None
        if isinstance(chart_config, dict):
            image_path = chart_config.get('image_path') or chart_config.get('path')
        elif isinstance(chart_config, (str, Path)):
            image_path = chart_config

        slide_title = slide.shapes.title.text if slide.shapes.title is not None else ''
        if image_path:
            path = Path(str(image_path))
            if path.exists():
                message = f"Could not embed image {str(path)!r} on slide {slide_title!r}"
                try:
                    return slide.shapes.add_picture(str(path), left, top, width, height)
                except OSError as e:
                    if e.errno is not None:
                        # A filesystem error from opening the file already
                        # names it; keep it intact, errno included.
                        raise
                    # A decoding error such as PIL's UnidentifiedImageError
                    # does not name the file; keep its type and add the names.
                    raise type(e)(f"{message}: {e}") from e
                except ValueError as e:
                    raise ValueError(f"{message}: {e}") from e
            log.warning(
                f"Image {str(path)!r} for slide {slide_title!r} was not found; "
                f"a placeholder is shown instead"
            )
        elif isinstance(chart_config, dict) and ('image_path' in chart_config or 'path' in chart_config):
            # The key shows an image was meant, but its value is empty, for
            # example a path that came back None from a failed chart build.
            log.warning(
                f"{kind} for slide {slide_title!r} has an empty image path "
                f"({_describe_item(chart_config)}); a placeholder is shown instead"
            )
        elif hasattr(chart_config, 'filename'):
            # The library's chart and map engines return ReportLab Images
            # whose .filename holds the PNG as a base64 data URI.
            from siege_utilities.reporting.image_utils import decode_rl_image
            message = f"Could not embed {kind.lower()} image on slide {slide_title!r}"
            try:
                png = decode_rl_image(chart_config)
                if png is not None:
                    return slide.shapes.add_picture(io.BytesIO(png), left, top, width, height)
            except OSError as e:
                # Corrupt image data, e.g. PIL's UnidentifiedImageError:
                # keep its type and name the slide.
                raise type(e)(f"{message}: {e}") from e
            except ValueError as e:
                # Invalid base64 or an unsupported image format.
                raise ValueError(f"{message}: {e}") from e
            log.warning(
                f"{kind} image ({_describe_item(chart_config)}) for slide {slide_title!r} "
                f"does not hold its image as a base64 data URI, so it cannot be embedded; "
                f"pass the image file path instead. A placeholder is shown"
            )
        elif not (isinstance(chart_config, dict) and ('title' in chart_config or 'type' in chart_config)):
            log.warning(
                f"{kind} ({_describe_item(chart_config)}) for slide {slide_title!r} is not "
                f"an image path or a described chart; a placeholder is shown instead"
            )

        # Graceful fallback: add a labeled textbox
        label = ''
        if isinstance(chart_config, dict):
            label = chart_config.get('title', chart_config.get('type', kind))
        else:
            label = str(chart_config)
        box = slide.shapes.add_textbox(left, top, width, height)
        tf = box.text_frame
        tf.word_wrap = True
        tf.text = f"[{kind}: {label}]"
        for paragraph in tf.paragraphs:
            paragraph.font.size = Pt(12)
        return box

    def _format_title_slide(self, slide):
        """Apply formatting to title slide."""
        try:
            # Format title
            title_shape = slide.shapes.title
            title_shape.text_frame.paragraphs[0].font.size = Pt(44)
            title_shape.text_frame.paragraphs[0].font.bold = True
            title_shape.text_frame.paragraphs[0].alignment = PP_ALIGN.CENTER
            
            # Format subtitle
            subtitle_shape = slide.placeholders[1]
            for paragraph in subtitle_shape.text_frame.paragraphs:
                paragraph.font.size = Pt(24)
                paragraph.alignment = PP_ALIGN.CENTER
                
        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
            log.warning(f"Could not apply formatting to title slide: {e}")

    def _format_content_slide(self, slide):
        """Apply formatting to content slide."""
        try:
            # Format title
            title_shape = slide.shapes.title
            title_shape.text_frame.paragraphs[0].font.size = Pt(36)
            title_shape.text_frame.paragraphs[0].font.bold = True
            
            # Format content
            content_shape = slide.placeholders[1]
            for paragraph in content_shape.text_frame.paragraphs:
                paragraph.font.size = Pt(18)
                
        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
            log.warning(f"Could not apply formatting to content slide: {e}")

    def create_presentation_from_dataframe(self, df: pd.DataFrame,
                                         presentation_title: str = "",
                                         max_slides: int = 10) -> Path:
        """
        Create a PowerPoint presentation from a pandas DataFrame.
        
        Args:
            df: Pandas DataFrame
            presentation_title: Title of the presentation
            max_slides: Maximum number of slides to create
            
        Returns:
            Path to the generated PowerPoint file
        """
        try:
            # Generate filename
            output_path = self._presentation_path("dataframe")
            
            # Create presentation
            prs = Presentation()
            
            # Add title slide
            title = presentation_title or f"{self.client_name} Data Analysis"
            self._add_title_slide(prs, title)
            
            # Add data overview slide
            self._add_data_overview_slide(prs, df)
            
            # Add summary statistics slide
            self._add_summary_stats_slide(prs, df)
            
            # Add sample data slides
            self._add_sample_data_slides(prs, df, max_slides - 4)
            
            # Save presentation
            prs.save(str(output_path))
            
            log.info(f"DataFrame PowerPoint presentation created: {output_path}")
            return output_path
            
        except Exception as e:
            log.error(f"Error creating DataFrame PowerPoint presentation: {e}")
            raise

    def _add_data_overview_slide(self, prs: Presentation, df: pd.DataFrame) -> Any:
        """Add a data overview slide. Returns the added Slide."""
        slide_layout = prs.slide_layouts[self.slide_layouts['content']]
        slide = prs.slides.add_slide(slide_layout)
        
        # Set title
        title_shape = slide.shapes.title
        title_shape.text = "Data Overview"
        
        # Set content
        content_shape = slide.placeholders[1]
        content_text = "Dataset Information:\n\n"
        content_text += f"• Number of rows: {len(df):,}\n"
        content_text += f"• Number of columns: {len(df.columns)}\n"
        content_text += f"• Data types: {', '.join(df.dtypes.astype(str).unique())}\n"
        content_text += f"• Memory usage: {df.memory_usage(deep=True).sum() / 1024 / 1024:.2f} MB"
        
        content_shape.text = content_text

        # Apply formatting
        self._format_content_slide(slide)
        return slide

    def _add_summary_stats_slide(self, prs: Presentation, df: pd.DataFrame) -> Any:
        """Add a summary statistics slide. Returns the added Slide."""
        slide_layout = prs.slide_layouts[self.slide_layouts['two_content']]
        slide = prs.slides.add_slide(slide_layout)
        
        # Set title
        title_shape = slide.shapes.title
        title_shape.text = "Summary Statistics"
        
        # Every numeric column is shown: the first half (rounded up) on the
        # left, the rest on the right. A single column goes on the left; it
        # used to be dropped, leaving the slide blank (#1607).
        numeric_cols = list(df.select_dtypes(include=['number']).columns)

        def column_stats(columns) -> str:
            text = ""
            for col in columns:
                stats = df[col].describe()
                text += f"{col}:\n"
                text += f"  Mean: {stats['mean']:.2f}\n"
                text += f"  Std: {stats['std']:.2f}\n"
                text += f"  Min: {stats['min']:.2f}\n"
                text += f"  Max: {stats['max']:.2f}\n\n"
            return text

        split = (len(numeric_cols) + 1) // 2
        slide.placeholders[1].text = (
            column_stats(numeric_cols[:split]) if numeric_cols
            else "No numeric columns in this data."
        )
        slide.placeholders[2].text = column_stats(numeric_cols[split:])

        # Apply formatting
        self._format_content_slide(slide)
        return slide

    def _add_sample_data_slides(self, prs: Presentation, df: pd.DataFrame, max_slides: int) -> List[Any]:
        """Add slides with sample data. Returns the list of added Slides (possibly empty)."""
        if df.empty or max_slides <= 0:
            return []

        added: List[Any] = []
        # Calculate rows per slide
        rows_per_slide = max(1, min(20, len(df) // max_slides))
        
        for i in range(0, min(len(df), max_slides * rows_per_slide), rows_per_slide):
            slide_layout = prs.slide_layouts[self.slide_layouts['content']]
            slide = prs.slides.add_slide(slide_layout)
            
            # Set title
            title_shape = slide.shapes.title
            title_shape.text = f"Sample Data (Rows {i+1}-{min(i+rows_per_slide, len(df))})"
            
            # Set content
            content_shape = slide.placeholders[1]
            
            # Get sample data
            sample_df = df.iloc[i:i+rows_per_slide]
            
            # Create formatted table text
            content_text = "Columns: " + " | ".join(str(col) for col in df.columns) + "\n\n"
            
            for idx, row in sample_df.iterrows():
                row_text = " | ".join([str(val)[:20] for val in row.values])
                content_text += f"{row_text}\n"
            
            content_shape.text = content_text

            # Apply formatting
            self._format_content_slide(slide)
            added.append(slide)
        return added

    def _create_slide_from_section(self, section: Dict[str, Any], prs: Presentation) -> Any:
        """
        Create a PowerPoint slide from a section definition.
        
        Args:
            section: Section dictionary
            prs: PowerPoint presentation object
            
        Returns:
            Created slide object
        """
        section_type = section.get('type', 'text_slide')
        
        try:
            if section_type == 'title_slide':
                return self._create_title_slide(section, prs)
            elif section_type == 'table_of_contents':
                return self._create_toc_slide(section, prs)
            elif section_type == 'agenda':
                return self._create_agenda_slide(section, prs)
            elif section_type == 'text_slide':
                return self._create_text_slide(section, prs)
            elif section_type == 'chart_slide':
                return self._create_chart_slide(section, prs)
            elif section_type == 'map_slide':
                return self._create_map_slide(section, prs)
            elif section_type == 'table_slide':
                return self._create_table_slide(section, prs)
            elif section_type == 'comparison_slide':
                return self._create_comparison_slide(section, prs)
            elif section_type == 'summary_slide':
                return self._create_summary_slide(section, prs)
            else:
                # Default to text slide
                return self._create_text_slide(section, prs)
                
        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
            raise RuntimeError(
                f"Failed to create slide for section {section_type!r}: {e}"
            ) from e

    def _create_title_slide(self, section: Dict[str, Any], prs: Presentation) -> Any:
        """Create a title slide."""
        slide_layout = prs.slide_layouts[0]  # Title slide layout
        slide = prs.slides.add_slide(slide_layout)
        
        # Set title
        title = slide.shapes.title
        title.text = section.get('title', '')
        
        # Set subtitle
        subtitle = slide.placeholders[1]
        subtitle.text = section.get('subtitle', '')
        
        # Add additional information
        if 'author' in section or 'client' in section or 'date' in section:
            # Add text box for additional info
            left = Inches(1)
            top = Inches(6)
            width = Inches(8)
            height = Inches(2)
            
            txBox = slide.shapes.add_textbox(left, top, width, height)
            tf = txBox.text_frame
            
            if 'author' in section:
                p = tf.add_paragraph()
                p.text = f"Author: {section['author']}"
                p.font.size = Pt(14)
            
            if 'client' in section:
                p = tf.add_paragraph()
                p.text = f"Client: {section['client']}"
                p.font.size = Pt(14)
            
            if 'date' in section:
                p = tf.add_paragraph()
                p.text = f"Date: {section['date']}"
                p.font.size = Pt(14)
        
        return slide

    def _create_toc_slide(self, section: Dict[str, Any], prs: Presentation) -> Any:
        """Create a table of contents slide."""
        slide_layout = prs.slide_layouts[1]  # Title and content layout
        slide = prs.slides.add_slide(slide_layout)
        
        # Set title
        title = slide.shapes.title
        title.text = section.get('title', 'Table of Contents')
        
        # Add content
        content = slide.placeholders[1]
        tf = content.text_frame
        
        # Add TOC items
        toc_content = section.get('content', [])
        for item in toc_content:
            p = tf.add_paragraph()
            p.text = item
            p.font.size = Pt(18)
            p.level = 0
        
        return slide

    def _create_agenda_slide(self, section: Dict[str, Any], prs: Presentation) -> Any:
        """Create an agenda slide."""
        slide_layout = prs.slide_layouts[1]  # Title and content layout
        slide = prs.slides.add_slide(slide_layout)
        
        # Set title
        title = slide.shapes.title
        title.text = section.get('title', 'Agenda')
        
        # Add content
        content = slide.placeholders[1]
        tf = content.text_frame
        
        # Add agenda items
        agenda_content = section.get('content', [])
        for item in agenda_content:
            p = tf.add_paragraph()
            p.text = item
            p.font.size = Pt(18)
            p.level = 0
        
        return slide

    def _create_text_slide(self, section: Dict[str, Any], prs: Presentation) -> Any:
        """Create a text slide."""
        slide_layout = prs.slide_layouts[1]  # Title and content layout
        slide = prs.slides.add_slide(slide_layout)
        
        # Set title
        title = slide.shapes.title
        title.text = section.get('title', '')
        
        # Add content
        content = slide.placeholders[1]
        tf = content.text_frame
        
        text_content = section.get('content', {}).get('text', '')
        use_bullets = section.get('content', {}).get('bullet_points', True)
        
        if use_bullets and '\n' in text_content:
            # Split into bullet points
            lines = text_content.split('\n')
            for i, line in enumerate(lines):
                if line.strip():
                    p = tf.add_paragraph()
                    p.text = line.strip()
                    p.font.size = Pt(18)
                    p.level = 0
        else:
            # Single paragraph
            p = tf.add_paragraph()
            p.text = text_content
            p.font.size = Pt(18)
        
        return slide

    def _add_slide_description(self, slide, description: str) -> None:
        """Show a slide's description between its title and its charts or maps."""
        if description:
            box = slide.shapes.add_textbox(Inches(0.5), Inches(1.55), Inches(9.0), Inches(0.45))
            box.text_frame.word_wrap = True
            box.text_frame.text = description
            for paragraph in box.text_frame.paragraphs:
                paragraph.font.size = Pt(14)

    def _create_chart_slide(self, section: Dict[str, Any], prs: Presentation) -> Any:
        """Create a chart slide with its title, description and charts.

        Reads the ``charts``, ``description`` and ``layout`` that
        ``add_chart_slide`` stores. Each layout has fixed chart positions
        (``_CHART_LAYOUT_POSITIONS``): a layout with fewer charts than
        positions fills the first ones, and charts beyond the last position
        continue on further slides titled "<title> (continued)". A slide with
        no charts logs a warning. Each chart goes through
        ``_add_chart_to_slide``.

        Returns:
            The first slide, which carries the section's speaker notes.

        Raises:
            ValueError: the layout is not one of the chart slide layouts, or
                ``charts`` is not a list, tuple or None.
        """
        content = section.get('content', {})
        title = section.get('title', '')
        description = content.get('description', '')
        # None under 'charts' means no charts, as in 4.0.0.
        charts = _chart_list(content.get('charts'), title)
        positions = _chart_layout_positions(content.get('layout', 'single_chart'))
        if not charts:
            log.warning(f"Chart slide {title!r} has no charts")

        per_slide = len(positions)
        groups = [charts[i:i + per_slide] for i in range(0, len(charts), per_slide)] or [[]]

        slides = []
        for index, group in enumerate(groups):
            slide = prs.slides.add_slide(prs.slide_layouts[1])  # Title and content layout
            slide.shapes.title.text = title if index == 0 else f"{title} (continued)"
            if index == 0:
                self._add_slide_description(slide, description)
            for chart, (left, top, width, height) in zip(group, positions):
                self._add_chart_to_slide(chart, slide, Inches(left), Inches(top), Inches(width), Inches(height))
            slides.append(slide)

        return slides[0]

    def _create_map_slide(self, section: Dict[str, Any], prs: Presentation) -> Any:
        """Create a map slide with its title, description and up to four maps.

        Reads the ``maps`` and ``description`` that ``add_map_slide`` stores.
        One map fills the slide, two sit side by side, and three or four
        form a 2x2 grid. Maps beyond the fourth continue on further slides
        titled "<title> (continued)". Each map goes through
        ``_add_chart_to_slide``, so a missing image gets a labeled
        placeholder and a warning, and an unreadable image raises.

        Returns:
            The first slide, which carries the section's speaker notes.
        """
        content = section.get('content', {})
        title = section.get('title', '')
        description = content.get('description', '')
        maps = content.get('maps', [])
        if not maps:
            log.warning(f"Map slide {title!r} has no maps")

        # (left, top, width, height) in inches, below the description.
        positions_by_count = {
            1: [(1.0, 2.1, 8.0, 5.0)],
            2: [(0.5, 2.1, 4.25, 4.25), (5.25, 2.1, 4.25, 4.25)],
            4: [(0.5, 2.1, 4.25, 2.45), (5.25, 2.1, 4.25, 2.45),
                (0.5, 4.7, 4.25, 2.45), (5.25, 4.7, 4.25, 2.45)],
        }
        maps_per_slide = 4
        groups = [maps[i:i + maps_per_slide] for i in range(0, len(maps), maps_per_slide)] or [[]]

        slides = []
        for index, group in enumerate(groups):
            slide = prs.slides.add_slide(prs.slide_layouts[self.slide_layouts['title_only']])
            slide.shapes.title.text = title if index == 0 else f"{title} (continued)"

            if index == 0:
                self._add_slide_description(slide, description)

            positions = positions_by_count.get(len(group), positions_by_count[maps_per_slide])
            for map_config, (left, top, width, height) in zip(group, positions):
                self._add_chart_to_slide(
                    map_config, slide, Inches(left), Inches(top), Inches(width), Inches(height), kind="Map",
                )
            slides.append(slide)

        return slides[0]

    def _create_table_slide(self, section: Dict[str, Any], prs: Presentation) -> Any:
        """Create a table slide."""
        slide_layout = prs.slide_layouts[1]  # Title and content layout
        slide = prs.slides.add_slide(slide_layout)
        
        # Set title
        title = slide.shapes.title
        title.text = section.get('title', '')
        
        # Add table
        table_data = section.get('content', {}).get('data', [])
        if table_data:
            rows = len(table_data)
            cols = len(table_data[0]) if table_data else 1
            
            left = Inches(1)
            top = Inches(2)
            width = Inches(8)
            height = Inches(4)
            
            table = slide.shapes.add_table(rows, cols, left, top, width, height).table
            
            # Populate table
            for i, row in enumerate(table_data):
                for j, cell_value in enumerate(row):
                    table.cell(i, j).text = str(cell_value)
        
        return slide

    def _create_comparison_slide(self, section: Dict[str, Any], prs: Presentation) -> Any:
        """Create a comparison slide with two-column layout."""
        slide_layout = prs.slide_layouts[self.slide_layouts['title_only']]
        slide = prs.slides.add_slide(slide_layout)

        # Set title
        title = slide.shapes.title
        title.text = section.get('title', '')

        # Content may be nested under 'content' or at top level
        comparison_data = section.get('content', {})
        left_text = (comparison_data.get('left_content')
                     or section.get('left_content', 'Left content'))
        right_text = (comparison_data.get('right_content')
                      or section.get('right_content', 'Right content'))

        # Left column textbox
        left_box = slide.shapes.add_textbox(
            Inches(0.5), Inches(2.0), Inches(4.0), Inches(4.5),
        )
        left_tf = left_box.text_frame
        left_tf.word_wrap = True
        left_tf.text = left_text
        for paragraph in left_tf.paragraphs:
            paragraph.font.size = Pt(14)

        # Right column textbox
        right_box = slide.shapes.add_textbox(
            Inches(5.5), Inches(2.0), Inches(4.0), Inches(4.5),
        )
        right_tf = right_box.text_frame
        right_tf.word_wrap = True
        right_tf.text = right_text
        for paragraph in right_tf.paragraphs:
            paragraph.font.size = Pt(14)

        return slide

    def _create_summary_slide(self, section: Dict[str, Any], prs: Presentation) -> Any:
        """Create a summary slide."""
        slide_layout = prs.slide_layouts[1]  # Title and content layout
        slide = prs.slides.add_slide(slide_layout)
        
        # Set title
        title = slide.shapes.title
        title.text = section.get('title', 'Summary')
        
        # Add key points
        content = slide.placeholders[1]
        tf = content.text_frame
        
        key_points = section.get('content', {}).get('key_points', [])
        for point in key_points:
            p = tf.add_paragraph()
            p.text = f"• {point}"
            p.font.size = Pt(18)
            p.level = 0
        
        return slide

    def _generate_toc_content(self, sections: List[Dict]) -> List[str]:
        """Generate table of contents content from sections."""
        toc_items = []
        for section in sections:
            if section.get('type') not in ['title_slide', 'table_of_contents', 'agenda']:
                toc_items.append(section.get('title', 'Untitled'))
        return toc_items

    def _generate_agenda_content(self, sections: List[Dict]) -> List[str]:
        """Generate agenda content from sections."""
        agenda_items = []
        for section in sections:
            if section.get('type') not in ['title_slide', 'table_of_contents', 'agenda']:
                agenda_items.append(section.get('title', 'Untitled'))
        return agenda_items
