"""Caller data that reaches a Folium/branca object must be shown as text, never
compiled as a Jinja2 template (#1939, same class as the map-title fix #1938).

``folium.Popup`` compiles the HTML it wraps as a Jinja2 template in branca's
non-sandboxed environment, and ``folium.GeoJson(name=...)`` /
``folium.Choropleth(legend_name=...)`` do the same for the layer/legend name.
So a value holding Jinja2 delimiters is otherwise evaluated: ``{{ 7 * 191 }}``
renders as ``1337`` and a malformed ``{{`` raises a TemplateSyntaxError
mid-render. Nothing here mocks folium — every path renders with real folium and
the saved HTML is inspected.
"""

import pytest

pytest.importorskip("folium")
pytest.importorskip("reportlab")
pytest.importorskip("matplotlib")
pd = pytest.importorskip("pandas")
gpd = pytest.importorskip("geopandas")
box = pytest.importorskip("shapely.geometry").box

import folium

from siege_utilities.reporting._markup import _build_popup_html, _escape_folium_markup
from siege_utilities.reporting.chart_generator import ChartGenerator

# An expression whose result holds letters that are not hex digits, so it cannot
# occur by chance in the random hex ids folium gives elements (a number could).
EVALUATED = "QZXEVAL"
EXPR = "{{ 'QZX' ~ 'EVAL' }}"

# The full delimiter matrix: expression, statement, comment, undefined name, a
# malformed delimiter (crashes a template), and stray braces/percent.
PAYLOADS = [
    EXPR,
    "{{ 7 * 191 }}",
    "{% if true %}X{% endif %}",
    "{# c #}",
    "{{ undefined_name }}",
    "{{",
    "{7} and 50% }}",
]


def _only_saved_html(tmp_path):
    files = list(tmp_path.glob("*.html"))
    assert len(files) == 1, f"expected one saved map, got {files}"
    return files[0].read_text()


def _marker_points(label):
    return pd.DataFrame({
        "lat": [40.71, 34.05],
        "lon": [-74.01, -118.24],
        "value": [8.3, 3.9],
        "label": [label, "plain"],
    })


def _choropleth_gdf(value_col):
    return gpd.GeoDataFrame(
        {"geoid": ["01", "02"], value_col: [1.0, 2.0]},
        geometry=[box(-100, 30, -99, 31), box(-99, 30, -98, 31)],
        crs="EPSG:4326",
    )


def _bivariate_gdf():
    rows = []
    for i in range(3):
        for j in range(3):
            rows.append({
                "geoid": f"{i}{j}", "v1": i * 3 + j, "v2": (j * 3 + i) * 1.5,
                "geometry": box(-100 + j, 30 + i, -100 + j + 0.9, 30 + i + 0.9),
            })
    return gpd.GeoDataFrame(rows, geometry="geometry", crs="EPSG:4326")


# --- unit level: the shared escaper neutralises every delimiter ---------------

@pytest.mark.parametrize("payload", PAYLOADS)
def test_escaped_popup_markup_is_not_evaluated_by_folium(payload):
    """_build_popup_html output must render through folium.Popup as text: no
    evaluation, no TemplateSyntaxError. Removing the brace escaping in
    _escape_folium_markup makes the expression evaluate / the malformed one
    raise here."""
    m = folium.Map(location=[0, 0], zoom_start=2)
    html = _build_popup_html(f"L{payload}", [f"d{payload}"])
    folium.CircleMarker([0, 0], popup=folium.Popup(html)).add_to(m)
    out = m.get_root().render()  # must not raise
    # QZXEVAL is a letter result that cannot occur by chance in folium's random
    # hex element ids, so it is the reliable evaluation sentinel. (A numeric
    # sentinel like 1337 from `7 * 191` is NOT safe: folium ids such as
    # `circle_marker_...d513371ce...` contain "1337" by coincidence and caused a
    # spurious develop-CI failure — same trap the #1936 title test avoided.)
    assert EVALUATED not in out
    # The braces were escaped to character references before reaching folium, so
    # no Jinja2 delimiter can form from any payload — the real non-eval proof.
    assert "&#123;" in html


def test_escape_folium_markup_strips_all_braces():
    assert "{" not in _escape_folium_markup("{{ 7 * 191 }}")
    assert "}" not in _escape_folium_markup("{% raw %}")
    assert _escape_folium_markup("a<b>&c") == "a&lt;b&gt;&amp;c"


# --- end to end: every map path renders the payload as text -------------------

@pytest.mark.parametrize("payload", PAYLOADS)
def test_marker_map_popup_label_is_not_evaluated(tmp_path, payload):
    gen = ChartGenerator(output_dir=tmp_path)
    gen.create_marker_map(_marker_points(payload), "lat", "lon",
                          value_column="value", label_column="label")
    assert EVALUATED not in _only_saved_html(tmp_path)


@pytest.mark.parametrize("payload", PAYLOADS)
def test_cluster_map_popup_label_is_not_evaluated(tmp_path, payload):
    gen = ChartGenerator(output_dir=tmp_path)
    gen.create_cluster_map(_marker_points(payload), "lat", "lon", label_column="label")
    assert EVALUATED not in _only_saved_html(tmp_path)


@pytest.mark.parametrize("payload", PAYLOADS)
def test_choropleth_legend_name_is_not_evaluated(tmp_path, payload):
    # legend_name is the value column's NAME; a caller-chosen column name with
    # Jinja delimiters must not be evaluated by branca's colormap caption.
    gen = ChartGenerator(output_dir=tmp_path)
    geo = _choropleth_gdf(payload)[["geoid", "geometry"]]
    data = pd.DataFrame({"geoid": ["01", "02"], payload: [1.0, 2.0]})
    gen.create_choropleth_map(
        data, geo_data=geo,
        location_column="geoid", value_column=payload,
        key_on="feature.properties.geoid",
    )
    assert EVALUATED not in _only_saved_html(tmp_path)


@pytest.mark.parametrize("payload", PAYLOADS)
def test_bivariate_geojson_layer_name_is_not_evaluated(tmp_path, payload):
    gen = ChartGenerator(output_dir=tmp_path)
    gen.create_bivariate_choropleth(
        _bivariate_gdf(), geo_data=None,
        value_column1="v1", value_column2="v2", title=payload,
    )
    assert EVALUATED not in _only_saved_html(tmp_path)
