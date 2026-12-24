"""Dependency-free Census API exception hierarchy (#2295).

These exceptions are a plain ``Exception`` family a caller catches around
Census API access. They lived in ``census_api_client``, which imports pandas at
module top, so they could not be named on a minimal install. Defined here
(stdlib-only) and re-exported from ``census_api_client`` unchanged; the geo
package exposes them at their dep-free home.
"""

from __future__ import annotations

__all__ = [
    "CensusAPIError",
    "CensusAPIKeyError",
    "CensusGeographyError",
    "CensusRateLimitError",
    "CensusServerError",
    "CensusVariableError",
]


class CensusAPIError(Exception):
    """Base exception for Census API errors."""
    pass


class CensusServerError(CensusAPIError):
    """Census service unavailable: HTTP 5xx, connection/DNS failure, or timeout."""


class CensusAPIKeyError(CensusAPIError):
    """Error related to API key authentication."""
    pass


class CensusRateLimitError(CensusAPIError):
    """Rate limit exceeded error."""
    pass


class CensusVariableError(CensusAPIError):
    """Invalid or unavailable variable error."""
    pass


class CensusGeographyError(CensusAPIError):
    """Invalid geography specification error."""
    pass
