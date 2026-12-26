import hashlib
import os
import sqlite3
import time
import json
import logging
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
from geopy.geocoders import Nominatim
from geopy.exc import GeocoderTimedOut, GeocoderServiceError

from .geocoding_core import (
    COUNTRY_CODES,
    DEFAULT_COUNTRY_CODE,
    NOMINATIM_INTERNAL_URL,
    US_WORK_COUNTRY_CODES,
    GeocodingError,
    concatenate_addresses,
    get_country_code,
    get_country_name,
    is_public_nominatim,
    list_countries,
)

__all__ = [
    'COUNTRY_CODES',
    'DEFAULT_COUNTRY_CODE',
    'GEOCODER_CONFIG',
    'NOMINATIM_INTERNAL_URL',
    'GeocodingError',
    'NominatimGeoClassifier',
    'SpatiaLiteCache',
    'concatenate_addresses',
    'geocode_addresses_with_nominatim',
    'geocode_with_nominatim_public',
    'get_coordinates',
    'get_country_code',
    'get_country_name',
    'list_countries',
    'mark_valid_geocode_data_pandas',
    'use_nominatim_geocoder',
    'validate_geocode_data_pandas',
]

# Logging — bind the module logger directly. The previous fallback to
# print() if the package-level helpers couldn't be imported routed
# diagnostics around the user's logging configuration and bypassed log
# levels. The stdlib logger is a hard requirement; no fallback needed.
logger = logging.getLogger(__name__)


def log_warning(message: str) -> None:
    logger.warning(message)


def log_info(message: str) -> None:
    logger.info(message)


def log_debug(message: str) -> None:
    logger.debug(message)


def log_error(message: str) -> None:
    logger.error(message)


GEOCODER_CONFIG = {
    # Identify the library + a contact URL, per the OSM usage policy (#1545).
    'user_agent': 'siege_utilities geocoder (+https://github.com/siege-analytics/siege_utilities)',
    'timeout': 10,
    # Mainland + US territories (PR/GU/VI/AS/MP have their own ISO codes); `us`
    # alone drops every territory address (#1545).
    'country_codes': ','.join(US_WORK_COUNTRY_CODES),
    'rate_limit_seconds': 1,
}


def _validate_max_retries(max_retries: int) -> int:
    """Validate caller retry preconditions before geocoder construction."""
    if isinstance(max_retries, bool) or not isinstance(max_retries, int) or max_retries < 1:
        raise ValueError("max_retries must be a positive integer")
    return max_retries


def _coerce_float(value, field_name: str, *, context: str) -> float:
    """Coerce a coordinate component and reject NaN/inf values."""
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{context} has invalid {field_name}: {value!r}") from exc
    if not math.isfinite(parsed):
        raise ValueError(f"{context} has non-finite {field_name}: {value!r}")
    return parsed


def _validate_wgs84_coordinates(lat, lon, *, context: str) -> Tuple[float, float]:
    """Return normalized WGS84 coordinates or raise ``ValueError``."""
    latitude = _coerce_float(lat, "latitude", context=context)
    longitude = _coerce_float(lon, "longitude", context=context)
    if not -90 <= latitude <= 90:
        raise ValueError(f"{context} latitude out of WGS84 range: {latitude!r}")
    if not -180 <= longitude <= 180:
        raise ValueError(f"{context} longitude out of WGS84 range: {longitude!r}")
    return latitude, longitude


def _validate_provider_coordinates(lat, lon, *, context: str) -> Tuple[float, float]:
    """Validate provider-supplied coordinates and wrap failures."""
    try:
        return _validate_wgs84_coordinates(lat, lon, context=context)
    except ValueError as exc:
        raise GeocodingError(str(exc)) from exc


def _pandas_coordinate_mask(df: pd.DataFrame, lat_col: str, lon_col: str, crs=None,
                            strict_area_of_use: bool = False):
    lat_min, lat_max, lon_min, lon_max, is_geographic = (
        _get_crs_bounds(crs) if crs else (-90, 90, -180, 180, True)
    )
    lat_values = pd.to_numeric(df[lat_col], errors="coerce")
    lon_values = pd.to_numeric(df[lon_col], errors="coerce")
    # Remain strict about missing/non-finite values even if CRS bounds fail.
    mask = (
        lat_values.notna()
        & lon_values.notna()
        & lat_values.between(-math.inf, math.inf, inclusive="neither")
        & lon_values.between(-math.inf, math.inf, inclusive="neither")
        & lat_values.between(lat_min, lat_max)
    )
    if is_geographic and lon_min > lon_max:
        mask &= (lon_values >= lon_min) | (lon_values <= lon_max)
    else:
        mask &= lon_values.between(lon_min, lon_max)
    if is_geographic:
        mask &= lat_values.between(-90, 90) & lon_values.between(-180, 180)
        # Exact (0, 0) is the Null Island failed-geocode sentinel only in
        # geographic coordinates; a projected CRS may have a valid origin.
        mask &= ~((lat_values == 0) & (lon_values == 0))
    else:
        mask &= _projected_area_of_use_mask(
            crs, lon_values, lat_values, mask, strict=strict_area_of_use,
        )
    return mask


# Tolerances for the projected area-of-use check.
# - Membership margin: EPSG publishes area-of-use bounds rounded to 0.01
#   degrees, and the WGS84 frame used for the check differs from a CRS's own
#   datum by well under 1 km (for example NAD27 by tens to a few hundred
#   metres). A 0.01 degree margin keeps essentially every point inside the
#   published area (a tiny fraction still fail the round-trip for a few CRSs
#   whose datum operation is not cleanly invertible near an edge; see #1949).
# - Round trip: points inside the domain return to their input within the
#   accuracy of the datum transformation (metres); a point beyond the domain
#   whose inverse longitude wraps around misses by a projection period
#   (thousands of km). 1 km on the ground separates the two cases.
_AREA_OF_USE_MARGIN_DEG = 0.01
_ROUND_TRIP_TOLERANCE_M = 1000.0


