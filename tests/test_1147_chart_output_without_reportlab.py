"""Regression tests for #1147: the standalone chart functions must be able to
return a chart as PNG bytes, a base64 data-URL, or a matplotlib Figure WITHOUT
reportlab installed, so a web/non-PDF consumer is not forced to install the PDF
dependency. The default ``output="reportlab"`` behaviour (and its reportlab
requirement) is unchanged.

reportlab-absence is simulated by patching ``base_engine.REPORTLAB_AVAILABLE`` to
False (``_require_reportlab`` and the engine read that module global at call
time), so the test runs in CI where reportlab is installed.
"""

from __future__ import annotations

import pytest

pytest.importorskip("matplotlib")

import matplotlib

matplotlib.use("Agg")

import matplotlib.figure

from siege_utilities.reporting import chart_generator
from siege_utilities.reporting.engines import base_engine

DATA = {"category": ["a", "b", "c"], "value": [1, 2, 3]}


@pytest.fixture
def reportlab_absent(monkeypatch):
    monkeypatch.setattr(base_engine, "REPORTLAB_AVAILABLE", False)
    yield


def test_png_output_needs_no_reportlab(reportlab_absent):
    result = chart_generator.create_bar_chart(DATA, x_column="category", y_column="value", output="png")
    assert isinstance(result, (bytes, bytearray))
    assert bytes(result[:8]) == b"\x89PNG\r\n\x1a\n"  # PNG magic number


def test_data_url_output_needs_no_reportlab(reportlab_absent):
    result = chart_generator.create_line_chart(DATA, x_column="category", y_column="value", output="data_url")
    assert isinstance(result, str)
    assert result.startswith("data:image/png;base64,")


def test_figure_output_needs_no_reportlab_and_is_not_closed(reportlab_absent):
    result = chart_generator.create_pie_chart(DATA, label_column="category", value_column="value", output="figure")
    assert isinstance(result, matplotlib.figure.Figure)
    assert result.get_axes()  # returned live, not closed/emptied
    matplotlib.pyplot.close(result)


def test_default_output_still_requires_reportlab(reportlab_absent):
    # Preserve current behaviour: the default reportlab path raises without it.
    with pytest.raises(ImportError, match="reportlab"):
        chart_generator.create_bar_chart(DATA, x_column="category", y_column="value")


def test_invalid_output_mode_raises_valueerror():
    with pytest.raises(ValueError, match="image_output"):
        base_engine.BaseChartEngine(image_output="bogus")


def test_reportlab_output_still_returns_image_when_present():
    pytest.importorskip("reportlab")
    from reportlab.platypus import Image

    result = chart_generator.create_bar_chart(DATA, x_column="category", y_column="value")
    assert isinstance(result, Image)
