"""Discover and load the themes bundled with the library.

Bundled themes live beside this module as ``tokens/<name>.theme.json``
portable artifacts. :func:`get_theme` validates and returns one; callers then
render it into the branding seam with
:meth:`~siege_utilities.reporting.theming.theme.Theme.to_branding_config` or
:meth:`~siege_utilities.reporting.theming.theme.Theme.to_branding_model`.
"""

from __future__ import annotations

from pathlib import Path
from typing import List

from .theme import Theme

__all__ = ["TOKENS_DIR", "get_theme", "list_themes"]

#: Directory holding the bundled ``<name>.theme.json`` token artifacts.
TOKENS_DIR = Path(__file__).parent / "tokens"

_SUFFIX = ".theme.json"


def list_themes() -> List[str]:
    """Return the sorted names of every bundled theme."""
    return sorted(
        path.name[: -len(_SUFFIX)]
        for path in TOKENS_DIR.glob("*" + _SUFFIX)
        if path.is_file()
    )


def get_theme(name: str) -> Theme:
    """Load a bundled theme by name.

    Args:
        name: The theme slug, e.g. ``"storeminder"``.

    Returns:
        The validated :class:`Theme`.

    Raises:
        KeyError: If no bundled theme has that name.
    """
    path = TOKENS_DIR / f"{name}{_SUFFIX}"
    if not path.is_file():
        available = ", ".join(list_themes()) or "(none)"
        raise KeyError(f"unknown theme {name!r}; available: {available}")
    return Theme.from_json_file(path)
