"""Resolve catalogued design assets to locally cached files.

This module ships the *mechanism* for a ``design-assets`` archive, not any one
store's assets. A **catalog** (``<name>.assets.yaml``) records, per asset, a
stable ``key``, descriptive metadata, an optional ``content_sha256`` integrity
hash, licence/provenance, and where the binary lives - either an in-repo
``path`` (small bundled assets) or an object-store URI (``gcs_uri`` / ``uri``,
or built from the catalog's ``storage.bucket`` + the key). :class:`AssetRegistry`
loads the catalog(s), lists/describes entries, and resolves a key to a local
:class:`~pathlib.Path`, fetching from the object store and caching on disk.

Design goals:

* **Generic / configurable.** Bucket and cache directory are constructor
  arguments or environment variables (``SIEGE_DESIGN_ASSETS_BUCKET`` /
  ``SIEGE_DESIGN_ASSETS_CACHE``); nothing is hardcoded to one store's bucket.
  The object-store backend is a pluggable :class:`ObjectStoreBackend`.
* **Offline-friendly and testable.** In-repo assets never touch the network,
  and the fetch backend is injectable, so tests stub it instead of requiring
  live cloud storage.
* **Integrity.** When a catalog carries ``content_sha256`` the fetched bytes
  are verified; a mismatch raises rather than silently serving bad data.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union
from urllib.parse import urlsplit, urlunsplit

import yaml
from pydantic import BaseModel, Field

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

log = logging.getLogger(__name__)

#: Directory holding the bundled ``<name>.assets.yaml`` catalog artifacts.
CATALOG_DIR = Path(__file__).parent

_CATALOG_SUFFIX = ".assets.yaml"

#: Environment overrides (see module docstring).
ENV_BUCKET = "SIEGE_DESIGN_ASSETS_BUCKET"
ENV_CACHE = "SIEGE_DESIGN_ASSETS_CACHE"

#: Fallback file extensions per MIME type, used when neither the key nor the
#: URI carries one.
_MIME_EXT = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/svg+xml": ".svg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "application/pdf": ".pdf",
}


# --------------------------------------------------------------------- errors
class AssetError(Exception):
    """Base class for every design-asset registry error."""


class AssetNotFoundError(AssetError, KeyError):
    """No catalog entry has the requested key."""


class AssetFetchError(AssetError):
    """The asset binary could not be retrieved from its object store."""


class AssetIntegrityError(AssetError):
    """Fetched bytes did not match the catalogued ``content_sha256``."""


# --------------------------------------------------------------------- models
class StorageConfig(BaseModel):
    """Where a catalog's binaries live by default."""

    model_config = {"extra": "allow"}

    bucket: Optional[str] = None
    prefix: Optional[str] = None


class AssetEntry(BaseModel):
    """One catalogued asset: its key, metadata, location and provenance.

    Unknown catalog fields are preserved (``extra="allow"``) so a catalog may
    carry additional bookkeeping without a schema bump.
    """

    model_config = {"extra": "allow"}

    key: str = Field(min_length=1, description="Stable registry key")
    title: str = ""
    category: str = ""
    mime: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    bytes: Optional[int] = None
    content_sha256: Optional[str] = None
    audience: Optional[str] = None
    license: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    description: str = ""
    #: Object-store URI (generic). ``gcs_uri`` is the GCS-specific alias the
    #: bundled catalog uses; either is accepted and ``uri`` wins when both set.
    uri: Optional[str] = None
    gcs_uri: Optional[str] = None
    #: Path to an in-repo binary, relative to the catalog file's directory.
    path: Optional[str] = None
    provenance: Dict[str, Any] = Field(default_factory=dict)

    def storage_uri(self) -> Optional[str]:
        """Return the explicit object-store URI for this entry, if any."""
        return self.uri or self.gcs_uri

    def extension(self) -> str:
        """Best-effort file extension for caching (``.png`` ...; '' if unknown)."""
        for candidate in (self.storage_uri() or "", self.path or "", self.key):
            suffix = Path(candidate).suffix
            if suffix:
                return suffix
        if self.mime:
            return _MIME_EXT.get(self.mime.lower().split(";", 1)[0].strip(), "")
        return ""


class AssetCatalog(BaseModel):
    """A parsed ``<name>.assets.yaml`` catalog."""

    model_config = {"extra": "allow"}

    version: int = 1
    audience: Optional[str] = None
    owner: Optional[str] = None
    storage: StorageConfig = Field(default_factory=StorageConfig)
    assets: List[AssetEntry] = Field(default_factory=list)

    @classmethod
    def from_yaml_file(cls, path: Union[str, Path]) -> "AssetCatalog":
        """Load and validate a catalog from a YAML artifact on disk."""
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        return cls.model_validate(data)


