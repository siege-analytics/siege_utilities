"""
Boundary provider abstraction for geographic boundary data.

Provides a pluggable architecture for fetching administrative boundary geometries
from different sources:

- **CensusTIGERProvider**: US boundaries via Census TIGER/Line shapefiles
- **GADMProvider**: International boundaries via the Database of Global Administrative Areas
- **resolve_boundary_provider()**: Factory that selects the appropriate provider by country

Usage::

    from siege_utilities.geo.providers.boundary_providers import resolve_boundary_provider

    provider = resolve_boundary_provider('US')
    gdf = provider.get_boundary('county', state_fips='06')

    intl_provider = resolve_boundary_provider('DE')
    gdf = intl_provider.get_boundary('admin1', country_code='DEU')
"""

from __future__ import annotations

import logging
import re
from abc import ABC, abstractmethod
from typing import Any, Optional

logger = logging.getLogger(__name__)

__all__ = [
    'BoundaryFetchError',
    'BoundaryProvider',
    'CensusTIGERProvider',
    'GADMProvider',
    'RDHProvider',
    'resolve_boundary_provider',
]


# 9.0 (#2594): join the SiegeError hierarchy so `except SiegeError` catches geo failures.
from siege_utilities.exceptions import SiegeGeoError  # noqa: E402
from siege_utilities.geo.boundary_result import BoundaryInputError  # noqa: E402


class BoundaryFetchError(SiegeGeoError, RuntimeError):
    """Raised when a boundary provider cannot satisfy a request after retries."""


class BoundaryProvider(ABC):
    """Abstract base class for geographic boundary data providers."""

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Human-readable name for this provider."""

    @abstractmethod
    def get_boundary(self, level: str, identifier: Optional[str] = None, **kwargs: Any) -> Any:
        """
        Fetch boundary geometry for a given geographic level.

        Args:
            level: Geographic level (e.g. 'county', 'tract', 'admin1').
            identifier: Optional identifier to narrow the query (e.g. state FIPS).
            **kwargs: Provider-specific options. Recognized cross-provider kwargs:
                engine: Optional DataFrameEngine instance. When provided,
                    the result is converted to the engine's native format
                    via ``engine.from_geodataframe()``. Default (None)
                    returns a GeoDataFrame.

        Returns:
            GeoDataFrame when engine is None; engine-native DataFrame otherwise.
        """

    @abstractmethod
    def list_levels(self) -> list[str]:
        """Return the geographic levels this provider supports."""

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if this provider's dependencies are installed and reachable."""

    def _maybe_convert(self, gdf: Any, engine: Any = None) -> Any:
        """Convert GeoDataFrame to engine-native format if engine is provided."""
        if engine is None:
            return gdf
        logger.info(
            "%s: converting result to %s engine format",
            self.provider_name, getattr(engine, 'name', type(engine).__name__),
        )
        return engine.from_geodataframe(gdf)


