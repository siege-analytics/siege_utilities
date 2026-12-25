"""Texas A&M Geoservices batch geocoder backend.

Wraps the TAMU geocoding API behind the :class:`BatchGeocoder` ABC.
TAMU returns Census geography (state, county, tract, block GEOIDs)
directly in its response, so no spatial join is needed.

Requires an API key — get one at https://geoservices.tamu.edu/.
"""

from __future__ import annotations

import json
import logging
import os
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import replace
from typing import Optional, Union

from siege_utilities.core._http import redact_url_secrets

from .batch_geocoder import (
    AddressInput,
    BatchGeocoder,
    BatchGeocodingResult,
    GeocodingResult,
    MatchQuality,
    normalize_addresses,
)

log = logging.getLogger(__name__)

__all__ = [
    'DEFAULT_RATE_LIMIT',
    'ENV_API_KEY',
    'TAMU_BASE_URL',
    'TAMUBatchGeocoder',
]

TAMU_BASE_URL = "https://geoservices.tamu.edu/Services/Geocode/WebService/GeocoderWebServiceHttpNonParsed_V04_01.aspx"
DEFAULT_RATE_LIMIT = 0.25
ENV_API_KEY = "TAMU_API_KEY"

_MATCH_QUALITY_MAP = {
    "exact": MatchQuality.EXACT.value,
    "nearexact": MatchQuality.EXACT.value,
    "interpolated": MatchQuality.INTERPOLATED.value,
    "approximate": MatchQuality.APPROXIMATE.value,
}

_GEOID_LENGTHS = {"tract": 11, "block": 15}


def _classify_tamu_error(exc: BaseException) -> str:
    """Return a reason prefix that tells apart the common TAMU failure modes.

    An invalid API key (HTTP 401), rate limiting (HTTP 429) and a network
    timeout otherwise all surface as the same generic "request failed", so a
    caller cannot tell a bad key from throttling or a flaky network (#2039).
    """
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code == 401:
            return "TAMU authentication failed (HTTP 401); check the API key"
        if exc.code == 429:
            return "TAMU rate limited (HTTP 429); slow the request rate or retry later"
        return f"TAMU HTTP error {exc.code}"
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return "TAMU request timed out"
    if isinstance(exc, urllib.error.URLError) and isinstance(
        getattr(exc, "reason", None), (socket.timeout, TimeoutError)
    ):
        return "TAMU request timed out"
    return "TAMU request failed"


def _checked_geoid(
    geoid: str, kind: str, input_id: str, errors: Optional[list[str]],
) -> str:
    """Return *geoid* if it is the right number of ASCII digits, else ``""``.

    A rejected GEOID is reported in *errors* by input_id, so a malformed
    census field never reaches callers as a GEOID.
    """
    length = _GEOID_LENGTHS[kind]
    if len(geoid) == length and geoid.isascii() and geoid.isdigit():
        return geoid
    error = f"TAMU {kind} GEOID for {input_id} is not {length} digits; left empty"
    log.warning("%s", error)
    if errors is not None:
        errors.append(error)
    return ""


