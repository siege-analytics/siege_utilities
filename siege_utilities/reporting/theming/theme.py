"""Named, render-time-selectable themes for the reporting engines.

A :class:`Theme` is a portable, format-neutral design artifact the library
owns: colour tokens, a typography scale, a spacing scale, component-style
hooks (tables, pills/badges, cards, chart defaults) and template references.
One theme drives many renderers, so a deck, a PDF and a chart stay
brand-consistent by construction rather than by hand.

The reporting engines and the PDF side already consume a nested
``branding_config`` mapping (``colors`` / ``fonts`` / ``page_margins`` / ...)
and the typed :class:`~siege_utilities.config.models.branding_config.BrandingConfig`
model. A theme renders *down* into either of those existing seams through
:meth:`Theme.to_branding_config` and :meth:`Theme.to_branding_model`, so the
theming layer wires into the current render path without replacing it.

Binary assets (logos, brand marks) are referenced here only by string key;
resolving a key to bytes is the asset-registry concern, not this module's.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Union

from pydantic import BaseModel, Field, field_validator

if TYPE_CHECKING:  # pragma: no cover - typing only
    from siege_utilities.config.models.branding_config import BrandingConfig

__all__ = [
    "ColorTokens",
    "TypographyScale",
    "SpacingScale",
    "TableStyle",
    "BadgeStyle",
    "CardStyle",
    "ChartDefaults",
    "ComponentStyles",
    "TemplateRefs",
    "Theme",
]

#: Six-digit hex colour, the form matplotlib, ReportLab and python-pptx all read.
_HEX = r"^#[0-9A-Fa-f]{6}$"

#: Chart palette names the BrandingConfig model accepts (its field pattern).
_NAMED_PALETTES = (
    "viridis", "plasma", "inferno", "magma", "Blues", "Greens", "Reds",
    "Purples", "Oranges", "Greys", "YlOrRd", "YlGnBu", "RdYlBu",
)


def _check_hex_list(values: List[str], field: str) -> List[str]:
    """Return *values* when every entry is a six-digit hex colour."""
    for colour in values:
        if not isinstance(colour, str) or not re.match(_HEX, colour):
            raise ValueError(
                f"{field} entry {colour!r} must be a six-digit hex colour, "
                f"e.g. '#97C148'"
            )
    return values


class ColorTokens(BaseModel):
    """Brand colour tokens shared by every renderer."""

    model_config = {"extra": "forbid"}

    primary: str = Field(pattern=_HEX, description="Primary brand colour")
    secondary: str = Field(pattern=_HEX, description="Secondary brand colour")
    accent: str = Field(pattern=_HEX, description="Accent colour")
    surface: str = Field(pattern=_HEX, description="Page/background surface")
    surface_raised: str = Field(pattern=_HEX, description="Cards / elevated surface")
    text_primary: str = Field(pattern=_HEX, description="Primary text colour")
    text_secondary: str = Field(pattern=_HEX, description="Supporting text colour")
    series: List[str] = Field(
        default_factory=list,
        description="Ordered chart-series palette (hex); falls back to brand colours",
    )

    @field_validator("series")
    @classmethod
    def _validate_series(cls, value: List[str]) -> List[str]:
        return _check_hex_list(value, "color.series")


class TypographyScale(BaseModel):
    """Font families and a point-size scale for print renderers.

    Families carry up to three brand roles: ``sans`` is the base body/data
    family, ``display`` an optional heading/display family, and ``callout`` an
    optional emphasis/callout family. ``display`` and ``callout`` fall back to
    ``sans`` when unset, so a one-family theme still renders.
    """

    model_config = {"extra": "forbid"}

    sans: str = Field(min_length=1, description="Base body & data family")
    display: Optional[str] = Field(
        default=None, description="Display/heading family (falls back to sans)"
    )
    callout: Optional[str] = Field(
        default=None, description="Callout/emphasis family (falls back to sans)"
    )
    mono: Optional[str] = Field(
        default=None, description="Optional monospace family for data & code"
    )
    serif: Optional[str] = Field(default=None, description="Optional serif family")
    hero: int = Field(default=44, ge=8, le=200)
    h1: int = Field(default=28, ge=8, le=120)
    h2: int = Field(default=20, ge=8, le=96)
    h3: int = Field(default=16, ge=6, le=72)
    body: int = Field(default=11, ge=6, le=48)
    label: int = Field(default=9, ge=5, le=36)
    small: int = Field(default=8, ge=5, le=36)
    line_height: float = Field(default=1.4, gt=0.0, le=4.0)

    def display_family(self) -> str:
        """Heading/display family, falling back to the base ``sans`` family."""
        return self.display or self.sans

    def callout_family(self) -> str:
        """Callout/emphasis family, falling back to the base ``sans`` family."""
        return self.callout or self.sans


class SpacingScale(BaseModel):
    """Named spacing steps in a single unit."""

    model_config = {"extra": "forbid"}

    unit: str = Field(default="pt", min_length=1, max_length=8)
    xs: float = Field(default=4.0, ge=0.0)
    sm: float = Field(default=8.0, ge=0.0)
    md: float = Field(default=16.0, ge=0.0)
    lg: float = Field(default=24.0, ge=0.0)
    xl: float = Field(default=40.0, ge=0.0)


class TableStyle(BaseModel):
    """Colours for rendered tables."""

    model_config = {"extra": "forbid"}

    header_bg: str = Field(pattern=_HEX)
    header_text: str = Field(pattern=_HEX)
    row_bg: str = Field(pattern=_HEX)
    row_bg_alt: str = Field(pattern=_HEX)
    grid: str = Field(pattern=_HEX)
    text: str = Field(pattern=_HEX)


class BadgeStyle(BaseModel):
    """Pill / badge styling."""

    model_config = {"extra": "forbid"}

    bg: str = Field(pattern=_HEX)
    text: str = Field(pattern=_HEX)
    radius: float = Field(default=8.0, ge=0.0)


class CardStyle(BaseModel):
    """Card / panel styling."""

    model_config = {"extra": "forbid"}

    bg: str = Field(pattern=_HEX)
    border: str = Field(pattern=_HEX)
    radius: float = Field(default=6.0, ge=0.0)


class ChartDefaults(BaseModel):
    """Default chart look, in terms the engines already understand."""

    model_config = {"extra": "forbid"}

    palette: str = Field(default="Greens", description="Named colour ramp")
    background: str = Field(default="#ffffff", pattern=_HEX)
    grid: str = Field(default="#e0e0e0", pattern=_HEX)

    @field_validator("palette")
    @classmethod
    def _validate_palette(cls, value: str) -> str:
        if value not in _NAMED_PALETTES:
            raise ValueError(
                f"chart.palette {value!r} must be one of {', '.join(_NAMED_PALETTES)}"
            )
        return value


class ComponentStyles(BaseModel):
    """Hooks for component-level styling beyond raw colour/typography tokens."""

    model_config = {"extra": "forbid"}

    table: TableStyle
    badge: BadgeStyle
    card: CardStyle
    chart: ChartDefaults = Field(default_factory=ChartDefaults)


class TemplateRefs(BaseModel):
    """String references to templates and brand assets.

    These are keys/names, never binaries: a slide-master or logo key is
    resolved to a file by the generator or the asset registry, not here.
    """

    model_config = {"extra": "forbid"}

    slide_master: Optional[str] = None
    page_template: Optional[str] = None
    logo: Optional[str] = None
    brand_mark: Optional[str] = None


class Theme(BaseModel):
    """A named, render-time-selectable theme.

    Build one from a dict or a bundled JSON artifact, then render it into the
    existing branding seam with :meth:`to_branding_config` (the nested mapping
    the chart engines and PDF template read) or :meth:`to_branding_model` (the
    typed :class:`BrandingConfig`).
    """

    model_config = {"extra": "forbid", "validate_assignment": True}

    name: str = Field(
        pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$",
        description="Stable lowercase slug, e.g. 'storeminder'",
    )
    label: str = Field(min_length=1, max_length=128, description="Human-readable name")
    description: str = Field(default="")
    color: ColorTokens
    typography: TypographyScale
    spacing: SpacingScale = Field(default_factory=SpacingScale)
    components: ComponentStyles
    templates: TemplateRefs = Field(default_factory=TemplateRefs)

    # ------------------------------------------------------------------ build
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Theme":
        """Validate and build a theme from a plain mapping."""
        return cls.model_validate(data)

    @classmethod
    def from_json_file(cls, path: Union[str, Path]) -> "Theme":
        """Validate and build a theme from a JSON artifact on disk."""
        text = Path(path).read_text(encoding="utf-8")
        return cls.model_validate_json(text)

    def to_dict(self) -> Dict[str, Any]:
        """Return the theme as a portable, JSON-serialisable mapping."""
        return self.model_dump(mode="json")

    # ------------------------------------------------------------------ render
    def chart_series(self) -> List[str]:
        """Ordered chart-series palette, falling back to the brand colours."""
        if self.color.series:
            return list(self.color.series)
        return [self.color.primary, self.color.accent, self.color.secondary]

    def to_branding_config(self) -> Dict[str, Any]:
        """Render the theme into the nested ``branding_config`` mapping.

        This is the mapping the chart engines
        (``branding_config['colors']['primary']`` ...) and the PDF page template
        (``fonts`` / ``page_margins`` / ``header`` / ``footer``) already read,
        so a themed generator is ``ChartGenerator(branding_config=theme
        .to_branding_config())``.
        """
        typo = self.typography
        colour = self.color

        def _leading(size: int) -> int:
            return max(size + 1, round(size * typo.line_height))

        return {
            "name": self.label,
            "colors": {
                "primary": colour.primary,
                "secondary": colour.secondary,
                "accent": colour.accent,
                "text_color": colour.text_primary,
                "header_footer_text_color": colour.text_secondary,
                "background": colour.surface,
            },
            "fonts": {
                "default_font": typo.sans,
                "display_font": typo.display_family(),
                "callout_font": typo.callout_family(),
                "h1": {"font_size": typo.h1, "leading": _leading(typo.h1)},
                "h2": {"font_size": typo.h2, "leading": _leading(typo.h2)},
                "h3": {"font_size": typo.h3, "leading": _leading(typo.h3)},
                "BodyText": {"font_size": typo.body, "leading": _leading(typo.body)},
            },
            "page_margins": {"top": 1.0, "bottom": 1.0, "left": 0.75, "right": 0.75},
        }

    def to_branding_model(self) -> "BrandingConfig":
        """Render the theme into the typed :class:`BrandingConfig` model.

        Point sizes are clamped to the model's documented ranges so a theme
        tuned for a different medium (e.g. a 44pt hero) still yields a valid
        config.
        """
        from siege_utilities.config.models.branding_config import BrandingConfig

        def _clamp(value: int, low: int, high: int) -> int:
            return max(low, min(high, value))

        typo = self.typography
        colour = self.color
        chart = self.components.chart
        return BrandingConfig(
            primary_color=colour.primary,
            secondary_color=colour.secondary,
            accent_color=colour.accent,
            text_color=colour.text_primary,
            background_color=colour.surface,
            primary_font=typo.sans,
            secondary_font=typo.callout_family(),
            title_font_size=_clamp(typo.h1, 12, 72),
            subtitle_font_size=_clamp(typo.h2, 10, 48),
            body_font_size=_clamp(typo.body, 8, 24),
            caption_font_size=_clamp(typo.small, 6, 18),
            chart_color_palette=chart.palette,
            chart_background_color=chart.background,
            chart_grid_color=chart.grid,
        )
