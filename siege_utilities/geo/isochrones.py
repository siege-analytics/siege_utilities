"""Isochrone utilities with open-source-first providers and custom server support.

This module provides both a function-based API (backward-compatible) and a
provider-based OOP architecture via :class:`IsochroneProvider` and its concrete
subclasses :class:`OpenRouteServiceProvider` and :class:`ValhallaProvider`.

Use :func:`get_provider` to obtain a configured provider instance by name.
"""

from __future__ import annotations

import abc
import logging
import math
import time
from typing import TYPE_CHECKING, Any, Dict, Literal, Mapping, Optional

import httpx

from siege_utilities.geo.crs import reproject_if_needed

if TYPE_CHECKING:
    import geopandas as gpd

logger = logging.getLogger(__name__)

__all__ = [
    "DEFAULT_ORS_BASE_URL",
    "DEFAULT_VALHALLA_BASE_URL",
    "ISOCHRONE_DEFAULT_RETRIES",
    "IsochroneError",
    "IsochroneNetworkError",
    "IsochroneProvider",
    "IsochroneProviderError",
    "IsochroneRequest",
    "OpenRouteServiceProvider",
    "ValhallaProvider",
    "build_isochrone_request",
    "get_isochrone",
    "get_provider",
    "isochrone_to_geodataframe",
]

DEFAULT_ORS_BASE_URL = "https://api.openrouteservice.org"
DEFAULT_VALHALLA_BASE_URL = "http://localhost:8002"

ISOCHRONE_DEFAULT_RETRIES = 3
ISOCHRONE_RETRY_BACKOFF_BASE = 1  # seconds

_PROVIDER_ORS = "openrouteservice"
_PROVIDER_VALHALLA = "valhalla"

_RETRYABLE_STATUS_CODES = {429, 502, 503, 504}


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


# 9.0 (#2594): join the SiegeError hierarchy so `except SiegeError` catches geo failures.
from siege_utilities.exceptions import SiegeGeoError  # noqa: E402


class IsochroneError(SiegeGeoError):
    """Base exception for isochrone operations."""


class IsochroneNetworkError(IsochroneError):
    """Network failure (timeout, connection refused, DNS resolution)."""


class IsochroneProviderError(IsochroneError):
    """Provider returned an HTTP error or an unparseable response."""


# ---------------------------------------------------------------------------
# TypedDict for the request definition
# ---------------------------------------------------------------------------

try:
    from typing import TypedDict
except ImportError:  # Python <3.8 fallback; not expected on 3.11+
    from typing_extensions import TypedDict


class IsochroneRequest(TypedDict):
    """Structured request definition returned by :func:`build_isochrone_request`."""

    provider: Literal["openrouteservice", "valhalla"]
    method: Literal["POST", "GET"]
    url: str
    headers: Dict[str, str]
    params: Dict[str, Any]
    json: Dict[str, Any]


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _normalize_provider(provider: str) -> str:
    normalized = (provider or "").strip().lower()
    if normalized in {"ors", "openrouteservice"}:
        return _PROVIDER_ORS
    if normalized in {"valhalla"}:
        return _PROVIDER_VALHALLA
    raise ValueError(
        "provider must be one of: openrouteservice (ors), valhalla"
    )


def _validate_inputs(latitude: float, longitude: float, travel_time_minutes: float) -> None:
    if not (-90 <= latitude <= 90):
        raise ValueError("latitude must be between -90 and 90")
    if not (-180 <= longitude <= 180):
        raise ValueError("longitude must be between -180 and 180")
    if not math.isfinite(travel_time_minutes) or travel_time_minutes <= 0:
        raise ValueError("travel_time_minutes must be a finite number > 0")
    # ORS takes whole seconds; a value that rounds to 0 s would ask for an
    # empty isochrone (#1505).
    if round(travel_time_minutes * 60) < 1:
        raise ValueError(
            f"travel_time_minutes={travel_time_minutes!r} rounds to 0 seconds; "
            "use at least 1 second (about 0.0084 minutes)"
        )


