"""Design-asset registry for the theming layer.

A :class:`Theme` references binary brand assets (logos, brand marks, hero
illustrations) by *string key* only; turning a key into bytes on disk is this
subpackage's concern. The registry loads one or more YAML *catalogs*
(``<name>.assets.yaml``) that record each asset's key, metadata, integrity
hash, licence/provenance and object-store location, then resolves a key to a
locally cached file through a pluggable object-store backend.

The mechanism is generic: the bundled ``storeminder.assets.yaml`` catalog is
only seed data. Point the registry at your own catalog and bucket
(constructor arguments or the ``SIEGE_DESIGN_ASSETS_BUCKET`` /
``SIEGE_DESIGN_ASSETS_CACHE`` environment variables) to run a ``design-assets``
archive for any store.

    >>> from siege_utilities.reporting.theming.assets import list_assets
    >>> [a.key for a in list_assets(audience="ourselves")]  # doctest: +SKIP
    ['ourselves/storeminder/logos/logo-wordmark', ...]
"""

from .registry import (
    AssetCatalog,
    AssetEntry,
    AssetError,
    AssetFetchError,
    AssetIntegrityError,
    AssetNotFoundError,
    AssetRegistry,
    GCSBackend,
    LocalFileBackend,
    ObjectStoreBackend,
    get_asset,
    get_asset_registry,
    list_assets,
    resolve_theme_assets,
)

__all__ = [
    "AssetCatalog",
    "AssetEntry",
    "AssetError",
    "AssetFetchError",
    "AssetIntegrityError",
    "AssetNotFoundError",
    "AssetRegistry",
    "GCSBackend",
    "LocalFileBackend",
    "ObjectStoreBackend",
    "get_asset",
    "get_asset_registry",
    "list_assets",
    "resolve_theme_assets",
]
