"""PowerPoint decks hold real content, never developer placeholders (#1607).

Chart, trend and image slides embed the image they are given or raise; the
statistics slide shows every numeric column; long tables continue across
slides; and data-frame decks accept non-string column names.
"""

import pandas as pd
import pytest

pytest.importorskip("pptx")
PILImage = pytest.importorskip("PIL.Image")

from pptx import Presentation  # noqa: E402
from pptx.enum.shapes import MSO_SHAPE_TYPE  # noqa: E402

from siege_utilities.reporting.powerpoint_generator import PowerPointGenerator  # noqa: E402

PLACEHOLDER = "will be added here"


@pytest.fixture
def gen(tmp_path):
    return PowerPointGenerator("Acme", output_dir=tmp_path / "decks")


@pytest.fixture
def chart_png(tmp_path):
    path = tmp_path / "votes.png"
    PILImage.new("RGB", (64, 48), "navy").save(path)
    return path


def slide_texts(slide):
    texts = []
    for shape in slide.shapes:
        if shape.has_text_frame:
            texts.append(shape.text_frame.text)
        if shape.has_table:
            texts.extend(cell.text for row in shape.table.rows for cell in row.cells)
    return texts


def deck_text(path):
    return "\n".join(text for slide in Presentation(str(path)).slides for text in slide_texts(slide))


def pictures(slide):
    return [shape for shape in slide.shapes if shape.shape_type == MSO_SHAPE_TYPE.PICTURE]


def slide_titled(path, title):
    return next(s for s in Presentation(str(path)).slides if s.shapes.title.text == title)


def no_deck_written(gen):
    return list(gen.output_dir.glob("*.pptx")) == []


# --- chart, trend and image slides ----------------------------------------------

def test_analytics_chart_slide_embeds_the_image(gen, chart_png):
    path = gen.create_analytics_presentation({"charts": [
        {"type": "bar", "title": "Votes by county", "image_path": str(chart_png)},
    ]})
    assert len(pictures(slide_titled(path, "Votes by county"))) == 1
    assert PLACEHOLDER not in deck_text(path)


@pytest.mark.parametrize("chart", [
    {"type": "bar", "title": "Votes by county"},
    {"type": "bar", "title": "Votes by county", "image_path": "missing.png"},
], ids=["no-image", "missing-file"])
def test_analytics_chart_without_an_image_raises(gen, chart):
    with pytest.raises(ValueError, match="Votes by county"):
        gen.create_analytics_presentation({"charts": [chart]})
    assert no_deck_written(gen)


def test_performance_trend_slides_embed_their_images(gen, chart_png):
    path = gen.create_performance_presentation(
        {"trends": {"Revenue": str(chart_png), "Growth": {"image_path": chart_png}}}, metrics=[])
    for name in ("Revenue", "Growth"):
        assert len(pictures(slide_titled(path, f"{name} Trend"))) == 1
    assert PLACEHOLDER not in deck_text(path)


def test_performance_trend_without_an_image_raises(gen):
    with pytest.raises(ValueError, match="Revenue Trend"):
        gen.create_performance_presentation({"trends": {"Revenue": "Upward"}}, metrics=[])
    assert no_deck_written(gen)


@pytest.mark.parametrize("slide_type", ["chart", "image"])
def test_custom_chart_and_image_slides_embed_the_image_and_keep_the_caption(gen, chart_png,
                                                                           slide_type):
    path = gen.create_custom_presentation({"slides": [
        {"type": slide_type, "title": "Turnout", "image_path": str(chart_png),
         "caption": "Turnout by precinct"},
    ]})
    slide = slide_titled(path, "Turnout")
    assert len(pictures(slide)) == 1
    assert "Turnout by precinct" in slide_texts(slide)
    assert PLACEHOLDER not in deck_text(path)


