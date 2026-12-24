"""Pinning tests for the #1929 report-generator follow-ups (after #1485/#1736).

Items 1 and 4 were already implemented on develop (the no-sections TOC
replacement and ``create_content_page`` raising for unknown section types);
these tests pin that behaviour so it can't silently regress. Item 5's
bare-string ``headers`` rejection is the genuine residual fixed alongside.
"""

from __future__ import annotations

import logging
import re

import pytest

pytest.importorskip("reportlab")
pytest.importorskip("pandas")
PdfReader = pytest.importorskip("pypdf").PdfReader
PILImage = pytest.importorskip("PIL.Image")

from reportlab.pdfgen.canvas import Canvas

from siege_utilities.reporting.report_generator import ReportGenerator
from siege_utilities.reporting.templates.content_page_template import create_content_page

RG_LOGGER = "siege_utilities.reporting.report_generator"


@pytest.fixture
def generator(tmp_path):
    return ReportGenerator("1929", output_dir=tmp_path)


@pytest.fixture
def chart_path(tmp_path):
    p = tmp_path / "c.png"
    PILImage.new("RGB", (40, 30), "teal").save(p)
    return p


# --- item 5: table headers --------------------------------------------------


class TestTableHeaders:
    def test_bare_string_headers_rejected(self, generator):
        report = generator.create_comprehensive_report("T")
        with pytest.raises(ValueError, match=r"headers must be a list of column names, not a string"):
            generator.add_table_section(report, "Tbl", [["a", "b"]], headers="ab")

    def test_unknown_record_header_still_rejected(self, generator):
        report = generator.create_comprehensive_report("T")
        with pytest.raises(ValueError, match=r"not keys of the table records"):
            generator.add_table_section(report, "Tbl", [{"x": 1}], headers=["x", "nope"])

    def test_records_with_differing_keys_fill_blanks(self, generator, tmp_path):
        # Decision (pinned): the column set is the union of keys; a record
        # missing a column renders a blank, it does not raise.
        report = generator.create_comprehensive_report("T", table_of_contents=False)
        generator.add_table_section(report, "Tbl", [{"a": 1, "b": 2}, {"a": 3}])
        out = tmp_path / "diff.pdf"
        generator.generate_pdf_report(report, str(out))
        assert out.is_file()


# --- item 4: create_content_page rejects unknown types ----------------------


def test_create_content_page_raises_on_unknown_type(tmp_path):
    canvas = Canvas(str(tmp_path / "x.pdf"))
    with pytest.raises(ValueError, match=r"Unknown content section type: 'mystery'"):
        create_content_page(canvas, "Title", 1, [{"type": "mystery"}])


# --- item 1: a table of contents with no headed sections --------------------


def test_toc_with_no_headed_sections_renders_no_sections(generator, tmp_path, caplog):
    report = generator.create_comprehensive_report("T", table_of_contents=True)
    # Only an untitled/untocced body: no headed sections for the TOC to list.
    out = tmp_path / "notoc.pdf"
    with caplog.at_level(logging.WARNING, logger=RG_LOGGER):
        generator.generate_pdf_report(report, str(out))
    pages = [p.extract_text() for p in PdfReader(out).pages]
    assert any("No sections." in p for p in pages)
    assert any("no titled report sections" in r.message for r in caplog.records)


# --- item 2: empty-content sections warn ------------------------------------


def test_empty_text_section_logs_warning(generator, tmp_path, caplog):
    report = generator.create_comprehensive_report("T", table_of_contents=False)
    generator.add_text_section(report, "Empty", "")
    out = tmp_path / "empty.pdf"
    with caplog.at_level(logging.WARNING, logger=RG_LOGGER):
        generator.generate_pdf_report(report, str(out))
    assert any("Empty content" in r.message for r in caplog.records), caplog.text


# --- item 3: TOC page numbers match image sections spanning pages -----------


def test_toc_page_numbers_match_image_sections(generator, chart_path, tmp_path):
    report = generator.create_comprehensive_report("T", table_of_contents=True)
    for i in range(3):
        generator.add_chart_section(
            report, f"Chart section {i}", charts=[str(chart_path)],
            description=f"Figure {i} caption",
        )
        # Force each chart section onto its own page so the TOC must track
        # multi-page layout, not a single page.
        report["sections"][-1]["page_break_after"] = True
    out = tmp_path / "toc_images.pdf"
    generator.generate_pdf_report(report, str(out))
    pages = [p.extract_text() for p in PdfReader(out).pages]
    toc_page = next(p for p in pages if "Table of Contents" in p)
    for i in range(3):
        title = f"Chart section {i}"
        actual = next(n for n, text in enumerate(pages, 1) if title in text and "Table of Contents" not in text)
        # The TOC lists the page where the headed section actually landed.
        assert re.search(r"\b" + str(actual) + r"\s*" + re.escape(title), toc_page), (
            f"{title}: TOC entry does not point at page {actual}"
        )