# ------------------------------------------------------------------- backends
class ObjectStoreBackend:
    """Pluggable object-store backend: fetch a URI to a local destination.

    Subclass and override :meth:`fetch`. The default implementation dispatches
    by URI scheme to :class:`GCSBackend` (``gs://``) or :class:`LocalFileBackend`
    (``file://`` / bare paths), so most callers never need a custom backend;
    tests inject one to avoid network access.
    """

    def fetch(self, uri: str, dest: Path) -> None:
        """Download *uri* to the local file *dest* (atomic-ish via caller)."""
        scheme = urlsplit(uri).scheme
        if scheme == "gs":
            GCSBackend().fetch(uri, dest)
        elif scheme in ("", "file"):
            LocalFileBackend().fetch(uri, dest)
        else:
            raise AssetFetchError(
                f"no backend for URI scheme {scheme!r} ({uri!r}); supply a "
                f"custom ObjectStoreBackend"
            )


class LocalFileBackend(ObjectStoreBackend):
    """Fetch from the local filesystem (``file://`` URIs or bare paths)."""

    def fetch(self, uri: str, dest: Path) -> None:
        parts = urlsplit(uri)
        src = Path(parts.path if parts.scheme == "file" else uri)
        if not src.is_file():
            raise AssetFetchError(f"local asset source does not exist: {src}")
        shutil.copyfile(src, dest)


class GCSBackend(ObjectStoreBackend):
    """Fetch from Google Cloud Storage (``gs://bucket/object``).

    Requires ``google-cloud-storage`` and ambient GCP credentials. Kept behind
    a lazy import so the registry stays usable (in-repo + injected-backend
    paths) without the cloud SDK installed.
    """

    def fetch(self, uri: str, dest: Path) -> None:
        bucket, blob = _split_gs_uri(uri)
        try:
            from google.cloud import storage  # type: ignore
        except ImportError as exc:
            raise AssetFetchError(
                f"google-cloud-storage is required to fetch {uri!r}; install it "
                f"or inject an ObjectStoreBackend"
            ) from exc
        client = storage.Client()
        client.bucket(bucket).blob(blob).download_to_filename(str(dest))


def _split_gs_uri(uri: str) -> Tuple[str, str]:
    """Split ``gs://bucket/object/path`` into ``(bucket, object/path)``."""
    parts = urlsplit(uri)
    if parts.scheme != "gs" or not parts.netloc:
        raise AssetFetchError(f"not a gs:// URI: {uri!r}")
    return parts.netloc, parts.path.lstrip("/")


