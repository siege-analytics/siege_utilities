"""#2144 — the design-token source of truth drives every brand consumer.

The theming layer (``reporting/theming``) owns the portable brand-token
artifact (``tokens/<name>.theme.json``). Issue #2144's acceptance is that the
two legacy brand consumers read *that* artifact rather than carrying their own
copy of the tokens:

* ``reporting/_brand_colors.py`` — the colour validator/reader the PDF and
  chart sides hand a ``branding_config`` to; and
* ``reporting/client_branding.py`` — the ``ClientBrandingManager`` that serves
  branding templates to the report/PowerPoint generators.

These tests prove one source (``get_theme``) drives *both* the chart reader and
the client-branding reader with identical values, and that the branding manager
reads the artifact rather than a re-hardcoded copy (a static guard plus exact
value-equality that goes red the moment the two diverge).
"""

import pathlib

import pytest

from siege_utilities.reporting.client_branding import ClientBrandingManager
from siege_utilities.reporting.theming import get_theme, list_themes

# The one bundled theme today; the asserts below are written against it so a
# second bundled theme does not silently escape the convergence guarantee.
THEME = "storeminder"


def _sot_config():
    """The branding_config rendered straight from the token artifact."""
    return get_theme(THEME).to_branding_config()


# --------------------------------------------------- client_branding reads SoT
def test_manager_registers_every_bundled_theme_from_the_artifact():
    """Each bundled theme's design tokens are sourced from its token file.

    #2144's guarantee is that the manager reads the colour/typography tokens
    from the artifact rather than hand-copying them. A themed brand may still
    layer keys the token model does not express — e.g. the elect.info running
    header/footer collar (#1165) — so every token-owned key must be
    value-identical to the artifact, while extra non-token keys are permitted.
    """
    mgr = ClientBrandingManager()
    for name in list_themes():
        assert name in mgr.branding_templates
        served = mgr.get_client_branding(name)
        token = get_theme(name).to_branding_config()
        # Token-owned keys flow value-identical from the artifact (not a
        # hand-copied subset); the brand may carry additional collar keys.
        for key, value in token.items():
            assert served[key] == value, f"{name}.{key} diverged from the token artifact"


def test_manager_storeminder_template_equals_the_token_source():
    """get_client_branding(theme) returns exactly what the SoT renders."""
    mgr = ClientBrandingManager()
    assert mgr.get_client_branding(THEME) == _sot_config()


def test_token_backed_template_is_predefined_and_undeletable():
    """A token-backed brand is a bundled template, not a user config."""
    mgr = ClientBrandingManager()
    from siege_utilities.reporting.client_branding import ClientBrandingError

    with pytest.raises(ClientBrandingError):
        mgr.delete_client_branding(THEME)


def test_client_branding_source_does_not_hardcode_the_token_primary():
    """Guard against a re-hardcoded copy: the SoT hex must not be a literal.

    If a future edit pastes the token value back into client_branding.py, the
    file would carry its own brand constant again — exactly what #2144 removes.
    The value must flow from the artifact, so the literal must be absent here.
    """
    primary = get_theme(THEME).color.primary  # e.g. "#1A2D7A"
    # Resolve the module file robustly regardless of CWD.
    import siege_utilities.reporting.client_branding as cb

    text = pathlib.Path(cb.__file__).read_text(encoding="utf-8")
    assert primary.lower() not in text.lower(), (
        f"client_branding.py hardcodes the {THEME} primary {primary!r}; it must "
        "read the value from the token artifact instead"
    )


# --------------------------------------- one SoT drives chart AND branding read
def _bar_chart_facecolor(branding_config):
    """Render a bar chart over *branding_config* and return the bar RGBA."""
    pytest.importorskip("matplotlib")
    pytest.importorskip("pandas")
    import matplotlib.colors as mcolors
    from siege_utilities.reporting.engines.base_engine import BaseChartEngine
    from siege_utilities.reporting.engines.bar_engine import BarChartMixin

    class _Harness(BaseChartEngine, BarChartMixin):
        def _matplotlib_to_reportlab_image(self, fig, width, height):
            return fig

        def _create_placeholder_chart(self, width, height, message):
            raise AssertionError(f"chart fell back to placeholder: {message}")

    harness = _Harness(branding_config=branding_config)
    fig = harness.create_bar_chart({"name": ["A", "B"], "value": [10, 20]},
                                   "name", "value")
    bars = fig.axes[0].patches
    assert bars, "expected bar artists"
    return mcolors.to_rgba(bars[0].get_facecolor())


def test_single_token_source_drives_chart_and_branding_manager_alike():
    """The chart reader and the branding manager agree, both sourced from SoT."""
    import matplotlib.colors as mcolors

    sot_primary = get_theme(THEME).color.primary

    # Reader 1: the chart engine, fed the SoT-derived branding_config.
    chart_rgba = _bar_chart_facecolor(_sot_config())
    assert chart_rgba == pytest.approx(mcolors.to_rgba(sot_primary))

    # Reader 2: the client-branding manager, which now reads the same artifact.
    mgr_primary = ClientBrandingManager().get_client_branding(THEME)["colors"]["primary"]
    assert mgr_primary == sot_primary

    # Both consumers resolve to the one token value — no second source.
    assert mcolors.to_rgba(mgr_primary) == pytest.approx(chart_rgba)
