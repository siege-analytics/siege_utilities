"""One authored ReportSpec renders to HTML / CSV / XLSX / PDF / PPTX (#2298).

``ReportSpec`` promotes ``Argument`` to the shared content model so a report is
authored once and rendered to every format. These tests lock the contract that
makes that real:

* the same spec produces each format without re-authoring content;
* HTML / CSV / XLSX output is identical to calling the existing ``Argument``
  consumers directly (the adapters must not diverge);
* the authored table and chart actually reach PDF and PPTX;
* ``theme`` is a render-time override everywhere.

Tamper tests (must go RED):
* drop the table section in ``_to_report_content`` -> ``test_pdf_*`` loses the
  header text / ``test_to_tabular_csv`` is unaffected but the PDF byte floor
  drops;
* make ``_theme`` ignore the override -> ``test_to_html_theme_override_wins``
  fails (the override colour is absent);
* make ``_render_first_figure`` return ``None`` always -> ``test_to_pptx_*``
  chart-slide count drops.
"""

from __future__ import annotations

import matplotlib

matplotlib.use("Agg")  # headless; no display needed
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402
import pytest  # noqa: E402

from siege_utilities.reporting import ReportSpec  # noqa: E402
from siege_utilities.reporting.pages.page_models import Argument, TableType  # noqa: E402
from siege_utilities.reporting.tabular_export import EMPHASIS_COLUMN  # noqa: E402

try:
    import reportlab  # noqa: F401,E402
    REPORTLAB = True
except ImportError:
    REPORTLAB = False

try:
    from pptx import Presentation  # noqa: E402
    PPTX = True
except ImportError:
    PPTX = False


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def chart():
    fig, ax = plt.subplots()
    ax.bar(["a", "b"], [3, 7])
    yield fig
    plt.close(fig)


@pytest.fixture
def spec(chart):
    df = pd.DataFrame({"Party": ["Left", "Right"], "Share": [62, 38]})
    arg = Argument(
        headline="Party identification",
        narrative="Most respondents lean left.",
        table=df,
        table_type=TableType.SINGLE_RESPONSE,
        chart=chart,
        caption="Figure 1. Party ID.",
    )
    return ReportSpec(
        title="Quarterly Survey",
        subtitle="Wave 4",
        arguments=[arg],
        client_name="Acme",
        prepared_by="Research Team",
        executive_summary="Support is stable.",
    )


# ---------------------------------------------------------------------------
# HTML / tabular — must match the existing Argument consumers exactly
# ---------------------------------------------------------------------------

def test_to_html_matches_render_html_report(spec):
    from siege_utilities.reporting.html_report import render_html_report

    direct = render_html_report(
        spec.arguments, title=spec.title, subtitle=spec.subtitle,
        theme=None, client_name=spec.client_name, prepared_by=spec.prepared_by,
        source_note=None, chart_format="png",
        executive_summary=spec.executive_summary, glossary=None,
    )
    assert spec.to_html() == direct


def test_to_html_renders_content(spec):
    html = spec.to_html()
    assert "Quarterly Survey" in html
    assert "Party identification" in html
    assert "Most respondents lean left." in html
    assert "Support is stable." in html  # executive summary
    assert "<img" in html  # chart embedded


def test_to_html_theme_override_wins(spec):
    """An explicit render-time theme overrides the spec default."""
    brand = {"colors": {"primary": "#abc12f", "secondary": "#654321",
                        "accent": "#0f0f0f"}}
    html = spec.to_html(theme=brand)
    assert "#abc12f" in html


def test_to_tabular_csv_matches_export_arguments(spec):
    from siege_utilities.reporting.tabular_export import export_arguments

    assert spec.to_tabular("csv") == export_arguments(spec.arguments, "csv")


def test_to_tabular_xlsx_is_valid_workbook(spec, tmp_path):
    out = tmp_path / "r.xlsx"
    data = spec.to_tabular("xlsx", out)
    assert data[:2] == b"PK"  # xlsx is a zip
    assert out.read_bytes() == data


def test_table_frame_drops_emphasis_column():
    from siege_utilities.reporting.report_spec import _table_frame

    df = pd.DataFrame({"x": [1, 2], "y": [3, 4], EMPHASIS_COLUMN: ["chosen", None]})
    headers, rows = _table_frame(df)
    assert headers == ["x", "y"]
    assert rows == [[1, 3], [2, 4]]


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not REPORTLAB, reason="reportlab not installed")
def test_to_pdf_writes_pdf(spec, tmp_path):
    out = tmp_path / "r.pdf"
    returned = spec.to_pdf(out, output_dir=tmp_path)
    assert returned == str(out)
    data = out.read_bytes()
    assert data[:5] == b"%PDF-"
    assert len(data) > 1500  # a real document, not an empty shell


@pytest.mark.skipif(not REPORTLAB, reason="reportlab not installed")
def test_report_content_carries_table_and_chart(spec):
    content = spec._to_report_content()
    types = [s["type"] for s in content["sections"]]
    assert "executive_summary" in types
    assert "text" in types      # headline + narrative
    assert "table" in types     # authored table reached PDF input
    assert "charts" in types    # authored chart reached PDF input
    table = next(s for s in content["sections"] if s["type"] == "table")
    assert table["content"]["headers"] == ["Party", "Share"]


# ---------------------------------------------------------------------------
# PPTX
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not PPTX, reason="python-pptx not installed")
def test_to_pptx_writes_deck_with_slides(spec, tmp_path):
    out = spec.to_pptx(output_dir=tmp_path)
    assert out.exists() and out.suffix == ".pptx"
    prs = Presentation(str(out))
    # title + exec-summary + (narrative, table, chart) for the one argument
    assert len(prs.slides) >= 5


@pytest.mark.skipif(not PPTX, reason="python-pptx not installed")
def test_to_pptx_embeds_chart_image(spec, tmp_path):
    """The authored matplotlib chart is rendered and embedded as a picture."""
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    out = spec.to_pptx(output_dir=tmp_path)
    prs = Presentation(str(out))
    pictures = [
        shape for slide in prs.slides for shape in slide.shapes
        if shape.shape_type == MSO_SHAPE_TYPE.PICTURE
    ]
    assert pictures, "the chart figure should be embedded as a picture"


# ---------------------------------------------------------------------------
# Parity — one spec, every format, no re-authoring
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not (REPORTLAB and PPTX), reason="needs reportlab + pptx")
def test_one_spec_renders_all_formats(spec, tmp_path):
    assert isinstance(spec.to_html(), str)
    assert isinstance(spec.to_tabular("csv"), bytes)
    assert isinstance(spec.to_tabular("xlsx"), bytes)
    assert spec.to_pdf(tmp_path / "a.pdf", output_dir=tmp_path).endswith(".pdf")
    assert spec.to_pptx(output_dir=tmp_path).suffix == ".pptx"
