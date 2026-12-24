"""Dependency-free dual-source Census contract types (#2295).

``Provenance`` (retrieval history), ``CensusSourceProtocol`` (the source
Protocol) and ``AlternationPolicy`` (pure fallback configuration) are the lightweight
contract objects of the dual-source Census client. They lived in
``dual_source``, which imports pandas and numpy at module top (the concrete
sources and the client need them), so they could not be named on a minimal
install. Defined here (stdlib + the dependency-free Census error leaf) and
re-exported from ``dual_source`` unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from requests.exceptions import Timeout

from siege_utilities.geo._census_api_errors import (
    CensusRateLimitError,
    CensusServerError,
)

if TYPE_CHECKING:  # pragma: no cover - annotations only (PEP 563 strings at runtime)
    import pandas as pd

__all__ = [
    "AlternationPolicy",
    "CensusDataSource",  # deprecated alias of CensusSourceProtocol (#1423)
    "CensusSourceProtocol",
    "Provenance",
]


@dataclass(frozen=True)
class Provenance:
    """Origin and retrieval history for one returned frame.

    ``source`` is ``"api"`` or ``"bulk"``. ``location`` lists every origin URL,
    even when a cache supplies the data; API URLs are built without the key
    and carry ``&key=[REDACTED]`` when one was sent. ``cache_hit`` is True if
    any input was cached; ``cache_paths`` identifies those inputs (filesystem
    paths or Django cache keys). ``url_or_path`` retains the first served
    URL/path for callers using the 6.0.0 field.
    ``attempts`` counts source-level
    fetch calls for this request, including failed calls across both sources;
    transport retries and cache access inside a source are not counted.
    ``degraded`` indicates that the secondary source served the request.
    """

    source: str
    url_or_path: str | None
    attempts: int
    degraded: bool
    location: tuple[str, ...] = ()
    cache_hit: bool = False
    cache_paths: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.location and self.url_or_path is not None:
            object.__setattr__(self, "location", (self.url_or_path,))


class CensusSourceProtocol(Protocol):
    """A tabular source accepting CensusAPI.fetch_data keyword arguments."""

    name: str

    def fetch(self, **request: Any) -> tuple[pd.DataFrame, Provenance]:
        """Return a frame and its provenance, or raise a retrieval error."""
        ...


# Deprecated alias (#1423). The dual-source Census source Protocol was named
# ``CensusDataSource``, which collides with the unrelated TIGER boundary
# downloader ``siege_utilities.geo.spatial_data.CensusDataSource``. Use
# ``CensusSourceProtocol``. Kept for one minor release so existing imports and
# type annotations keep resolving; remove in the following minor.
CensusDataSource = CensusSourceProtocol


@dataclass(frozen=True)
class AlternationPolicy:
    """Pure configuration for a bounded primary-then-secondary attempt order.

    ``max_api_attempts`` is a positive source-call budget for primaries other
    than ``ApiSource``. ``ApiSource`` is called once because ``CensusAPI``
    owns its transport retries and delays. Only ``fallback_on`` errors
    consume the source-call budget; other errors propagate immediately.
    An empty tuple disables source retries and fallback, but does not
    change retries inside ``CensusAPI``.
    ``alternate_under_sustained_pressure`` defaults to False and is reserved
    for a future cross-request scheduling policy. This framework does not
    track pressure across requests; each fetch starts with the primary.
    """

    max_api_attempts: int = 3
    fallback_on: tuple[type[Exception], ...] = (CensusRateLimitError, Timeout, CensusServerError)
    alternate_under_sustained_pressure: bool = False

    def __post_init__(self) -> None:
        if (
            isinstance(self.max_api_attempts, bool)
            or not isinstance(self.max_api_attempts, int)
            or self.max_api_attempts < 1
        ):
            raise ValueError("max_api_attempts must be a positive integer")
