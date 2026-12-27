"""
Extensible chart type system for siege_utilities.
Provides base chart types and easy extension capabilities.
"""
from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING, Dict, Any, Optional, List, Callable
from dataclasses import dataclass, field
import yaml

if TYPE_CHECKING:
    from matplotlib.figure import Figure

try:
    import geopandas as gpd
    _GEOPANDAS_AVAILABLE = True
except ImportError:
    gpd = None
    _GEOPANDAS_AVAILABLE = False

log = logging.getLogger(__name__)

__all__ = [
    "ChartCreationError",
    "ChartParameterError",
    "ChartType",
    "ChartTypeRegistry",
    "UnknownChartTypeError",
    "create_chart",
    "get_chart_registry",
    "register_chart_type",
]


class UnknownChartTypeError(LookupError):
    """Raised when a chart type name is not in the registry."""


class ChartParameterError(ValueError):
    """Raised when required parameters are missing or invalid."""


class ChartCreationError(RuntimeError):
    """Raised when the underlying create function fails to produce a Figure."""


@dataclass
class ChartType:
    """Base chart type configuration."""
    
    name: str
    category: str  # 'geographic', 'statistical', 'temporal', 'comparative'
    description: str = ""
    
    # Required parameters
    required_parameters: List[str] = field(default_factory=list)
    
    # Optional parameters with defaults
    optional_parameters: Dict[str, Any] = field(default_factory=dict)
    
    # Chart properties
    supports_interactive: bool = False
    supports_3d: bool = False
    supports_animation: bool = False
    
    # Rendering options
    default_width: float = 10.0
    default_height: float = 8.0
    default_dpi: int = 300
    
    # Custom elements
    custom_options: Dict[str, Any] = field(default_factory=dict)
    
    # Chart functions
    create_function: Optional[Callable] = None
    validate_function: Optional[Callable] = None
    customize_function: Optional[Callable] = None


# Create functions for the built-in chart types (#1608). Each one maps the
# registry's parameter names onto one ``ChartGenerator`` method and returns
# that method's ReportLab Image. A keyword the method does not take raises
# TypeError, which ``create_chart`` reports as ChartCreationError, so no
# argument is silently ignored.

def _chart_generator():
    """Build a default ChartGenerator, imported lazily like the module helpers."""
    from .chart_generator import ChartGenerator
    return ChartGenerator()


_BAR_ORIENTATIONS = {"vertical": "bar", "horizontal": "horizontal"}


def _create_bar_chart(*, orientation: str = "vertical", **kwargs):
    """Draw ``bar_chart``: ``orientation`` selects the engine's bar chart type."""
    if orientation not in _BAR_ORIENTATIONS:
        raise ValueError(
            f"orientation must be one of {sorted(_BAR_ORIENTATIONS)}, got {orientation!r}"
        )
    return _chart_generator().create_bar_chart(
        chart_type=_BAR_ORIENTATIONS[orientation], **kwargs
    )


def _create_line_chart(*, y_column: str, **kwargs):
    """Draw ``line_chart``: the single ``y_column`` is the engine's one series."""
    return _chart_generator().create_line_chart(y_columns=[y_column], **kwargs)


def _create_scatter_plot(**kwargs):
    """Draw ``scatter_plot`` with ``ChartGenerator.create_scatter_plot``."""
    return _chart_generator().create_scatter_plot(**kwargs)


def _create_rose_chart(**kwargs):
    """Draw ``rose_chart`` with ``ChartGenerator.create_rose_chart`` (polar)."""
    return _chart_generator().create_rose_chart(**kwargs)


def _create_sankey_diagram(**kwargs):
    """Draw ``sankey_diagram`` with ``ChartGenerator.create_sankey_diagram``."""
    return _chart_generator().create_sankey_diagram(**kwargs)


def _create_timeline_chart(**kwargs):
    """Draw ``timeline_chart`` with ``ChartGenerator.create_timeline_chart``."""
    return _chart_generator().create_timeline_chart(**kwargs)


