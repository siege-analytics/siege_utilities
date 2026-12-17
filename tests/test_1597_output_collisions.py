"""Reporting outputs must not silently overwrite each other (#1597).

Covers: unique Folium map filenames, uuid-suffixed PPTX names on every
creator, and slug-sanitized filename parts (client name, type, client_code).
"""

import pytest

folium = pytest.importorskip("folium")

from siege_utilities.reporting.chart_generator import ChartGenerator  # noqa: E402


@pytest.fixture
def engine(tmp_path):
    return ChartGenerator(output_dir=tmp_path)


def test_save_folium_map_does_not_overwrite(engine, tmp_path):
    """Two saves with the same base name leave two distinct HTML files."""
    m1 = folium.Map(location=[0, 0])
    m2 = folium.Map(location=[1, 1])
    engine._save_folium_map(m1, "temp_marker_map.html", "Marker", 4, 3)
    engine._save_folium_map(m2, "temp_marker_map.html", "Marker", 4, 3)
    html_files = list(tmp_path.glob("*.html"))
    assert len(html_files) == 2, f"expected 2 distinct files, got {html_files}"


def test_create_marker_map_twice_distinct_files(tmp_path):
    """The falsifier: two create_marker_map calls leave two distinct files."""
    import pandas as pd
    engine = ChartGenerator(output_dir=tmp_path)
    df = pd.DataFrame({"lat": [40.0, 41.0], "lon": [-100.0, -99.0], "v": [1, 2]})
    engine.create_marker_map(df, "lat", "lon", value_column="v", title="A")
    engine.create_marker_map(df, "lat", "lon", value_column="v", title="B")
    assert len(list(tmp_path.glob("*.html"))) == 2


# --- PPTX creators ---------------------------------------------------------

pptx = pytest.importorskip("pptx")
from siege_utilities.reporting.powerpoint_generator import PowerPointGenerator  # noqa: E402


def test_dataframe_presentation_same_second_distinct(tmp_path):
    """Two create_presentation_from_dataframe calls in one second → two files."""
    import pandas as pd
    gen = PowerPointGenerator("Acme Corp", output_dir=tmp_path)
    df = pd.DataFrame({"a": [1, 2], "b": [3, 4]})
    p1 = gen.create_presentation_from_dataframe(df, "T1", max_slides=2)
    p2 = gen.create_presentation_from_dataframe(df, "T2", max_slides=2)
    assert p1 != p2
    assert len(list(tmp_path.glob("*.pptx"))) == 2


def test_custom_presentation_same_second_distinct(tmp_path):
    gen = PowerPointGenerator("Acme Corp", output_dir=tmp_path)
    p1 = gen.create_custom_presentation({"type": "quarterly", "title": "Q1"})
    p2 = gen.create_custom_presentation({"type": "quarterly", "title": "Q1"})
    assert p1 != p2
    assert len(list(tmp_path.glob("*.pptx"))) == 2


def test_client_name_with_slash_stays_inside_output_dir(tmp_path):
    """A client name with a path separator must not escape output_dir."""
    import pandas as pd
    gen = PowerPointGenerator("A/B Partners", output_dir=tmp_path)
    df = pd.DataFrame({"a": [1], "b": [2]})
    p = gen.create_presentation_from_dataframe(df, "T", max_slides=1)
    assert tmp_path in p.parents, f"{p} escaped {tmp_path}"
    assert p.exists()


def test_custom_type_with_traversal_stays_inside_output_dir(tmp_path):
    gen = PowerPointGenerator("Acme", output_dir=tmp_path)
    p = gen.create_custom_presentation({"type": "../../etc", "title": "X"})
    assert tmp_path in p.parents, f"{p} escaped {tmp_path}"
    assert p.exists()


def test_get_report_output_directory_sanitizes_client_code(tmp_path, monkeypatch):
    pytest.importorskip("pydantic")
    import siege_utilities.config.enhanced_config as ec
    from siege_utilities.reporting import get_report_output_directory
    base = tmp_path / "base"
    monkeypatch.setattr(ec, "get_download_directory", lambda username: base)
    d = get_report_output_directory("../../evil")
    assert ".." not in d.parts, f"{d} escaped base dir"
    assert d.name == "reports"
    # The sanitized code sits directly under the base dir, not escaping it.
    assert d.parent.parent == base
    assert "evil" in d.parent.name