def _metres_per_crs_unit(crs) -> float:
    """Return metres per unit of the CRS's first axis (1.0 if unknown)."""
    axes = getattr(crs, "axis_info", None) or []
    factor = getattr(axes[0], "unit_conversion_factor", None) if axes else None
    if isinstance(factor, (int, float)) and math.isfinite(factor) and factor > 0:
        return float(factor)
    return 1.0


def _projected_area_of_use_mask(crs, x_values: pd.Series, y_values: pd.Series,
                                candidates: pd.Series, strict: bool = False) -> pd.Series:
    """Return True where a projected (x, y) is a valid coordinate for the CRS.

    Area-of-use membership is ADVISORY by default (#1949 item 1): a projected
    point outside the CRS's published area of use is KEPT, with the count logged
    as a warning, because real locations legitimately fall outside it (Honolulu,
    Anchorage and San Juan in EPSG:5070; statewide data in a single UTM/State
    Plane zone). Pass ``strict=True`` to reject out-of-area points (the former
    hard boundary). Structural invalidity -- a non-finite inverse, a failed
    round-trip (so a point beyond the projection domain cannot pass through
    longitude wrap-around), or a (0, 0) inverse (Null Island) -- is ALWAYS
    rejected regardless of ``strict``.

    The area of use is a geographic lon/lat box. Each candidate point is
    inverse-projected to WGS84 lon/lat and tested for membership in that box,
    widened by ``_AREA_OF_USE_MARGIN_DEG`` (the precision of published EPSG
    bounds, which also covers datum differences). It is then projected forward
    again and compared with the input within ``_ROUND_TRIP_TOLERANCE_M``, so a
    point beyond the projection's domain cannot pass through longitude
    wrap-around. Nearly every point inside the area of use passes, including
    projection extrema that an x/y envelope sampled from the area's edges can
    miss; the exception is a small fraction (~0.02-0.11% observed for EPSG
    6204/9945/6316 under PROJ 9.5.1) whose bundled datum round-trip misses by
    more than ``_ROUND_TRIP_TOLERANCE_M`` near an operation-area edge -- the
    separately selected inverse and forward datum operations disagree there, so
    the round-trip rejects them. A non-finite inverse and a (0, 0) inverse
    (Null Island) are always invalid; a point outside the widened area is
    advisory-kept by default and rejected only when ``strict`` (see above). The
    out-of-area and structurally-rejected counts are logged so both are
    observable (#1949 items 1, 2, 5).

    If the CRS, its area of use or the transformation is unavailable, log a
    warning and accept every candidate rather than comparing projected
    coordinates against degrees.
    """
    try:
        from pyproj import CRS as ProjCRS
        from pyproj import Transformer

        if not isinstance(crs, ProjCRS):
            crs = ProjCRS.from_user_input(crs)
        aou = crs.area_of_use
        if aou is None:
            raise ValueError("CRS has no area of use")
        inverse = Transformer.from_crs(crs, 4326, always_xy=True)
        forward = Transformer.from_crs(4326, crs, always_xy=True)
        result = pd.Series(False, index=x_values.index)
        if not candidates.any():
            return result
        x = x_values[candidates].to_numpy(dtype=float)
        y = y_values[candidates].to_numpy(dtype=float)
        lon, lat = inverse.transform(x, y)
        x_back, y_back = forward.transform(lon, lat)
    except (ValueError, TypeError, RuntimeError, AttributeError) as exc:
        # Intentional fail-open, tracked on #1949 item 4: when the CRS, its area
        # of use, or the transformer is unavailable there is no basis to reject,
        # so accept every candidate (geographic/finite checks in the caller
        # still apply) and log. The exception scanner auto-allows this as a
        # data-function log-and-return, so the behavior is recorded here and on
        # the issue rather than in the allowlist.
        logger.warning(
            "Could not derive bounds from CRS %r, skipping bounds validation: %s",
            crs, exc,
        )
        return pd.Series(True, index=x_values.index)

    lon, lat = np.asarray(lon, dtype=float), np.asarray(lat, dtype=float)
    x_back = np.asarray(x_back, dtype=float)
    y_back = np.asarray(y_back, dtype=float)
    margin = _AREA_OF_USE_MARGIN_DEG
    in_lat = (lat >= aou.south - margin) & (lat <= aou.north + margin)
    if aou.west <= aou.east:
        in_lon = (lon >= aou.west - margin) & (lon <= aou.east + margin)
    else:  # The area of use crosses the antimeridian.
        in_lon = (lon >= aou.west - margin) | (lon <= aou.east + margin)
    round_trip_tol = _ROUND_TRIP_TOLERANCE_M / _metres_per_crs_unit(crs)
    round_trip = (
        np.isclose(x_back, x, rtol=0.0, atol=round_trip_tol)
        & np.isclose(y_back, y, rtol=0.0, atol=round_trip_tol)
    )
    # A projected (0, 0) in a world projection (e.g. EPSG:3857) inverse-projects
    # to geographic (0, 0) -- the Null Island failed-geocode sentinel -- which
    # must be rejected just as it is on the geographic path. The inverse is
    # already computed, so test it directly (#1949 item 2).
    not_null_island = ~((lon == 0.0) & (lat == 0.0))
    # Structural validity, always enforced: a finite inverse that round-trips
    # (blocking longitude wrap-around) and is not the Null Island sentinel.
    hard_valid = np.isfinite(lon) & np.isfinite(lat) & round_trip & not_null_island
    in_area = in_lat & in_lon
    # Area-of-use membership is advisory by default (#1949 item 1): out-of-area
    # points are kept unless strict. (A small fraction of genuinely interior
    # points for a few CRSs still fail the round-trip near an operation-area
    # edge -- EPSG 6204/9945/6316, ~0.02-0.11% under PROJ 9.5.1 -- and so count
    # as structurally rejected, not out-of-area; see #1949 item 5.)
    out_of_area = hard_valid & ~in_area
    inside = (hard_valid & in_area) if strict else hard_valid
    total = int(len(inside))
    n_out = int(out_of_area.sum())
    if n_out:
        if strict:
            logger.info(
                "Projected area-of-use check (strict) rejected %d of %d row(s) "
                "outside the CRS %r published area of use.", n_out, total, crs,
            )
        else:
            logger.warning(
                "%d of %d row(s) fall outside the CRS %r published area of use; "
                "kept (advisory). Pass strict_area_of_use=True to reject them.",
                n_out, total, crs,
            )
    n_hard = int((~hard_valid).sum())
    if n_hard:
        logger.info(
            "Projected check rejected %d of %d row(s) for CRS %r as structurally "
            "invalid (non-finite inverse, failed round-trip, or Null Island).",
            n_hard, total, crs,
        )
    result.loc[candidates] = inside
    return result