def _create_bivariate_choropleth(*, data, geodata=None, **kwargs):
    """Draw ``bivariate_choropleth`` as a static map.

    ``geodata`` may be omitted when ``data`` is itself a GeoDataFrame.
    """
    if geodata is None:
        if not (_GEOPANDAS_AVAILABLE and isinstance(data, gpd.GeoDataFrame)):
            raise ValueError(
                "bivariate_choropleth needs geodata (a GeoDataFrame or a path) "
                "unless data is a GeoDataFrame"
            )
        geodata = data
    return _chart_generator().create_bivariate_choropleth_matplotlib(
        data=data, geodata=geodata, **kwargs
    )


def _create_marker_map(**kwargs):
    """Draw ``marker_map`` with ``ChartGenerator.create_marker_map`` (Folium)."""
    return _chart_generator().create_marker_map(**kwargs)


def _create_3d_map(**kwargs):
    """Draw ``3d_map`` with ``ChartGenerator.create_3d_map``."""
    return _chart_generator().create_3d_map(**kwargs)


def _create_heatmap_map(**kwargs):
    """Draw ``heatmap_map`` with ``ChartGenerator.create_heatmap_map`` (Folium)."""
    return _chart_generator().create_heatmap_map(**kwargs)


def _create_cluster_map(**kwargs):
    """Draw ``cluster_map`` with ``ChartGenerator.create_cluster_map`` (Folium)."""
    return _chart_generator().create_cluster_map(**kwargs)


def _create_flow_map(**kwargs):
    """Draw ``flow_map`` with ``ChartGenerator.create_flow_map`` (Folium)."""
    return _chart_generator().create_flow_map(**kwargs)


def _create_layered_vector_map(**kwargs):
    """Draw ``layered_vector_map`` with ``ChartGenerator.create_layered_vector_map``."""
    return _chart_generator().create_layered_vector_map(**kwargs)


