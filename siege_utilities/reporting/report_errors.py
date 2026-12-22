"""Dependency-free report-generation exceptions (#2295).

``TableRowTooTallError`` is a plain ``ValueError`` subclass a caller catches
around PDF generation. It lived in ``report_generator``, which imports pandas,
reportlab templates and the matplotlib-backed chart generator at module top, so
it could not be named on a minimal install. Defined here (stdlib-only) and
re-exported from ``report_generator`` unchanged. See the
``geo.geocoding_errors`` precedent.
"""

from __future__ import annotations

__all__ = ["TableRowTooTallError"]


class TableRowTooTallError(ValueError):
    """Raised when a report table row is taller than a page and cannot be split.

    Rows of text are split across pages; a row holding an image or several
    flowables taller than a page cannot be. The message names the table
    section, row and column. No PDF is written.
    """
