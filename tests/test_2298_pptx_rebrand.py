"""One PowerPointGenerator emits many branded decks via render-time rebrand (#2298).

PowerPoint branding (the themed logo / brand-mark placed on the title slide) was
fixed at construction, so emitting the SAME deck under a second client's brand
meant building a second generator. :meth:`PowerPointGenerator.rebrand` makes
``theme`` a render-time choice for PowerPoint, mirroring
:meth:`ReportGenerator.rebrand` (#2268): re-apply the theme on an existing
generator and re-run the same ``create_*_presentation`` call.

The invariant that keeps it honest: a rebranded generator must be
indistinguishable from one freshly constructed with the same theme, because both
resolve the theme's assets through the same ``resolve_theme_assets`` path.

Asset resolution never touches live cloud storage here: a stub backend writes
known bytes and a local catalog is keyed to the storeminder theme's asset
references, matching ``test_design_asset_registry``.

Tamper test (must go RED): make ``rebrand`` skip re-resolving the assets (leave
``theme_logo_path`` as the old value) and ``test_rebrand_resolves_theme_assets``
/ ``test_rebranded_matches_fresh_construction`` fail; make ``rebrand`` not reset
the paths to ``None`` first and ``test_rebrand_to_none_clears_theme`` fails.
"""

from __future__ import annotations

import hashlib

import pytest

try:
    from pptx import Presentation as _Pptx  # noqa: F401
    PPTX_AVAILABLE = True
except ImportError:
    PPTX_AVAILABLE = False

pytestmark = pytest.mark.skipif(not PPTX_AVAILABLE, reason="python-pptx not installed")

from siege_utilities.reporting.powerpoint_generator import PowerPointGenerator
from siege_utilities.reporting.theming.assets import (
    AssetCatalog,
    AssetRegistry,
    ObjectStoreBackend,
)

THEME = "storeminder"
PNG_BYTES = b"\x89PNG\r\n\x1a\n-stub-logo-bytes"
PNG_SHA = hashlib.sha256(PNG_BYTES).hexdigest()


class _StubBackend(ObjectStoreBackend):
    """Write fixed bytes instead of hitting a network."""

    def fetch(self, uri, dest):
        dest.write_bytes(PNG_BYTES)


def _stub_registry(tmp_path):
    """A local registry keyed to the storeminder theme's logo / brand-mark."""
    def entry(key):
        return {
            "key": key,
            "category": "logos",
            "mime": "image/png",
            "content_sha256": PNG_SHA,
            "audience": "ourselves",
            "gcs_uri": f"gs://example-design-assets/{key}.png",
        }

    catalog = AssetCatalog.model_validate(
        {
            "version": 1,
            "storage": {"bucket": "gs://example-design-assets"},
            "assets": [
                entry("ourselves/storeminder/logos/logo-wordmark"),
                entry("ourselves/storeminder/logos/icon-mark"),
            ],
        }
    )
    return AssetRegistry([catalog], cache_dir=tmp_path, backend=_StubBackend())


def _gen(tmp_path, **kw):
    return PowerPointGenerator("ClientX", output_dir=tmp_path, **kw)


def test_rebrand_is_chainable(tmp_path):
    """rebrand returns the same instance so it can be chained before a render."""
    g = _gen(tmp_path)
    assert g.rebrand(theme=THEME, asset_registry=_stub_registry(tmp_path)) is g


def test_rebrand_applies_theme(tmp_path):
    """rebrand swaps the active theme on an unthemed generator."""
    g = _gen(tmp_path)
    assert g.theme is None
    g.rebrand(theme=THEME, asset_registry=_stub_registry(tmp_path))
    assert g.theme is not None
    assert g.theme.name == THEME


def test_rebrand_resolves_theme_assets(tmp_path):
    """rebrand resolves the theme's logo / brand-mark asset keys, not just the
    theme object."""
    g = _gen(tmp_path).rebrand(theme=THEME, asset_registry=_stub_registry(tmp_path))
    assert g.theme_logo_path is not None
    assert g.theme_brand_mark_path is not None


def test_rebranded_matches_fresh_construction(tmp_path):
    """A rebranded generator is indistinguishable from a freshly built one."""
    registry = _stub_registry(tmp_path)
    g = _gen(tmp_path).rebrand(theme=THEME, asset_registry=registry)
    fresh = _gen(tmp_path, theme=THEME, asset_registry=registry)
    assert g.theme == fresh.theme
    assert g.theme_logo_path == fresh.theme_logo_path
    assert g.theme_brand_mark_path == fresh.theme_brand_mark_path


def test_rebrand_to_none_clears_theme(tmp_path):
    """Rebranding to no theme clears the themed assets (an unbranded deck)."""
    g = _gen(tmp_path, theme=THEME, asset_registry=_stub_registry(tmp_path))
    assert g.theme_logo_path is not None
    g.rebrand(theme=None)
    assert g.theme is None
    assert g.theme_logo_path is None
    assert g.theme_brand_mark_path is None
