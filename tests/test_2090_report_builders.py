"""Report builder regressions outside #1485's Done-when (#2090).

Each builder either produces a section the PDF renderer accepts or rejects
the input itself, with the renderer's message; ignored arguments are either
implemented or deprecated with a warning; and a report with no sections and
no title raises instead of building an empty PDF.
"""

import warnings

import pytest

pytest.importorskip("reportlab")
pd = pytest.importorskip("pandas")
PdfReader = pytest.importorskip("PyPDF2").PdfReader
PILImage = pytest.importorskip("PIL.Image")

from reportlab.pdfgen.canvas import Canvas  # noqa: E402

from siege_utilities.reporting.report_generator import ReportGenerator  # noqa: E402
from siege_utilities.reporting.templates.content_page_template import (  # noqa: E402
    create_content_page,
)


def image_count(reader):
    return sum(
        image.get_object().get("/Subtype") == "/Image"
        for page in reader.pages if "/XObject" in page["/Resources"]
        for image in page["/Resources"]["/XObject"].values()
    )


def pdf_text(path):
    return "\n".join(page.extract_text() for page in PdfReader(path).pages)


@pytest.fixture
def generator(tmp_path):
    return ReportGenerator("PDF regression", output_dir=tmp_path)


@pytest.fixture
def chart_path(tmp_path):
    image_path = tmp_path / "chart.png"
    PILImage.new("RGB", (32, 24), "navy").save(image_path)
    return image_path


def build(generator, report, tmp_path, name="out.pdf"):
    output = tmp_path / name
    generator.generate_pdf_report(report, str(output))
    return output


# --- charts=None ---------------------------------------------------------------

def test_analytics_report_accepts_charts_none(generator, tmp_path):
    report = generator.create_analytics_report("Q3", charts=None, insights=["X1"])

    assert not any(section["type"] == "charts" for section in report["sections"])
    assert report["metadata"]["total_charts"] == 0
    assert "X1" in pdf_text(build(generator, report, tmp_path))


# --- layout and map_type are deprecated; appendix_type now changes the output ----

@pytest.mark.parametrize("layout", ["horizontal", "grid"])
def test_chart_layout_other_than_vertical_is_deprecated(generator, chart_path, layout):
    with pytest.warns(DeprecationWarning, match="layout"):
        generator.add_chart_section({}, "Charts", [chart_path], layout=layout)


def test_default_chart_layout_does_not_warn(generator, chart_path):
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        generator.add_chart_section({}, "Charts", [chart_path])
        generator.add_chart_section({}, "Charts", [chart_path], layout="vertical")


def test_map_type_other_than_default_is_deprecated(generator, chart_path):
    with pytest.warns(DeprecationWarning, match="map_type"):
        generator.add_map_section({}, "Maps", [chart_path], map_type="heatmap")
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        generator.add_map_section({}, "Maps", [chart_path])


@pytest.mark.parametrize("data", [
    pd.DataFrame({"Region": ["North", "South"], "Votes": [101, 202]}),
    [["Region", "Votes"], ["North", 101], ["South", 202]],
    [{"Region": "North", "Votes": 101}, {"Region": "South", "Votes": 202}],
], ids=["dataframe", "rows", "records"])
def test_data_appendix_renders_a_table(generator, tmp_path, data):
    report = generator.add_appendix({"title": "Report"}, "Raw data", data)

    assert report["sections"][-1]["appendix_type"] == "data"
    text = pdf_text(build(generator, report, tmp_path))
    for expected in ("Raw data", "Region", "North", "202"):
        assert expected in text


def test_text_appendix_still_renders_text(generator, tmp_path):
    report = generator.add_appendix({"title": "Report"}, "Notes", "Appendix evidence")
    assert "Appendix evidence" in pdf_text(build(generator, report, tmp_path))
    report = generator.add_appendix({"title": "Report"}, "Notes", "Typed text",
                                    appendix_type="text")
    assert "Typed text" in pdf_text(build(generator, report, tmp_path, "typed.pdf"))


def test_charts_appendix_renders_images(generator, chart_path, tmp_path):
    report = generator.add_appendix({"title": "Report"}, "Figures", [chart_path],
                                    appendix_type="charts")
    assert image_count(PdfReader(build(generator, report, tmp_path))) == 1


def test_charts_appendix_takes_an_existing_image_path_string(generator, chart_path, tmp_path):
    report = generator.add_appendix({"title": "Report"}, "Figure", str(chart_path),
                                    appendix_type="charts")
    assert image_count(PdfReader(build(generator, report, tmp_path))) == 1


