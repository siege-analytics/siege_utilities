"""Tests for the design-asset registry (``reporting.theming.assets``).

The registry resolves a catalogued asset key to a local file, fetching from an
object store and caching on disk. These tests never touch live cloud storage:
the fetch backend is a stub that writes known bytes, and the in-repo path is
exercised with temporary files. Real-bucket fetch (GCS) is validated
out-of-CI.
"""

import hashlib

import pytest

from siege_utilities.reporting.theming import get_theme
from siege_utilities.reporting.theming.assets import (
    AssetCatalog,
    AssetEntry,
    AssetIntegrityError,
    AssetNotFoundError,
    AssetRegistry,
    ObjectStoreBackend,
    get_asset_registry,
    list_assets,
    resolve_theme_assets,
)

PNG_BYTES = b"\x89PNG\r\n\x1a\n-stub-logo-bytes"
PNG_SHA = hashlib.sha256(PNG_BYTES).hexdigest()


class StubBackend(ObjectStoreBackend):
    """Record fetches and write fixed bytes instead of hitting a network."""

    def __init__(self, payload: bytes = PNG_BYTES):
        self.payload = payload
        self.calls = []

    def fetch(self, uri, dest):
        self.calls.append(uri)
        dest.write_bytes(self.payload)


def _theme_asset_catalog(sha=PNG_SHA, bucket="gs://example-design-assets"):
    """Catalog keyed to the storeminder theme's logo/brand-mark references.

    Lets the theme-wiring tests resolve the real theme keys through a stub
    backend by making the catalogued sha256 match the stub's bytes.
    """
    def entry(key):
        return {
            "key": key,
            "category": "logos",
            "mime": "image/png",
            "content_sha256": sha,
            "audience": "ourselves",
            "gcs_uri": f"{bucket}/{key}.png",
        }

    return AssetCatalog.model_validate(
        {
            "version": 1,
            "storage": {"bucket": bucket},
            "assets": [
                entry("ourselves/storeminder/logos/logo-wordmark"),
                entry("ourselves/storeminder/logos/icon-mark"),
            ],
        }
    )


def _object_catalog(sha=PNG_SHA, bucket="gs://example-design-assets"):
    """A one-entry catalog whose binary lives in an object store."""
    return AssetCatalog.model_validate(
        {
            "version": 1,
            "audience": "ourselves",
            "owner": "acme",
            "storage": {"bucket": bucket, "prefix": "ourselves/acme"},
            "assets": [
                {
                    "key": "ourselves/acme/logos/wordmark",
                    "title": "Acme wordmark",
                    "category": "logos",
                    "mime": "image/png",
                    "content_sha256": sha,
                    "audience": "ourselves",
                    "license": "Proprietary - Acme",
                    "tags": ["logo", "wordmark"],
                    "gcs_uri": f"{bucket}/ourselves/acme/logos/wordmark.png",
                    "provenance": {"extracted": "2026-12-13"},
                }
            ],
        }
    )


# ----------------------------------------------------------- bundled catalog
def test_bundled_storeminder_catalog_loads_and_lists():
    registry = get_asset_registry()
    keys = registry.keys()
    assert "ourselves/storeminder/logos/logo-wordmark" in keys
    assert "ourselves/storeminder/logos/icon-mark" in keys
    # The module-level convenience mirrors the registry.
    assert {a.key for a in list_assets()} == set(keys)


def test_list_assets_filters_by_audience_category_and_tag():
    logos = list_assets(category="logos")
    assert logos and all(a.category == "logos" for a in logos)
    assert all(a.audience == "ourselves" for a in list_assets(audience="ourselves"))
    tagged = list_assets(tag="wordmark")
    assert tagged and all("wordmark" in a.tags for a in tagged)
    assert list_assets(audience="no-such-tier") == []


def test_describe_surfaces_license_and_provenance():
    registry = get_asset_registry()
    entry = registry.describe("ourselves/storeminder/logos/logo-wordmark")
    assert isinstance(entry, AssetEntry)
    assert "StoreMinder" in entry.license
    assert entry.content_sha256
    assert entry.provenance.get("extracted")  # provenance is surfaced


def test_unknown_key_raises_asset_not_found():
    registry = get_asset_registry()
    with pytest.raises(AssetNotFoundError) as excinfo:
        registry.get_asset("ourselves/storeminder/logos/does-not-exist")
    # Message lists an available key so a caller can recover.
    assert "logo-wordmark" in str(excinfo.value)


# ------------------------------------------------------------ object store
def test_get_asset_fetches_verifies_and_caches(tmp_path):
    backend = StubBackend()
    registry = AssetRegistry(
        [_object_catalog()], cache_dir=tmp_path, backend=backend
    )
    path = registry.get_asset("ourselves/acme/logos/wordmark")
    assert path.is_file()
    assert path.read_bytes() == PNG_BYTES
    # Content-addressed cache name = sha256 + extension.
    assert path.name == f"{PNG_SHA}.png"
    assert backend.calls == [
        "gs://example-design-assets/ourselves/acme/logos/wordmark.png"
    ]
    # Second call is served from cache - no second fetch.
    again = registry.get_asset("ourselves/acme/logos/wordmark")
    assert again == path
    assert len(backend.calls) == 1
    # refresh=True forces a re-fetch.
    registry.get_asset("ourselves/acme/logos/wordmark", refresh=True)
    assert len(backend.calls) == 2