class CensusTIGERProvider(BoundaryProvider):
    """
    US Census TIGER/Line boundary provider.

    Wraps :class:`siege_utilities.geo.spatial_data.CensusDataSource` and
    :data:`siege_utilities.config.census_constants.CANONICAL_GEOGRAPHIC_LEVELS`.
    """

    @property
    def provider_name(self) -> str:
        return 'Census TIGER/Line'

    def get_boundary(self, level: str, identifier: Optional[str] = None, **kwargs: Any):
        """
        Fetch US Census TIGER boundaries.

        Args:
            level: A canonical geographic level (e.g. 'county', 'tract', 'cd').
            identifier: State FIPS code when the level requires it.
            **kwargs: Forwarded to ``CensusDataSource.fetch_geographic_boundaries``
                      (e.g. ``year``, ``congress_number``).
                      ``engine``: Optional DataFrameEngine for result conversion.

        Returns:
            GeoDataFrame (default) or engine-native DataFrame when engine is provided.

        Raises:
            BoundaryFetchError: When the boundary retrieval fails.
        """
        from ..spatial_data import CensusDataSource

        engine = kwargs.pop('engine', None)
        kwargs.pop('geographic_level', None)
        call_kwargs: dict[str, Any] = {
            'geographic_level': level,
            **kwargs,
        }
        if identifier is not None:
            call_kwargs['state_fips'] = identifier

        ds = CensusDataSource()
        result = ds.fetch_geographic_boundaries(**call_kwargs)
        if not result.success:
            raise BoundaryFetchError(
                f"CensusTIGERProvider: boundary retrieval failed "
                f"[{result.error_stage}] {result.message}"
            )
        return self._maybe_convert(result.geodataframe, engine)

    def list_levels(self) -> list[str]:
        """Return canonical Census geographic level names."""
        from siege_utilities.config.census_constants import CANONICAL_GEOGRAPHIC_LEVELS
        return sorted(CANONICAL_GEOGRAPHIC_LEVELS.keys())

    def is_available(self) -> bool:
        """Census TIGER provider is always available (pure-HTTP downloads)."""
        return True

    # ------------------------------------------------------------------
    # Vintage discovery (SU#540)
    # ------------------------------------------------------------------

    _TIGER_LISTING_URL = 'https://www2.census.gov/geo/tiger/'

    def list_available_vintages(self, timeout: int = 30) -> list[int]:
        """Fetch the Census TIGER listing and parse out published TIGER{YYYY} years.

        Returns a sorted list of int years.

        Raises:
            requests.RequestException: On network failure.
        """
        import re
        import requests

        try:
            resp = requests.get(self._TIGER_LISTING_URL, timeout=timeout)
            resp.raise_for_status()
        except requests.RequestException as exc:
            logger.warning('TIGER listing fetch failed: %s', exc)
            raise

        years = {int(m) for m in re.findall(r'TIGER(\d{4})/', resp.text)}
        return sorted(years)

    def latest_vintage(self, timeout: int = 30) -> Optional[int]:
        """Return the newest published TIGER vintage year, or None on failure."""
        import requests

        try:
            vintages = self.list_available_vintages(timeout=timeout)
        except requests.RequestException as exc:
            logger.warning("Failed to fetch latest TIGER vintage: %s", exc)
            return None
        return max(vintages) if vintages else None


# ---------------------------------------------------------------------------
# GADM (Database of Global Administrative Areas)
# ---------------------------------------------------------------------------

# GADM download URL template.  Level 0 = country, 1 = admin1, etc.
# GADM 4.1 ships the directory as ``gadm4.1`` but the FILENAME prefix as
# ``gadm41`` (version digits only), and levels >= 1 as ``.json.zip`` (#1600).
_GADM_VERSION = '4.1'
_GADM_BASE_URL = (
    'https://geodata.ucdavis.edu/gadm/gadm{version}/json/'
    'gadm{prefix}_{country}_{level}.json'
)

_GADM_LEVELS = ['country', 'admin1', 'admin2', 'admin3']
# Bounded per-request timeout (seconds) for the GADM download; GDAL /vsicurl
# itself has no overall timeout, so a stalled server would hang indefinitely
# (#1572). Applied to the connect/read of the bounded download, not a total cap.
_GADM_DOWNLOAD_TIMEOUT = 60
_VSIZIP_VSICURL_PREFIX = '/vsizip//vsicurl/'
_GADM_LEVEL_MAP = {
    'country': 0,
    'admin1': 1,
    'admin2': 2,
    'admin3': 3,
}