@pytest.mark.parametrize("content, appendix_type, message", [
    (pd.DataFrame({"a": [1]}), "text", "'appendix' section: expected a string"),
    ({"text": "words"}, "charts", "appendix_type='charts' takes images, got text"),
    ("Some prose for the appendix", "charts", "appendix_type='charts' takes images, got text"),
    ("missing-figure.png", "charts", "appendix_type='charts' takes images, got text"),
    (pd.DataFrame({"a": [1]}), "charts", "'charts' section: expected a list, tuple or None under 'charts'"),
    (["a", "b"], "data", "'table' section: expected a list of rows or a DataFrame"),
    ("words", "table", "appendix_type must be one of"),
])
def test_appendix_rejects_mismatched_content_at_the_builder(generator, content,
                                                            appendix_type, message):
    report = {"sections": []}
    with pytest.raises(ValueError, match=message):
        generator.add_appendix(report, "Bad", content, appendix_type=appendix_type)
    assert report["sections"] == []


# --- output_dir accepts str ------------------------------------------------------

def test_output_dir_accepts_a_string(tmp_path):
    target = tmp_path / "as" / "string"
    generator = ReportGenerator("PDF regression", output_dir=str(target))
    assert generator.output_dir == target
    assert target.is_dir()


# --- empty table keeps its header row -------------------------------------------

def test_empty_table_with_headers_draws_the_header_row(generator, tmp_path):
    report = generator.add_table_section({"title": "Report"}, "Empty", [],
                                         headers=["H1", "H2"])
    text = pdf_text(build(generator, report, tmp_path))
    assert "H1" in text and "H2" in text


# --- builders reject what the renderer would reject -----------------------------

def test_text_section_rejects_none_at_the_builder(generator):
    report = {"sections": []}
    with pytest.raises(ValueError, match="'text' section: expected a string"):
        generator.add_text_section(report, "T", None)
    assert report["sections"] == []


def _as_buffer(path):
    import io
    return io.BytesIO(path.read_bytes())


def _as_figure(path):
    pyplot = pytest.importorskip("matplotlib.pyplot")
    figure, axes = pyplot.subplots(figsize=(2, 1))
    axes.plot([0, 1], [1, 0])
    return figure


@pytest.mark.parametrize("as_type", [str, lambda path: path, PILImage.open, _as_buffer, _as_figure],
                         ids=["str", "path", "pil", "bytesio", "figure"])
def test_chart_section_accepts_one_image(generator, chart_path, tmp_path, as_type):
    report = generator.add_chart_section({"title": "Report"}, "One chart",
                                         as_type(chart_path))
    assert len(report["sections"][-1]["content"]["charts"]) == 1
    assert image_count(PdfReader(build(generator, report, tmp_path))) == 1


@pytest.mark.parametrize("make_charts", [
    lambda path: (p for p in [path, path]),
    lambda path: {path},
    lambda path: pd.Series([str(path), str(path)]),
    lambda path: {"a": path, "b": path}.values(),
    lambda path: 5,
], ids=["generator", "set", "series", "dict-values", "int"])
def test_chart_section_rejects_a_collection_or_non_image_at_the_builder(generator, chart_path,
                                                                        make_charts):
    # Before this check a non-list was wrapped as one "image" and the PDF
    # silently built without it; develop raised at the PDF build instead.
    report = {"sections": []}
    with pytest.raises(ValueError, match="expected a list, tuple or None under 'charts'"):
        generator.add_chart_section(report, "Charts", make_charts(chart_path))
    assert report["sections"] == []


@pytest.mark.parametrize("section_type, content, message", [
    ("summary", "text", "Unknown report section type: 'summary'"),
    ("maps", ["map.png"], "'maps' section: expected a maps mapping"),
    ("table", [["a", "b"]], "'table' section: expected a mapping with table data"),
    ("table", pd.DataFrame({"a": [1]}), "'table' section: expected a mapping with table data"),
    ("insights", "one string", "'insights' section: expected a list of nonempty strings"),
])
def test_add_section_rejects_unrenderable_input(generator, section_type, content, message):
    report = {"sections": []}
    with pytest.raises(ValueError, match=message):
        generator.add_section(report, section_type, "T", content)
    assert report["sections"] == []


