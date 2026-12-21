"""Pin create_dashboard's handling of a missing matplotlib (#2063).

When #2045 (placeholders name the missing module) merged with #1745's
dashboard rework, the resolution kept #1745's validate-first ordering: an
invalid dashboard configuration raises even without matplotlib, and only then
does the matplotlib check return a placeholder, which names matplotlib like
every other chart. With matplotlib installed the dashboard is drawn as before.

The four no-matplotlib cases were written by the independent reviewer of
#2045. Of the two with-matplotlib cases, one checks that no placeholder is
used (#2063) and one, from the independent review of #2064, checks that every
requested chart is drawn (#2071).
"""
import base64
import io
import warnings

import pytest

pytest.importorskip("matplotlib")
pytest.importorskip("reportlab")
pytest.importorskip("PIL")

from siege_utilities.reporting.chart_generator import ChartGenerator  # noqa: E402
from siege_utilities.reporting.engines import base_engine, composite_engine  # noqa: E402


def _config(kind="bar", title="Traffic"):
    return {"type": kind, "title": title,
            "data": {"labels": ["A", "B"], "datasets": [{"label": "Sessions", "data": [1, 2]}]}}


@pytest.fixture
def no_matplotlib(monkeypatch):
    for module in (base_engine, composite_engine):
        monkeypatch.setattr(module, "MATPLOTLIB_AVAILABLE", False)


def test_dashboard_without_matplotlib_warns_naming_matplotlib(no_matplotlib):
    with pytest.warns(UserWarning, match=r"matplotlib is not installed.*'matplotlib not available'"):
        image = ChartGenerator().create_dashboard([_config()], layout="1x1")
    assert image is not None


@pytest.mark.parametrize("charts, layout, match", [
    ([_config("radar")], "1x1", "Unknown chart type 'radar' for 'Traffic'"),
    ([_config(title="Kept"), _config(title="Lost")], "1x1", "overflow.*Lost"),
    ([_config()], "0x2", "must be positive"),
])
def test_dashboard_without_matplotlib_still_rejects_invalid_configuration(no_matplotlib, charts, layout, match):
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pytest.raises(RuntimeError, match=match):
            ChartGenerator().create_dashboard(charts, layout=layout)


def test_dashboard_with_matplotlib_uses_no_placeholder(monkeypatch):
    """With matplotlib, no placeholder is created or warned about and the image is not blank-sized.

    Whether each chart is actually drawn is checked by
    test_dashboard_with_matplotlib_contains_both_charts (#2071).
    """
    from PIL import Image as PILImage

    placeholder_calls = []
    original = base_engine.BaseChartEngine._create_placeholder_chart

    def spy(self, *args, **kwargs):
        placeholder_calls.append((args, kwargs))
        return original(self, *args, **kwargs)

    monkeypatch.setattr(base_engine.BaseChartEngine, "_create_placeholder_chart", spy)
    with warnings.catch_warnings(record=True) as record:
        warnings.simplefilter("always")
        image = ChartGenerator().create_dashboard(
            [_config(), _config("line", "Trend")], layout="2x1")

    assert placeholder_calls == []
    assert not [w for w in record if "placeholder" in str(w.message)]
    raw = base64.b64decode(image.filename.split(",", 1)[1])
    width, height = PILImage.open(io.BytesIO(raw)).size
    assert width > 1 and height > 1


def test_dashboard_with_matplotlib_contains_both_charts():
    """Both requested charts are drawn: the first series colour appears in the
    left half (the bars) and in the right half (the line).

    From the independent review of #2064 (#2071).
    """
    import matplotlib.colors as mcolors
    from PIL import Image as PILImage

    generator = ChartGenerator()
    image = generator.create_dashboard([_config(), _config("line", "Trend")], layout="2x1")

    raw = base64.b64decode(image.filename.split(",", 1)[1])
    picture = PILImage.open(io.BytesIO(raw)).convert("RGB")
    width, height = picture.size
    series = tuple(round(channel * 255) for channel in mcolors.to_rgb(generator.color_palette[0]))

    def series_pixels(box):
        colours = picture.crop(box).getcolors(maxcolors=width * height)
        return sum(count for count, colour in colours
                   if all(abs(a - b) <= 2 for a, b in zip(colour, series)))

    # Pin WHICH chart lands in WHICH panel, not merely that each half holds some
    # series-coloured pixels (#2081): a legend swatch alone, the bars copied into
    # both panels, or a panel swap all satisfy "some pixels each half". Thresholds
    # are fractions of the panel area so they do not depend on the figure size.
    half = width // 2
    panel_area = half * height
    left = series_pixels((0, 0, half, height))
    right = series_pixels((half, 0, width, height))

    # The bars fill a large block of the LEFT panel. A thin line, a legend swatch
    # or an empty panel cannot reach this fraction, so "bars drawn without bars"
    # and a panel swap (bars land on the right) both fail here.
    assert left > 0.05 * panel_area, (
        f"left panel is not a filled bar chart ({left} of {panel_area} series px)")

    # The RIGHT panel is the line, not the bars: well below a filled chart, so
    # first-chart-in-both, a panel swap and a transposed grid (all of which put
    # the bars on the right) fail here.
    assert right < 0.05 * panel_area, (
        f"right panel looks like a filled chart, not a line "
        f"({right} of {panel_area} series px)")

    # ...and the line is actually drawn: a line from A to B spans the panel
    # width, so series pixels appear in both the left and right quarters of the
    # right panel. A legend swatch sits in one corner, so a line drawn without
    # its data (legend only) fails this span check.
    quarter = (width - half) // 4
    left_span = series_pixels((half, 0, half + quarter, height))
    right_span = series_pixels((width - quarter, 0, width, height))
    span_floor = 0.0001 * panel_area
    assert left_span > span_floor and right_span > span_floor, (
        f"right panel has no line spanning its width (left quarter {left_span}, "
        f"right quarter {right_span}, floor {span_floor:.0f})")
