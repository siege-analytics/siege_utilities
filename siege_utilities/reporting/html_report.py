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
from html import escape
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Sequence, Union

from .tabular_export import table_to_dataframe

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .pages.page_models import Argument

__all__ = ["render_html_report", "figure_to_data_uri", "DEFAULT_HTML_BRANDING"]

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
    except Exception:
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

    Returns:
        A complete, self-contained HTML string.
    """
    args = list(arguments) if isinstance(arguments, (list, tuple)) else [arguments]
    branding = _resolve_branding(theme)
    colors = branding.get("colors", {})
    fonts = branding.get("fonts", {})
    palette = {
        "primary": colors.get("primary", "#1F2A44"),
        "secondary": colors.get("secondary", "#5B6B8C"),
        "accent": colors.get("accent", "#2E7D6B"),
        "text": colors.get("text_color", "#1A1A1A"),
        "background": colors.get("background", "#FFFFFF"),
    }
    font_family = fonts.get("default_font", "Helvetica, Arial, sans-serif")

    parts: List[str] = []
    parts.append("<!DOCTYPE html>")
    parts.append('<html lang="en"><head><meta charset="utf-8">')
    parts.append('<meta name="viewport" content="width=device-width, initial-scale=1">')
    parts.append(f"<title>{escape(title)}</title>")
    parts.append(_style_block(palette, font_family))
    parts.append("</head><body>")
    parts.append(_header_html(title, subtitle, client_name, prepared_by))

    for arg in args:
        parts.append(_argument_html(arg, chart_format))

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
        except Exception:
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
        ".report-table tr:nth-child(even) td{background:#f7f8fa;}"
        ".report-chart{margin:14px 0;}.report-chart img{max-width:100%;height:auto;}"
        f".notes{{font-size:11px;color:{palette['secondary']};margin-top:6px;}}"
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
    out.append(f"<h2>{escape(headline)}</h2>")
    narrative = getattr(arg, "narrative", "") or ""
    if narrative:
        out.append(f'<p class="narrative">{escape(narrative)}</p>')

    df = table_to_dataframe(getattr(arg, "table", None))
    if not df.empty:
        out.append(f'<div class="report-table">{df.to_html(index=False, border=0, escape=True)}</div>')

    uri = figure_to_data_uri(getattr(arg, "chart", None), fmt=chart_format)
    if uri:
        out.append(f'<div class="report-chart"><img src="{uri}" alt="{escape(headline)} chart"></div>')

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
            anchor = f'<a href="{escape(str(url))}">{label}</a>' if url else f"<span>{label}</span>"
            out.append(f'<li><span class="kind">{kind}</span> {anchor}</li>')
        out.append("</ul>")

    out.append("</section>")
    return "".join(out)
