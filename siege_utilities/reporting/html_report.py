"""Standalone branded HTML report rendering.

Renders a list of :class:`~siege_utilities.reporting.pages.page_models.Argument`
objects to a single self-contained, framework-agnostic HTML string: no template
engine, no external assets. Charts (matplotlib figures on ``Argument.chart``)
are embedded as ``<img>`` ``data:`` URIs; tables come from the argument's
``DataFrame``/``Chain``; brand colours and fonts come from a
:class:`~siege_utilities.reporting.theming.theme.Theme` (by object, name, or a
pre-built ``branding_config`` mapping).

``Argument.links`` (a list of
:class:`~siege_utilities.reporting.pages.page_models.ReportLink`) renders as
anchors beneath each section.
"""

from __future__ import annotations

import base64
import io
import logging
import re
from html import escape
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Sequence, Union

from .tabular_export import split_emphasis, table_to_dataframe

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .pages.page_models import Argument

log = logging.getLogger(__name__)

__all__ = ["DEFAULT_HTML_BRANDING", "figure_to_data_uri", "render_html_report"]

# Schemes allowed on a rendered anchor; anything else (javascript:, data:, ...)
# is neutralized to a non-link so a ReportLink URL cannot execute script.
_SAFE_URL_SCHEMES = frozenset({"http", "https", "mailto"})
_URL_SCHEME_RE = re.compile(r"^([a-zA-Z][a-zA-Z0-9+.\-]*):")
# Characters a theme-supplied value must not carry into a <style> block: they
# could close the element (</style>) or break out of a CSS declaration.
_CSS_UNSAFE_RE = re.compile(r"""[<>{};"'\\\n\r]""")


def _safe_href(url: Any) -> Optional[str]:
    """Return ``url`` if safe to use as an ``href``, else ``None``.

    Allows relative URLs (no scheme, or starting ``/`` ``#`` ``?``) and the
    http/https/mailto schemes. Control characters and whitespace are stripped
    before scheme inspection because browsers ignore them inside a scheme
    (e.g. ``java\\tscript:`` → ``javascript:``).
    """
    if not url:
        return None
    cleaned = re.sub(r"[\x00-\x20]+", "", str(url))
    if not cleaned:
        return None
    match = _URL_SCHEME_RE.match(cleaned)
    if match is None:
        return str(url)  # no scheme → relative, safe
    return str(url) if match.group(1).lower() in _SAFE_URL_SCHEMES else None


def _css_token(value: Any) -> str:
    """Strip characters that could break out of a CSS value / ``<style>``."""
    return _CSS_UNSAFE_RE.sub("", str(value))

#: Neutral fallback branding when no theme is supplied.
DEFAULT_HTML_BRANDING: Dict[str, Any] = {
    "colors": {
        "primary": "#1F2A44",
        "secondary": "#5B6B8C",
        "accent": "#2E7D6B",
        "text_color": "#1A1A1A",
        "background": "#FFFFFF",
    },
    "fonts": {"default_font": "Helvetica, Arial, sans-serif"},
}

_IMAGE_MIME = {"png": "image/png", "svg": "image/svg+xml"}


def figure_to_data_uri(fig: Any, fmt: str = "png", dpi: int = 150) -> str:
    """Render a matplotlib ``Figure`` to a ``data:`` URI, or ``""`` on failure.

    Returns ``""`` for a ``None`` figure or if matplotlib cannot save it.
    """
    if fig is None:
        return ""
    if fmt not in _IMAGE_MIME:
        raise ValueError(f"unsupported image format {fmt!r}; expected png or svg")
    if not hasattr(fig, "savefig"):
        return ""
    buffer = io.BytesIO()
    try:
        fig.savefig(
            buffer, format=fmt, dpi=dpi, bbox_inches="tight",
            facecolor="white", edgecolor="none",
        )
    except Exception as exc:
        log.warning("figure_to_data_uri: chart savefig failed, omitting image: %s", exc)
        return ""
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return f"data:{_IMAGE_MIME[fmt]};base64,{encoded}"