def test_get_asset_integrity_mismatch_raises_and_cleans_up(tmp_path):
    backend = StubBackend(payload=b"not-the-expected-bytes")
    registry = AssetRegistry(
        [_object_catalog()], cache_dir=tmp_path, backend=backend
    )
    with pytest.raises(AssetIntegrityError):
        registry.get_asset("ourselves/acme/logos/wordmark")
    # The bad download is not left behind as a cached file.
    assert not any(tmp_path.glob("*.png"))


def test_bucket_override_swaps_gs_netloc(tmp_path):
    backend = StubBackend()
    registry = AssetRegistry(
        [_object_catalog()],
        cache_dir=tmp_path,
        backend=backend,
        bucket="gs://my-own-bucket",
    )
    registry.get_asset("ourselves/acme/logos/wordmark")
    assert backend.calls == [
        "gs://my-own-bucket/ourselves/acme/logos/wordmark.png"
    ]


def test_bucket_override_via_env(tmp_path, monkeypatch):
    monkeypatch.setenv("SIEGE_DESIGN_ASSETS_BUCKET", "gs://env-bucket")
    backend = StubBackend()
    registry = AssetRegistry([_object_catalog()], cache_dir=tmp_path, backend=backend)
    registry.get_asset("ourselves/acme/logos/wordmark")
    assert backend.calls[0].startswith("gs://env-bucket/")


# ---------------------------------------------------------------- in-repo
def test_in_repo_asset_is_returned_without_fetch(tmp_path):
    asset = tmp_path / "mark.png"
    asset.write_bytes(PNG_BYTES)
    catalog = tmp_path / "acme.assets.yaml"
    catalog.write_text(
        "version: 1\n"
        "assets:\n"
        "  - key: local/mark\n"
        "    category: logos\n"
        "    path: mark.png\n"
        f"    content_sha256: {PNG_SHA}\n",
        encoding="utf-8",
    )

    class ExplodingBackend(ObjectStoreBackend):
        def fetch(self, uri, dest):  # pragma: no cover - must not run
            raise AssertionError("in-repo asset must not fetch")

    registry = AssetRegistry([catalog], backend=ExplodingBackend())
    path = registry.get_asset("local/mark")
    assert path == asset.resolve()


def test_in_repo_asset_integrity_mismatch_raises(tmp_path):
    asset = tmp_path / "mark.png"
    asset.write_bytes(b"tampered")
    catalog = tmp_path / "acme.assets.yaml"
    catalog.write_text(
        "version: 1\n"
        "assets:\n"
        "  - key: local/mark\n"
        "    path: mark.png\n"
        f"    content_sha256: {PNG_SHA}\n",
        encoding="utf-8",
    )
    registry = AssetRegistry([catalog])
    with pytest.raises(AssetIntegrityError):
        registry.get_asset("local/mark")


# ---------------------------------------------------------- theme wiring
def test_resolve_theme_assets_resolves_logo_and_brand_mark(tmp_path):
    theme = get_theme("storeminder")
    backend = StubBackend()
    registry = AssetRegistry(
        [_theme_asset_catalog()], cache_dir=tmp_path, backend=backend
    )
    resolved = resolve_theme_assets(theme, registry=registry)
    assert set(resolved) == {"logo", "brand_mark"}
    assert resolved["logo"].is_file()
    assert resolved["brand_mark"].is_file()


def test_report_generator_places_themed_logo(tmp_path):
    pytest.importorskip("reportlab")
    from siege_utilities.reporting.report_generator import ReportGenerator

    backend = StubBackend()
    registry = AssetRegistry([_theme_asset_catalog()], cache_dir=tmp_path, backend=backend)
    gen = ReportGenerator(
        "Acme",
        output_dir=tmp_path / "out",
        theme="storeminder",
        asset_registry=registry,
    )
    logo = gen.branding_config.get("logo")
    assert logo and logo["image_url"].endswith(".png")
    # The logo image_url is a real local file produced by the registry.
    assert (tmp_path / "out").exists()
    assert logo["image_url"].startswith(str(tmp_path))
    # The theme also drove the colour tokens onto the branding seam.
    assert gen.branding_config["colors"]["primary"] == "#1A2D7A"


def test_report_generator_explicit_logo_wins_over_theme(tmp_path):
    pytest.importorskip("reportlab")
    from siege_utilities.reporting.report_generator import ReportGenerator

    backend = StubBackend()
    registry = AssetRegistry([_theme_asset_catalog()], cache_dir=tmp_path, backend=backend)
    branding = {"logo": {"image_url": "/tmp/explicit.png", "width": 1.0}}
    gen = ReportGenerator(
        "Acme",
        output_dir=tmp_path / "out",
        branding_config=branding,
        theme="storeminder",
        asset_registry=registry,
    )
    assert gen.branding_config["logo"]["image_url"] == "/tmp/explicit.png"
    # No fetch happened: the explicit logo short-circuited resolution.
    assert backend.calls == []


def test_powerpoint_generator_resolves_theme_logo(tmp_path):
    pytest.importorskip("pptx")
    from siege_utilities.reporting.powerpoint_generator import PowerPointGenerator

    backend = StubBackend()
    registry = AssetRegistry([_theme_asset_catalog()], cache_dir=tmp_path, backend=backend)
    gen = PowerPointGenerator(
        "Acme",
        output_dir=tmp_path / "out",
        theme="storeminder",
        asset_registry=registry,
    )
    assert gen.theme_logo_path is not None and gen.theme_logo_path.is_file()
    assert gen.theme_brand_mark_path is not None


def test_top_level_symbols_are_exported():
    import siege_utilities

    assert callable(siege_utilities.get_asset)
    assert callable(siege_utilities.list_assets)
    assert siege_utilities.AssetRegistry is AssetRegistry
