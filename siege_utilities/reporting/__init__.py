"""
Reporting utilities — lazy-loaded.

Comprehensive PDF and PowerPoint report generation with client branding.
All submodules load on first attribute access via PEP 562 __getattr__.
"""

import importlib
import logging
import sys
from pathlib import Path

log = logging.getLogger(__name__)

_LAZY_IMPORTS = {}


def _register(names, module):
    for name in names:
        _LAZY_IMPORTS[name] = module


_register(['BaseReportTemplate'], '.templates.base_template')
_register(['ReportGenerator'], '.report_generator')
_register([
    'ChartGenerator', 'RenderSpec', 'create_bar_chart', 'create_line_chart',
    'create_scatter_plot', 'create_pie_chart', 'create_heatmap',
    'create_choropleth_map', 'create_bivariate_choropleth',
    'create_schematic_choropleth',
    'create_region_choropleth', 'create_planogram_choropleth',
    'create_marker_map', 'create_flow_map', 'create_convergence_diagram',
    'create_dashboard', 'create_facet_grid',
    'create_dataframe_summary_charts', 'generate_chart_from_dataframe',
    'create_sparkline', 'create_dot_plot', 'create_histogram',
    'create_status_panel', 'create_status_strip',
], '.chart_generator')

# Schematic frames: FrameSpec abstraction + built-in frame library + custom API.
_register([
    'FrameSpec', 'Region',
    'polygon_frame', 'grid_frame', 'shelf_frame', 'planogram_frame',
    'BUILTIN_FRAME_BUILDERS',
], '.schematic_frames')
_register(['ClientBrandingManager'], '.client_branding')
_register(['Theme', 'get_theme', 'list_themes'], '.theming')
_register(['AnalyticsReportGenerator'], '.analytics_reports')
_register(['SocialMediaReportGenerator'], '.social_media_reports')
_register(['PowerPointGenerator'], '.powerpoint_generator')
_register(['decode_rl_image', 'show_rl_image', 'save_rl_image'], '.image_utils')
_register(['ChartTypeRegistry'], '.chart_types')
_register(['PollingAnalyzer'], '.analytics.polling_analyzer')
_register(['Argument', 'TableType', 'ReportLink', 'HONESTY_TAGS'], '.pages.page_models')

# Shared report content model: one authored ReportSpec -> many formats (#2298)
_register(['ReportSpec'], '.report_spec')

# HTML rendering + tabular export + font registration (additive, SU#2160)
_register(['render_html_report', 'figure_to_data_uri'], '.html_report')
_register([
    'export_arguments', 'export_table', 'table_to_dataframe',
    'SUPPORTED_TABULAR_FORMATS',
], '.tabular_export')
_register(['register_report_fonts'], '.fonts')

# Hex cartograms (tile maps): one hexagon per admin unit, three sizing modes.
_register([
    'Algorithm', 'Sizing',
    'BUILTIN_LAYOUTS', 'hex_tile_layout', 'hex_tile_map', 'register_layout',
], '.hex_cartogram')

# IDML (InDesign) export
_register(['IDMLExporter', 'export_report_idml', 'SIMPLEIDML_AVAILABLE'], '.idml_export')

# 3D map rendering (pydeck / deck.gl)
_register([
    'ThreeDMapRenderer', 'PYDECK_AVAILABLE',
    'create_3d_hexbin', 'create_3d_columns',
], '.map_3d')

# Professional page templates
_register(['TitlePageTemplate', 'create_title_page'], '.templates.title_page_template')
_register([
    'TableOfContentsTemplate', 'create_table_of_contents',
    'generate_sections_from_report_structure',
], '.templates.table_of_contents_template')
_register(['ContentPageTemplate', 'create_content_page'], '.templates.content_page_template')
_register(['sort_table_data'], '.table_utils')