def get_coordinates(query_address, country_codes=None, max_retries=3, server_url=None):
    """
    Get coordinates (latitude, longitude) for an address using Nominatim.

    Args:
        query_address: The address to geocode
        country_codes: Optional country code filter (defaults to US)
        max_retries: Maximum number of retry attempts
        server_url: Optional custom Nominatim server URL (e.g.,
            "http://nominatim.nominatim.svc.cluster.local" for self-hosted).
            Defaults to None (public OSM Nominatim).

    Returns:
        tuple: (latitude, longitude), or ``None`` when Nominatim returned
        no match for the address (a legitimate non-error outcome).

    Raises:
        ValueError: If ``query_address`` is empty or None.
        GeocodingError: If geocoding failed due to a network, service, or
            parse error — i.e., the geocoder could not even attempt to
            match. Wraps the underlying exception via ``__cause__``.
    """
    result_json = use_nominatim_geocoder(
        query_address, country_codes=country_codes,
        max_retries=max_retries, server_url=server_url,
    )
    if result_json is None:
        return None
    try:
        data = json.loads(result_json)
    except json.JSONDecodeError as e:
        raise GeocodingError(
            f"Could not parse Nominatim response for {query_address!r}"
        ) from e
    if not isinstance(data, dict):
        raise GeocodingError(
            f"Nominatim response for {query_address!r} must be an object"
        )
    lat = data.get('nominatim_lat')
    lng = data.get('nominatim_lng')
    if lat is None or lng is None:
        raise GeocodingError(
            f"Nominatim response for {query_address!r} missing lat/lng fields"
        )
    return _validate_provider_coordinates(
        lat, lng, context=f"Nominatim response for {query_address!r}"
    )


def use_nominatim_geocoder(query_address, id=None, country_codes=None,
    max_retries=3, server_url=None):
    """
    Geocode an address using Nominatim with proper rate limiting and error handling.
    Returns the result as a JSON string for Spark UDF compatibility.

    Args:
        query_address: The address to geocode
        id: An identifier for tracking
        country_codes: Optional country code filter (defaults to US)
        max_retries: Number of retry attempts for transient errors
        server_url: Optional custom Nominatim server URL (e.g.,
            "http://nominatim.nominatim.svc.cluster.local" for self-hosted).
            Defaults to None (public OSM Nominatim with rate limiting).
            When set, rate limiting is skipped (self-hosted servers
            don't require it).

    Returns:
        JSON string of the geocoding result, or ``None`` when Nominatim
        returned no match for the address (a legitimate non-error outcome).

    Raises:
        ValueError: If ``query_address`` is empty or None.
        GeocodingError: If geocoding failed due to a network, service, or
            parse error after retries (i.e., the geocoder could not even
            attempt to match). Wraps the underlying geopy exception via
            ``__cause__``.
    """
    max_retries = _validate_max_retries(max_retries)
    # Log lines never carry the address, coordinates or exception text, which
    # can include the request URL and so the address (#1697).
    if not query_address:
        raise ValueError('query_address must be a non-empty string')
    log_info('Geocoding one address with Nominatim')
    if not country_codes:
        country_codes = GEOCODER_CONFIG.get('country_codes')
    # Build geocoder — use custom server domain if provided
    geocoder_kwargs = {
        'user_agent': GEOCODER_CONFIG.get('user_agent'),
        'timeout': GEOCODER_CONFIG.get('timeout'),
    }
    if server_url:
        # Strip protocol for geopy's domain parameter
        domain = server_url.replace('http://', '').replace('https://', '').rstrip('/')
        geocoder_kwargs['domain'] = domain
        geocoder_kwargs['scheme'] = 'https' if server_url.startswith('https') else 'http'
    geocoder = Nominatim(**geocoder_kwargs)
    for attempt in range(max_retries):
        try:
            # Keep the 1 req/s OSM floor for the public host even when its URL
            # is passed explicitly (any scheme/trailing slash); only a genuine
            # self-hosted server gets the fast delay (#1545).
            if not server_url or is_public_nominatim(server_url):
                time.sleep(GEOCODER_CONFIG.get('rate_limit_seconds'))
            else:
                time.sleep(0.05)  # Minimal delay for self-hosted
            result = geocoder.geocode(query_address, country_codes=
                country_codes, addressdetails=True, exactly_one=True)
            if result:
                output = dict(result.raw)
                if id is not None:
                    output['id'] = id
                output['nominatim_lat'] = result.latitude
                output['nominatim_lng'] = result.longitude
                log_debug('Nominatim matched the address')
                return json.dumps(output)
            else:
                log_warning('Nominatim found no match for the address')
                return None
        except (GeocoderTimedOut, GeocoderServiceError) as e:
            log_warning(
                f'Geocoding attempt {attempt + 1} of {max_retries} failed: '
                f'{type(e).__name__}'
            )
            if attempt == max_retries - 1:
                log_error(f'All {max_retries} geocoding attempts failed')
                raise GeocodingError(
                    f'Nominatim geocoding failed for {query_address!r} '
                    f'after {max_retries} attempts'
                ) from e
            time.sleep(2 ** attempt)
        except Exception as e:
            log_error(f'Unexpected error during geocoding: {type(e).__name__}')
            raise GeocodingError(
                f'Unexpected error geocoding {query_address!r}'
            ) from e
    # Defensive: the loop only exits via return (success / no match) or
    # raise (retries exhausted). Reaching here implies max_retries < 1.
    raise GeocodingError(
        f'Nominatim geocoder loop exited without result for '
        f'{query_address!r} (max_retries={max_retries})'
    )


