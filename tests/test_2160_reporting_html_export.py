"""SU#2160: HTML renderer, CSV/XLSX export, Argument.links, font helper.

All additive. These exercise the new reporting-engine pieces without a database
and without requiring the full optional stack (matplotlib/reportlab are
``importorskip``-gated; pandas + openpyxl are core dependencies).
"""

import io

import pandas as pd
import pytest

from siege_utilities.reporting.pages.page_models import (
    HONESTY_TAGS,
    Argument,
    ReportLink,
    TableType,
)
from siege_utilities.reporting.tabular_export import (
    EMPHASIS_COLUMN,
    export_arguments,
    export_table,
    split_emphasis,
    table_to_dataframe,
)
from siege_utilities.reporting.html_report import (
    figure_to_data_uri,
    render_html_report,
)
from siege_utilities.reporting.fonts import (
    DEFAULT_FAMILIES,
    find_font_file,
    register_report_fonts,
)


def _df():
    return pd.DataFrame({"metric": ["Sales", "Footfall"], "value": [1200, 3400]})


def _argument(**overrides):
    base = dict(
        headline="Daily Operations",
        narrative="Sales held steady.",
        table=_df(),
        table_type=TableType.SINGLE_RESPONSE,
    )
    base.update(overrides)
    return Argument(**base)


class _ChainLike:
    def __init__(self, df):
        self._df = df

    def to_dataframe(self):
        return self._df


# --------------------------------------------------------------------------- links / backward-compat

class TestArgumentLinks:
    def test_links_default_none_backward_compatible(self):
        arg = _argument()
        assert arg.links is None

    def test_links_attachable(self):
        link = ReportLink(label="Store 202", url="https://x.test/202", kind="store", id="202")
        arg = _argument(links=[link])
        assert arg.links[0].label == "Store 202"
        assert arg.links[0].url == "https://x.test/202"
        assert arg.links[0].kind == "store"

    def test_reportlink_minimal_fields(self):
        link = ReportLink(label="L", url="https://x.test")
        assert link.kind is None and link.id is None

    def test_reportlink_exported_from_reporting(self):
        from siege_utilities.reporting import ReportLink as Exported

        assert Exported is ReportLink


# --------------------------------------------------------------------------- table_to_dataframe

class TestTableToDataFrame:
    def test_none_is_empty(self):
        assert table_to_dataframe(None).empty

    def test_dataframe_passthrough(self):
        assert list(table_to_dataframe(_df())["value"]) == [1200, 3400]

    def test_records(self):
        out = table_to_dataframe([{"a": 1, "b": 2}])
        assert list(out.columns) == ["a", "b"]

    def test_chain_like_named_index_promoted(self):
        df = pd.DataFrame({"county": [1, 2]}, index=pd.Index(["dem", "gop"], name="party"))
        out = table_to_dataframe(_ChainLike(df))
        assert "party" in out.columns
        assert list(out["party"]) == ["dem", "gop"]

    def test_bad_type_raises(self):
        with pytest.raises(TypeError):
            table_to_dataframe(object())


# --------------------------------------------------------------------------- csv / xlsx

class TestExport:
    def test_export_table_csv(self):
        data = export_table(_df(), "csv")
        text = data.decode("utf-8")
        assert "metric" in text and "Sales" in text and "1200" in text

    def test_export_arguments_csv_sections_and_links(self):
        arg = _argument(links=[ReportLink("Store 202", "https://x.test/202", kind="store")])
        text = export_arguments([arg], "csv").decode("utf-8")
        assert "Daily Operations" in text
        assert "store: Store 202" in text
        assert "https://x.test/202" in text

    def test_export_table_xlsx_opens(self):
        import openpyxl

        wb = openpyxl.load_workbook(io.BytesIO(export_table(_df(), "xlsx")))
        values = [c.value for row in wb[wb.sheetnames[0]].iter_rows() for c in row]
        assert "metric" in values and "Sales" in values

    def test_export_arguments_xlsx_one_sheet_per_item(self):
        import openpyxl

        args = [_argument(headline="A"), _argument(headline="B")]
        wb = openpyxl.load_workbook(io.BytesIO(export_arguments(args, "xlsx")))
        assert len(wb.sheetnames) == 2

    def test_xlsx_sheet_title_sanitized(self):
        import openpyxl

        arg = _argument(headline="Q1: sales/revenue [West]*?")
        wb = openpyxl.load_workbook(io.BytesIO(export_arguments([arg], "xlsx")))
        title = wb.sheetnames[0]
        assert len(title) <= 31 and not (set(title) & set("[]:*?/\\"))

    def test_unknown_format_raises(self):
        with pytest.raises(ValueError):
            export_table(_df(), "json")

    def test_export_writes_to_path_atomically(self, tmp_path):
        out = tmp_path / "r.csv"
        data = export_table(_df(), "csv", path=str(out))
        assert out.exists()
        assert out.read_bytes() == data
        assert "Sales" in out.read_text(encoding="utf-8")