class TAMUBatchGeocoder(BatchGeocoder):
    """Texas A&M Geoservices geocoding backend.

    Geocodes addresses one at a time via TAMU's HTTP API.
    Returns Census geography (block-level GEOIDs) directly.

    Args:
        api_key: TAMU API key. Falls back to TAMU_API_KEY env var.
        rate_limit: Seconds between requests. Default 0.25.
        census_year: Census year for geography lookup. Default "2020".
        max_retries: Max retries per address on transient failure.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        rate_limit: float = DEFAULT_RATE_LIMIT,
        census_year: str = "2020",
        max_retries: int = 2,
    ):
        self._api_key = api_key or os.environ.get(ENV_API_KEY, "")
        self._rate_limit = rate_limit
        self._census_year = census_year
        self._max_retries = max_retries

    @property
    def backend_name(self) -> str:
        return "tamu"

    def is_available(self) -> bool:
        return bool(self._api_key)

    def geocode(
        self,
        addresses: Union[list[dict], list[str], list[AddressInput]],
    ) -> BatchGeocodingResult:
        """Geocode addresses via the TAMU Geoservices API.

        Args:
            addresses: Addresses in any supported format.
        """
        normalized = normalize_addresses(addresses)
        if not normalized:
            return BatchGeocodingResult(backend=self.backend_name)

        if not self._api_key:
            result = BatchGeocodingResult(backend=self.backend_name)
            result.errors.append("TAMU API key not configured")
            return result

        result = BatchGeocodingResult(backend=self.backend_name)
        last_request_time = 0.0

        for addr in normalized:
            elapsed = time.monotonic() - last_request_time
            if elapsed < self._rate_limit:
                time.sleep(self._rate_limit - elapsed)

            gr = self._geocode_single(addr, result.errors)
            result.results.append(gr)
            last_request_time = time.monotonic()

        log.info(
            "TAMU batch: %d/%d matched (%.1f%%)",
            result.matched_count,
            result.total,
            result.match_rate * 100,
        )
        return result

    def _geocode_single(
        self, addr: AddressInput, errors: Optional[list[str]] = None,
    ) -> GeocodingResult:
        """Geocode a single address via TAMU.

        A request or response failure that persists after retries gives an
        ``error`` result, so callers and the composite geocoder can tell an
        outage from an address TAMU does not know (``no_match``).

        Tract and block GEOIDs are returned only when they are 11 and 15
        digits. A malformed one is left empty (a block also when its tract is
        malformed), with a message naming the input_id appended to *errors*;
        the point, match quality and the state and county GEOIDs are kept.
        """
        query = ""
        try:
            query = addr.one_line
            resp = self._tamu_request(addr) if query else None
            if resp is not None:
                tract_geoid = resp.tract_geoid and _checked_geoid(
                    resp.tract_geoid, "tract", addr.input_id, errors,
                )
                block_geoid = ""
                if resp.block_geoid and tract_geoid:
                    block_geoid = _checked_geoid(
                        resp.block_geoid, "block", addr.input_id, errors,
                    )
                return replace(resp, tract_geoid=tract_geoid, block_geoid=block_geoid)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
            # Confine the documented per-row failure modes to one row (#2039):
            # RuntimeError is _tamu_request's exhausted-retries signal (already
            # redacted of any URL-bearing secret, #2039); OSError/ValueError/
            # KeyError cover request/parse failures from an alternate request
            # path; and a TypeError from constructing the query of a malformed
            # address (one_line). A pure programming error (NameError/
            # AttributeError) is NOT a subclass of these, so it is NOT caught:
            # it propagates instead of silently degrading to an "error" result
            # (#1107).
            # Exception text may contain the address or request URL.
            error = f"TAMU geocode failed for {addr.input_id}: {type(exc).__name__}"
            log.warning("%s", error)
            if errors is not None:
                errors.append(error)
            return GeocodingResult(
                input_address=query,
                input_id=addr.input_id,
                match_quality=MatchQuality.ERROR.value,
                backend=self.backend_name,
            )

        return GeocodingResult(
            input_address=query,
            input_id=addr.input_id,
            match_quality=MatchQuality.NO_MATCH.value,
            backend=self.backend_name,
        )

    def _tamu_request(self, addr: AddressInput) -> Optional[GeocodingResult]:
        """Make a single TAMU geocoding request.

        Returns a GeocodingResult or None if no match.
        Raises RuntimeError with safe diagnostics when retries are exhausted.
        """
        params = {
            "streetAddress": addr.street,
            "city": addr.city,
            "state": addr.state,
            "zip": addr.zipcode,
            "apiKey": self._api_key,
            "format": "json",
            "census": "true",
            "censusYear": self._census_year,
            "version": "4.01",
        }
        # The v4.01 HTTP endpoint documents query authentication, not POST bodies:
        # https://geoservices.tamu.edu/Services/Geocode/WebService/v04_01/Simple/HTTP/
        url = f"{TAMU_BASE_URL}?{urllib.parse.urlencode(params)}"

        req = urllib.request.Request(url, headers={
            "User-Agent": "siege_utilities geocoder",
        })

        for attempt in range(self._max_retries + 1):
            try:
                with urllib.request.urlopen(req, timeout=15) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    return self._parse_response(data, addr)
            except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
                # Narrowed off bare ``except Exception`` so a pure programming
                # error (NameError) propagates instead of being retried then
                # swallowed into an "error" result (#1107). AttributeError/
                # TypeError/KeyError/IndexError are RETAINED on purpose:
                # _parse_response walks an untrusted nested JSON body with
                # dict.get()/[0], so a malformed TAMU response surfaces as one of
                # these and must stay a confined per-row failure, not crash the
                # batch. OSError keeps #2039 URL-redaction over urllib's
                # URL-bearing HTTPError/URLError.
                # Preserve the failure message without retaining URL-bearing
                # urllib errors, including HTTPError.url and URLError.reason.
                # The reason prefix distinguishes an invalid key (HTTP 401)
                # from rate limiting (HTTP 429) and a network timeout, which
                # otherwise all read as the same "request failed" (#2039).
                error = RuntimeError(
                    redact_url_secrets(f"{_classify_tamu_error(exc)}: {exc}")
                )
                if attempt == self._max_retries:
                    break
                time.sleep(self._rate_limit)
        else:
            return None

        raise error from None

    def _parse_response(
        self, data: dict, addr: AddressInput
    ) -> Optional[GeocodingResult]:
        """Parse TAMU JSON response into a GeocodingResult."""
        output_geocodes = data.get("OutputGeocodes", [])
        if not output_geocodes:
            return None

        geocode = output_geocodes[0]
        geocode_attrs = geocode.get("OutputGeocode", {})
        matched_address = geocode_attrs.get("MatchedAddress", "")
        lat_str = geocode_attrs.get("Latitude", "")
        lon_str = geocode_attrs.get("Longitude", "")

        match_type = geocode_attrs.get("MatchType", "").lower()
        quality = _MATCH_QUALITY_MAP.get(match_type, MatchQuality.APPROXIMATE.value)

        if not lat_str or not lon_str:
            return None

        try:
            lat = float(lat_str)
            lon = float(lon_str)
        except (ValueError, TypeError):
            return None

        if lat == 0.0 and lon == 0.0:
            return None

        state_geoid = ""
        county_geoid = ""
        tract_geoid = ""
        block_geoid = ""

        census_values = geocode.get("CensusValues", [])
        if census_values:
            cv = census_values[0].get("CensusValue1", {})
            state_fips = cv.get("CensusStateFips", "")
            county_fips = cv.get("CensusCountyFips", "")
            tract = cv.get("CensusTract", "")
            block = cv.get("CensusBlock", "")

            if state_fips:
                state_geoid = state_fips
            if state_fips and county_fips:
                county_geoid = f"{state_fips}{county_fips}"
            if state_fips and county_fips and tract:
                tract_geoid = f"{state_fips}{county_fips}{tract}"
            if state_fips and county_fips and tract and block:
                block_geoid = f"{state_fips}{county_fips}{tract}{block}"

        return GeocodingResult(
            input_address=addr.one_line,
            input_id=addr.input_id,
            matched_address=matched_address,
            lat=lat,
            lon=lon,
            match_quality=quality,
            state_geoid=state_geoid,
            county_geoid=county_geoid,
            tract_geoid=tract_geoid,
            block_geoid=block_geoid,
            backend=self.backend_name,
        )