def geocode_with_nominatim_public(address, country_codes=None):
    """Geocode a single address using the public Nominatim service.

    Thin wrapper around :func:`get_coordinates` that forces the public
    endpoint (no custom ``server_url``).

    Args:
        address: Address string to geocode.
        country_codes: Optional country code filter (defaults to US).

    Returns:
        ``(lat, lon)`` tuple, or ``None`` if no match found.

    Raises:
        ValueError: If *address* is empty.
        GeocodingError: On network/service failure.
    """
    return get_coordinates(address, country_codes=country_codes, server_url=None)


def geocode_addresses_with_nominatim(addresses, country_codes=None,
                                     max_retries=3, server_url=None):
    """Batch-geocode a list of addresses using Nominatim.

    Calls :func:`get_coordinates` for each address sequentially with
    Nominatim's built-in rate limiting (1 s for public, 50 ms for
    self-hosted).

    Args:
        addresses: Iterable of address strings.
        country_codes: Optional country code filter (defaults to US).
        max_retries: Retry attempts per address.
        server_url: Optional custom Nominatim server URL.

    Returns:
        List of ``{"address": str, "lat": float, "lon": float}`` dicts.

        A genuine **no-match** yields ``{"address": addr, "lat": None,
        "lon": None}`` — unchanged.

        A **hard failure** (a :class:`GeocodingError` raised after retries —
        network, parse, server error) yields the same row **plus** a truthy
        ``"error"`` key naming the exception type, e.g.
        ``{"address": addr, "lat": None, "lon": None, "error": "GeocodingError"}``.
        This makes a hard failure detectable and distinct from a legitimate
        no-match (SU-1: "errors are not data", #2595). Callers can branch on
        ``row.get("error")``; a no-match row has no ``"error"`` key, so existing
        consumers that only read ``address``/``lat``/``lon`` are unaffected.
        The exception text names the address, so only the *type* is recorded
        (never the address, #1697).
    """
    results = []
    for position, addr in enumerate(addresses):
        try:
            coords = get_coordinates(
                addr, country_codes=country_codes,
                max_retries=max_retries, server_url=server_url,
            )
        except GeocodingError as exc:
            # A raised error is NOT a no-match: tag the row so the caller can
            # tell "the geocoder failed" from "this address has no match"
            # (SU-1, #2595). Log the position, not the address (#1697).
            log_warning(
                f"Geocoding failed for address at position {position}: "
                f"{type(exc).__name__}"
            )
            results.append({
                "address": addr, "lat": None, "lon": None,
                "error": type(exc).__name__,
            })
            continue
        if coords is not None:
            results.append({"address": addr, "lat": coords[0], "lon": coords[1]})
        else:
            results.append({"address": addr, "lat": None, "lon": None})
    return results