# ------------------------------------------------------------------- registry
class AssetRegistry:
    """Load design-asset catalog(s) and resolve keys to local files.

    Args:
        catalogs: Catalog sources to load, each a path to a ``*.assets.yaml``
            file or an already-built :class:`AssetCatalog`. When omitted, every
            ``*.assets.yaml`` bundled beside this module is loaded. Later
            catalogs override earlier ones on key collision.
        bucket: Override the object-store bucket for *all* ``gs://`` URIs
            (and for URIs built from a catalog's ``storage.bucket``). Falls
            back to ``$SIEGE_DESIGN_ASSETS_BUCKET`` then the catalog value.
        cache_dir: Directory for fetched binaries. Falls back to
            ``$SIEGE_DESIGN_ASSETS_CACHE`` then
            ``~/.cache/siege_utilities/design-assets``.
        backend: Object-store backend. Defaults to scheme-dispatching
            :class:`ObjectStoreBackend`; inject one in tests.
    """

    def __init__(
        self,
        catalogs: Optional[List[Union[str, Path, AssetCatalog]]] = None,
        *,
        bucket: Optional[str] = None,
        cache_dir: Optional[Union[str, Path]] = None,
        backend: Optional[ObjectStoreBackend] = None,
    ) -> None:
        self.bucket = bucket or os.environ.get(ENV_BUCKET) or None
        self.backend = backend or ObjectStoreBackend()
        self.cache_dir = Path(
            cache_dir
            or os.environ.get(ENV_CACHE)
            or (_default_cache_root() / "siege_utilities" / "design-assets")
        )

        self._index: Dict[str, Tuple[AssetEntry, AssetCatalog, Path]] = {}
        for source in self._coerce_sources(catalogs):
            catalog, base_dir = source
            for entry in catalog.assets:
                self._index[entry.key] = (entry, catalog, base_dir)

    # ------------------------------------------------------------- discovery
    @staticmethod
    def _coerce_sources(
        catalogs: Optional[List[Union[str, Path, AssetCatalog]]],
    ) -> List[Tuple[AssetCatalog, Path]]:
        if catalogs is None:
            return [
                (AssetCatalog.from_yaml_file(path), CATALOG_DIR)
                for path in sorted(CATALOG_DIR.glob("*" + _CATALOG_SUFFIX))
                if path.is_file()
            ]
        sources: List[Tuple[AssetCatalog, Path]] = []
        for item in catalogs:
            if isinstance(item, AssetCatalog):
                sources.append((item, Path.cwd()))
            else:
                path = Path(item)
                sources.append((AssetCatalog.from_yaml_file(path), path.parent))
        return sources

    # ----------------------------------------------------------------- query
    def keys(self) -> List[str]:
        """Return every catalogued asset key, sorted."""
        return sorted(self._index)

    def describe(self, key: str) -> AssetEntry:
        """Return the :class:`AssetEntry` for *key* (metadata, licence, ...).

        Raises:
            AssetNotFoundError: if no catalog carries *key*.
        """
        if key not in self._index:
            raise AssetNotFoundError(self._unknown_key_message(key))
        return self._index[key][0]

    def list_assets(
        self,
        *,
        audience: Optional[str] = None,
        category: Optional[str] = None,
        tag: Optional[str] = None,
    ) -> List[AssetEntry]:
        """Return catalogued entries, optionally filtered.

        Args:
            audience: Keep entries whose ``audience`` matches (e.g.
                ``"ourselves"`` / ``"clients"`` / ``"prospects"``).
            category: Keep entries whose ``category`` matches (e.g. ``"logos"``).
            tag: Keep entries carrying this tag.
        """
        entries = [self._index[k][0] for k in sorted(self._index)]
        if audience is not None:
            entries = [e for e in entries if e.audience == audience]
        if category is not None:
            entries = [e for e in entries if e.category == category]
        if tag is not None:
            entries = [e for e in entries if tag in e.tags]
        return entries

    # --------------------------------------------------------------- resolve
    def get_asset(self, key: str, *, verify: bool = True, refresh: bool = False) -> Path:
        """Resolve *key* to a local file, fetching and caching as needed.

        In-repo assets (catalog ``path``) are returned in place without any
        network access. Otherwise the binary is fetched from its object store
        into the cache directory; a cached copy is reused unless *refresh* is
        set or it fails integrity verification.

        Args:
            key: The catalogued asset key.
            verify: Verify the file's sha256 against the catalogued
                ``content_sha256`` (when present).
            refresh: Ignore any cached copy and re-fetch.

        Returns:
            Path to the local file.

        Raises:
            AssetNotFoundError: no catalog carries *key*.
            AssetFetchError: the binary could not be retrieved.
            AssetIntegrityError: fetched bytes failed sha256 verification.
        """
        if key not in self._index:
            raise AssetNotFoundError(self._unknown_key_message(key))
        entry, catalog, base_dir = self._index[key]

        # 1) In-repo asset: resolve relative to the catalog file's directory.
        if entry.path:
            local = (base_dir / entry.path).resolve()
            if local.is_file():
                if verify:
                    self._verify(local, entry)
                return local
            if not entry.storage_uri() and not catalog.storage.bucket:
                raise AssetNotFoundError(
                    f"asset {key!r} declares in-repo path {entry.path!r} but no "
                    f"such file exists ({local}) and no object-store URI is set"
                )

        # 2) Object-store asset: fetch into the cache.
        uri = self._object_uri(entry, catalog)
        dest = self.cache_dir / self._cache_name(entry)
        if dest.is_file() and not refresh:
            if not (verify and entry.content_sha256):
                return dest
            if _sha256(dest) == entry.content_sha256.lower():
                return dest
            log.warning("cached asset %s failed integrity check; re-fetching", key)

        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        self.backend.fetch(uri, tmp)
        if verify:
            # Returns True or raises AssetIntegrityError (removing *tmp* first).
            self._verify(tmp, entry, cleanup=tmp)
        tmp.replace(dest)
        return dest

    # ----------------------------------------------------------------- utils
    def _object_uri(self, entry: AssetEntry, catalog: AssetCatalog) -> str:
        """Return the (bucket-overridden) object-store URI for *entry*."""
        uri = entry.storage_uri()
        if uri:
            return self._apply_bucket_override(uri)
        bucket = self.bucket or catalog.storage.bucket
        if not bucket:
            raise AssetFetchError(
                f"asset {entry.key!r} has no URI and its catalog has no "
                f"storage.bucket to build one from"
            )
        base = bucket if "://" in bucket else f"gs://{bucket}"
        return f"{base.rstrip('/')}/{entry.key}{entry.extension()}"

    def _apply_bucket_override(self, uri: str) -> str:
        """Swap the bucket in a ``gs://`` URI when an override is configured."""
        if not self.bucket:
            return uri
        parts = urlsplit(uri)
        if parts.scheme != "gs":
            return uri
        override = urlsplit(self.bucket)
        netloc = override.netloc or override.path.strip("/") or self.bucket
        return urlunsplit(("gs", netloc, parts.path, "", ""))

    def _cache_name(self, entry: AssetEntry) -> str:
        """Content-addressed cache filename (falls back to a safe key slug)."""
        ext = entry.extension()
        if entry.content_sha256:
            return f"{entry.content_sha256.lower()}{ext}"
        slug = entry.key.replace("/", "__").replace("\\", "__")
        return f"{slug}{ext}"

    def _verify(self, path: Path, entry: AssetEntry, cleanup: Optional[Path] = None) -> bool:
        """Return True when *path* matches the catalogued sha256, else raise.

        When no ``content_sha256`` is catalogued, verification is a no-op
        (returns True). On mismatch *cleanup* (if given) is removed before the
        :class:`AssetIntegrityError` is raised.
        """
        if not entry.content_sha256:
            return True
        actual = _sha256(path)
        if actual == entry.content_sha256.lower():
            return True
        if cleanup is not None and cleanup.is_file():
            cleanup.unlink()
        raise AssetIntegrityError(
            f"asset {entry.key!r} sha256 mismatch: expected "
            f"{entry.content_sha256.lower()}, got {actual}"
        )

    def _unknown_key_message(self, key: str) -> str:
        available = ", ".join(self.keys()) or "(none)"
        return f"unknown asset key {key!r}; available: {available}"