class ChartTypeRegistry:
    """
    Registry for chart types and their implementations.
    Provides easy extension and customization of chart types.
    """
    
    def __init__(self):
        """Initialize the chart type registry."""
        self.chart_types: Dict[str, ChartType] = {}
        self._register_default_chart_types()
    
    def _register_default_chart_types(self):
        """Register the built-in chart types.

        Every built-in type is wired to one ``ChartGenerator`` method and
        lists only the parameters that method takes (#1608). The Folium map
        types save an HTML map under the generator's ``output_dir`` and
        return a ReportLab Image noting where it was saved.
        """

        # Geographic Chart Types
        self.register_chart_type(ChartType(
            name='bivariate_choropleth',
            category='geographic',
            description=(
                'Two-variable choropleth map (3x3 quantile classes) showing '
                'relationships between variables; geodata may be omitted when '
                'data is a GeoDataFrame'
            ),
            required_parameters=['data', 'location_column', 'value_column1', 'value_column2'],
            optional_parameters={
                'geodata': None,
                'title': '',
                'width': 12.0,
                'height': 10.0,
                'color_scheme': 'default',
            },
            create_function=_create_bivariate_choropleth,
        ))
        
        self.register_chart_type(ChartType(
            name='marker_map',
            category='geographic',
            description='Point-based map with a marker per row (Folium)',
            required_parameters=['data', 'latitude_column', 'longitude_column'],
            optional_parameters={
                'value_column': None,
                'label_column': None,
                'title': '',
                'width': 10.0,
                'height': 8.0,
                'map_style': 'open-street-map',
                'zoom_level': 10,
            },
            supports_interactive=True,
            create_function=_create_marker_map,
        ))
        
        self.register_chart_type(ChartType(
            name='3d_map',
            category='geographic',
            description='Three-dimensional elevation visualization',
            required_parameters=['data', 'latitude_column', 'longitude_column', 'elevation_column'],
            optional_parameters={
                'title': '',
                'width': 12.0,
                'height': 10.0,
                'view_angle': 45,
                'elevation_scale': 1.0,
            },
            supports_3d=True,
            create_function=_create_3d_map,
        ))
        
        self.register_chart_type(ChartType(
            name='heatmap_map',
            category='geographic',
            description='Density and intensity heatmap over a map (Folium)',
            required_parameters=['data', 'latitude_column', 'longitude_column', 'value_column'],
            optional_parameters={
                'title': '',
                'width': 10.0,
                'height': 8.0,
                'grid_size': 50,
                'blur_radius': 0.5,
            },
            supports_interactive=True,
            create_function=_create_heatmap_map,
        ))
        
        self.register_chart_type(ChartType(
            name='cluster_map',
            category='geographic',
            description='Clustered point data visualization (Folium MarkerCluster)',
            required_parameters=['data', 'latitude_column', 'longitude_column'],
            optional_parameters={
                'cluster_column': None,
                'label_column': None,
                'title': '',
                'width': 10.0,
                'height': 8.0,
                'max_cluster_radius': 80,
            },
            supports_interactive=True,
            create_function=_create_cluster_map,
        ))
        
        self.register_chart_type(ChartType(
            name='flow_map',
            category='geographic',
            description='Movement and connection flow visualization (Folium)',
            required_parameters=['data', 'origin_lat_column', 'origin_lon_column',
                                 'dest_lat_column', 'dest_lon_column'],
            optional_parameters={
                'flow_value_column': None,
                'title': '',
                'width': 12.0,
                'height': 10.0,
            },
            supports_interactive=True,
            create_function=_create_flow_map,
        ))

        self.register_chart_type(ChartType(
            name='layered_vector_map',
            category='geographic',
            description=(
                'Multi-geometry vector overlay: point, line and polygon layers '
                'drawn on one static map (matplotlib + geopandas). Pass any of '
                'polygons / lines / points (GeoDataFrame, path or GeoJSON); at '
                'least one is required'
            ),
            required_parameters=[],
            optional_parameters={
                'title': '',
                'width': 10.0,
                'height': 8.0,
            },
            create_function=_create_layered_vector_map,
        ))

        # Statistical Chart Types
        self.register_chart_type(ChartType(
            name='bar_chart',
            category='statistical',
            description='Bar chart for categorical data comparison',
            required_parameters=['data', 'x_column', 'y_column'],
            optional_parameters={
                'title': '',
                'width': 6.0,
                'height': 4.0,
                'orientation': 'vertical',
            },
            create_function=_create_bar_chart,
        ))
        
        self.register_chart_type(ChartType(
            name='line_chart',
            category='statistical',
            description='Line chart for trend visualization',
            required_parameters=['data', 'x_column', 'y_column'],
            optional_parameters={
                'title': '',
                'width': 6.0,
                'height': 4.0,
            },
            create_function=_create_line_chart,
        ))
        
        self.register_chart_type(ChartType(
            name='scatter_plot',
            category='statistical',
            description='Scatter plot for correlation analysis',
            required_parameters=['data', 'x_column', 'y_column'],
            optional_parameters={
                'title': '',
                'width': 6.0,
                'height': 4.0,
                'color_column': None,
            },
            create_function=_create_scatter_plot,
        ))

        self.register_chart_type(ChartType(
            name='rose_chart',
            category='statistical',
            description=(
                'Rose / polar (nightingale) chart: each category is an '
                'equal-angle wedge and its value is encoded by wedge area '
                '(area_true, the default) or radius'
            ),
            required_parameters=['data', 'category_column', 'value_column'],
            optional_parameters={
                'title': '',
                'width': 6.0,
                'height': 6.0,
                'area_true': True,
            },
            create_function=_create_rose_chart,
        ))

        self.register_chart_type(ChartType(
            name='sankey_diagram',
            category='statistical',
            description=(
                'Sankey / flow diagram (non-geographic): source->target flows '
                'laid out in longest-path layers, each link a band whose '
                'thickness encodes its value'
            ),
            required_parameters=['data', 'source_column', 'target_column', 'value_column'],
            optional_parameters={
                'title': 'Sankey Diagram',
                'width': 10.0,
                'height': 6.0,
                'node_gap': 0.6,
            },
            create_function=_create_sankey_diagram,
        ))

        # Temporal Chart Types
        self.register_chart_type(ChartType(
            name='timeline_chart',
            category='temporal',
            description=(
                'Timeline / temporal-event chart: dated events ordered along a '
                'real time axis, one mark per event, optionally laned by category'
            ),
            required_parameters=['data', 'time_column'],
            optional_parameters={
                'label_column': None,
                'category_column': None,
                'title': 'Timeline',
                'width': 10.0,
                'height': 5.0,
            },
            create_function=_create_timeline_chart,
        ))

        # time_series, comparison_chart and sales_pipeline were listed here
        # before #1608 but no ChartGenerator method draws them, so create_chart
        # always raised. They are no longer built in; register a ChartType with
        # a create_function to provide one.

    def register_chart_type(self, chart_type: ChartType):
        """
        Register a new chart type.
        
        Args:
            chart_type: ChartType object to register
        """
        self.chart_types[chart_type.name] = chart_type
        log.info(f"Registered chart type: {chart_type.name}")
    
    def get_chart_type(self, chart_type_name: str) -> Optional[ChartType]:
        """
        Get a chart type by name.
        
        Args:
            chart_type_name: Name of the chart type
            
        Returns:
            ChartType object or None if not found
        """
        return self.chart_types.get(chart_type_name)
    
    def list_chart_types(self, category: Optional[str] = None) -> List[str]:
        """
        List available chart types.
        
        Args:
            category: Filter by category
            
        Returns:
            List of chart type names
        """
        if category:
            return [name for name, chart_type in self.chart_types.items() 
                   if chart_type.category == category]
        return list(self.chart_types.keys())
    
    def get_chart_categories(self) -> List[str]:
        """Get list of available chart categories."""
        categories = set(chart_type.category for chart_type in self.chart_types.values())
        return sorted(list(categories))
    
    def create_chart(self, chart_type_name: str, **kwargs) -> Optional[Figure]:
        """
        Create a chart using the specified chart type.

        Parameters
        ----------
        chart_type_name : str
            Name of the chart type (must exist in the registry).
        **kwargs
            Parameters for the chart; must include every entry in the chart
            type's ``required_parameters``.

        Returns
        -------
        matplotlib.figure.Figure

        Raises
        ------
        UnknownChartTypeError
            If ``chart_type_name`` isn't registered.
        ChartParameterError
            If required parameters are missing.
        ChartCreationError
            If the chart type has no create function, or the create function
            raised.
        """
        chart_type = self.get_chart_type(chart_type_name)
        if not chart_type:
            log.error("Chart type not found: %s", chart_type_name)
            raise UnknownChartTypeError(
                f"chart type {chart_type_name!r} not in registry; "
                f"known: {sorted(self.chart_types.keys())}"
            )

        # Validate required parameters
        missing_params = [param for param in chart_type.required_parameters
                         if param not in kwargs]
        if missing_params:
            log.error("Missing required parameters for %s: %s", chart_type_name, missing_params)
            raise ChartParameterError(
                f"chart type {chart_type_name!r} missing required params: {missing_params}"
            )

        # Apply default values for optional parameters
        for param, default_value in chart_type.optional_parameters.items():
            if param not in kwargs:
                kwargs[param] = default_value

        if chart_type.create_function is None:
            raise ChartCreationError(
                f"chart type {chart_type_name!r} has no create function registered; "
                f"call add_chart_creator() first"
            )

        try:
            return chart_type.create_function(**kwargs)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as e:
            log.error("Create function for %s raised: %s", chart_type_name, e)
            raise ChartCreationError(
                f"create function for chart type {chart_type_name!r} failed"
            ) from e
    
    def add_chart_creator(self, chart_type_name: str, create_function: Callable):
        """
        Add or update the create function for a chart type.
        
        Args:
            chart_type_name: Name of the chart type
            create_function: Function to create the chart
        """
        chart_type = self.get_chart_type(chart_type_name)
        if chart_type:
            chart_type.create_function = create_function
            log.info(f"Updated create function for chart type: {chart_type_name}")
        else:
            log.warning(f"Chart type not found: {chart_type_name}")
    
    def validate_chart_parameters(self, chart_type_name: str, **kwargs) -> bool:
        """Validate parameters for a chart type without creating the chart.

        Parameters
        ----------
        chart_type_name : str
        **kwargs
            Chart parameters to validate against the chart type's
            ``required_parameters``. If the chart type defines a custom
            ``validate_function``, all kwargs are forwarded to it.

        Returns
        -------
        bool
            True iff required params present AND any custom ``validate_function``
            returns truthy.

        Raises
        ------
        UnknownChartTypeError
            If ``chart_type_name`` isn't registered. (Legitimately-missing
            validation returns False; unknown chart type is a caller error.)
        ChartParameterError
            If the custom validate function raised.
        """
        chart_type = self.get_chart_type(chart_type_name)
        if not chart_type:
            raise UnknownChartTypeError(
                f"chart type {chart_type_name!r} not in registry"
            )

        # Check required parameters
        missing_params = [param for param in chart_type.required_parameters
                         if param not in kwargs]
        if missing_params:
            log.warning("Missing required parameters for %s: %s", chart_type_name, missing_params)
            return False

        if chart_type.validate_function is None:
            return True

        try:
            return bool(chart_type.validate_function(**kwargs))
        except (ValueError, TypeError, KeyError, AttributeError) as e:
            log.error("validate function for %s raised: %s", chart_type_name, e)
            raise ChartParameterError(
                f"validate_function for chart type {chart_type_name!r} raised"
            ) from e
    
    def get_chart_help(self, chart_type_name: str) -> Dict[str, Any]:
        """
        Get help information for a chart type.
        
        Args:
            chart_type_name: Name of the chart type
            
        Returns:
            Dictionary with help information
        """
        chart_type = self.get_chart_type(chart_type_name)
        if not chart_type:
            return {}
        
        return {
            'name': chart_type.name,
            'category': chart_type.category,
            'description': chart_type.description,
            'required_parameters': chart_type.required_parameters,
            'optional_parameters': chart_type.optional_parameters,
            'custom_options': chart_type.custom_options,
            'supports_interactive': chart_type.supports_interactive,
            'supports_3d': chart_type.supports_3d,
            'supports_animation': chart_type.supports_animation
        }
    
    def export_chart_type_config(self, chart_type_name: str, output_path: str):
        """
        Export chart type configuration to a file.
        
        Args:
            chart_type_name: Name of the chart type to export
            output_path: Path to export the configuration
        """
        chart_type = self.get_chart_type(chart_type_name)
        if not chart_type:
            log.warning(f"Chart type not found: {chart_type_name}")
            return
        
        try:
            # Convert to dict, excluding function references
            config_data = {
                'name': chart_type.name,
                'category': chart_type.category,
                'description': chart_type.description,
                'required_parameters': chart_type.required_parameters,
                'optional_parameters': chart_type.optional_parameters,
                'supports_interactive': chart_type.supports_interactive,
                'supports_3d': chart_type.supports_3d,
                'supports_animation': chart_type.supports_animation,
                'default_width': chart_type.default_width,
                'default_height': chart_type.default_height,
                'default_dpi': chart_type.default_dpi,
                'custom_options': chart_type.custom_options
            }
            
            with open(output_path, 'w', encoding='utf-8') as f:
                yaml.dump(config_data, f, default_flow_style=False)
            
            log.info(f"Exported chart type configuration to: {output_path}")
        except (OSError, yaml.YAMLError, AttributeError) as e:
            log.error(f"Failed to export chart type configuration: {e}")

_chart_registry = None
_chart_registry_lock = threading.Lock()


def get_chart_registry() -> ChartTypeRegistry:
    """Get or create the global chart type registry."""
    global _chart_registry
    if _chart_registry is None:
        with _chart_registry_lock:
            if _chart_registry is None:
                _chart_registry = ChartTypeRegistry()
    return _chart_registry

def register_chart_type(chart_type: ChartType):
    """Register a new chart type."""
    get_chart_registry().register_chart_type(chart_type)

def create_chart(chart_type_name: str, **kwargs) -> Optional[Figure]:
    """Create a chart using the specified chart type.

    Args:
        chart_type_name: Name of a registered chart type.
        **kwargs: Forwarded to the chart type's create function. Must include
            all of the chart type's required_parameters. Optional parameters
            are filled from the chart type's defaults. See
            ChartTypeRegistry.create_chart() for details.
    """
    return get_chart_registry().create_chart(chart_type_name, **kwargs)
