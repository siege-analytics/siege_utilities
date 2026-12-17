"""Report table sorting handles money, missing values and headerless tables (#1602)."""

import math

import pytest

from siege_utilities.reporting.table_utils import sort_table_data

NAN = float("nan")


def column(rows, index=1):
    return [row[index] for row in rows[1:]]


# --- the issue's four probes ---------------------------------------------------------

def test_currency_sorts_by_amount():
    table = [["Cand", "Raised"], ["A", "$900"], ["B", "$1,200"], ["C", "$15,000"]]
    assert column(sort_table_data(table, sort_by="Raised", sort_order="desc")) == [
        "$15,000", "$1,200", "$900"]
    assert column(sort_table_data(table, sort_by="Raised")) == ["$900", "$1,200", "$15,000"]


@pytest.mark.parametrize("sort_order", ["asc", "desc"])
def test_nan_sorts_last_in_both_directions(sort_order):
    table = [["Cand", "Pct"], ["A", NAN], ["B", 3.0], ["C", 1.0], ["D", 2.0]]
    result = sort_table_data(table, sort_by="Pct", sort_order=sort_order)
    present = [1.0, 2.0, 3.0] if sort_order == "asc" else [3.0, 2.0, 1.0]
    assert column(result)[:3] == present
    assert math.isnan(column(result)[3])


@pytest.mark.parametrize("sort_order", ["asc", "desc"])
def test_none_sorts_last_in_both_directions(sort_order):
    table = [["Cand", "Votes"], ["A", None], ["B", 3], ["C", 10]]
    result = sort_table_data(table, sort_by="Votes", sort_order=sort_order)
    assert column(result) == ([3, 10, None] if sort_order == "asc" else [10, 3, None])


def test_headerless_table_section_sorts_every_row():
    pytest.importorskip("reportlab")
    from siege_utilities.reporting.report_generator import ReportGenerator

    report = ReportGenerator("Sorting").add_table_section(
        {}, "t", [["A", 5], ["B", 9], ["C", 1]], sort_by=1, sort_order="desc")
    assert [row[0] for row in report["sections"][0]["content"]["data"]] == ["B", "A", "C"]


def test_table_section_with_headers_keeps_the_header_first():
    pytest.importorskip("reportlab")
    from siege_utilities.reporting.report_generator import ReportGenerator

    report = ReportGenerator("Sorting").add_table_section(
        {}, "t", [["A", 5], ["B", 9], ["C", 1]], headers=["Name", "N"], sort_by="N")
    assert report["sections"][0]["content"]["data"] == [["Name", "N"], ["C", 1], ["A", 5], ["B", 9]]


def test_headerless_table_slide_sorts_every_row():
    pytest.importorskip("pptx")
    from siege_utilities.reporting.powerpoint_generator import PowerPointGenerator

    deck = PowerPointGenerator.__new__(PowerPointGenerator).add_table_slide(
        {"sections": []}, "t", [["A", 5], ["B", 9], ["C", 1]], sort_by=1, sort_order="desc")
    assert [row[0] for row in deck["sections"][0]["content"]["data"]] == ["B", "A", "C"]


# --- number parsing named by the Done-when ------------------------------------------

@pytest.mark.parametrize("values, expected", [
    (["$5", "(1,234)", "$-20", "-$3"], ["(1,234)", "$-20", "-$3", "$5"]),
    (["−7", "2", "−$1,000.50"], ["−$1,000.50", "−7", "2"]),
    (["€1,200", "£900", "¥150", "$2,000"], ["¥150", "£900", "€1,200", "$2,000"]),
    (["45.0%", "9%", "100%"], ["9%", "45.0%", "100%"]),
    (["(12%)", "3%"], ["(12%)", "3%"]),
], ids=["accounting-and-signs", "unicode-minus", "currency-symbols", "percent", "negative-percent"])
def test_numeric_text_sorts_by_value(values, expected):
    table = [["v"]] + [[value] for value in values]
    assert [row[0] for row in sort_table_data(table, sort_by=0)[1:]] == expected


