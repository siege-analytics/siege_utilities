"""Escape plain data before embedding it in reporting markup."""

from html import escape


def _escape_paragraph(text: str) -> str:
    """Escape characters ReportLab Paragraph parses as mini-HTML markup.

    Paragraph treats ``<`` as a tag start and ``&`` as an entity start;
    a raw user string like ``"Q&A about <3 favorites"`` raises a parse
    error mid-render. We escape both before they reach the parser.
    Order matters — escape ``&`` first so the ``&`` introduced by
    ``&lt;`` / ``&gt;`` is not re-escaped.
    """
    if not isinstance(text, str):
        text = str(text)
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _escape_folium_markup(text) -> str:
    """Escape a value for embedding in Folium popup/tooltip HTML.

    ``folium.Popup`` compiles the HTML it is given as a Jinja2 template in
    branca's non-sandboxed environment, so a value holding Jinja2 delimiters is
    otherwise evaluated: ``{{ 7 * 191 }}`` renders as ``1337`` and a malformed
    ``{{`` raises a TemplateSyntaxError mid-render (#1939, same class as the
    map-title injection fixed in #1938). HTML-escape first, then write braces as
    the character references ``&#123;`` / ``&#125;`` — every Jinja2 delimiter
    (``{{``, ``{%``, ``{#``) starts with a brace, so none can form, and a
    browser still shows the braces as typed.
    """
    return escape(str(text)).replace("{", "&#123;").replace("}", "&#125;")


def _build_popup_html(label=None, details=()) -> str:
    """Build a Folium popup with a bold label and plain-text detail lines."""
    parts = []
    if label is not None:
        parts.append(f"<b>{_escape_folium_markup(label)}</b>")
    parts.extend(_escape_folium_markup(detail) for detail in details)
    return "<br>".join(parts)