def render_html_report(
    arguments: Union["Argument", Sequence["Argument"]],
    *,
    title: str,
    subtitle: Optional[str] = None,
    theme: Any = None,
    client_name: Optional[str] = None,
    prepared_by: Optional[str] = None,
    source_note: Optional[str] = None,
    chart_format: str = "png",
    executive_summary: Optional[str] = None,
    glossary: Optional[Sequence[Any]] = None,
) -> str:
    """Render ``arguments`` to a standalone branded HTML document string.

    Args:
        arguments: A single ``Argument`` or a sequence of them.
        title: Report title (document ``<title>`` and header).
        subtitle: Optional subtitle under the title.
        theme: A ``Theme``, a bundled theme name, a ``branding_config`` mapping,
            or ``None`` (neutral defaults).
        client_name: Optional client/organisation shown in the header.
        prepared_by: Optional "prepared by" attribution in the header.
        source_note: Optional footer note.
        chart_format: ``"png"`` or ``"svg"`` for embedded chart images.
        executive_summary: Optional decision-first summary rendered as a
            prominent card at the very top, before the detailed exhibits. Blank
            lines separate paragraphs.
        glossary: Optional "how to read this" glossary rendered at the end, as a
            sequence of ``(term, definition)`` pairs or ``{"term", "definition"}``
            mappings.

    Returns:
        A complete, self-contained HTML string.

    Report conventions this renderer supports (generic "deck" idiom): an
    executive-summary-first section; per-``Argument`` plain-language
    ``narrative``, a figure ``caption`` and an ``honesty_tag`` pill
    (MEASURED/PROXY/PLANNED/VERDICT); branded tables with a highlight
    (``chosen``) and dim (``dim``) row class driven by a reserved
    ``__emphasis__`` table column, and right-aligned numeric columns.
    """
    args = list(arguments) if isinstance(arguments, (list, tuple)) else [arguments]
    branding = _resolve_branding(theme)
    colors = branding.get("colors", {})
    fonts = branding.get("fonts", {})
    # Theme values are interpolated into a <style> block, so strip any
    # CSS/element-breakout characters first (a hostile theme font value like
    # "Arial</style><script>..." must not escape the stylesheet).
    palette = {
        "primary": _css_token(colors.get("primary", "#1F2A44")),
        "secondary": _css_token(colors.get("secondary", "#5B6B8C")),
        "accent": _css_token(colors.get("accent", "#2E7D6B")),
        "text": _css_token(colors.get("text_color", "#1A1A1A")),
        "background": _css_token(colors.get("background", "#FFFFFF")),
    }
    font_family = _css_token(fonts.get("default_font", "Helvetica, Arial, sans-serif"))

    parts: List[str] = []
    parts.append("<!DOCTYPE html>")
    parts.append('<html lang="en"><head><meta charset="utf-8">')
    parts.append('<meta name="viewport" content="width=device-width, initial-scale=1">')
    parts.append(f"<title>{escape(title)}</title>")
    parts.append(_style_block(palette, font_family))
    parts.append("</head><body>")
    parts.append(_header_html(title, subtitle, client_name, prepared_by))

    if executive_summary:
        parts.append(_exec_summary_html(executive_summary))

    for arg in args:
        parts.append(_argument_html(arg, chart_format))

    if glossary:
        parts.append(_glossary_html(glossary))

    if source_note:
        parts.append(f'<footer class="report-footer">{escape(source_note)}</footer>')
    parts.append("</body></html>")
    return "\n".join(parts)


# --------------------------------------------------------------------------- internals

def _resolve_branding(theme: Any) -> Dict[str, Any]:
    if theme is None:
        return dict(DEFAULT_HTML_BRANDING)
    if isinstance(theme, dict):
        return theme
    to_branding = getattr(theme, "to_branding_config", None)
    if callable(to_branding):
        return to_branding()
    if isinstance(theme, str):
        try:
            from .theming import get_theme

            return get_theme(theme).to_branding_config()
        except Exception as exc:
            log.warning(
                "render_html_report: unknown theme %r (%s); using default branding. "
                "The report will render UNBRANDED — check the theme name.",
                theme, exc,
            )
            return dict(DEFAULT_HTML_BRANDING)
    return dict(DEFAULT_HTML_BRANDING)


