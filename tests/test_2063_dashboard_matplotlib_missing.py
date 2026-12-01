"""Pin create_dashboard's handling of a missing matplotlib (#2063).

When #2045 (placeholders name the missing module) merged with #1745's
dashboard rework, the resolution kept #1745's validate-first ordering: an
invalid dashboard configuration raises even without matplotlib, and only then
does the matplotlib check return a placeholder, which names matplotlib like
every other chart. With matplotlib installed the dashboard is drawn as before.

The four no-matplotlib cases were written by the independent reviewer of
#2045; the with-matplotlib case covers the third half of #2063.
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


def test_dashboard_with_matplotlib_draws_charts_without_a_placeholder(monkeypatch):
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
