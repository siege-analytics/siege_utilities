"""Regression tests for #1937.

Folium maps are interactive HTML, so a static report embeds a *placeholder*
image rather than the map. Before the fix the placeholder was indistinguishable
from a real map (no marker) and its drawn text carried an absolute local file
path, meaningless to anyone reading a shared report. The placeholder must now be
detectable (``img.su_is_placeholder``) and labelled with the file name only; the
full path is exposed through a clearly named attribute, and the interactive HTML
is still written.
"""

import os

import pandas as pd
import pytest

pytest.importorskip("folium")
pytest.importorskip("reportlab")
import numpy as np
from unittest.mock import patch

from siege_utilities.reporting.chart_generator import ChartGenerator


@pytest.fixture
def point_data():
    rng = np.random.default_rng(42)
    return pd.DataFrame({
        "lat": rng.uniform(33, 42, 8),
        "lon": rng.uniform(-122, -71, 8),
        "value": rng.integers(1, 100, 8),
    })


@pytest.fixture
def flow_data():
    return pd.DataFrame({
        "origin_lat": [34.0, 40.7], "origin_lon": [-118.2, -74.0],
        "dest_lat": [40.7, 34.0], "dest_lon": [-74.0, -118.2], "flow": [100, 200],
    })


def _call(method, data):
    if method == "create_flow_map":
        return dict(origin_lat_column="origin_lat", origin_lon_column="origin_lon",
                    dest_lat_column="dest_lat", dest_lon_column="dest_lon")
    if method == "create_heatmap_map":
        return dict(latitude_column="lat", longitude_column="lon", value_column="value")
    return dict(latitude_column="lat", longitude_column="lon")


FOLIUM_METHODS = {
    "create_marker_map": "temp_marker_map.html",
    "create_heatmap_map": "temp_heatmap.html",
    "create_cluster_map": "temp_cluster_map.html",
    "create_flow_map": "temp_flow_map.html",
}


@pytest.mark.parametrize("method,filename", list(FOLIUM_METHODS.items()))
@patch("siege_utilities.reporting.chart_generator.folium.LayerControl")
@patch("siege_utilities.reporting.chart_generator.folium.Map")
def test_folium_method_returns_detectable_placeholder(_mock_map, _mock_lc, tmp_path,
                                                      point_data, flow_data, method, filename):
    generator = ChartGenerator(output_dir=tmp_path)
    data = flow_data if method == "create_flow_map" else point_data
    image = getattr(generator, method)(data, **_call(method, data))

    # A caller can tell the placeholder from a real map.
    assert getattr(image, "su_is_placeholder", False) is True
    # The map is saved under a unique name (base stem + fragment, #1597); the
    # attribute names that actual file, and the full path is exposed only here.
    # (folium.Map is mocked here, so no HTML is actually written; real-file
    # writing is covered by test_save_folium_map_writes_... below.)
    stem = filename[: -len(".html")]
    uniq = getattr(image, "su_interactive_map", "") or ""
    assert uniq.startswith(stem + "_") and uniq.endswith(".html"), uniq
    path = getattr(image, "su_interactive_map_path", "") or ""
    assert path.endswith(uniq), path


def test_save_folium_map_writes_html_and_labels_without_an_absolute_path(tmp_path):
    import folium

    generator = ChartGenerator(output_dir=tmp_path)
    captured = {}
    real = generator._create_placeholder_chart

    def spy(width, height, text=None, **kwargs):
        captured["text"] = text
        return real(width, height, text, **kwargs)

    generator._create_placeholder_chart = spy
    fmap = folium.Map(location=[34.0, -118.2], zoom_start=4)

    image = generator._save_folium_map(fmap, "temp_marker_map.html", "Marker Map", 6.0, 4.0)

    # The interactive HTML is still written, under a unique name (#1597).
    uniq = image.su_interactive_map
    assert uniq.startswith("temp_marker_map_") and uniq.endswith(".html"), uniq
    assert (tmp_path / uniq).is_file()
    # Detectable placeholder with the actual path on a named attribute.
    assert image.su_is_placeholder is True
    assert image.su_interactive_map_path == str(tmp_path / uniq)
    # The drawn label names the (unique) file, never the absolute local path.
    assert uniq in captured["text"]
    assert str(tmp_path) not in captured["text"]
    assert os.sep + uniq not in captured["text"]


def test_folium_method_docstrings_disclose_the_placeholder():
    for name in FOLIUM_METHODS:
        doc = getattr(ChartGenerator, name).__doc__ or ""
        assert "placeholder" in doc.lower(), name
