"""Shared report content model (``ReportSpec``) — one authored spec, many formats.

The reporting package historically carried a *different* content currency per
format: :class:`~siege_utilities.reporting.pages.page_models.Argument` fed only
HTML (:func:`~siege_utilities.reporting.html_report.render_html_report`) and
CSV/XLSX (:func:`~siege_utilities.reporting.tabular_export.export_arguments`);
the PDF builder (:class:`~siege_utilities.reporting.report_generator.ReportGenerator`)
consumed a bespoke ``{'sections': [...]}`` dict; the PPTX builder
(:class:`~siege_utilities.reporting.powerpoint_generator.PowerPointGenerator`)
consumed its own ``report_data`` / ``presentation_config`` dicts. "Author once,
render to many formats" was therefore impossible (#2298).

``ReportSpec`` promotes ``Argument`` to the shared content model: a report is a
title plus report-level metadata plus an ordered list of ``Argument`` objects,
and a single spec renders to **HTML, CSV, XLSX, PDF and PPTX** through adapters
that translate it into each builder's native input. The existing
``Argument``/``render_html_report``/``ReportGenerator``/``PowerPointGenerator``
contracts are untouched — the adapters sit on top, so the authored currency is
unified without breaking any current caller (e.g. StoreMinder's banner-book
render path).

``theme`` is a render-time choice everywhere: set a default on the spec and
override per call (``spec.to_html(theme=...)`` / ``to_pdf`` / ``to_pptx``),
matching HTML's per-call theme, :meth:`ReportGenerator.rebrand` and
:meth:`PowerPointGenerator.rebrand`.

Per-format fidelity (each format renders what it can carry):

================  ====================================================
Field             HTML / CSV / XLSX / PDF / PPTX
================  ====================================================
``headline``      section / slide title everywhere
``narrative``     HTML paragraph, PDF text, PPTX content slide (CSV: row)
``table``         rendered table in every format
``chart``         embedded image (HTML/PDF/PPTX); omitted from CSV/XLSX
``caption``       figure caption (HTML/PDF/PPTX)
``base_note``,    small notes (HTML); CSV rows; omitted elsewhere
``source_note``
``links``         anchors (HTML); rows (CSV)
``honesty_tag``   provenance pill (HTML)
================  ====================================================
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, List, Optional, Sequence, Union

__all__ = ["ReportSpec"]


@dataclass
class ReportSpec:
    """A format-agnostic report: title + metadata + ordered ``Argument`` list.

    Attributes:
        title: Report title (document title / first slide / PDF title page).
        arguments: Ordered :class:`Argument` objects — the report's content.
        subtitle: Optional subtitle under the title.
        client_name: Optional client/organisation; also the generator client
            name for the PDF/PPTX output paths. Defaults to ``title`` when a
            generator needs one.
        prepared_by: Optional "prepared by" attribution (HTML header).
        author: Optional author (PDF title page).
        source_note: Optional footer / closing note (HTML footer; PDF closing
            text).
        executive_summary: Optional decision-first summary rendered before the
            exhibits (HTML card; PDF/PPTX leading section).
        glossary: Optional "how to read this" entries — ``(term, definition)``
            pairs or ``{"term", "definition"}`` mappings (HTML only).
        theme: Default theme (a ``Theme``, a bundled theme name, a
            ``branding_config`` mapping, or ``None``). Overridable per render.
        start_date, end_date: Optional reporting-period bounds (PDF title page).
    """

    title: str
    arguments: List[Any] = field(default_factory=list)
    subtitle: Optional[str] = None
    client_name: Optional[str] = None
    prepared_by: Optional[str] = None
    author: Optional[str] = None
    source_note: Optional[str] = None
    executive_summary: Optional[str] = None
    glossary: Optional[Sequence[Any]] = None
    theme: Any = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None

    # ---------------------------------------------------------------- helpers
    def _args(self) -> list:
        return list(self.arguments)

    def _theme(self, override: Any) -> Any:
        """Render-time theme: an explicit override wins over the spec default.

        A sentinel is not needed — ``None`` is "no theme", and overriding to
        the (already-``None``) default is a no-op, so a plain ``is not None``
        check gives the intended "override only when asked" behaviour.
        """
        return override if override is not None else self.theme

    def _client(self) -> str:
        return self.client_name or self.title or "Report"

    # ------------------------------------------------------------------- HTML
    def to_html(self, *, theme: Any = None, chart_format: str = "png") -> str:
        """Render to a standalone branded HTML string.

        Delegates to :func:`~siege_utilities.reporting.html_report.render_html_report`
        — the existing ``Argument`` consumer — so HTML output is byte-identical
        to calling it directly with the same arguments.
        """
        from .html_report import render_html_report

        return render_html_report(
            self._args(),
            title=self.title,
            subtitle=self.subtitle,
            theme=self._theme(theme),
            client_name=self.client_name,
            prepared_by=self.prepared_by,
            source_note=self.source_note,
            chart_format=chart_format,
            executive_summary=self.executive_summary,
            glossary=self.glossary,
        )

    # --------------------------------------------------------------- tabular
    def to_tabular(
        self, fmt: str, path: Optional[Union[str, Path]] = None
    ) -> bytes:
        """Export the arguments' tables to ``"csv"`` or ``"xlsx"`` bytes.

        Delegates to
        :func:`~siege_utilities.reporting.tabular_export.export_arguments`.
        """
        from .tabular_export import export_arguments

        return export_arguments(self._args(), fmt, path)

    # -------------------------------------------------------------------- PDF
    def to_pdf(
        self,
        output_path: Union[str, Path],
        *,
        theme: Any = None,
        output_dir: Optional[Path] = None,
        template_config: Optional[str] = None,
        asset_registry: Optional[Any] = None,
    ) -> str:
        """Render to a PDF at ``output_path`` and return the path as ``str``.

        Builds a :class:`ReportGenerator` for the effective theme, translates
        the spec into the generator's ``{'metadata', 'sections'}`` dict, and
        calls :meth:`ReportGenerator.generate_pdf_report`. The generator is
        untouched — the translation sits on top.
        """
        from .report_generator import ReportGenerator

        generator = ReportGenerator(
            self._client(), output_dir=output_dir,
            theme=self._theme(theme), asset_registry=asset_registry,
        )
        report_content = self._to_report_content()
        generator.generate_pdf_report(
            report_content, str(output_path), template_config=template_config
        )
        return str(output_path)

    def _to_report_content(self) -> dict:
        """Translate the spec into ``ReportGenerator``'s report_content dict."""
        sections: List[dict] = []

        if self.executive_summary:
            sections.append({
                "type": "executive_summary",
                "title": "Executive summary",
                "content": str(self.executive_summary),
            })

        for index, arg in enumerate(self._args(), start=1):
            headline = getattr(arg, "headline", None) or f"Item {index}"

            narrative = getattr(arg, "narrative", None)
            # The headline must appear even when there is no narrative, so a
            # text section (which carries the heading) is always emitted; an
            # empty string is a valid, if warned, text content.
            sections.append({
                "type": "text",
                "title": headline,
                "content": str(narrative) if narrative else "",
            })

            headers, rows = _table_frame(getattr(arg, "table", None))
            if rows:
                sections.append({
                    "type": "table",
                    "content": {"data": rows, "headers": headers},
                })

            figures = _figures(arg)
            if figures:
                sections.append({
                    "type": "charts",
                    "content": {
                        "charts": figures,
                        "description": str(getattr(arg, "caption", "") or ""),
                    },
                })

        if self.source_note:
            sections.append({"type": "text", "content": str(self.source_note)})

        return {
            "metadata": {
                "title": self.title,
                "subtitle": self.subtitle or "",
                "author": self.author or "",
                "client": self.client_name or "",
            },
            "sections": sections,
        }

    # ------------------------------------------------------------------- PPTX
    def to_pptx(
        self,
        *,
        theme: Any = None,
        output_dir: Optional[Path] = None,
        asset_registry: Optional[Any] = None,
    ) -> Path:
        """Render to a PowerPoint deck and return its ``Path``.

        Builds a :class:`PowerPointGenerator` for the effective theme,
        translates the spec into a custom-presentation config (one or more
        slides per ``Argument``), and calls
        :meth:`PowerPointGenerator.create_custom_presentation`. Matplotlib
        figures on an ``Argument`` are rendered to temporary PNGs for the
        duration of the build (PowerPoint embeds image files, not figures).
        """
        import tempfile

        from .powerpoint_generator import PowerPointGenerator

        generator = PowerPointGenerator(
            self._client(), output_dir=output_dir,
            theme=self._theme(theme), asset_registry=asset_registry,
        )
        with tempfile.TemporaryDirectory(prefix="reportspec_pptx_") as tmp:
            config = self._to_presentation_config(Path(tmp))
            return generator.create_custom_presentation(config)

    def _to_presentation_config(self, image_dir: Path) -> dict:
        """Translate the spec into ``create_custom_presentation``'s config."""
        slides: List[dict] = []

        if self.executive_summary:
            slides.append({
                "type": "content",
                "title": "Executive Summary",
                "content": str(self.executive_summary),
            })

        for index, arg in enumerate(self._args(), start=1):
            headline = getattr(arg, "headline", None) or f"Item {index}"

            narrative = getattr(arg, "narrative", None)
            if narrative:
                slides.append({
                    "type": "content", "title": headline,
                    "content": str(narrative),
                })

            headers, rows = _table_frame(getattr(arg, "table", None))
            if rows:
                slides.append({
                    "type": "table", "title": headline,
                    "headers": headers, "data": rows,
                })

            image_path = _render_first_figure(arg, image_dir, index)
            if image_path is not None:
                slides.append({
                    "type": "chart", "title": headline,
                    "image_path": image_path,
                    "caption": getattr(arg, "caption", None),
                })

            # An argument with only a headline still deserves a slide.
            if not narrative and not rows and image_path is None:
                slides.append({
                    "type": "content", "title": headline, "content": headline,
                })

        return {"type": "report", "title": self.title, "slides": slides}