BAD_SECTIONS = [
    {"type": "unknown", "content": "x"},
    {"type": "text", "content": None},
    {"type": "text", "content": {"text": 3}},
    {"type": "insights", "content": ["ok", ""]},
    {"type": "table", "content": {"data": [["a"]], "headers": "a"}},
    {"type": "table", "content": {"data": "rows"}},
    {"type": "charts", "content": "x"},
    {"type": "charts", "content": {"charts": "x"}},
    {"type": "charts", "content": {"charts": [], "description": 5}},
    {"type": "maps", "content": ["x"]},
    {"type": "table_of_contents", "content": "x"},
    {"type": "appendix_header", "title": ""},
    {"type": "title_page", "title": ""},
]
GOOD_SECTIONS = [
    {"type": "text", "title": "T", "content": {"text": "body"}},
    {"type": "insights", "title": "I", "content": ["a"]},
    {"type": "table", "title": "T", "content": {"data": [("a", 1)], "headers": ("h1", "h2")}},
    {"type": "charts", "title": "C", "content": {"charts": None, "description": None}},
    {"type": "maps", "title": "M", "content": {"maps": ()}},
    {"type": "appendix_header", "title": "Appendices"},
    {"type": "title_page", "title": "Cover"},
]


@pytest.mark.parametrize("section", BAD_SECTIONS)
def test_builder_and_renderer_reject_the_same_shapes(generator, tmp_path, section):
    report = {"title": "Report", "sections": [dict(section)]}
    with pytest.raises(ValueError) as rendered:
        build(generator, report, tmp_path)
    with pytest.raises(ValueError) as built:
        generator._check_section_shape(dict(section))
    assert str(built.value) == str(rendered.value)


@pytest.mark.parametrize("section", GOOD_SECTIONS)
def test_builder_accepts_what_the_renderer_accepts(generator, tmp_path, section):
    generator._check_section_shape(dict(section))
    build(generator, {"title": "Report", "sections": [dict(section)]}, tmp_path)


# One shape the renderer draws and one it rejects, for every supported type.
SHAPES_BY_TYPE = {
    "text": ({"content": "body"}, {"content": None}),
    "executive_summary": ({"content": "body"}, {"content": 3}),
    "methodology": ({"content": {"text": "body"}}, {"content": ["body"]}),
    "data_summary": ({"content": "body"}, {"content": None}),
    "appendix": ({"content": "body"}, {"content": {"text": None}}),
    "insights": ({"content": ["a"]}, {"content": "a"}),
    "recommendations": ({"content": ["a"]}, {"content": [""]}),
    "title_page": ({"title": "Cover"}, {"title": "Cover", "content": "x"}),
    "table_of_contents": ({}, {"content": "x"}),
    "appendix_header": ({"title": "Appendices"}, {"title": "Appendices", "content": "x"}),
    "table": ({"content": {"data": [["a", 1]]}}, {"content": {"data": "rows"}}),
    "chart": ({"content": []}, {"content": 5}),
    "charts": ({"content": {"charts": []}}, {"content": {"charts": 5}}),
    "map": ({"content": {"maps": []}}, {"content": []}),
    "maps": ({"content": {"maps": None}}, {"content": {"maps": "x"}}),
}


def test_every_supported_type_has_a_parity_shape():
    from siege_utilities.reporting.report_generator import _SECTION_TYPES
    assert set(SHAPES_BY_TYPE) == set(_SECTION_TYPES)


@pytest.mark.parametrize("section_type", sorted(SHAPES_BY_TYPE))
def test_builder_and_renderer_agree_for_every_type(generator, tmp_path, section_type):
    good, bad = SHAPES_BY_TYPE[section_type]
    good = {"type": section_type, "title": "T", **good}
    generator._check_section_shape(dict(good))
    build(generator, {"title": "Report", "sections": [dict(good)]}, tmp_path)

    bad = {"type": section_type, "title": "T", **bad}
    with pytest.raises(ValueError) as rendered:
        build(generator, {"title": "Report", "sections": [dict(bad)]}, tmp_path, "bad.pdf")
    with pytest.raises(ValueError) as built:
        generator._check_section_shape(dict(bad))
    assert str(built.value) == str(rendered.value)


# --- create_content_page and empty reports --------------------------------------

def test_create_content_page_rejects_an_unknown_content_type(tmp_path):
    canvas = Canvas(str(tmp_path / "page.pdf"))
    with pytest.raises(ValueError, match="Unknown content section type: 'chart'"):
        create_content_page(canvas, "Page", 1, [
            {"type": "paragraph", "text": "kept"},
            {"type": "chart", "data": "lost"},
        ])


@pytest.mark.parametrize("report", [{}, {"sections": []}, {"metadata": {}, "sections": []}])
def test_report_with_nothing_to_draw_raises_and_writes_nothing(generator, tmp_path, report):
    output = tmp_path / "empty.pdf"
    with pytest.raises(ValueError, match="nothing to draw"):
        generator.generate_pdf_report(report, str(output))
    assert list(tmp_path.glob("*.pdf")) == []
    assert list(tmp_path.glob(".*.part")) == []


def test_title_only_report_still_builds(generator, tmp_path):
    assert "Cover only" in pdf_text(build(generator, {"title": "Cover only"}, tmp_path))
