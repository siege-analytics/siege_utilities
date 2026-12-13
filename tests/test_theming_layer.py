"""Tests for the reporting theming layer and its wiring into the branding seam.

Covers the portable ``Theme`` artifact, the bundled ``storeminder`` theme, the
two render paths onto the existing branding seam (``to_branding_config`` dict
and ``to_branding_model`` typed config), and an end-to-end chart render proving
a theme drives the real ``BaseChartEngine`` colour path.

The chart check follows the repo chart-test harness pattern: subclass the
engine mixins and stub ``_matplotlib_to_reportlab_image`` to hand back the
Matplotlib figure before the ReportLab boundary, then inspect the artists.
"""

import json

import pytest
from pydantic import ValidationError

from siege_utilities.reporting.theming import Theme, get_theme, list_themes

PRIMARY = "#1A2D7A"  # StoreMinder deep indigo
SURFACE = "#FFFFFF"  # white page surface


# ---------------------------------------------------------------- registry ---
def test_list_themes_includes_storeminder():
    assert "storeminder" in list_themes()


def test_get_theme_unknown_raises_keyerror_naming_available():
    with pytest.raises(KeyError) as excinfo:
        get_theme("no_such_theme")
    # The message lists what *is* available so a caller can recover.
    assert "storeminder" in str(excinfo.value)


def test_storeminder_tokens_match_brand():
    theme = get_theme("storeminder")
    assert theme.name == "storeminder"
    assert theme.label == "StoreMinder"
    assert theme.color.primary == PRIMARY
    assert theme.color.surface == SURFACE
    assert theme.typography.sans == "Arial"  # base body/data family
    assert theme.typography.display == "Alexandria"  # headings / wordmark
    assert theme.typography.callout == "Sora"  # callouts / emphasis
    assert theme.typography.mono is None  # brand has no monospace face
    # Component-style hooks and template refs are carried, not just colours.
    assert theme.components.table.header_text == "#FFFFFF"
    assert theme.components.chart.palette == "Blues"
    assert theme.components.badge.radius == pytest.approx(8.0)
    assert theme.templates.logo == "ourselves/storeminder/logos/logo-wordmark"
    # Chart series palette leads with the brand indigo.
    assert theme.chart_series()[0] == PRIMARY


def test_bundled_theme_is_portable_json_round_trips():
    theme = get_theme("storeminder")
    # to_dict() must be JSON-serialisable and rebuild an identical theme.
    blob = json.dumps(theme.to_dict())
    rebuilt = Theme.from_dict(json.loads(blob))
    assert rebuilt == theme


# ------------------------------------------------------------- validation ---
def test_theme_rejects_non_hex_colour():
    data = get_theme("storeminder").to_dict()
    data["color"]["primary"] = "green"  # not six-digit hex
    with pytest.raises(ValidationError):
        Theme.from_dict(data)


def test_theme_forbids_unknown_fields():
    data = get_theme("storeminder").to_dict()
    data["color"]["mystery"] = "#000000"
    with pytest.raises(ValidationError):
        Theme.from_dict(data)


def test_chart_palette_must_be_named_ramp():
    data = get_theme("storeminder").to_dict()
    data["components"]["chart"]["palette"] = "rainbow"
    with pytest.raises(ValidationError):
        Theme.from_dict(data)


# --------------------------------------------------- render onto the seam ---
def test_to_branding_config_shape_and_values():
    theme = get_theme("storeminder")
    bc = theme.to_branding_config()
    assert bc["name"] == "StoreMinder"
    assert bc["colors"]["primary"] == PRIMARY
    assert bc["colors"]["background"] == SURFACE
    assert bc["colors"]["text_color"] == theme.color.text_primary
    assert bc["fonts"]["default_font"] == "Arial"  # body/data
    assert bc["fonts"]["display_font"] == "Alexandria"  # headings
    assert bc["fonts"]["callout_font"] == "Sora"  # callouts
    body = bc["fonts"]["BodyText"]
    assert body["font_size"] == 11
    # leading = round(size * line_height) = round(11 * 1.4) = 15
    assert body["leading"] == 15


def test_to_branding_config_is_readable_by_existing_brand_colors_seam():
    """The dict a theme emits must satisfy the library's own colour validator."""
    validate = pytest.importorskip(
        "siege_utilities.reporting._brand_colors"
    ).validate_brand_colors
    # Raises BrandingColorError if any read key is not a colour; must not raise.
    validate(get_theme("storeminder").to_branding_config())


def test_to_branding_model_builds_valid_brandingconfig():
    theme = get_theme("storeminder")
    model = theme.to_branding_model()
    assert model.primary_color == PRIMARY
    assert model.background_color == SURFACE
    assert model.secondary_font == "Sora"  # callout family
    assert model.chart_color_palette == "Blues"
    # The typed accessors reflect the theme.
    assert model.get_color_scheme()["primary"] == PRIMARY
    assert model.get_typography_scheme()["primary_font"] == "Arial"


# ------------------------------------------------- end-to-end chart render ---
def _chart_harness(branding_config):
    """Build a chart engine over *branding_config*, stubbed at the RL boundary."""
    pytest.importorskip("matplotlib")
    pytest.importorskip("pandas")
    from siege_utilities.reporting.engines.base_engine import BaseChartEngine
    from siege_utilities.reporting.engines.bar_engine import BarChartMixin

    class ThemeChartHarness(BaseChartEngine, BarChartMixin):
        def _matplotlib_to_reportlab_image(self, fig, width, height):
            return fig

        def _create_placeholder_chart(self, width, height, message):
            raise AssertionError(f"chart fell back to placeholder: {message}")

    return ThemeChartHarness(branding_config=branding_config)


def test_storeminder_theme_drives_bar_chart_colour():
    import matplotlib.colors as mcolors

    theme = get_theme("storeminder")
    harness = _chart_harness(theme.to_branding_config())

    fig = harness.create_bar_chart({"name": ["A", "B"], "value": [10, 20]},
                                   "name", "value")
    bars = fig.axes[0].patches
    assert bars, "expected bar artists"
    expected = mcolors.to_rgba(PRIMARY)
    for bar in bars:
        assert mcolors.to_rgba(bar.get_facecolor()) == pytest.approx(expected)


def test_grouped_bars_lead_with_theme_primary():
    import matplotlib.colors as mcolors

    theme = get_theme("storeminder")
    harness = _chart_harness(theme.to_branding_config())
    data = {
        "name": ["A", "A", "B", "B"],
        "series": ["x", "y", "x", "y"],
        "value": [10, 5, 20, 8],
    }
    fig = harness.create_bar_chart(data, "name", "value", group_by="series")
    first_series_bar = fig.axes[0].patches[0]
    assert mcolors.to_rgba(first_series_bar.get_facecolor()) == pytest.approx(
        mcolors.to_rgba(PRIMARY)
    )