# --------------------------------------------------------------------------- helpers

def _table_frame(table: Any):
    """Return ``(headers, rows)`` for a report table, or ``([], [])`` if empty.

    Uses the same coercion as the tabular/HTML renderers (``table_to_dataframe``
    + ``split_emphasis``) so the reserved emphasis column is dropped and a named
    index is promoted to a column — the table is identical across formats.
    """
    from .tabular_export import split_emphasis, table_to_dataframe

    df, _ = split_emphasis(table_to_dataframe(table))
    if df.empty:
        return [], []
    headers = [str(col) for col in df.columns]
    rows = [list(record) for record in df.itertuples(index=False, name=None)]
    return headers, rows


def _figures(arg: Any) -> list:
    """Return the renderable figures on an ``Argument`` (chart, then map).

    Only objects a chart renderer can embed are returned; the PDF chart path
    (``_process_chart_list``) accepts matplotlib ``Figure`` objects directly.
    """
    figures = []
    for attr in ("chart", "map_figure"):
        fig = getattr(arg, attr, None)
        if fig is not None:
            figures.append(fig)
    return figures


def _render_first_figure(arg: Any, image_dir: Path, index: int) -> Optional[str]:
    """Save an ``Argument``'s first matplotlib figure to a PNG, return its path.

    PowerPoint embeds image *files*, not figures, so a matplotlib ``Figure`` is
    rendered to ``image_dir``. Returns ``None`` when there is no figure or it is
    not a savable matplotlib figure (a non-matplotlib map object is skipped
    rather than guessed at).
    """
    for fig in _figures(arg):
        if hasattr(fig, "savefig"):
            out = image_dir / f"figure_{index}.png"
            fig.savefig(str(out), format="png", bbox_inches="tight", dpi=150)
            return str(out)
    return None