_VALHALLA_COSTING = {
    "driving-car": "auto",
    "driving-hgv": "truck",
    "cycling-regular": "bicycle",
    "foot-walking": "pedestrian",
    "auto": "auto",
    "truck": "truck",
    "bicycle": "bicycle",
    "pedestrian": "pedestrian",
}


def _valhalla_costing(profile: str) -> str:
    """Map a profile to a Valhalla costing model.

    Raises:
        ValueError: The profile has no Valhalla costing here. It used to be
            computed as ``"auto"`` (driving), which silently returned a car
            isochrone for walking or cycling profiles (#1505).
    """
    profile_norm = (profile or "").strip().lower()
    if profile_norm not in _VALHALLA_COSTING:
        raise ValueError(
            f"Unsupported Valhalla profile {profile!r}; use one of: "
            + ", ".join(sorted(_VALHALLA_COSTING))
        )
    return _VALHALLA_COSTING[profile_norm]


def _dispatch_request(
    request_def: IsochroneRequest,
    timeout_seconds: int,
) -> httpx.Response:
    """Send the HTTP request described by *request_def*."""
    method = request_def["method"].upper()
    if method == "POST":
        return httpx.post(
            request_def["url"],
            headers=request_def["headers"],
            params=request_def["params"],
            json=request_def["json"],
            timeout=timeout_seconds,
        )
    if method == "GET":
        return httpx.get(
            request_def["url"],
            headers=request_def["headers"],
            params={**request_def["params"], **request_def["json"]},
            timeout=timeout_seconds,
        )
    raise ValueError(f"Unsupported HTTP method in request definition: {method}")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def build_isochrone_request(
    latitude: float,
    longitude: float,
    travel_time_minutes: float,
    *,
    provider: str = _PROVIDER_ORS,
    base_url: Optional[str] = None,
    profile: str = "driving-car",
    api_key: Optional[str] = None,
    extra_params: Optional[Mapping[str, Any]] = None,
) -> IsochroneRequest:
    """Build a provider-specific HTTP request definition for an isochrone call.

    This supports open-source providers and self-hosted/custom endpoints.

    Args:
        latitude: Center latitude (-90 to 90).
        longitude: Center longitude (-180 to 180).
        travel_time_minutes: Travel-time contour in minutes; may be
            fractional. ORS receives ``round(travel_time_minutes * 60)``
            seconds and Valhalla the minutes unchanged, so ``7.5`` is 450 s
            or 7.5 min (#1505). Must be finite and at least one second.
        provider: ``"openrouteservice"`` (or ``"ors"``) or ``"valhalla"``.
        base_url: Custom server root for self-hosted providers.
        profile: Travel profile (``"driving-car"``, ``"cycling-regular"``,
            ``"foot-walking"``, etc.). For Valhalla only ``driving-car``,
            ``driving-hgv``, ``cycling-regular``, ``foot-walking`` and the
            costing names ``auto``, ``truck``, ``bicycle``, ``pedestrian``
            are accepted.
        api_key: Optional API key (commonly used for hosted ORS), sent in
            the ``Authorization`` header.
        extra_params: Provider-specific extra request fields merged into the
            JSON body for both providers (for ORS, options such as
            ``range_type``, ``smoothing`` or ``attributes``). They are
            merged last, so they can override the generated fields.

    Returns:
        An :class:`IsochroneRequest` dict with ``provider``, ``method``,
        ``url``, ``headers``, ``params``, and ``json`` keys.

    Raises:
        ValueError: If inputs are out of range, ``travel_time_minutes``
            rounds to 0 seconds or is not finite, the provider is unknown,
            or the Valhalla profile is not supported.
    """
    _validate_inputs(latitude, longitude, travel_time_minutes)
    provider_norm = _normalize_provider(provider)

    if provider_norm == _PROVIDER_ORS:
        root = (base_url or DEFAULT_ORS_BASE_URL).rstrip("/")
        headers: Dict[str, str] = {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if api_key:
            headers["Authorization"] = api_key
        # ORS v2 POST /v2/isochrones/{profile} reads its options from the
        # JSON body, not the query string (#1505).
        ors_body: Dict[str, Any] = {
            "locations": [[float(longitude), float(latitude)]],
            "range": [round(travel_time_minutes * 60)],
        }
        if extra_params:
            ors_body.update(dict(extra_params))
        return IsochroneRequest(
            provider="openrouteservice",
            method="POST",
            url=f"{root}/v2/isochrones/{profile}",
            headers=headers,
            params={},
            json=ors_body,
        )

    # Valhalla
    root = (base_url or DEFAULT_VALHALLA_BASE_URL).rstrip("/")
    payload: Dict[str, Any] = {
        "locations": [{"lat": float(latitude), "lon": float(longitude)}],
        "costing": _valhalla_costing(profile),
        "contours": [{"time": float(travel_time_minutes)}],
        "polygons": True,
    }
    if extra_params:
        payload.update(dict(extra_params))
    return IsochroneRequest(
        provider="valhalla",
        method="POST",
        url=f"{root}/isochrone",
        headers={"Accept": "application/json", "Content-Type": "application/json"},
        params={},
        json=payload,
    )


def get_isochrone(
    latitude: float,
    longitude: float,
    travel_time_minutes: float,
    *,
    provider: str = _PROVIDER_ORS,
    base_url: Optional[str] = None,
    profile: str = "driving-car",
    api_key: Optional[str] = None,
    timeout_seconds: int = 30,
    extra_params: Optional[Mapping[str, Any]] = None,
    max_retries: int = ISOCHRONE_DEFAULT_RETRIES,
) -> Dict[str, Any]:
    """Fetch an isochrone GeoJSON response.

    Args:
        latitude: Center latitude.
        longitude: Center longitude.
        travel_time_minutes: Travel-time contour in minutes; may be
            fractional (see :func:`build_isochrone_request`).
        provider: ``"openrouteservice"`` (default) or ``"valhalla"``.
        base_url: Custom server root for self-hosted providers.
        profile: Travel profile (``"driving-car"``, ``"cycling-regular"``,
            ``"foot-walking"``, etc.).
        api_key: Optional API key (commonly used for hosted ORS).
        timeout_seconds: HTTP timeout in seconds (default 30).
        extra_params: Provider-specific extra request fields, merged into
            the JSON body for both providers.
        max_retries: Maximum number of attempts for transient failures
            (default 3). Set to 1 to disable retries.

    Returns:
        Provider response parsed as JSON (typically a GeoJSON
        FeatureCollection).

    Raises:
        IsochroneNetworkError: On timeout, connection, or DNS failure.
        IsochroneProviderError: On HTTP error or unparseable response.
        ValueError: If inputs are out of range, ``travel_time_minutes``
            rounds to 0 seconds or is not finite, the provider is unknown,
            or the Valhalla profile is not supported.
    """
    request_def = build_isochrone_request(
        latitude,
        longitude,
        travel_time_minutes,
        provider=provider,
        base_url=base_url,
        profile=profile,
        api_key=api_key,
        extra_params=extra_params,
    )

    last_exc: Optional[Exception] = None
    attempts = max(1, max_retries)

    for attempt in range(attempts):
        try:
            response = _dispatch_request(request_def, timeout_seconds)
        except httpx.TimeoutException as exc:
            last_exc = IsochroneNetworkError(
                f"Isochrone request to {request_def['url']} timed out "
                f"after {timeout_seconds}s (attempt {attempt + 1}/{attempts})"
            )
            last_exc.__cause__ = exc
            logger.warning("%s", last_exc)
            if attempt < attempts - 1:
                time.sleep(ISOCHRONE_RETRY_BACKOFF_BASE * (2 ** attempt))
            continue
        except httpx.ConnectError as exc:
            last_exc = IsochroneNetworkError(
                f"Connection to {request_def['url']} failed "
                f"(attempt {attempt + 1}/{attempts}): {exc}"
            )
            last_exc.__cause__ = exc
            logger.warning("%s", last_exc)
            if attempt < attempts - 1:
                time.sleep(ISOCHRONE_RETRY_BACKOFF_BASE * (2 ** attempt))
            continue
        except httpx.RequestError as exc:
            raise IsochroneNetworkError(
                f"Isochrone request failed: {exc}"
            ) from exc

        # Retry on transient HTTP status codes
        if response.status_code in _RETRYABLE_STATUS_CODES and attempt < attempts - 1:
            logger.warning(
                "Isochrone provider returned %d (attempt %d/%d), retrying",
                response.status_code, attempt + 1, attempts,
            )
            time.sleep(ISOCHRONE_RETRY_BACKOFF_BASE * (2 ** attempt))
            continue

        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise IsochroneProviderError(
                f"Provider {request_def['provider']} returned HTTP "
                f"{response.status_code}: {response.text[:200]}"
            ) from exc

        try:
            data = response.json()
        except ValueError as exc:
            raise IsochroneProviderError(
                f"Provider returned non-JSON response: "
                f"{response.text[:200]}"
            ) from exc

        if not isinstance(data, dict):
            raise IsochroneProviderError(
                f"Isochrone response must be a JSON object, "
                f"got {type(data).__name__}"
            )
        return data

    # All retries exhausted
    if last_exc is not None:
        raise last_exc
    raise IsochroneNetworkError("Isochrone request failed after all retry attempts")


def isochrone_to_geodataframe(
    isochrone_geojson: Mapping[str, Any],
    *,
    crs: str | None = None,
) -> "gpd.GeoDataFrame":
    """Convert an isochrone GeoJSON object to a GeoDataFrame.

    Requires ``geopandas``. Install with ``pip install siege_utilities[geo]``.

    GeoJSON is always ingested as EPSG:4326 (the GeoJSON spec mandates WGS 84).
    If *crs* differs from EPSG:4326 the result is reprojected to the
    requested CRS before returning.

    Args:
        isochrone_geojson: A GeoJSON dict (typically a FeatureCollection
            returned by :func:`get_isochrone`).
        crs: Target coordinate reference system. Defaults to
            :func:`~siege_utilities.geo.crs.get_default_crs` (initially
            ``"EPSG:4326"``).  Pass any string accepted by ``pyproj``.

    Returns:
        A GeoDataFrame with one row per feature in the requested *crs*.

    Raises:
        ImportError: If geopandas is not installed.
    """
    try:
        import geopandas as _gpd
    except ImportError as exc:
        raise ImportError(
            "geopandas is required for isochrone_to_geodataframe. "
            "Install with: pip install siege_utilities[geo]"
        ) from exc

    # GeoJSON is always WGS 84 per RFC 7946
    features = isochrone_geojson.get("features", [])
    if not features:
        return _gpd.GeoDataFrame()
    gdf = _gpd.GeoDataFrame.from_features(features, crs="EPSG:4326")
    return reproject_if_needed(gdf, crs)


# ---------------------------------------------------------------------------
# Provider architecture (ABC + concrete implementations)
# ---------------------------------------------------------------------------


class IsochroneProvider(abc.ABC):
    """Abstract base class for isochrone providers.

    Subclasses must implement :meth:`fetch`, :meth:`validate_config`, and the
    :attr:`provider_name` property.
    """

    @abc.abstractmethod
    def fetch(
        self,
        lat: float,
        lon: float,
        time_minutes: float,
        profile: str = "driving-car",
    ) -> Dict[str, Any]:
        """Fetch an isochrone as a GeoJSON dict.

        Args:
            lat: Center latitude (-90 to 90).
            lon: Center longitude (-180 to 180).
            time_minutes: Travel-time contour in minutes (must be > 0).
            profile: Travel profile (e.g. ``"driving-car"``).

        Returns:
            A GeoJSON dict (typically a FeatureCollection).
        """

    @abc.abstractmethod
    def validate_config(self) -> bool:
        """Check whether this provider is properly configured.

        Returns:
            ``True`` if the provider configuration is valid, ``False`` otherwise.
        """

    @property
    @abc.abstractmethod
    def provider_name(self) -> str:
        """Return the canonical name of this provider."""


class OpenRouteServiceProvider(IsochroneProvider):
    """Concrete :class:`IsochroneProvider` wrapping the OpenRouteService API.

    Args:
        api_key: ORS API key. Required for the hosted service; optional for
            self-hosted instances.
        base_url: Root URL of the ORS server. Defaults to
            ``DEFAULT_ORS_BASE_URL``.
        timeout_seconds: HTTP timeout in seconds (default 30).
        max_retries: Maximum retry attempts for transient failures (default 3).
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout_seconds: int = 30,
        max_retries: int = ISOCHRONE_DEFAULT_RETRIES,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url or DEFAULT_ORS_BASE_URL
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries

    @property
    def provider_name(self) -> str:
        return "openrouteservice"

    def validate_config(self) -> bool:
        """Check that the provider is configured.

        For the hosted ORS service (default URL), an API key is required.
        For self-hosted instances, the base URL must be non-empty.
        """
        if self.base_url == DEFAULT_ORS_BASE_URL:
            return bool(self.api_key)
        return bool(self.base_url)

    def fetch(
        self,
        lat: float,
        lon: float,
        time_minutes: float,
        profile: str = "driving-car",
    ) -> Dict[str, Any]:
        return get_isochrone(
            latitude=lat,
            longitude=lon,
            travel_time_minutes=time_minutes,
            provider="openrouteservice",
            base_url=self.base_url,
            profile=profile,
            api_key=self.api_key,
            timeout_seconds=self.timeout_seconds,
            max_retries=self.max_retries,
        )


class ValhallaProvider(IsochroneProvider):
    """Concrete :class:`IsochroneProvider` wrapping a Valhalla server.

    Args:
        base_url: Root URL of the Valhalla server. Defaults to
            ``DEFAULT_VALHALLA_BASE_URL``.
        timeout_seconds: HTTP timeout in seconds (default 30).
        max_retries: Maximum retry attempts for transient failures (default 3).
    """

    def __init__(
        self,
        base_url: Optional[str] = None,
        timeout_seconds: int = 30,
        max_retries: int = ISOCHRONE_DEFAULT_RETRIES,
    ) -> None:
        self.base_url = base_url or DEFAULT_VALHALLA_BASE_URL
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries

    @property
    def provider_name(self) -> str:
        return "valhalla"

    def validate_config(self) -> bool:
        """Check that the base URL is configured."""
        return bool(self.base_url)

    def fetch(
        self,
        lat: float,
        lon: float,
        time_minutes: float,
        profile: str = "driving-car",
    ) -> Dict[str, Any]:
        return get_isochrone(
            latitude=lat,
            longitude=lon,
            travel_time_minutes=time_minutes,
            provider="valhalla",
            base_url=self.base_url,
            profile=profile,
            timeout_seconds=self.timeout_seconds,
            max_retries=self.max_retries,
        )


def get_provider(name: str = "ors", **kwargs: Any) -> IsochroneProvider:
    """Factory function returning a configured :class:`IsochroneProvider`.

    Args:
        name: Provider name — ``"ors"`` / ``"openrouteservice"`` or
            ``"valhalla"``.
        **kwargs: Passed through to the provider constructor (e.g.
            ``api_key``, ``base_url``, ``timeout_seconds``).

    Returns:
        A configured provider instance.

    Raises:
        ValueError: If *name* is not a recognised provider.
    """
    normalized = _normalize_provider(name)
    if normalized == _PROVIDER_ORS:
        return OpenRouteServiceProvider(**kwargs)
    if normalized == _PROVIDER_VALHALLA:
        return ValhallaProvider(**kwargs)
    # _normalize_provider already raises, but guard just in case
    raise ValueError(f"Unknown isochrone provider: {name!r}")