def _style_block(palette: Dict[str, str], font_family: str) -> str:
    return (
        "<style>"
        f"body{{font-family:{font_family};color:{palette['text']};"
        f"background:{palette['background']};margin:0;padding:0 24px 48px;line-height:1.5;}}"
        f"header.report-header{{border-bottom:4px solid {palette['primary']};padding:24px 0 16px;margin-bottom:24px;}}"
        f"header.report-header h1{{color:{palette['primary']};margin:0 0 4px;font-size:28px;}}"
        f".subtitle{{color:{palette['secondary']};font-size:16px;}}"
        f".meta{{color:{palette['secondary']};font-size:12px;margin-top:8px;}}"
        "section.report-item{margin:0 0 36px;padding-bottom:8px;border-bottom:1px solid #e5e7eb;}"
        f"section.report-item h2{{color:{palette['primary']};font-size:20px;margin:0 0 8px;}}"
        ".narrative{margin:0 0 12px;}"
        ".report-table table{border-collapse:collapse;width:100%;font-size:13px;}"
        f".report-table th{{background:{palette['primary']};color:#fff;text-align:left;padding:6px 10px;}}"
        ".report-table td{padding:6px 10px;border-bottom:1px solid #e5e7eb;}"
        ".report-table tbody tr:nth-child(even) td{background:#f7f8fa;}"
        ".report-table th.num,.report-table td.num{text-align:right;font-variant-numeric:tabular-nums;}"
        f".report-table tbody tr.chosen td{{background:{palette['accent']}1a;font-weight:600;"
        f"box-shadow:inset 3px 0 0 {palette['accent']};}}"
        ".report-table tbody tr.dim td{color:#8a8a8a;font-style:italic;}"
        ".report-chart{margin:14px 0;}.report-chart img{max-width:100%;height:auto;}"
        f".caption{{font-size:12px;color:{palette['secondary']};margin:4px 0 0;font-style:italic;}}"
        f".notes{{font-size:11px;color:{palette['secondary']};margin-top:6px;}}"
        ".honesty-tag{display:inline-block;margin-left:8px;padding:1px 8px;border-radius:9px;"
        "font-size:10px;font-weight:700;letter-spacing:.04em;vertical-align:middle;color:#fff;}"
        ".honesty-tag.tag-measured{background:#2E7D6B;}"
        ".honesty-tag.tag-proxy{background:#B07D2B;}"
        ".honesty-tag.tag-planned{background:#5B6B8C;}"
        f".honesty-tag.tag-verdict{{background:{palette['primary']};}}"
        ".honesty-tag.tag-other{background:#6b7280;}"
        f".exec-summary{{border:1px solid {palette['primary']};border-left:5px solid {palette['primary']};"
        "border-radius:6px;padding:14px 18px;margin:0 0 28px;background:#f7f8fa;}}"
        f".exec-summary h2{{color:{palette['primary']};font-size:18px;margin:0 0 8px;}}"
        ".exec-summary p{margin:0 0 8px;}"
        f".glossary{{margin:28px 0 0;border-top:1px solid #e5e7eb;padding-top:14px;}}"
        f".glossary h2{{color:{palette['primary']};font-size:16px;margin:0 0 8px;}}"
        ".glossary dt{font-weight:600;margin-top:6px;}"
        f".glossary dd{{margin:0 0 2px;color:{palette['secondary']};}}"
        ".entity-links{margin:10px 0 0;padding:0;list-style:none;font-size:12px;}"
        ".entity-links li{display:inline-block;margin:0 10px 6px 0;}"
        f".entity-links a{{color:{palette['accent']};text-decoration:none;}}"
        f".entity-links .kind{{color:{palette['secondary']};text-transform:uppercase;font-size:10px;letter-spacing:.04em;}}"
        f"footer.report-footer{{color:{palette['secondary']};font-size:11px;margin-top:24px;}}"
        "</style>"
    )


def _header_html(
    title: str, subtitle: Optional[str], client_name: Optional[str], prepared_by: Optional[str]
) -> str:
    out = ['<header class="report-header">', f"<h1>{escape(title)}</h1>"]
    if subtitle:
        out.append(f'<div class="subtitle">{escape(subtitle)}</div>')
    meta = []
    if client_name:
        meta.append(escape(client_name))
    if prepared_by:
        meta.append(f"Prepared by {escape(prepared_by)}")
    if meta:
        out.append(f'<div class="meta">{" &middot; ".join(meta)}</div>')
    out.append("</header>")
    return "".join(out)