def test_text_and_missing_values_keep_their_groups():
    table = [["v"], ["beta"], [None], ["$10"], [NAN], ["alpha"], [2]]
    asc = [row[0] for row in sort_table_data(table, sort_by=0)[1:]]
    assert asc[:4] == [2, "$10", "alpha", "beta"]
    assert asc[4] is None and math.isnan(asc[5])
    desc = [row[0] for row in sort_table_data(table, sort_by=0, sort_order="desc")[1:]]
    assert desc[:4] == ["beta", "alpha", "$10", 2]
    assert desc[4] is None and math.isnan(desc[5])


@pytest.mark.parametrize("sort_order", ["asc", "desc"])
def test_missing_and_equal_amount_rows_are_stable(sort_order):
    pd = pytest.importorskip("pandas")
    rows = [["none", None], ["first", "$1,200"], ["nan", NAN],
            ["low", "(£20)"], ["equal", 1200], ["nat", pd.NaT],
            ["na", pd.NA], ["minus", "−€5"]]
    original = [row[:] for row in rows]
    identities = [id(row) for row in rows]
    result = sort_table_data(rows, sort_by=1, sort_order=sort_order, has_header=False)
    expected = (["low", "minus", "first", "equal"] if sort_order == "asc"
                else ["first", "equal", "minus", "low"])
    assert [row[0] for row in result] == expected + ["none", "nan", "nat", "na"]
    assert [id(row) for row in rows] == identities
    assert all(result_row is next(row for row in rows if row[0] == result_row[0])
               for result_row in result)
    assert [row[0] for row in rows] == [row[0] for row in original]


@pytest.mark.parametrize("sort_order", ["asc", "desc"])
@pytest.mark.parametrize("with_headers", [False, True])
@pytest.mark.parametrize("consumer", ["pdf", "pptx", "template"])
@pytest.mark.parametrize("review_case", ["amounts", "textnan", "embedded_currency"])
def test_sorted_amounts_reach_serialized_consumers(
        tmp_path, consumer, with_headers, sort_order, review_case):
    rows = [["midtoken", "$900"], ["hightoken", "$1,200"],
            ["lowtoken", "($20)"], ["minustoken", "−$5"],
            ["missingtoken", None], ["equaltoken", "$900"]]
    headers = ["Name", "Amount"] if with_headers else None
    expected = (["lowtoken", "minustoken", "midtoken", "equaltoken", "hightoken"]
                if sort_order == "asc" else
                ["hightoken", "midtoken", "equaltoken", "minustoken", "lowtoken"])
    expected += ["missingtoken"]
    if review_case == "textnan":
        rows = [["threetoken", 3], ["textnantoken", " NaN "],
                ["nonetoken", None], ["onetoken", 1], ["twotoken", 2],
                ["lowernantoken", "nan"]]
        expected = (["onetoken", "twotoken", "threetoken"] if sort_order == "asc"
                    else ["threetoken", "twotoken", "onetoken"])
        expected += ["textnantoken", "nonetoken", "lowernantoken"]
    elif review_case == "embedded_currency":
        rows = [["twentytoken", 20], ["texttoken", "1$2"], ["fourtoken", 4]]
        expected = (["fourtoken", "twentytoken", "texttoken"] if sort_order == "asc"
                    else ["texttoken", "twentytoken", "fourtoken"])
    sort = {"headers": headers, "sort_by": "Amount" if with_headers else 1,
            "sort_order": sort_order}
    if consumer == "pptx":
        Presentation = pytest.importorskip("pptx").Presentation
        from siege_utilities.reporting.powerpoint_generator import PowerPointGenerator

        generator = PowerPointGenerator("Sorting", output_dir=tmp_path)
        content = generator.add_table_slide({"sections": []}, "Amounts", rows, **sort)
        output = tmp_path / "amounts.pptx"
        generator.generate_powerpoint_presentation(content, str(output))
        deck = Presentation(output)
        table = next(shape.table for slide in deck.slides for shape in slide.shapes if shape.has_table)
        actual = [row.cells[0].text for row in table.rows]
        assert actual == (["Name"] if with_headers else []) + expected
    else:
        pytest.importorskip("reportlab")
        PdfReader = pytest.importorskip("PyPDF2").PdfReader
        output = tmp_path / "amounts.pdf"
        if consumer == "pdf":
            from siege_utilities.reporting.report_generator import ReportGenerator

            generator = ReportGenerator("Sorting", output_dir=tmp_path)
            content = generator.add_table_section({"sections": []}, "Amounts", rows, **sort)
            generator.generate_pdf_report(content, str(output))
        else:
            from reportlab.pdfgen.canvas import Canvas
            from siege_utilities.reporting.templates.content_page_template import ContentPageTemplate

            canvas = Canvas(str(output))
            template = ContentPageTemplate(canvas)
            template.start_page("Amounts", 1, "Sorting")
            template.add_table(rows, **sort)
            canvas.save()
        text = "\n".join(page.extract_text() for page in PdfReader(output).pages)
        positions = [text.index(token) for token in expected]
        assert positions == sorted(positions)
        if with_headers:
            assert text.index("Name") < positions[0]