class NominatimGeoClassifier:
    """
    A classifier for geocoding results using Nominatim.
    Provides methods to categorize and analyze geocoding results.
    """
    
    def __init__(self):
        self.place_rank_dict = {
            0: 'Country',
            1: 'State',
            2: 'County',
            3: 'City',
            4: 'Town',
            5: 'Village',
            6: 'Hamlet',
            7: 'Suburb',
            8: 'Neighbourhood',
            9: 'Street',
            10: 'Building'
        }
        
        self.importance_dict = {
            0.9: 'Country',
            0.8: 'State',
            0.7: 'County',
            0.6: 'City',
            0.5: 'Town',
            0.4: 'Village',
            0.3: 'Hamlet',
            0.2: 'Suburb',
            0.1: 'Neighbourhood',
            0.05: 'Street',
            0.01: 'Building'
        }

    def get_place_ranks_by_label(self, label):
        """Reverse lookup on ``place_rank_dict``: label → matching rank IDs.

        Nominatim returns an integer ``place_rank`` per result (0=country
        … 10=building). This helper goes the other direction so callers
        can write ``filter(rank=cls.get_place_ranks_by_label("City"))``
        without hard-coding the integer.

        Returns ``[]`` (not ``None``) when the label is unknown so the
        caller can ``in`` / iterate without a None-check.
        """
        return [k for k, v in self.place_rank_dict.items() if v == label]

    def get_importance_threshold_by_label(self, label):
        """Reverse lookup on ``importance_dict``: label → importance threshold.

        Nominatim's ``importance`` field is a float in [0, 1] that mixes
        Wikipedia hit-count, place type, and population. We bucket those
        floats into ordinal labels (``Country`` / ``State`` / …) and
        this method returns the float threshold that corresponds to a
        label — useful when filtering a Nominatim result set
        programmatically.

        Returns ``None`` when no label matches; callers should treat
        that as "don't filter on importance."
        """
        for k, v in self.importance_dict.items():
            if v == label:
                return k
        return None

    def to_json(self):
        """Serialize the classifier's lookup tables to a JSON string.

        Used to persist customised rank/importance overrides between
        runs or to ship a classifier configuration to a worker process.
        The result round-trips through :meth:`from_json`.
        """
        return json.dumps({
            'place_ranks': self.place_rank_dict,
            'importance_thresholds': self.importance_dict
        })

    def from_json(self, json_string):
        """Replace the classifier's lookup tables from a JSON string.

        Args:
            json_string: JSON produced by :meth:`to_json`.

        Inverse of :meth:`to_json` — overwrites ``place_rank_dict`` and
        ``importance_dict`` in place. Unknown top-level keys are
        ignored; missing keys leave the corresponding table empty
        rather than raising, so a partial payload doesn't poison the
        classifier.
        """
        try:
            data = json.loads(json_string)
        except (json.JSONDecodeError, TypeError) as exc:
            raise ValueError("Invalid NominatimGeoClassifier JSON") from exc
        if not isinstance(data, dict):
            raise ValueError("NominatimGeoClassifier JSON must be an object")

        place_ranks_raw = data.get('place_ranks', {})
        importance_raw = data.get('importance_thresholds', {})
        if not isinstance(place_ranks_raw, dict):
            raise ValueError("place_ranks must be an object")
        if not isinstance(importance_raw, dict):
            raise ValueError("importance_thresholds must be an object")

        try:
            place_ranks = {int(k): v for k, v in place_ranks_raw.items()}
        except (TypeError, ValueError) as exc:
            raise ValueError("place_ranks keys must be integers") from exc
        try:
            importance = {float(k): v for k, v in importance_raw.items()}
        except (TypeError, ValueError) as exc:
            raise ValueError("importance_thresholds keys must be floats") from exc

        self.place_rank_dict = place_ranks
        self.importance_dict = importance
        return self


# =============================================================================
# Geocode validation (Pandas)
# =============================================================================

def _get_crs_bounds(crs) -> Tuple[float, float, float, float, bool]:
    """Return (y_min, y_max, x_min, x_max, is_geographic) in CRS units.

    Geographic CRSs use world ranges rather than their area of use so NAD83
    coordinates in US Pacific territories remain valid. Projected CRSs return
    unbounded x/y ranges here; ``_projected_area_of_use_mask`` then accepts a
    point only if it inverse-projects into the CRS area of use.

    Parameters:
        crs: A pyproj CRS, an EPSG integer, or a string accepted by
             ``pyproj.CRS.from_user_input``.

    Returns:
        Bounds and a geographic flag. Geographic CRSs and invalid CRS inputs
        use WGS84 world bounds.
    """
    try:
        from pyproj import CRS as ProjCRS

        if not isinstance(crs, ProjCRS):
            crs = ProjCRS.from_user_input(crs)
        if crs.is_geographic:
            # Area of use describes the CRS, not all valid geocode locations:
            # TIGER also supplies NAD83 coordinates for US Pacific territories.
            return (-90.0, 90.0, -180.0, 180.0, True)
        return (-math.inf, math.inf, -math.inf, math.inf, False)
    except (ValueError, TypeError, RuntimeError, AttributeError) as exc:
        # Intentional fail-open, tracked on #1949 item 4: an unparseable CRS
        # falls back to WGS84 world bounds (validate as degrees) with only a log
        # line. Auto-allowed by the exception scanner as a data-function
        # log-and-return; recorded here and on the issue, not in the allowlist.
        logger.warning(
            "Could not derive bounds from CRS %r, falling back to world bounds: %s",
            crs, exc,
        )
        return (-90.0, 90.0, -180.0, 180.0, True)


def validate_geocode_data_pandas(
    df: pd.DataFrame,
    lat_col: str,
    lon_col: str,
    crs=None,
    strict_area_of_use: bool = False,
) -> pd.DataFrame:
    """Filter rows with invalid geographic or projected coordinates.

    Pandas equivalent of ``spark_utils.validate_geocode_data()``.

    Parameters:
        df: Input DataFrame.
        lat_col: Name of the latitude (or projected y) column.
        lon_col: Name of the longitude (or projected x) column.
        crs: Optional CRS (pyproj CRS, EPSG int, or string). Geographic CRSs
             use world ranges (-90..90, -180..180), not area-of-use limits,
             to retain US Pacific territories in NAD83. Projected coordinates
             are valid when they inverse-project into the CRS area of use.
             If the CRS has no area of use or the transformation fails,
             finite coordinates are accepted with a warning.
             Defaults to WGS84. Geographic (0, 0) is always invalid.
        strict_area_of_use: for a projected CRS, when False (default) a point
             outside the CRS's published area of use is KEPT (advisory) and the
             count is logged as a warning -- real locations can fall outside it
             (#1949). Set True to reject out-of-area points. A non-finite
             inverse, a failed round-trip, and the (0, 0) Null Island sentinel
             are rejected either way.

    Returns:
        DataFrame with only rows whose coordinates fall within the valid range.
    """
    mask = _pandas_coordinate_mask(
        df, lat_col, lon_col, crs=crs, strict_area_of_use=strict_area_of_use,
    )
    return df[mask].reset_index(drop=True)