__all__ = [
    # Templates
    'BaseReportTemplate',
    'TitlePageTemplate', 'create_title_page',
    'TableOfContentsTemplate', 'create_table_of_contents',
    'generate_sections_from_report_structure',
    'ContentPageTemplate', 'create_content_page',
    # Generators
    'ReportGenerator', 'PowerPointGenerator', 'AnalyticsReportGenerator',
    'SocialMediaReportGenerator',
    'ChartGenerator', 'ChartTypeRegistry', 'RenderSpec',
    # Chart creation functions
    'create_bar_chart', 'create_line_chart', 'create_scatter_plot',
    'create_pie_chart', 'create_heatmap',
    'create_choropleth_map', 'create_bivariate_choropleth',
    'create_schematic_choropleth',
    'create_region_choropleth', 'create_planogram_choropleth',
    # Schematic frames
    'FrameSpec', 'Region',
    'polygon_frame', 'grid_frame', 'shelf_frame', 'planogram_frame',
    'BUILTIN_FRAME_BUILDERS',
    'create_marker_map', 'create_flow_map',
    'create_convergence_diagram',
    'create_dashboard', 'create_facet_grid',
    'create_dataframe_summary_charts',
    'generate_chart_from_dataframe',
    'create_sparkline', 'create_dot_plot', 'create_histogram',
    'create_status_panel', 'create_status_strip',
    # Branding
    'ClientBrandingManager',
    # Theming
    'Theme', 'get_theme', 'list_themes',
    # Image utilities
    'decode_rl_image', 'show_rl_image', 'save_rl_image',
    # Analytics
    'PollingAnalyzer',
    # Page models
    'Argument', 'TableType', 'ReportLink', 'HONESTY_TAGS',
    # Shared report content model (#2298)
    'ReportSpec',
    # HTML rendering + tabular export + fonts (SU#2160)
    'render_html_report', 'figure_to_data_uri',
    'export_arguments', 'export_table', 'table_to_dataframe',
    'SUPPORTED_TABULAR_FORMATS', 'register_report_fonts',
    # Hex cartograms
    'Algorithm', 'Sizing',
    'BUILTIN_LAYOUTS', 'hex_tile_layout', 'hex_tile_map', 'register_layout',
    # IDML export
    'IDMLExporter', 'export_report_idml', 'SIMPLEIDML_AVAILABLE',
    # 3D maps
    'ThreeDMapRenderer', 'PYDECK_AVAILABLE',
    'create_3d_hexbin', 'create_3d_columns',
    # Table utilities
    'sort_table_data',
    # Module-level convenience functions
    'get_report_output_directory', 'create_report_generator',
    'create_powerpoint_generator',
    'export_branding_config', 'import_branding_config', 'export_chart_type_config',
    # Errors
    'ReportingConfigError',
]


def __getattr__(name):
    if name in _LAZY_IMPORTS:
        mod = importlib.import_module(_LAZY_IMPORTS[name], __package__)
        val = getattr(mod, name)
        setattr(sys.modules[__name__], name, val)
        return val
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(list(globals().keys()) + list(_LAZY_IMPORTS.keys())))


# Profile-integrated reporting functions (defined here, use lazy internal imports)

def get_report_output_directory(client_code: str = None) -> Path:
    """Get the appropriate output directory for reports based on profile system."""
    try:
        from ..config.enhanced_config import get_download_directory
        import os
        username = os.environ.get('SIEGE_USERNAME', os.environ.get('USER', 'default'))
        base_dir = get_download_directory(username)
        if client_code:
            # Reduce client_code to a single safe path segment before the join
            # so it cannot inject separators or escape base_dir (e.g. a
            # ``../../x`` traversal) (#1597). Use the final path component,
            # which can contain no separator and so is always a direct child;
            # otherwise-valid characters such as hyphens are preserved
            # (``client-a`` stays ``client-a``, not re-slugged).
            segment = os.path.basename(str(client_code).replace('\\', '/').rstrip('/'))
            if not segment or segment in ('.', '..'):
                segment = 'client'
            return base_dir / segment / "reports"
        return base_dir / "reports"
    except ImportError:
        import logging as _logging
        _logging.getLogger(__name__).warning(
            "Enhanced config not available; report output directory "
            "falling back to %s/reports",
            Path.cwd(),
        )
        return Path.cwd() / "reports"


def create_report_generator(client_name: str, client_code: str = None):
    """Create a ReportGenerator with profile-based output directory.

    When the user has no profile (``get_report_output_directory`` raises
    FileNotFoundError), the generator is built with ``output_dir=None`` so
    ``ReportGenerator`` applies its own default (``Path.cwd() / "reports"``)
    and a warning names the missing profile file and the directory used
    (#2042).
    """
    from .report_generator import ReportGenerator as _RG
    try:
        output_dir = get_report_output_directory(client_code)
    except FileNotFoundError as e:
        # No profile: defer to the constructor's own default location.
        generator = _RG(client_name, None)
        log.warning(
            "No user profile found (%s); create_report_generator is using "
            "ReportGenerator's default output directory %s",
            e, generator.output_dir,
        )
        return generator
    return _RG(client_name, output_dir)


