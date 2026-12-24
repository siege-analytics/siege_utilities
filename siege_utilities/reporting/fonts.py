"""Font registration for branded reports.

Registers brand font families with both reportlab's ``pdfmetrics`` (PDF output)
and matplotlib's font manager (chart rendering), so a themed report can use the
brand faces end to end.

The helper is **no-op-safe**: when no matching font files are found (or
reportlab / matplotlib are not installed) it registers nothing and returns an
empty list rather than raising. Drop ``<Family>.ttf`` / ``<Family>-Regular.ttf``
files into a directory and pass it as ``font_dir`` to register them.
"""

from __future__ import annotations

import os
from typing import Iterable, List, Optional

__all__ = ["DEFAULT_FAMILIES", "find_font_file", "register_report_fonts"]

#: Brand display/body families registered by default when present in ``font_dir``.
DEFAULT_FAMILIES = ("Alexandria", "Sora")

_FILENAME_PATTERNS = ("{family}.ttf", "{family}-Regular.ttf", "{family}-regular.ttf")


def find_font_file(family: str, font_dir: str) -> Optional[str]:
    """Return the path to ``family``'s TTF in ``font_dir``, or ``None``."""
    if not font_dir or not os.path.isdir(font_dir):
        return None
    for pattern in _FILENAME_PATTERNS:
        candidate = os.path.join(font_dir, pattern.format(family=family))
        if os.path.isfile(candidate):
            return candidate
    return None


def register_report_fonts(
    font_dir: Optional[str] = None,
    families: Optional[Iterable[str]] = None,
) -> List[str]:
    """Register brand font families with reportlab and matplotlib.

    Args:
        font_dir: Directory holding ``<Family>.ttf`` files. If ``None`` or no
            matching files are present, nothing is registered.
        families: Family names to register. Defaults to :data:`DEFAULT_FAMILIES`.

    Returns:
        The list of family names successfully registered (possibly empty). The
        call never raises on a missing directory, missing library, or an
        unreadable/invalid font file.
    """
    families = tuple(families) if families is not None else DEFAULT_FAMILIES
    registered: List[str] = []

    if not font_dir:
        return registered

    for family in families:
        path = find_font_file(family, font_dir)
        if path is None:
            continue
        ok_pdf = _register_reportlab(family, path)
        ok_mpl = _register_matplotlib(path)
        if ok_pdf or ok_mpl:
            registered.append(family)

    return registered


def _register_reportlab(family: str, path: str) -> bool:
    try:
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
    except Exception:
        return False
    try:
        pdfmetrics.registerFont(TTFont(family, path))
        return True
    except Exception:
        return False


def _register_matplotlib(path: str) -> bool:
    try:
        from matplotlib import font_manager
    except Exception:
        return False
    try:
        font_manager.fontManager.addfont(path)
        return True
    except Exception:
        return False