def mark_valid_geocode_data_pandas(
    df: pd.DataFrame,
    lat_col: str,
    lon_col: str,
    output_col: str = "is_valid",
    crs=None,
    strict_area_of_use: bool = False,
) -> pd.DataFrame:
    """Add a boolean validity column without removing rows.

    Pandas equivalent of ``spark_utils.mark_valid_geocode_data()``.

    Parameters:
        df: Input DataFrame.
        lat_col: Name of the latitude (or projected y) column.
        lon_col: Name of the longitude (or projected x) column.
        output_col: Name of the boolean column to add.
        crs: Optional CRS (pyproj CRS, EPSG int, or string). Geographic CRSs
             use world ranges (-90..90, -180..180), not area-of-use limits,
             to retain US Pacific territories in NAD83. Projected coordinates
             are valid when they inverse-project into the CRS area of use.
             If the CRS has no area of use or the transformation fails,
             finite coordinates are accepted with a warning.
             Defaults to WGS84. Geographic (0, 0) is always invalid.
        strict_area_of_use: for a projected CRS, when False (default) a point
             outside the CRS's published area of use is marked valid (advisory)
             and the count is logged as a warning (#1949). Set True to mark
             out-of-area points invalid. A non-finite inverse, a failed
             round-trip, and the (0, 0) Null Island sentinel are invalid either
             way.

    Returns:
        Copy of *df* with *output_col* appended.
    """
    result = df.copy()
    result[output_col] = _pandas_coordinate_mask(
        result, lat_col, lon_col, crs=crs, strict_area_of_use=strict_area_of_use,
    )
    return result


# =============================================================================
# SpatiaLite Geocoding Cache
# =============================================================================

_DEFAULT_CACHE_PATH = os.path.expanduser("~/.cache/siege_utilities/geocode_cache.db")


