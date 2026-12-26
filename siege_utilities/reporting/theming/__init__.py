"""Theming layer for the reporting engines.

A :class:`Theme` is a named, render-time-selectable design artifact carrying
colour tokens, a typography scale, spacing, component-style hooks and template
references. Bundled themes load by name via :func:`get_theme`; a theme renders
into the existing branding seam through ``Theme.to_branding_config()`` (the
nested mapping the engines read) or ``Theme.to_branding_model()`` (the typed
``BrandingConfig``).

    >>> from siege_utilities.reporting.theming import get_theme
    >>> theme = get_theme("storeminder")
    >>> theme.to_branding_config()["colors"]["primary"]
    '#1A2D7A'
"""

from .registry import TOKENS_DIR, get_theme, list_themes
from .theme import (
    BadgeStyle,
    CardStyle,
    ChartDefaults,
    ColorTokens,
    ComponentStyles,
    SpacingScale,
    TableStyle,
    TemplateRefs,
    Theme,
    TypographyScale,
)

__all__ = [
    "TOKENS_DIR",
    "BadgeStyle",
    "CardStyle",
    "ChartDefaults",
    "ColorTokens",
    "ComponentStyles",
    "SpacingScale",
    "TableStyle",
    "TemplateRefs",
    "Theme",
    "TypographyScale",
    "get_theme",
    "list_themes",
]