def _argument_html(arg: Any, chart_format: str) -> str:
    out = ['<section class="report-item">']
    headline = getattr(arg, "headline", "") or ""
    out.append(f"<h2>{escape(headline)}{_honesty_pill(getattr(arg, 'honesty_tag', None))}</h2>")
    narrative = getattr(arg, "narrative", "") or ""
    if narrative:
        out.append(f'<p class="narrative">{escape(narrative)}</p>')

    df = table_to_dataframe(getattr(arg, "table", None))
    if not df.empty:
        out.append(f'<div class="report-table">{_render_table_html(df)}</div>')

    uri = figure_to_data_uri(getattr(arg, "chart", None), fmt=chart_format)
    if uri:
        out.append(f'<div class="report-chart"><img src="{uri}" alt="{escape(headline)} chart">')
        caption = getattr(arg, "caption", None)
        if caption:
            out.append(f'<div class="caption">{escape(str(caption))}</div>')
        out.append("</div>")
    else:
        caption = getattr(arg, "caption", None)
        if caption:
            out.append(f'<div class="caption">{escape(str(caption))}</div>')

    for note_attr in ("base_note", "source_note"):
        note = getattr(arg, note_attr, None)
        if note:
            out.append(f'<div class="notes">{escape(str(note))}</div>')

    links = getattr(arg, "links", None) or []
    if links:
        out.append('<ul class="entity-links">')
        for link in links:
            kind = escape(str(getattr(link, "kind", "") or ""))
            label = escape(str(getattr(link, "label", "")))
            url = getattr(link, "url", None)
            href = _safe_href(url)
            anchor = f'<a href="{escape(href)}">{label}</a>' if href else f"<span>{label}</span>"
            out.append(f'<li><span class="kind">{kind}</span> {anchor}</li>')
        out.append("</ul>")

    out.append("</section>")
    return "".join(out)


_KNOWN_TAGS = {"measured", "proxy", "planned", "verdict"}


def _honesty_pill(tag: Any) -> str:
    if not tag:
        return ""
    text = str(tag).strip()
    if not text:
        return ""
    slug = text.lower() if text.lower() in _KNOWN_TAGS else "other"
    return f' <span class="honesty-tag tag-{slug}">{escape(text)}</span>'


def _render_table_html(df) -> str:
    """Render a DataFrame as a branded HTML table.

    Numeric columns are right-aligned (``num`` class). A reserved
    ``__emphasis__`` column (see :data:`~siege_utilities.reporting.tabular_export.EMPHASIS_COLUMN`)
    drives a per-row ``chosen`` (highlight) / ``dim`` class and is not displayed.
    """
    import pandas as pd

    df, emphasis = split_emphasis(df)
    columns = list(df.columns)
    numeric = [pd.api.types.is_numeric_dtype(df[col]) for col in columns]

    head = "".join(
        f'<th class="num">{escape(str(col))}</th>' if is_num else f"<th>{escape(str(col))}</th>"
        for col, is_num in zip(columns, numeric)
    )

    body_rows = []
    for row_index, record in enumerate(df.itertuples(index=False, name=None)):
        cells = "".join(
            f'<td class="num">{escape(_fmt(value))}</td>' if is_num else f"<td>{escape(_fmt(value))}</td>"
            for value, is_num in zip(record, numeric)
        )
        row_class = _emphasis_class(emphasis, row_index)
        tr_open = f'<tr class="{row_class}">' if row_class else "<tr>"
        body_rows.append(f"{tr_open}{cells}</tr>")

    return (
        "<table><thead><tr>" + head + "</tr></thead>"
        "<tbody>" + "".join(body_rows) + "</tbody></table>"
    )


def _emphasis_class(emphasis, index: int) -> str:
    if not emphasis or index >= len(emphasis):
        return ""
    value = emphasis[index]
    if value in ("chosen", "pass", "highlight"):
        return "chosen"
    if value in ("dim", "planned", "not-chosen"):
        return "dim"
    return ""


def _fmt(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value != value:  # NaN
        return ""
    return str(value)


def _exec_summary_html(summary: str) -> str:
    paragraphs = [p.strip() for p in str(summary).split("\n\n") if p.strip()]
    body = "".join(f"<p>{escape(p)}</p>" for p in paragraphs) or f"<p>{escape(str(summary))}</p>"
    return f'<section class="exec-summary"><h2>Executive summary</h2>{body}</section>'


def _glossary_html(glossary: Sequence[Any]) -> str:
    items = []
    for entry in glossary:
        if isinstance(entry, dict):
            term = entry.get("term", "")
            definition = entry.get("definition", "")
        else:
            term, definition = entry[0], entry[1]
        items.append(f"<dt>{escape(str(term))}</dt><dd>{escape(str(definition))}</dd>")
    if not items:
        return ""
    return f'<section class="glossary"><h2>How to read this</h2><dl>{"".join(items)}</dl></section>'