class GADMProvider(BoundaryProvider):
    """
    GADM (Global Administrative Areas) boundary provider.

    Downloads GeoJSON boundary files from the GADM project for non-US countries.
    Requires *geopandas* at runtime.
    """

    def __init__(self, version: str = _GADM_VERSION) -> None:
        self._version = version

    @property
    def provider_name(self) -> str:
        return 'GADM'

    def get_boundary(self, level: str, identifier: Optional[str] = None, **kwargs: Any):
        """
        Fetch GADM boundaries for a country.

        Args:
            level: One of 'country', 'admin1', 'admin2', 'admin3'.
            identifier: ISO-3 country code (e.g. 'DEU', 'FRA').
                        Can also be passed as ``country_code`` kwarg.
            **kwargs: ``country_code`` accepted as an alias for *identifier*.
                      ``engine``: Optional DataFrameEngine for result conversion.

        Returns:
            GeoDataFrame (default) or engine-native DataFrame when engine is provided.

        Raises:
            ValueError: If *level* is unknown or *country_code* is missing.
            ImportError: If geopandas is not installed.
        """
        engine = kwargs.pop('engine', None)
        country_code = kwargs.pop('country_code', None) or identifier
        if country_code is None:
            raise BoundaryInputError('GADMProvider.get_boundary() requires a country_code or identifier.')

        numeric_level = _GADM_LEVEL_MAP.get(level)
        if numeric_level is None:
            raise BoundaryInputError(
                f"Unknown GADM level {level!r}. Choose from {_GADM_LEVELS}."
            )

        url = self._gadm_url(country_code, numeric_level)

        try:
            import geopandas as gpd
        except ImportError as e:
            raise ImportError(
                'GADMProvider requires geopandas. Install with: pip install siege_utilities[geo]'
            ) from e

        logger.info('Downloading GADM boundaries: %s', url)
        try:
            gdf = self._read_remote_boundary(url, gpd)
        except BoundaryFetchError:
            raise
        except Exception as e:
            # A 404 (wrong country/level) or any GDAL/network read error must
            # surface as the provider's typed error, not a raw DataSourceError
            # (#1600). Re-raised, so nothing is swallowed.
            raise BoundaryFetchError(
                f"GADMProvider: failed to fetch {level!r} for {country_code!r} "
                f"from {url}: {e}"
            ) from e
        return self._maybe_convert(gdf, engine)

    def _read_remote_boundary(self, url: str, gpd):
        """Download the GADM file through a bounded request, then read it locally.

        GDAL's ``/vsicurl`` has no overall timeout (#1572), so reading the
        remote URL directly can hang on a stalled server. Fetch the bytes with
        a bounded timeout to a temp file first, then read that file — keeping
        GDAL's ``/vsizip`` VFS for the zipped admin levels (``level >= 1``).
        """
        import os
        import tempfile
        from siege_utilities.files.remote import download_file

        zipped = url.startswith(_VSIZIP_VSICURL_PREFIX)
        remote = url[len(_VSIZIP_VSICURL_PREFIX):] if zipped else url
        suffix = '.zip' if zipped else '.json'
        with tempfile.TemporaryDirectory() as tmp:
            local = os.path.join(tmp, f'gadm{suffix}')
            try:
                download_file(remote, local, timeout=_GADM_DOWNLOAD_TIMEOUT)
            except Exception as e:
                raise BoundaryFetchError(
                    f"GADMProvider: failed to download {remote!r}: {e}"
                ) from e
            read_target = f'/vsizip/{local}' if zipped else local
            return gpd.read_file(read_target)

    def _gadm_url(self, country_code: str, numeric_level: int) -> str:
        """Build the GADM 4.1 download URL for an ISO-3 country and level.

        The directory keeps the dotted version (``gadm4.1``) while the filename
        uses the digits only (``gadm41``); levels >= 1 ship zipped and are read
        through the GDAL zip VFS. The ISO-3 code is validated and upper-cased so
        ``'deu'`` resolves to the published ``DEU`` file (#1600).
        """
        iso3 = str(country_code).strip().upper()
        if not re.fullmatch(r'[A-Z]{3}', iso3):
            raise BoundaryInputError(
                f"GADMProvider requires an ISO-3 country code (three letters); "
                f"got {country_code!r}."
            )
        url = _GADM_BASE_URL.format(
            version=self._version,
            prefix=self._version.replace('.', ''),
            country=iso3,
            level=numeric_level,
        )
        if numeric_level >= 1:
            # GADM ships admin levels zipped; GDAL reads a remote zip via the
            # nested /vsizip//vsicurl/ virtual filesystem.
            return f"/vsizip//vsicurl/{url}.zip"
        return url

    def list_levels(self) -> list[str]:
        """Return GADM administrative levels."""
        return list(_GADM_LEVELS)

    def is_available(self) -> bool:
        """Return True if geopandas is importable."""
        try:
            import geopandas as gpd  # noqa: F401
            return True
        except ImportError:
            return False


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

# ISO-2 codes that should use Census TIGER (US + territories).
_US_CODES = frozenset({
    'US', 'USA',
    'PR', 'PRI',  # Puerto Rico
    'GU', 'GUM',  # Guam
    'VI', 'VIR',  # US Virgin Islands
    'AS', 'ASM',  # American Samoa
    'MP', 'MNP',  # Northern Mariana Islands
})


