"""One ReportGenerator emits many branded outputs via render-time rebrand (#2268).

The content a report renders (title, charts, sections) is passed at render
time, but branding/theme was fixed at construction — so emitting the SAME
report under a second client's brand meant building a second generator. This is
the first step of #2268 ("one report spec -> many branded outputs"):
``rebrand`` re-applies branding/theme on an existing generator so the authored
content can be re-rendered under another brand.

The invariant that keeps it honest: a rebranded generator must be
indistinguishable from one freshly constructed with the same branding, because
both go through the single ``_apply_branding`` path.

Tamper test (must go RED): make ``rebrand`` set ``branding_config`` but skip
rebuilding ``chart_generator`` and ``test_rebrand_rebuilds_chart_generator``
fails; make ``_apply_branding`` skip the dict type-check and
``test_rebrand_validates_branding`` fails.
"""

from __future__ import annotations

import pytest

from siege_utilities.reporting.report_generator import ReportGenerator

BRAND_A = {"colors": {"primary": "#111111", "secondary": "#eeeeee", "accent": "#ff0000"}}
BRAND_B = {"colors": {"primary": "#2222ee", "secondary": "#dddddd", "accent": "#00ff00"}}


def _gen(tmp_path, **kw):
    return ReportGenerator("ClientX", output_dir=tmp_path, **kw)


def test_rebrand_switches_branding(tmp_path):
    """rebrand swaps the active branding config on the same instance."""
    g = _gen(tmp_path, branding_config=BRAND_A)
    assert g.branding_config["colors"]["primary"] == "#111111"
    ret = g.rebrand(branding_config=BRAND_B)
    assert ret is g  # chainable
    assert g.branding_config["colors"]["primary"] == "#2222ee"


def test_rebrand_rebuilds_chart_generator(tmp_path):
    """The derived chart generator is rebuilt so charts pick up the new brand."""
    g = _gen(tmp_path, branding_config=BRAND_A)
    old = g.chart_generator
    g.rebrand(branding_config=BRAND_B)
    assert g.chart_generator is not old
    assert g.chart_generator.branding_config["colors"]["primary"] == "#2222ee"


def test_rebranded_matches_fresh_construction(tmp_path):
    """A rebranded generator's branding equals a freshly constructed one's."""
    g = _gen(tmp_path, branding_config=BRAND_A).rebrand(branding_config=BRAND_B)
    fresh = _gen(tmp_path, branding_config=BRAND_B)
    assert g.branding_config == fresh.branding_config
    assert g.theme == fresh.theme


def test_rebrand_validates_branding(tmp_path):
    """rebrand enforces the same branding_config type contract as __init__."""
    g = _gen(tmp_path, branding_config=BRAND_A)
    with pytest.raises(TypeError):
        g.rebrand(branding_config=["not", "a", "dict"])  # type: ignore[arg-type]


def test_rebrand_isolates_mutation(tmp_path):
    """rebrand deep-copies, so later edits to the caller's dict don't leak in."""
    payload = {"colors": {"primary": "#123456"}}
    g = _gen(tmp_path, branding_config=BRAND_A).rebrand(branding_config=payload)
    payload["colors"]["primary"] = "#000000"
    assert g.branding_config["colors"]["primary"] == "#123456"