@pytest.mark.parametrize("slide_type", ["chart", "image"])
def test_custom_chart_and_image_slides_without_an_image_raise(gen, slide_type):
    with pytest.raises(ValueError, match="Turnout"):
        gen.create_custom_presentation({"slides": [
            {"type": slide_type, "title": "Turnout", "caption": "Turnout by precinct"},
        ]})
    assert no_deck_written(gen)


def test_custom_content_slide_without_content_raises(gen):
    with pytest.raises(ValueError, match="Agenda"):
        gen.create_custom_presentation({"slides": [{"type": "content", "title": "Agenda"}]})
    assert no_deck_written(gen)


# --- statistics slide -------------------------------------------------------------

def test_statistics_slide_shows_a_single_numeric_column(gen):
    path = gen.create_presentation_from_dataframe(
        pd.DataFrame({"county": ["a", "b", "c"], "votes": [1, 2, 6]}))
    text = "\n".join(slide_texts(slide_titled(path, "Summary Statistics")))
    assert "votes" in text
    assert "Mean: 3.00" in text


@pytest.mark.parametrize("columns", [2, 3, 5])
def test_statistics_slide_shows_every_numeric_column(gen, columns):
    df = pd.DataFrame({f"m{i}": [i, i + 2] for i in range(columns)})
    text = "\n".join(slide_texts(slide_titled(gen.create_presentation_from_dataframe(df),
                                              "Summary Statistics")))
    for i in range(columns):
        assert f"m{i}:" in text and f"Mean: {i + 1:.2f}" in text


def test_statistics_slide_says_when_there_are_no_numeric_columns(gen):
    path = gen.create_presentation_from_dataframe(pd.DataFrame({"county": ["a", "b"]}))
    assert "No numeric columns" in "\n".join(slide_texts(slide_titled(path, "Summary Statistics")))


# --- tables -----------------------------------------------------------------------

def table_slides(path, title):
    return [s for s in Presentation(str(path)).slides
            if s.shapes.title.text in (title, f"{title} (continued)")]


def table_rows(slide):
    table = next(shape.table for shape in slide.shapes if shape.has_table)
    return [[cell.text for cell in row.cells] for row in table.rows]


ROWS = [[f"r{i}", str(i)] for i in range(30)]


@pytest.mark.parametrize("build", [
    lambda gen: gen.create_analytics_presentation({"tables": [
        {"title": "Results", "headers": ["Precinct", "Votes"], "data": ROWS}]}),
    lambda gen: gen.create_custom_presentation({"slides": [
        {"type": "table", "title": "Results", "headers": ["Precinct", "Votes"], "data": ROWS}]}),
], ids=["analytics", "custom"])
def test_long_tables_continue_across_slides(gen, build):
    slides = table_slides(build(gen), "Results")
    assert [s.shapes.title.text for s in slides] == ["Results", "Results (continued)",
                                                     "Results (continued)"]
    pages = [table_rows(s) for s in slides]
    assert all(page[0] == ["Precinct", "Votes"] for page in pages)
    assert [row for page in pages for row in page[1:]] == ROWS


def test_short_table_stays_on_one_slide(gen):
    path = gen.create_analytics_presentation({"tables": [
        {"title": "Results", "headers": ["Precinct", "Votes"], "data": ROWS[:12]}]})
    slides = table_slides(path, "Results")
    assert len(slides) == 1
    assert table_rows(slides[0])[1:] == ROWS[:12]


def test_row_with_more_values_than_headers_raises(gen):
    with pytest.raises(ValueError, match="Results"):
        gen.create_analytics_presentation({"tables": [
            {"title": "Results", "headers": ["Precinct"], "data": [["r1", "5"]]}]})
    assert no_deck_written(gen)


# --- data-frame decks -------------------------------------------------------------

def test_dataframe_deck_accepts_non_string_column_names(gen):
    path = gen.create_presentation_from_dataframe(pd.DataFrame({0: [1, 2], 1: [3, 4]}))
    assert "Columns: 0 | 1" in deck_text(path)