def create_powerpoint_generator(client_name: str, client_code: str = None):
    """Create a PowerPointGenerator with profile-based output directory.

    When the user has no profile (``get_download_directory`` raises
    FileNotFoundError), the generator is built with ``output_dir=None`` so
    ``PowerPointGenerator`` applies its own default
    (``Path.cwd() / "presentations"``) and a warning names the missing
    profile file and the directory used (#2042).
    """
    from .powerpoint_generator import PowerPointGenerator as _PG
    try:
        from ..config.enhanced_config import get_download_directory
        import os
        username = os.environ.get('SIEGE_USERNAME', os.environ.get('USER', 'default'))
        base_dir = get_download_directory(username)
        if client_code:
            output_dir = base_dir / client_code / "presentations"
        else:
            output_dir = base_dir / "presentations"
    except ImportError:
        output_dir = Path.cwd() / "presentations"
    except FileNotFoundError as e:
        # No profile: defer to the constructor's own default location.
        generator = _PG(client_name, None)
        log.warning(
            "No user profile found (%s); create_powerpoint_generator is using "
            "PowerPointGenerator's default output directory %s",
            e, generator.output_dir,
        )
        return generator
    return _PG(client_name, output_dir)


class ReportingConfigError(RuntimeError):
    """Raised when a reporting configuration export / import cannot complete."""


def export_branding_config(client_name: str, export_path: str) -> None:
    """Export client branding configuration to a file.

    Parameters
    ----------
    client_name : str
        Name of the client whose branding should be exported.
    export_path : str
        Destination path for the export.

    Raises
    ------
    ReportingConfigError
        On any failure — OS error writing the file, missing client, etc.
    """
    try:
        from .client_branding import ClientBrandingManager as _CBM
        branding_manager = _CBM()
        branding_manager.export_branding_config(client_name, Path(export_path))
    except (OSError, ValueError, KeyError) as e:
        log.error(
            "export_branding_config failed (client=%s, path=%s): %s",
            client_name, export_path, e,
        )
        raise ReportingConfigError(
            f"failed to export branding for client={client_name!r} to {export_path!r}"
        ) from e


def import_branding_config(import_path: str, client_name: str = None) -> None:
    """Import client branding configuration from a file.

    Parameters
    ----------
    import_path : str
        Source file to read branding from.
    client_name : str, optional
        Client to associate with the imported branding. When omitted, the
        implementation picks a name from the file.

    Raises
    ------
    ReportingConfigError
        On any failure — file missing, parse error, client collision.
    """
    try:
        from .client_branding import ClientBrandingManager as _CBM
        branding_manager = _CBM()
        branding_manager.import_branding_config(Path(import_path), client_name)
    except (OSError, ValueError, KeyError) as e:
        log.error(
            "import_branding_config failed (path=%s, client=%s): %s",
            import_path, client_name, e,
        )
        raise ReportingConfigError(
            f"failed to import branding from {import_path!r} (client={client_name!r})"
        ) from e


def export_chart_type_config(chart_type_name: str, output_path: str) -> bool:
    """Export chart type configuration to a file.

    Parameters
    ----------
    chart_type_name : str
        Name of the chart type (must exist in the registry).
    output_path : str
        Destination file path.

    Returns
    -------
    bool
        True on success.

    Raises
    ------
    ReportingConfigError
        On any failure — unknown chart type, OS error writing.
    """
    try:
        from .chart_types import ChartTypeRegistry as _CTR
        chart_registry = _CTR()
        chart_registry.export_chart_type_config(chart_type_name, output_path)
        return True
    except (OSError, ValueError, KeyError) as e:
        log.error(
            "export_chart_type_config failed (chart_type=%s, path=%s): %s",
            chart_type_name, output_path, e,
        )
        raise ReportingConfigError(
            f"failed to export chart type {chart_type_name!r} to {output_path!r}"
        ) from e
