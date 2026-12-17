"""Folium-based maps accept a title and the marker map's default tile style
works with real folium (#1936). Nothing here mocks folium."""

import pytest

pytest.importorskip("folium")
pytest.importorskip("reportlab")
pytest.importorskip("matplotlib")
pd = pytest.importorskip("pandas")

from siege_utilities.reporting.chart_generator import ChartGenerator

TITLE = "Regional <b>view</b> & more"
ESCAPED_TITLE = "Regional &lt;b&gt;view&lt;/b&gt; &amp; more"

POINTS = pd.DataFrame({
    "lat": [40.71, 34.05, 41.88],
    "lon": [-74.01, -118.24, -87.63],
    "value": [8.3, 3.9, 2.7],
    "label": ["New York", "Los Angeles", "Chicago"],
})
FLOWS = pd.DataFrame({
    "lat": [40.71, 34.05], "lon": [-74.01, -118.24],
    "dest_lat": [34.05, 41.88], "dest_lon": [-118.24, -87.63],
    "flow": [1500, 800],
})


def _make_map(chart_gen, kind, **kwargs):
    if kind == "marker":
        return chart_gen.create_marker_map(POINTS, "lat", "lon", value_column="value", label_column="label", **kwargs)
    if kind == "heatmap":
        return chart_gen.create_heatmap_map(POINTS, "lat", "lon", value_column="value", **kwargs)
    if kind == "cluster":
        return chart_gen.create_cluster_map(POINTS, "lat", "lon", label_column="label", **kwargs)
    return chart_gen.create_flow_map(FLOWS, "lat", "lon", "dest_lat", "dest_lon", flow_value_column="flow", **kwargs)


SAVED_AS = {
    "marker": "temp_marker_map.html",
    "heatmap": "temp_heatmap.html",
    "cluster": "temp_cluster_map.html",
    "flow": "temp_flow_map.html",
}


def _only_saved_html(tmp_path):
    """Return the single saved map file (its name now carries a unique
    fragment before the extension, #1597)."""
    files = list(tmp_path.glob("*.html"))
    assert len(files) == 1, f"expected one saved map, got {files}"
    return files[0]


@pytest.mark.parametrize("kind", list(SAVED_AS))
def test_titled_folium_map_saves_its_escaped_title(tmp_path, kind):
    chart_gen = ChartGenerator(output_dir=tmp_path)

    _make_map(chart_gen, kind, title=TITLE)

    html = _only_saved_html(tmp_path).read_text()
    assert ESCAPED_TITLE in html
    assert "<b>view</b>" not in html


@pytest.mark.parametrize("kind", list(SAVED_AS))
def test_folium_map_without_title_adds_no_title(tmp_path, kind):
    chart_gen = ChartGenerator(output_dir=tmp_path)

    _make_map(chart_gen, kind)

    html = _only_saved_html(tmp_path).read_text()
    assert "siege-map-title" not in html


def _saved_heading(html):
    """Return the title heading's text as a browser shows it."""
    import html as html_lib
    import re

    match = re.search(r'<h3 class="siege-map-title"[^>]*>(.*?)</h3>', html, re.DOTALL)
    assert match, "no title heading in the saved map"
    return html_lib.unescape(match.group(1))


# What the expression title below renders to if it is evaluated as a template.
# It holds letters that are not hex digits, so it cannot occur by chance in
# the random hex ids folium gives map elements; a number could.
EVALUATED = "QZXEVAL"

TEMPLATE_TITLES = [
    "Total {{ 'QZX' ~ 'EVAL' }}",          # an expression with a letter result
    "Total {{ 7 * 191 }}",                 # an expression with a number result
    "Region {% if true %}A{% endif %} map",  # a statement
    "Region {# note #} map",               # a comment
    "Region {{ undefined_name }} map",     # an undefined name
    "Broken {{ map",                       # a malformed delimiter
    "Ratio {7} and 50% }}",                # stray braces and percent
]


@pytest.mark.parametrize("title", TEMPLATE_TITLES)
@pytest.mark.parametrize("kind", list(SAVED_AS))
def test_title_is_shown_as_text_not_run_as_a_template(tmp_path, kind, title):
    chart_gen = ChartGenerator(output_dir=tmp_path)

    _make_map(chart_gen, kind, title=title)

    html = _only_saved_html(tmp_path).read_text()
    # The heading shows the title exactly as typed, so nothing was evaluated,
    # dropped or rewritten; this does not depend on the rest of the page.
    assert _saved_heading(html) == title
    assert EVALUATED not in html


def test_template_check_ignores_digits_in_element_ids(tmp_path, monkeypatch):
    # Folium names elements with random hex ids; force every id to contain
    # the digits an evaluated "{{ 7 * 191 }}" would give.
    from branca.element import Element

    monkeypatch.setattr(Element, "_generate_id", classmethod(lambda cls: "1337" * 8))
    title = "Total {{ 7 * 191 }}"
    chart_gen = ChartGenerator(output_dir=tmp_path)

    _make_map(chart_gen, "cluster", title=title)

    html = _only_saved_html(tmp_path).read_text()
    assert "1337" in html  # a check on the whole page for the number would fail here
    assert _saved_heading(html) == title


def test_title_with_quotes_is_escaped(tmp_path):
    title = 'He said "hi" & \'bye\''
    chart_gen = ChartGenerator(output_dir=tmp_path)

    _make_map(chart_gen, "marker", title=title)

    html = _only_saved_html(tmp_path).read_text()
    assert _saved_heading(html) == title
    assert '"hi"' not in html.split('class="siege-map-title"', 1)[1].split("</h3>", 1)[0]


def test_marker_map_accepts_a_tile_provider_object(tmp_path):
    xyzservices = pytest.importorskip("xyzservices")
    chart_gen = ChartGenerator(output_dir=tmp_path)

    chart_gen.create_marker_map(POINTS, "lat", "lon", map_style=xyzservices.providers.CartoDB.Positron)

    assert "basemaps.cartocdn.com" in _only_saved_html(tmp_path).read_text()


def test_marker_map_default_style_uses_openstreetmap_tiles(tmp_path):
    chart_gen = ChartGenerator(output_dir=tmp_path)

    chart_gen.create_marker_map(POINTS, "lat", "lon", label_column="label")

    html = _only_saved_html(tmp_path).read_text()
    assert "tile.openstreetmap.org" in html


@pytest.mark.parametrize("map_style, tile_host", [
    ("open-street-map", "tile.openstreetmap.org"),
    ("cartodb-positron", "basemaps.cartocdn.com"),
    ("CartoDB positron", "basemaps.cartocdn.com"),
])
def test_marker_map_accepts_documented_style_names(tmp_path, map_style, tile_host):
    chart_gen = ChartGenerator(output_dir=tmp_path)

    chart_gen.create_marker_map(POINTS, "lat", "lon", map_style=map_style)

    assert tile_host in _only_saved_html(tmp_path).read_text()


def test_marker_map_with_an_unknown_style_raises(tmp_path):
    chart_gen = ChartGenerator(output_dir=tmp_path)

    with pytest.raises(RuntimeError, match="Marker Map Error"):
        chart_gen.create_marker_map(POINTS, "lat", "lon", map_style="no-such-style")