# --------------------------------------------------------------------------- html

class TestHtmlRender:
    def test_chartless_render_contains_title_and_table(self):
        html = render_html_report([_argument()], title="Op Report", subtitle="Store 202")
        assert "<title>Op Report</title>" in html
        assert "Daily Operations" in html
        assert "<table" in html and "Sales" in html

    def test_render_escapes_narrative(self):
        arg = _argument(narrative="<script>alert(1)</script>")
        html = render_html_report([arg], title="T")
        assert "<script>alert(1)</script>" not in html
        assert "&lt;script&gt;" in html

    def test_render_entity_anchor(self):
        arg = _argument(links=[ReportLink("Store 202", "https://x.test/202", kind="store")])
        html = render_html_report([arg], title="T")
        assert 'href="https://x.test/202"' in html
        assert "Store 202" in html

    def test_render_single_argument_accepted(self):
        html = render_html_report(_argument(), title="T")
        assert "Daily Operations" in html

    def test_theme_dict_branding_applied(self):
        branding = {"colors": {"primary": "#abcdef"}, "fonts": {"default_font": "Sora"}}
        html = render_html_report([_argument()], title="T", theme=branding)
        assert "#abcdef" in html

    def test_render_with_matplotlib_chart_embeds_img(self):
        matplotlib = pytest.importorskip("matplotlib")
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        fig, ax = plt.subplots()
        ax.plot([0, 1, 2], [1, 3, 2])
        try:
            html = render_html_report([_argument(chart=fig)], title="T")
        finally:
            plt.close(fig)
        assert 'src="data:image/png;base64,' in html


class TestFigureToDataUri:
    def test_none_is_empty(self):
        assert figure_to_data_uri(None) == ""

    def test_non_figure_is_empty(self):
        assert figure_to_data_uri(object()) == ""

    def test_bad_format_raises(self):
        matplotlib = pytest.importorskip("matplotlib")
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        fig = plt.figure()
        try:
            with pytest.raises(ValueError):
                figure_to_data_uri(fig, fmt="gif")
        finally:
            plt.close(fig)


# --------------------------------------------------------------------------- fonts

class TestDeckIdiom:
    def test_honesty_tags_constant(self):
        assert set(HONESTY_TAGS) == {"MEASURED", "PROXY", "PLANNED", "VERDICT"}

    def test_argument_caption_and_tag_default_none(self):
        arg = _argument()
        assert arg.caption is None and arg.honesty_tag is None

    def test_argument_caption_and_tag_set(self):
        arg = _argument(caption="Fig 1. Sales", honesty_tag="MEASURED")
        assert arg.caption == "Fig 1. Sales"
        assert arg.honesty_tag == "MEASURED"

    def test_honesty_pill_rendered_with_known_class(self):
        html = render_html_report([_argument(honesty_tag="VERDICT")], title="T")
        assert "honesty-tag tag-verdict" in html
        assert "VERDICT" in html

    def test_unknown_honesty_tag_uses_other_class(self):
        html = render_html_report([_argument(honesty_tag="GUESS")], title="T")
        assert "tag-other" in html and "GUESS" in html

    def test_caption_rendered(self):
        html = render_html_report([_argument(caption="Fig 1. Sales by day")], title="T")
        assert 'class="caption"' in html and "Fig 1. Sales by day" in html

    def test_numeric_columns_right_aligned(self):
        html = render_html_report([_argument()], title="T")
        # 'value' is numeric -> num class; 'metric' is text -> no num class
        assert '<th class="num">value</th>' in html
        assert "<th>metric</th>" in html
        assert '<td class="num">1200</td>' in html

    def test_emphasis_column_drives_row_class_and_is_hidden(self):
        df = pd.DataFrame({
            "option": ["A", "B"],
            "score": [10, 20],
            EMPHASIS_COLUMN: ["chosen", "dim"],
        })
        arg = _argument(table=df)
        html = render_html_report([arg], title="T")
        assert '<tr class="chosen">' in html
        assert '<tr class="dim">' in html
        # reserved column not shown as a data column
        assert "__emphasis__" not in html

    def test_emphasis_stripped_from_csv(self):
        df = pd.DataFrame({"option": ["A"], EMPHASIS_COLUMN: ["chosen"]})
        text = export_table(df, "csv").decode("utf-8")
        assert "option" in text
        assert "__emphasis__" not in text and "chosen" not in text

    def test_split_emphasis_without_column(self):
        clean, emph = split_emphasis(pd.DataFrame({"a": [1]}))
        assert emph is None and list(clean.columns) == ["a"]

    def test_executive_summary_section(self):
        html = render_html_report([_argument()], title="T",
                                  executive_summary="Winner is A.\n\nRunner-up is B.")
        assert 'class="exec-summary"' in html
        assert "Executive summary" in html
        assert "Winner is A." in html and "Runner-up is B." in html
        # the exec-summary section appears before the first exhibit section
        assert html.index('class="exec-summary"') < html.index('class="report-item"')

    def test_glossary_section_pairs_and_mappings(self):
        html = render_html_report(
            [_argument()], title="T",
            glossary=[("Footfall", "visitors counted"),
                      {"term": "Conversion", "definition": "purchases / visitors"}],
        )
        assert 'class="glossary"' in html and "How to read this" in html
        assert "Footfall" in html and "visitors counted" in html
        assert "Conversion" in html

    def test_executive_summary_escaped(self):
        html = render_html_report([_argument()], title="T",
                                  executive_summary="<b>x</b>")
        assert "<b>x</b>" not in html and "&lt;b&gt;" in html


