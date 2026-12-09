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