def resolve_boundary_provider(country: str = 'US', **kwargs: Any) -> BoundaryProvider:
    """
    Return an appropriate :class:`BoundaryProvider` for the given country.

    Args:
        country: ISO-2 or ISO-3 country code (default ``'US'``).
        **kwargs: Forwarded to :class:`GADMProvider` constructor for non-US
            countries. Ignored for US (CensusTIGERProvider takes no options).

    Returns:
        CensusTIGERProvider for US / US territories, GADMProvider otherwise.
    """
    if country.upper() in _US_CODES:
        return CensusTIGERProvider()
    return GADMProvider(**kwargs)


# ---------------------------------------------------------------------------
# RDH (Redistricting Data Hub) provider
# ---------------------------------------------------------------------------


class RDHProvider(BoundaryProvider):
    """
    Redistricting Data Hub boundary provider.

    Wraps :class:`siege_utilities.geo.providers.redistricting_data_hub.RDHClient` to
    expose precinct / VTD boundaries — and enacted legislative plans — through
    the standard :class:`BoundaryProvider` interface.

    RDH requires a "designated API user" account.  Contact
    info@redistrictingdatahub.org to request access.  Pass credentials either
    via constructor arguments or environment variables
    ``RDH_USERNAME`` / ``RDH_PASSWORD``.

    Supported levels
    ----------------
    * ``'precinct'`` — precinct/VTD boundaries with election results
    * ``'congress'`` — enacted congressional district plans
    * ``'state_senate'`` — enacted upper-chamber plans
    * ``'state_house'`` — enacted lower-chamber plans

    Usage::

        import os
        from siege_utilities.geo.providers.boundary_providers import RDHProvider

        # Prefer env vars (RDH_USERNAME / RDH_PASSWORD); never hardcode
        provider = RDHProvider(
            username=os.environ["RDH_USERNAME"],
            password=os.environ["RDH_PASSWORD"],
        )
        gdf = provider.get_boundary('precinct', identifier='TX')
    """

    _LEVELS = ('precinct', 'congress', 'state_senate', 'state_house')

    # RDH "level" maps onto the PlanRegistry "district_type" vocabulary.
    # The PlanRegistry uses lowercase Census-aligned types ('cd', 'sldu',
    # 'sldl'); 'precinct' has no plan-level analog, so it isn't mapped.
    _LEVEL_TO_DISTRICT_TYPE = {
        'congress': 'cd',
        'state_senate': 'sldu',
        'state_house': 'sldl',
    }

    def __init__(
        self,
        username: Optional[str] = None,
        password: Optional[str] = None,
        cache_dir: Optional[str] = None,
    ) -> None:
        import os
        # Explicit None check so an intentional "" disables env fallback
        # and doesn't silently pick up ambient RDH_USERNAME / RDH_PASSWORD.
        self._username = username if username is not None else os.environ.get('RDH_USERNAME', '')
        self._password = password if password is not None else os.environ.get('RDH_PASSWORD', '')
        self._cache_dir = cache_dir
        self._client = None  # lazy-initialised

    def _get_client(self):
        """Return a cached :class:`RDHClient` instance."""
        if self._client is None:
            from siege_utilities.geo.providers.redistricting_data_hub import RDHClient
            self._client = RDHClient(
                username=self._username,
                password=self._password,
                **({"cache_dir": self._cache_dir} if self._cache_dir else {}),
            )
        return self._client

    @property
    def provider_name(self) -> str:
        return 'Redistricting Data Hub'

    def get_boundary(self, level: str, identifier: Optional[str] = None, **kwargs: Any):
        """
        Fetch RDH boundary data for a state.

        Args:
            level: One of ``'precinct'``, ``'congress'``, ``'state_senate'``,
                   ``'state_house'``.
            identifier: Two-letter state abbreviation (e.g. ``'TX'``).
                        Can also be passed as ``state`` kwarg.
            **kwargs:
                ``state`` — alias for *identifier*.
                ``year`` — filter datasets by year string (e.g. ``'2022'``).
                ``format`` — ``'shp'`` (default) or ``'csv'``.
                ``engine`` — Optional DataFrameEngine for result conversion.

        Returns:
            GeoDataFrame (default) or engine-native DataFrame when engine is provided.

        Raises:
            ValueError: If *level* is not recognised or *state* is missing.
            ImportError: If geopandas is not installed.
            BoundaryFetchError: If the dataset lookup fails or is ambiguous
                (more than one enacted plan matches), no dataset matches, or
                the shapefile cannot be loaded. The client error is chained
                as ``__cause__``.
        """
        engine = kwargs.pop('engine', None)
        if level not in self._LEVELS:
            raise BoundaryInputError(
                f"Unknown RDH level {level!r}. Choose from {self._LEVELS}."
            )

        state = kwargs.pop('state', None) or identifier
        if not state:
            raise BoundaryInputError(
                "RDHProvider.get_boundary() requires a state abbreviation "
                "(identifier or state= kwarg)."
            )

        year: Optional[str] = kwargs.pop('year', None)
        fmt: str = kwargs.pop('format', 'shp')
        when = kwargs.pop('when', None)
        plan_registry = kwargs.pop('plan_registry', None)

        if when is not None:
            # Date-driven resolution: consult the PlanRegistry for the
            # plan in effect on `when`, derive the RDH year filter from
            # its effective_from. The registry raises PlanResolutionError
            # if no plan covers the date — we let that bubble up so
            # callers can react.
            year = self._resolve_year_from_registry(
                level=level, state=state, when=when, registry=plan_registry,
            )

        client = self._get_client()

        # Single-selection lookup. Both the chamber selector and the precinct
        # guard raise ValueError on an ambiguous (>1) match; that, like other
        # lookup failures, uses the provider's BoundaryFetchError contract (the
        # ValueError is chained as __cause__). The uniqueness check lives in
        # this single-plan caller, so the client listing paths never raise on
        # multiplicity (#1912).
        try:
            if level == 'precinct':
                from siege_utilities.geo.providers.redistricting_data_hub import (
                    _require_unique_plan,
                )
                dataset = _require_unique_plan(
                    client.get_precinct_data(state, year=year, format=fmt),
                    f"precinct dataset for {state}"
                    + (f" year={year}" if year else ""),
                )
            else:
                dataset = client.get_enacted_plan(
                    state, chamber=level, year=year, format=fmt,
                )
        except (OSError, ValueError) as exc:
            raise BoundaryFetchError(
                f"RDHProvider: failed to look up {level} datasets for "
                f"state={state}, year={year}, format={fmt}: {exc}"
            ) from exc

        if dataset is None:
            raise BoundaryFetchError(
                f"RDHProvider: no {level} datasets found for state={state}, "
                f"year={year}, format={fmt}"
            )

        try:
            gdf = client.load_shapefile(dataset, **kwargs)
            return self._maybe_convert(gdf, engine)
        except (OSError, ValueError) as exc:
            raise BoundaryFetchError(
                f"RDHProvider: failed to load {level} shapefile for state={state}, "
                f"year={year}, format={fmt}"
            ) from exc

    def list_levels(self) -> list[str]:
        """Return the geographic levels this provider supports."""
        return list(self._LEVELS)

    def is_available(self) -> bool:
        """Return True if geopandas is installed and both credentials are set."""
        if not (self._username and self._password):
            return False
        try:
            import geopandas  # noqa: F401
            return True
        except ImportError:
            return False

    def _resolve_year_from_registry(
        self,
        *,
        level: str,
        state: str,
        when,
        registry,
    ) -> str:
        """Look up the plan in effect on *when* and return its year as a string.

        Helper for the ``when=`` keyword on :meth:`get_boundary`. Imports
        are deferred so callers that never use ``when`` don't pay them.
        """
        from ..plans import get_default_plan_registry
        from ..spatial_data import normalize_state_identifier

        district_type = self._LEVEL_TO_DISTRICT_TYPE.get(level)
        if district_type is None:
            raise BoundaryInputError(
                f"RDHProvider: when= keyword is not supported for level "
                f"{level!r}. Only district levels "
                f"{list(self._LEVEL_TO_DISTRICT_TYPE)} have plan-level "
                "temporal resolution."
            )

        # Two-letter abbreviation -> 2-digit FIPS for registry lookup.
        state_fips = normalize_state_identifier(state)
        if not state_fips:
            raise BoundaryInputError(
                f"RDHProvider: could not resolve state {state!r} to a FIPS "
                "code for plan-registry lookup."
            )

        active = (registry or get_default_plan_registry()).resolve_plan_at_date(
            state_fips, district_type, when,
        )
        return str(active.effective_from.year)
