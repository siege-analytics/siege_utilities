"""Every built-in chart type the registry lists can be created (#1608).

The registry advertised twelve built-in chart types, none of which had a
create function, so ``create_chart`` raised for every one. These tests pin
the fix: every listed built-in type is wired to its ``ChartGenerator``
method, types with no implementation are no longer advertised, and the
help text lists only options that are implemented.
"""

import warnings

import pandas as pd
import pytest

pytest.importorskip("matplotlib")
pytest.importorskip("reportlab")
gpd = pytest.importorskip("geopandas")
shapely_geometry = pytest.importorskip("shapely.geometry")

from reportlab.platypus import Image  # noqa: E402

from siege_utilities.reporting.chart_generator import ChartGenerator  # noqa: E402
from siege_utilities.reporting.chart_types import (  # noqa: E402
    ChartCreationError,
    ChartTypeRegistry,
)

POINTS = pd.DataFrame({
    "lat": [30.26, 30.27, 30.28, 30.29],
    "lon": [-97.74, -97.75, -97.76, -97.77],
    "value": [1.0, 2.0, 3.0, 4.0],
    "label": ["a", "b", "c", "d"],
})
CATEGORIES = pd.DataFrame({"x": ["a", "b", "c"], "y": [3, 1, 2]})
FLOWS = pd.DataFrame({
    "o_lat": [30.26, 29.76], "o_lon": [-97.74, -95.37],
    "d_lat": [32.78, 29.42], "d_lon": [-96.80, -98.49],
    "n": [10, 20],
})


def _tracts():
    """Nine square polygons with distinct values for both variables."""
    cells = [shapely_geometry.box(i, j, i + 1, j + 1) for i in range(3) for j in range(3)]
    return gpd.GeoDataFrame(
        {"geoid": [f"t{k}" for k in range(9)],
         "v1": list(range(1, 10)), "v2": list(range(9, 0, -1))},
        geometry=cells, crs="EPSG:4326",
    )


# Minimal required parameters for each built-in type, and whether the
# engine renders it with Folium (an HTML file plus a notice image).
MINIMAL = {
    "bivariate_choropleth": (False, lambda: dict(
        data=_tracts(), location_column="geoid", value_column1="v1", value_column2="v2")),
    "marker_map": (True, lambda: dict(
        data=POINTS, latitude_column="lat", longitude_column="lon")),
    "3d_map": (False, lambda: dict(
        data=POINTS, latitude_column="lat", longitude_column="lon", elevation_column="value")),
    "heatmap_map": (True, lambda: dict(
        data=POINTS, latitude_column="lat", longitude_column="lon", value_column="value")),
    "cluster_map": (True, lambda: dict(
        data=POINTS, latitude_column="lat", longitude_column="lon")),
    "flow_map": (True, lambda: dict(
        data=FLOWS, origin_lat_column="o_lat", origin_lon_column="o_lon",
        dest_lat_column="d_lat", dest_lon_column="d_lon")),
    "layered_vector_map": (False, lambda: dict(
        polygons=gpd.GeoDataFrame(geometry=[shapely_geometry.box(0, 0, 1, 1)]),
        lines=gpd.GeoDataFrame(geometry=[shapely_geometry.LineString([(0, 0), (1, 1)])]),
        points=gpd.GeoDataFrame(geometry=[shapely_geometry.Point(0.5, 0.5)]))),
    "bar_chart": (False, lambda: dict(data=CATEGORIES, x_column="x", y_column="y")),
    "line_chart": (False, lambda: dict(data=CATEGORIES, x_column="x", y_column="y")),
    "scatter_plot": (False, lambda: dict(data=POINTS, x_column="lon", y_column="lat")),
    "rose_chart": (False, lambda: dict(data=CATEGORIES, category_column="x", value_column="y")),
    "sankey_diagram": (False, lambda: dict(
        data=pd.DataFrame({"s": ["A", "A", "B"], "t": ["B", "C", "C"], "v": [3.0, 2.0, 1.0]}),
        source_column="s", target_column="t", value_column="v")),
    "timeline_chart": (False, lambda: dict(
        data=pd.DataFrame({"t": ["2020-01-01", "2020-06-01", "2021-03-01"]}),
        time_column="t")),
}

# Advertised before #1608 with no implementation anywhere in the package.
UNIMPLEMENTED = ["time_series", "comparison_chart", "sales_pipeline"]


@pytest.fixture
def home(tmp_path, monkeypatch):
    """Folium maps are saved under ``~/.siege_utilities``; keep them in tmp."""
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


def test_every_listed_built_in_type_has_minimal_parameters_here():
    assert sorted(ChartTypeRegistry().list_chart_types()) == sorted(MINIMAL)


