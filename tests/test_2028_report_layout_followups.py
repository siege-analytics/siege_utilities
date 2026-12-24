"""Pinning tests for the #2028 report-layout follow-ups (after #1998/#1999/#2000).

develop already carries the fixes; these lock in the current, documented
behaviour so it can't silently regress. Items that are genuinely "document as
a known limitation" (5: a downsampled flat-colour screenshot can be larger
than on 4.x; 6: an RGB PNG tRNS colour-key fringe) are recorded in the
``_encode_pil_image`` docstring rather than code-tested, and the #2000
CHANGELOG "charts stay lossless" line is in the released [7.0.0] section
(frozen) so it is not rewritten — the aggregate size-win nuance is noted in
that same docstring instead.
"""

from __future__ import annotations

import io

import pytest

pytest.importorskip("reportlab")
PILImage = pytest.importorskip("PIL.Image")

from reportlab.lib.styles import getSampleStyleSheet  # noqa: E402
from reportlab.pdfgen.canvas import Canvas  # noqa: E402

from siege_utilities.reporting.report_generator import ReportGenerator  # noqa: E402
from siege_utilities.reporting.templates.base_template import BaseReportTemplate  # noqa: E402


# --- item 4: greyscale / palette / bilevel modes are converted, not dropped --


@pytest.mark.parametrize("mode,kw,expected", [
    ("I;16", 40000, "L"),   # 16-bit greyscale -> scaled to 8-bit L
    ("I", 500, "L"),        # 32-bit int greyscale -> L
    ("F", 0.5, "L"),        # float greyscale -> L
    ("1", 1, "L"),          # bilevel -> L (before resample, keeps thin lines)
])
def test_single_channel_modes_convert_to_L(mode, kw, expected):
    img = PILImage.new(mode, (4, 4), kw)
    assert ReportGenerator._to_embeddable_mode(img, has_alpha=False).mode == expected


def test_palette_mode_honours_alpha():
    p = PILImage.new("P", (4, 4), 0)
    assert ReportGenerator._to_embeddable_mode(p, has_alpha=True).mode == "RGBA"
    assert ReportGenerator._to_embeddable_mode(p, has_alpha=False).mode == "RGB"


def test_standard_modes_pass_through():
    for mode in ("L", "LA", "RGB", "RGBA"):
        img = PILImage.new(mode, (4, 4))
        assert ReportGenerator._to_embeddable_mode(img, has_alpha="A" in mode).mode == mode


# --- item 1: a too-narrow header/footer band degrades to the ellipsis -------


def _fit(text, max_height):
    canvas = Canvas(io.BytesIO())
    style = getSampleStyleSheet()["Normal"]
    return BaseReportTemplate._fit_paragraph(canvas, text, style, 200, max_height)


def test_adequate_band_keeps_the_full_text():
    para, height = _fit("Quarterly report footer", 400)
    assert "Quarterly report footer" in para.text
    assert not para.text.rstrip().endswith(BaseReportTemplate._ELLIPSIS)


def test_ultra_narrow_band_degrades_to_ellipsis():
    # Below one line height the longest-prefix search collapses to just the
    # ellipsis; the docstring's "one line minimum" is met only by that glyph.
    para, height = _fit("Quarterly report footer", 2)
    assert para.text.rstrip().endswith(BaseReportTemplate._ELLIPSIS)
    assert len(para.text.strip()) <= 2  # effectively just the ellipsis


# --- item 2: a figure-filling chart title clips/shrinks, it does not raise ---


def test_oversize_chart_title_builds_clipped_not_raises():
    pytest.importorskip("matplotlib")
    from siege_utilities.reporting.chart_generator import create_bar_chart
    data = {"categories": ["a", "b", "c"], "values": [1, 2, 3]}
    # ~4800-char title on a small figure used to raise
    # RuntimeError("Chart generation failed") via "bottom cannot be >= top".
    huge_title = "Report " * 700
    img = create_bar_chart(
        data, x_column="categories", y_column="values",
        title=huge_title, width=6.0, height=4.0,
    )
    assert img is not None  # built (clipped), did not raise
