"""Regression tests for #2020 items 1 and 2.

Item 1: headings must resolve to the correct bold face for every built-in
ReportLab family — the naive ``f"{family}-Bold"`` produced ``Times-Roman-Bold``
(wrong; the real face is ``Times-Bold``) and ``Symbol-Bold`` (no such font), so
headings silently fell back to the plain weight.

Item 2: body text and the grid get the same contrast floor/warning as the
header, so a near-invisible body ``text_color`` is warned about and the grid
stays visible even when both the primary and the text colour are light.
"""

from __future__ import annotations

import logging

import pytest

# Reporting isn't installed in every lane (e.g. "geo without GDAL"); skip
# cleanly there instead of erroring at collection (#2020).
pytest.importorskip("reportlab")

from reportlab.lib import colors

from siege_utilities import ReportGenerator
from siege_utilities.reporting.templates.base_template import _bold_font_name


# --- item 1: bold face resolution ------------------------------------------


@pytest.mark.parametrize("family,expected", [
    ("Helvetica", "Helvetica-Bold"),
    ("Courier", "Courier-Bold"),
    ("Times-Roman", "Times-Bold"),      # NOT "Times-Roman-Bold"
    ("Symbol", "Symbol"),               # no bold face
    ("ZapfDingbats", "ZapfDingbats"),   # no bold face
    ("Liberation-Serif", "Liberation-Serif-Bold"),  # custom: -Bold convention
])
def test_bold_font_name(family, expected):
    assert _bold_font_name(family) == expected


def test_times_roman_headings_use_times_bold(tmp_path):
    branding = {"name": "Demo", "colors": {},
                "fonts": {"default_font": "Times-Roman"}}
    rg = ReportGenerator(client_name="Demo", output_dir=tmp_path / "o",
                         branding_config=branding)
    template = rg._get_template(str(tmp_path / "t.pdf"))
    # Headings resolve to the real bold face, not a silent fallback to plain.
    assert template.styles["h1"].fontName == "Times-Bold"
    assert template.styles["h2"].fontName == "Times-Bold"
    # Body stays the plain family.
    assert template.styles["BodyText"].fontName == "Times-Roman"


# --- item 2: body/grid contrast floor --------------------------------------


def _table_palette(tmp_path, **colours):
    branding = {"name": "Demo", "colors": colours, "fonts": {}}
    rg = ReportGenerator(client_name="Demo", output_dir=tmp_path / "o",
                         branding_config=branding)
    return rg._table_palette()


def test_near_white_body_text_on_white_body_warns(tmp_path, caplog):
    with caplog.at_level(logging.WARNING, logger="siege_utilities.reporting.report_generator"):
        palette = _table_palette(tmp_path, primary="#13293D", text_color="#FFFFFF")
    assert any("text_color" in r.message and "contrast" in r.message
               for r in caplog.records), caplog.text
    # The explicit brand colour is preserved (warned, not silently swapped).
    assert tuple(palette.body_text.rgb()) == (1.0, 1.0, 1.0)


def test_readable_body_text_does_not_warn(tmp_path, caplog):
    with caplog.at_level(logging.WARNING, logger="siege_utilities.reporting.report_generator"):
        _table_palette(tmp_path, primary="#13293D", text_color="darkred")
    assert not any("contrast" in r.message for r in caplog.records), caplog.text


def test_light_primary_and_light_text_keep_grid_visible(tmp_path, caplog):
    with caplog.at_level(logging.WARNING, logger="siege_utilities.reporting.report_generator"):
        palette = _table_palette(tmp_path, primary="#FFFFFF", text_color="#FEFEFE")
    # Neither the light primary nor the light text shows on the white body, so
    # the grid falls back to black and the table rules stay visible.
    assert tuple(palette.grid.rgb()) == (0.0, 0.0, 0.0)
    from siege_utilities.reporting._brand_colors import contrast_ratio
    assert contrast_ratio(palette.grid, colors.white) >= 3.0
    assert any("grid" in r.message.lower() for r in caplog.records), caplog.text