@pytest.mark.parametrize("name", sorted(MINIMAL))
def test_every_listed_built_in_type_creates_an_image(name, home):
    folium_backed, params = MINIMAL[name]
    with warnings.catch_warnings():
        # A missing-dependency placeholder warns "... not installed; returning
        # a placeholder image ..."; it must not pass as a chart.
        warnings.filterwarnings(
            "error", message=r".*not installed; returning", category=UserWarning)
        result = ChartTypeRegistry().create_chart(name, **params())
    assert isinstance(result, Image)
    saved_maps = list((home / ".siege_utilities").glob("*.html"))
    assert bool(saved_maps) is folium_backed


@pytest.mark.parametrize("name", UNIMPLEMENTED)
def test_types_with_no_implementation_are_not_advertised(name):
    registry = ChartTypeRegistry()
    assert name not in registry.list_chart_types()
    assert registry.get_chart_help(name) == {}


@pytest.mark.parametrize("name", sorted(MINIMAL))
def test_help_lists_no_unimplemented_custom_options(name):
    assert ChartTypeRegistry().get_chart_help(name)["custom_options"] == {}


def test_help_does_not_advertise_options_no_engine_implements():
    registry = ChartTypeRegistry()
    text = repr([registry.get_chart_help(n) for n in registry.list_chart_types()])
    for unimplemented in ("natural_breaks", "kmeans", "logarithmic", "'color'",
                          "line_style", "size_column", "'bins'"):
        assert unimplemented not in text


def test_every_advertised_optional_parameter_is_accepted(home):
    """create_chart fills every optional default in; all must be accepted."""
    registry = ChartTypeRegistry()
    for name in registry.list_chart_types():
        optional = registry.get_chart_help(name)["optional_parameters"]
        result = registry.create_chart(name, **MINIMAL[name][1](), **optional)
        assert isinstance(result, Image), name


def test_unsupported_keyword_is_refused_not_ignored(home):
    with pytest.raises(ChartCreationError) as excinfo:
        ChartTypeRegistry().create_chart("bar_chart", color="red", **MINIMAL["bar_chart"][1]())
    assert isinstance(excinfo.value.__cause__, TypeError)


def _record(monkeypatch, method):
    calls = []

    def fake(self, **kwargs):
        calls.append(kwargs)
        return "image"

    monkeypatch.setattr(ChartGenerator, method, fake)
    return calls


@pytest.mark.parametrize("orientation,chart_type", [("vertical", "bar"), ("horizontal", "horizontal")])
def test_bar_orientation_maps_to_the_engine_chart_type(monkeypatch, orientation, chart_type):
    calls = _record(monkeypatch, "create_bar_chart")
    ChartTypeRegistry().create_chart(
        "bar_chart", orientation=orientation, **MINIMAL["bar_chart"][1]())
    assert calls[0]["chart_type"] == chart_type
    assert "orientation" not in calls[0]


def test_unknown_bar_orientation_is_refused(monkeypatch):
    _record(monkeypatch, "create_bar_chart")
    with pytest.raises(ChartCreationError) as excinfo:
        ChartTypeRegistry().create_chart(
            "bar_chart", orientation="diagonal", **MINIMAL["bar_chart"][1]())
    assert "orientation" in str(excinfo.value.__cause__)


def test_line_chart_y_column_becomes_the_engine_series_list(monkeypatch):
    calls = _record(monkeypatch, "create_line_chart")
    ChartTypeRegistry().create_chart("line_chart", **MINIMAL["line_chart"][1]())
    assert calls[0]["y_columns"] == ["y"]
    assert "y_column" not in calls[0]


def test_bivariate_uses_a_geodataframe_as_its_own_geodata(monkeypatch):
    calls = _record(monkeypatch, "create_bivariate_choropleth_matplotlib")
    params = MINIMAL["bivariate_choropleth"][1]()
    ChartTypeRegistry().create_chart("bivariate_choropleth", **params)
    assert calls[0]["geodata"] is params["data"]


def test_bivariate_passes_explicit_geodata_through(monkeypatch):
    calls = _record(monkeypatch, "create_bivariate_choropleth_matplotlib")
    tracts = _tracts()
    table = pd.DataFrame(tracts.drop(columns="geometry"))
    ChartTypeRegistry().create_chart(
        "bivariate_choropleth", data=table, geodata=tracts,
        location_column="geoid", value_column1="v1", value_column2="v2")
    assert calls[0]["geodata"] is tracts


def test_bivariate_without_any_geometry_is_refused(monkeypatch):
    _record(monkeypatch, "create_bivariate_choropleth_matplotlib")
    table = pd.DataFrame(_tracts().drop(columns="geometry"))
    with pytest.raises(ChartCreationError) as excinfo:
        ChartTypeRegistry().create_chart(
            "bivariate_choropleth", data=table,
            location_column="geoid", value_column1="v1", value_column2="v2")
    assert "geodata" in str(excinfo.value.__cause__)


def test_a_registered_creator_still_replaces_the_built_in_one():
    registry = ChartTypeRegistry()
    registry.add_chart_creator("bar_chart", lambda **kwargs: "custom")
    assert registry.create_chart("bar_chart", **MINIMAL["bar_chart"][1]()) == "custom"