class TestSecurity:
    def test_javascript_url_neutralized(self):
        arg = _argument(links=[ReportLink("click", "javascript:alert(document.cookie)")])
        html = render_html_report([arg], title="T")
        assert "javascript:alert" not in html
        assert 'href="javascript' not in html
        # label still shown, just not as a live link
        assert "click" in html

    def test_data_uri_url_neutralized(self):
        arg = _argument(links=[ReportLink("x", "data:text/html,<script>alert(1)</script>")])
        html = render_html_report([arg], title="T")
        assert 'href="data:' not in html

    def test_http_and_mailto_and_relative_allowed(self):
        arg = _argument(links=[
            ReportLink("a", "https://example.test/p"),
            ReportLink("b", "mailto:x@example.test"),
            ReportLink("c", "/relative/path"),
            ReportLink("d", "#anchor"),
        ])
        html = render_html_report([arg], title="T")
        assert 'href="https://example.test/p"' in html
        assert 'href="mailto:x@example.test"' in html
        assert 'href="/relative/path"' in html
        assert 'href="#anchor"' in html

    def test_csv_formula_injection_neutralized(self):
        df = pd.DataFrame({"a": ["=1+1", "@cmd", "-2+3", "safe"]})
        text = export_table(df, "csv").decode("utf-8")
        assert "'=1+1" in text and "'@cmd" in text and "'-2+3" in text
        # a benign value is untouched
        assert "safe" in text

    def test_xlsx_formula_injection_neutralized(self):
        import openpyxl

        df = pd.DataFrame({"a": ["=1+1", "safe"]})
        wb = openpyxl.load_workbook(io.BytesIO(export_table(df, "xlsx")))
        values = [c.value for row in wb[wb.sheetnames[0]].iter_rows() for c in row]
        assert "'=1+1" in values  # stored as text, not a live formula
        assert "safe" in values

    def test_theme_css_injection_neutralized(self):
        branding = {"colors": {"primary": "#123456"},
                    "fonts": {"default_font": "Arial</style><script>alert(1)</script>"}}
        html = render_html_report([_argument()], title="T", theme=branding)
        assert "<script>alert(1)" not in html
        assert "</style><script" not in html

    def test_unknown_theme_logs_warning(self, caplog):
        import logging

        with caplog.at_level(logging.WARNING):
            render_html_report([_argument()], title="T", theme="no-such-theme-xyz")
        assert any("theme" in r.message.lower() for r in caplog.records)

    def test_xlsx_emphasis_stripped(self):
        import openpyxl

        df = pd.DataFrame({"opt": ["A", "B"], EMPHASIS_COLUMN: ["chosen", "dim"]})
        wb = openpyxl.load_workbook(io.BytesIO(export_table(df, "xlsx")))
        values = [c.value for row in wb[wb.sheetnames[0]].iter_rows() for c in row]
        assert "opt" in values
        assert "__emphasis__" not in values and "chosen" not in values


class TestFonts:
    def test_no_dir_is_noop(self):
        assert register_report_fonts(None) == []

    def test_missing_dir_is_noop(self):
        assert register_report_fonts("/no/such/dir") == []

    def test_default_families(self):
        assert "Alexandria" in DEFAULT_FAMILIES and "Sora" in DEFAULT_FAMILIES

    def test_find_font_file(self, tmp_path):
        (tmp_path / "Alexandria.ttf").write_bytes(b"x")
        assert find_font_file("Alexandria", str(tmp_path)).endswith("Alexandria.ttf")

    def test_invalid_ttf_is_noop_safe(self, tmp_path):
        (tmp_path / "Alexandria.ttf").write_bytes(b"not-a-font")
        assert isinstance(register_report_fonts(str(tmp_path), families=["Alexandria"]), list)