def _address_hash(address: str) -> str:
    """Deterministic SHA-256 hash of a normalized address string."""
    normalized = " ".join(address.lower().split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _normalize_country_codes(country_codes) -> Optional[str]:
    """Return country codes as a sorted, lower-case, comma-joined string.

    Accepts a comma- or space-separated string or an iterable of codes, so
    ``"US,ca"``, ``"ca us"`` and ``["us", "CA"]`` all give ``"ca,us"``.
    ``None`` or no codes gives ``None``.
    """
    if country_codes is None:
        return None
    if isinstance(country_codes, str):
        parts = country_codes.replace(",", " ").split()
    else:
        parts = [str(code) for code in country_codes]
    codes = sorted({part.strip().lower() for part in parts if part.strip()})
    return ",".join(codes) or None


def _normalize_server(server_url: Optional[str]) -> Optional[str]:
    """Return a server identity: lower-case host (and port) plus path.

    The scheme and a trailing slash are ignored, so
    ``"https://Nominatim.example.org/"`` and ``"http://nominatim.example.org"``
    are the same server. ``None`` or an empty URL gives ``None``.
    """
    if not server_url:
        return None
    from urllib.parse import urlparse

    parsed = urlparse(server_url if "://" in server_url else f"//{server_url}")
    identity = (parsed.netloc or "").lower() + parsed.path.rstrip("/")
    return identity or None


def _geocode_cache_key(address: str, country_codes=None, server_url=None) -> str:
    """Cache key for a geocode lookup in a given scope (#1553).

    With no country codes and no server, the key is :func:`_address_hash`, as
    before, so entries written without a scope keep their keys. With either,
    the key also covers the normalized scope, so the same address fetched for
    different countries or from different servers is stored separately.
    """
    codes = _normalize_country_codes(country_codes)
    server = _normalize_server(server_url)
    if codes is None and server is None:
        return _address_hash(address)
    normalized = " ".join(address.lower().split())
    scoped = "\x1f".join((normalized, codes or "", server or ""))
    return hashlib.sha256(scoped.encode("utf-8")).hexdigest()


class SpatiaLiteCache:
    """SpatiaLite-backed local cache for geocoding results and boundary lookups.

    Stores:
    - geocode results: key of (address, country codes, server) → (lat, lon,
      WKT point, source, timestamp, scope); see :meth:`put_geocode`
    - boundary lookups: geoid → (point WKT, boundary WKT, vintage_year)
    - crosswalk mappings: (source_geoid, target_geoid) → weight

    Spatial index on point geometry enables bounding-box queries.
    The database file is portable across machines.

    Usage::

        cache = SpatiaLiteCache()
        cache.put_geocode("123 Main St, Springfield, IL 62701", 39.7817, -89.6501, source="nominatim")
        result = cache.get_geocode("123 Main St, Springfield, IL 62701")
    """

    def __init__(self, db_path: Optional[str] = None):
        self.db_path = db_path or _DEFAULT_CACHE_PATH
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = None
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            # 10s lock-wait timeout per writing-code:15: prevents indefinite blocking
            # if another process holds an exclusive lock on the cache DB.
            self._conn = sqlite3.connect(self.db_path, timeout=10)
            # Try to load SpatiaLite extension
            try:
                self._conn.enable_load_extension(True)
                self._conn.load_extension("mod_spatialite")
            except (sqlite3.OperationalError, RuntimeError, AttributeError) as exc:
                logger.info(
                    "SpatiaLite extension not available, falling back to plain SQLite "
                    "(spatial index disabled): %s", exc,
                )
        return self._conn

    def _init_db(self):
        conn = self._get_conn()
        cur = conn.cursor()
        try:
            # Check if SpatiaLite is available
            try:
                cur.execute("SELECT spatialite_version()")
                version = cur.fetchone()
                logger.debug("SpatiaLite version: %s", version[0] if version else "unknown")
            except sqlite3.OperationalError:
                logger.debug("SpatiaLite not loaded; spatial features unavailable for geocode cache")

            # Geocode results table
            cur.execute("""
                CREATE TABLE IF NOT EXISTS geocode_cache (
                    address_hash TEXT PRIMARY KEY,
                    address_raw TEXT NOT NULL,
                    latitude REAL NOT NULL,
                    longitude REAL NOT NULL,
                    point_wkt TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'nominatim',
                    raw_response TEXT,
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
                    country_codes TEXT,
                    server TEXT
                )
            """)
            # Cache files created before #1553 lack the scope columns.
            columns = {row[1] for row in cur.execute("PRAGMA table_info(geocode_cache)")}
            if "country_codes" not in columns:
                cur.execute("ALTER TABLE geocode_cache ADD COLUMN country_codes TEXT")
            if "server" not in columns:
                cur.execute("ALTER TABLE geocode_cache ADD COLUMN server TEXT")

            # Boundary lookup table
            cur.execute("""
                CREATE TABLE IF NOT EXISTS boundary_cache (
                    geoid TEXT NOT NULL,
                    vintage_year INTEGER NOT NULL,
                    point_wkt TEXT,
                    boundary_wkt TEXT,
                    source TEXT NOT NULL DEFAULT 'tiger',
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    PRIMARY KEY (geoid, vintage_year)
                )
            """)

            # Crosswalk mapping table
            cur.execute("""
                CREATE TABLE IF NOT EXISTS crosswalk_cache (
                    source_geoid TEXT NOT NULL,
                    target_geoid TEXT NOT NULL,
                    weight REAL NOT NULL DEFAULT 1.0,
                    source TEXT NOT NULL DEFAULT 'census',
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    PRIMARY KEY (source_geoid, target_geoid)
                )
            """)

            # Indexes
            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_geocode_source
                ON geocode_cache(source)
            """)
            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_geocode_lat_lon
                ON geocode_cache(latitude, longitude)
            """)
            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_boundary_vintage
                ON boundary_cache(vintage_year)
            """)

            conn.commit()
        finally:
            cur.close()

    # ------------------------------------------------------------------
    # Geocode cache operations
    # ------------------------------------------------------------------

    def put_geocode(
        self,
        address: str,
        latitude: float,
        longitude: float,
        source: str = "nominatim",
        raw_response: Optional[str] = None,
        *,
        country_codes=None,
        server_url: Optional[str] = None,
    ) -> str:
        """Store a WGS84 geocoding result. Returns the cache key.

        *country_codes* and *server_url* are the scope the result was
        fetched in (#1553). They are stored, and an entry is found again only
        with the same scope: after normalization (case, order and separators
        of the country codes; scheme and trailing slash of the server URL).
        With neither given, the key is the address hash, as before.
        """
        latitude, longitude = _validate_wgs84_coordinates(
            latitude, longitude, context=f"cache entry for {address!r}"
        )
        addr_hash = _geocode_cache_key(address, country_codes, server_url)
        point_wkt = f"POINT({longitude} {latitude})"
        now = datetime.now(timezone.utc).isoformat()

        conn = self._get_conn()
        conn.execute(
            """
            INSERT OR REPLACE INTO geocode_cache
                (address_hash, address_raw, latitude, longitude, point_wkt,
                 source, raw_response, created_at, updated_at,
                 country_codes, server)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (addr_hash, address, latitude, longitude, point_wkt,
             source, raw_response, now, now,
             _normalize_country_codes(country_codes), _normalize_server(server_url)),
        )
        conn.commit()
        return addr_hash

    def get_geocode(
        self,
        address: str,
        *,
        country_codes=None,
        server_url: Optional[str] = None,
    ) -> Optional[Dict]:
        """Look up a cached geocoding result by address string and scope.

        Finds only an entry stored with the same *country_codes* and
        *server_url* (see :meth:`put_geocode`); with neither given, it finds
        entries stored without a scope. The result includes the stored
        ``country_codes`` and ``server``.
        """
        addr_hash = _geocode_cache_key(address, country_codes, server_url)
        conn = self._get_conn()
        row = conn.execute(
            """
            SELECT address_raw, latitude, longitude, point_wkt, source,
                   raw_response, created_at, updated_at, country_codes, server
            FROM geocode_cache WHERE address_hash = ?
            """,
            (addr_hash,),
        ).fetchone()

        if row is None:
            return None

        return {
            "address": row[0],
            "latitude": row[1],
            "longitude": row[2],
            "point_wkt": row[3],
            "source": row[4],
            "raw_response": row[5],
            "created_at": row[6],
            "updated_at": row[7],
            "country_codes": row[8],
            "server": row[9],
        }

    def get_geocode_or_fetch(
        self,
        address: str,
        country_codes: Optional[str] = None,
        server_url: Optional[str] = None,
    ) -> Optional[Dict]:
        """Look up cache, falling back to Nominatim if not cached.

        The cache is read and written in the scope of *country_codes* and
        *server_url* (#1553), so the same address asked for with different
        country codes or a different server is fetched and stored
        separately. With neither given, it uses entries stored without a
        scope, as before.

        Returns ``None`` when the cache misses AND Nominatim has no match
        for the address. Raises :class:`GeocodingError` when Nominatim
        fails (network/service/parse) — callers that want fail-open
        behavior must catch it explicitly. Raises :class:`ValueError`
        for an empty/None ``address``.
        """
        scope = {"country_codes": country_codes, "server_url": server_url}
        cached = self.get_geocode(address, **scope)
        if cached is not None:
            return cached

        result_json = use_nominatim_geocoder(
            address, country_codes=country_codes, server_url=server_url,
        )
        if result_json is None:
            return None

        try:
            data = json.loads(result_json)
        except json.JSONDecodeError as e:
            raise GeocodingError(
                f"Could not parse Nominatim response for {address!r}"
            ) from e
        if not isinstance(data, dict):
            raise GeocodingError(
                f"Nominatim response for {address!r} must be an object"
            )
        lat = data.get("nominatim_lat")
        lon = data.get("nominatim_lng")
        if lat is None or lon is None:
            raise GeocodingError(
                f"Nominatim response for {address!r} missing lat/lng fields"
            )
        lat, lon = _validate_provider_coordinates(
            lat, lon, context=f"Nominatim response for {address!r}"
        )

        self.put_geocode(
            address, lat, lon,
            source="nominatim", raw_response=result_json, **scope,
        )
        return self.get_geocode(address, **scope)

    def get_geocodes_in_bbox(
        self,
        lat_min: float,
        lat_max: float,
        lon_min: float,
        lon_max: float,
    ) -> List[Dict]:
        """Return all cached geocodes within a bounding box."""
        conn = self._get_conn()
        rows = conn.execute(
            """
            SELECT address_raw, latitude, longitude, point_wkt, source,
                   created_at
            FROM geocode_cache
            WHERE latitude BETWEEN ? AND ?
              AND longitude BETWEEN ? AND ?
            """,
            (lat_min, lat_max, lon_min, lon_max),
        ).fetchall()

        return [
            {
                "address": r[0],
                "latitude": r[1],
                "longitude": r[2],
                "point_wkt": r[3],
                "source": r[4],
                "created_at": r[5],
            }
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Boundary cache operations
    # ------------------------------------------------------------------

    def put_boundary(
        self,
        geoid: str,
        vintage_year: int,
        point_wkt: Optional[str] = None,
        boundary_wkt: Optional[str] = None,
        source: str = "tiger",
    ):
        """Cache a boundary lookup result."""
        conn = self._get_conn()
        conn.execute(
            """
            INSERT OR REPLACE INTO boundary_cache
                (geoid, vintage_year, point_wkt, boundary_wkt, source, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (geoid, vintage_year, point_wkt, boundary_wkt, source,
             datetime.now(timezone.utc).isoformat()),
        )
        conn.commit()

    def get_boundary(
        self, geoid: str, vintage_year: int,
    ) -> Optional[Dict]:
        """Look up a cached boundary by GEOID and vintage year."""
        conn = self._get_conn()
        row = conn.execute(
            """
            SELECT geoid, vintage_year, point_wkt, boundary_wkt, source, created_at
            FROM boundary_cache WHERE geoid = ? AND vintage_year = ?
            """,
            (geoid, vintage_year),
        ).fetchone()

        if row is None:
            return None

        return {
            "geoid": row[0],
            "vintage_year": row[1],
            "point_wkt": row[2],
            "boundary_wkt": row[3],
            "source": row[4],
            "created_at": row[5],
        }

    # ------------------------------------------------------------------
    # Crosswalk cache operations
    # ------------------------------------------------------------------

    def put_crosswalk(
        self,
        source_geoid: str,
        target_geoid: str,
        weight: float = 1.0,
        source: str = "census",
    ):
        """Cache a crosswalk mapping."""
        conn = self._get_conn()
        conn.execute(
            """
            INSERT OR REPLACE INTO crosswalk_cache
                (source_geoid, target_geoid, weight, source, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (source_geoid, target_geoid, weight, source,
             datetime.now(timezone.utc).isoformat()),
        )
        conn.commit()

    def get_crosswalk(
        self, source_geoid: str,
    ) -> List[Dict]:
        """Get all crosswalk targets for a source GEOID."""
        conn = self._get_conn()
        rows = conn.execute(
            """
            SELECT source_geoid, target_geoid, weight, source
            FROM crosswalk_cache WHERE source_geoid = ?
            """,
            (source_geoid,),
        ).fetchall()

        return [
            {
                "source_geoid": r[0],
                "target_geoid": r[1],
                "weight": r[2],
                "source": r[3],
            }
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Utility
    # ------------------------------------------------------------------

    def stats(self) -> Dict[str, int]:
        """Return row counts for all cache tables."""
        conn = self._get_conn()
        return {
            "geocodes": conn.execute("SELECT COUNT(*) FROM geocode_cache").fetchone()[0],
            "boundaries": conn.execute("SELECT COUNT(*) FROM boundary_cache").fetchone()[0],
            "crosswalks": conn.execute("SELECT COUNT(*) FROM crosswalk_cache").fetchone()[0],
        }

    _KNOWN_TABLES = frozenset({"geocode_cache", "boundary_cache", "crosswalk_cache"})

    def clear(self, table: Optional[str] = None):
        """Clear cache tables. If table is None, clear all."""
        conn = self._get_conn()
        tables = [table] if table else list(self._KNOWN_TABLES)
        for t in tables:
            if t not in self._KNOWN_TABLES:
                raise ValueError(f"Unknown cache table: {t!r}")
            conn.execute(f"DELETE FROM {t}")  # noqa: S608 — validated against allowlist above
        conn.commit()

    def close(self):
        """Close the database connection."""
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