# ---------------------------------------------------------------- module API
def _default_cache_root() -> Path:
    return Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def get_asset_registry(**kwargs: Any) -> AssetRegistry:
    """Return an :class:`AssetRegistry` over the bundled catalog(s).

    Keyword arguments are forwarded to :class:`AssetRegistry` (``bucket``,
    ``cache_dir``, ``backend``, ``catalogs``), so environment-based config is
    honoured by default while callers can still override per call.
    """
    return AssetRegistry(**kwargs)


def get_asset(key: str, *, verify: bool = True, refresh: bool = False, **kwargs: Any) -> Path:
    """Resolve *key* to a local file via the bundled catalog registry.

    Convenience wrapper over ``get_asset_registry(**kwargs).get_asset(...)``.
    """
    return get_asset_registry(**kwargs).get_asset(key, verify=verify, refresh=refresh)


def list_assets(
    *,
    audience: Optional[str] = None,
    category: Optional[str] = None,
    tag: Optional[str] = None,
    **kwargs: Any,
) -> List[AssetEntry]:
    """List catalogued assets from the bundled catalog registry.

    ``audience`` / ``category`` / ``tag`` filter the result; any other keyword
    arguments are forwarded to :class:`AssetRegistry` (e.g. ``catalogs``).
    """
    return get_asset_registry(**kwargs).list_assets(
        audience=audience, category=category, tag=tag
    )


def resolve_theme_assets(
    theme: Any,
    *,
    registry: Optional[AssetRegistry] = None,
    keys: Tuple[str, ...] = ("logo", "brand_mark"),
    verify: bool = True,
) -> Dict[str, Path]:
    """Resolve a theme's template asset references to local file paths.

    A :class:`~siege_utilities.reporting.theming.theme.Theme` names its logo and
    brand mark by catalog key (``theme.templates.logo`` ...). This helper turns
    those keys into local files through the asset registry, so a generator can
    place a themed logo without knowing the registry internals.

    Args:
        theme: A ``Theme`` (anything exposing ``templates`` with the named
            attributes).
        registry: Registry to resolve through; a default bundled registry is
            built when omitted.
        keys: Which ``templates`` attributes to resolve.
        verify: Forwarded to :meth:`AssetRegistry.get_asset`.

    Returns:
        Mapping of each resolved template attribute to its local path. Keys
        that are unset on the theme are omitted. Unresolvable keys raise.
    """
    registry = registry or get_asset_registry()
    templates = getattr(theme, "templates", None)
    resolved: Dict[str, Path] = {}
    for name in keys:
        asset_key = getattr(templates, name, None)
        if asset_key:
            resolved[name] = registry.get_asset(asset_key, verify=verify)
    return resolved