@pytest.mark.parametrize("sort_order", ["asc", "desc"])
@pytest.mark.parametrize("builder", ["pdf", "pptx"])
def test_dataframe_headers_and_missing_values(builder, sort_order, tmp_path):
    pd = pytest.importorskip("pandas")
    frame = pd.DataFrame({"Name": ["missing", "first", "low", "equal"],
                          "Amount": [pd.NA, "$1,200", "−£5", "$1,200"]})
    if builder == "pdf":
        pytest.importorskip("reportlab")
        from siege_utilities.reporting.report_generator import ReportGenerator

        generator = ReportGenerator("Sorting", output_dir=tmp_path)
        add = generator.add_table_section
    else:
        pytest.importorskip("pptx")
        from siege_utilities.reporting.powerpoint_generator import PowerPointGenerator

        generator = PowerPointGenerator("Sorting", output_dir=tmp_path)
        add = generator.add_table_slide
    result = add({"sections": []}, "Amounts", frame, sort_by="Amount", sort_order=sort_order)
    table = result["sections"][0]["content"]
    assert table["headers"] == ["Name", "Amount"]
    expected = (["low", "first", "equal", "missing"] if sort_order == "asc"
                else ["first", "equal", "low", "missing"])
    assert [row[0] for row in table["data"]] == ["Name"] + expected
    assert list(frame["Name"]) == ["missing", "first", "low", "equal"]


@pytest.mark.parametrize("sort_order, expected", [
    ("asc", [1, 2, 3, "NaN"]),
    ("desc", [3, 2, 1, "NaN"]),
])
def test_parsed_nan_never_enters_numeric_sort(sort_order, expected):
    result = sort_table_data([[3], ["NaN"], [1], [2]], sort_by=0,
                             has_header=False, sort_order=sort_order)
    assert result == [[value] for value in expected]


@pytest.mark.parametrize("sort_order, expected", [
    ("asc", [4, 20, "1$2"]),
    ("desc", ["1$2", 20, 4]),
])
def test_embedded_currency_remains_text(sort_order, expected):
    result = sort_table_data([[20], ["1$2"], [4]], sort_by=0,
                             has_header=False, sort_order=sort_order)
    assert result == [[value] for value in expected]


@pytest.mark.parametrize("sort_order", ["asc", "desc"])
def test_text_nan_is_stable_with_other_missing_values(sort_order):
    pd = pytest.importorskip("pandas")
    rows = [["three", 3], ["textnan", " NaN "], ["none", None],
            ["one", 1], ["signednan", "+nAn"], ["nan", NAN],
            ["two", 2], ["minusnan", "−NAN"], ["nat", pd.NaT], ["na", pd.NA]]
    expected = (["one", "two", "three"] if sort_order == "asc"
                else ["three", "two", "one"])
    expected += ["textnan", "none", "signednan", "nan", "minusnan", "nat", "na"]
    result = sort_table_data(rows, sort_by=1, has_header=False, sort_order=sort_order)
    assert [row[0] for row in result] == expected


@pytest.mark.parametrize("value, expected", [
    ("$1,200", 1200), ("(£20)", -20), ("−€5", -5), ("-$3", -3),
    ("$-3", -3), ("45%", 45), ("(12%)", -12), ("3s", 3),
    ("12€", 12), ("₹5", 5), ("₩6", 6), ("¥7", 7),
    ("1$2", None), ("1€2", None), ("1£2", None), ("1¥2", None),
    ("1₹2", None), ("1₩2", None), ("1e$2", None),
])
def test_currency_parser_preserves_valid_forms(value, expected):
    from siege_utilities.reporting.table_utils import _number_from_text

    assert _number_from_text(value) == expected
