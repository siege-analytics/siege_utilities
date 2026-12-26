"""
Pure-Python persistence for temporal boundaries and demographics.

Storage layout (Parquet default):
    {root}/boundaries/{geography_type}/{vintage_year}.parquet
    {root}/demographics/{geography_type}/{dataset}_{year}.parquet
    {root}/timeseries/{geography_type}/{variable_code}_{dataset}.parquet

GeoPackage is available as an alternative via format="gpkg" (boundaries only).
"""

from __future__ import annotations

import logging
import threading
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from siege_utilities.config._home import _ensure_cache_directory, _home_directory
from siege_utilities.files.operations import atomic_write_path

if TYPE_CHECKING:
    import geopandas as gpd
    import pandas as pd

__all__ = [
    'TemporalDataStore',
    'get_temporal_store',
    'load_boundaries',
    'load_demographics',
    'query_boundaries_at_date',
    'save_boundaries',
    'save_demographics',
]

log = logging.getLogger(__name__)

def _default_root() -> Path:
    """Resolve the default store root lazily so importing this module does not
    require a home directory (#2022); uses the no-home temp fallback when
    ``Path.home()`` is unavailable."""
    return _home_directory() / ".siege_utilities" / "store" / "temporal"


_SINGLETON: Optional["TemporalDataStore"] = None
_SINGLETON_LOCK = threading.Lock()


class TemporalDataStore:
    """Pure-Python persistence for temporal geographic data.

    Follows the CrosswalkClient pattern: class with module-level convenience
    functions for the common case.
    """

    SUPPORTED_FORMATS = ("parquet", "gpkg")

    def __init__(
        self,
        root_dir: str | Path | None = None,
        format: str = "parquet",
    ) -> None:
        self.root = Path(root_dir) if root_dir else _default_root()
        if format not in self.SUPPORTED_FORMATS:
            raise ValueError(
                f"Unsupported format {format!r}; choose from {self.SUPPORTED_FORMATS}"
            )
        if format == "parquet":
            # Fail fast with a named error if the parquet backend has no engine
            # (the [geo] extra installs none), rather than deep in a later
            # read/write. Store I/O must not silently lose data (#2006).
            from .._parquet_engine import ensure_parquet_engine

            ensure_parquet_engine()
        self.format = format

    # ------------------------------------------------------------------
    # Boundaries
    # ------------------------------------------------------------------

    def save_boundaries(
        self,
        gdf: "gpd.GeoDataFrame",
        geography_type: str,
        vintage_year: int,
    ) -> Path:
        """Persist a GeoDataFrame of boundaries."""
        dest = self._boundaries_path(geography_type, vintage_year)
        _ensure_cache_directory(dest.parent)

        if self.format == "gpkg":
            with atomic_write_path(dest) as tmp:
                gdf.to_file(str(tmp), driver="GPKG", layer=dest.stem)
        else:
            with atomic_write_path(dest) as tmp:
                gdf.to_parquet(str(tmp), index=False)

        log.info("Saved %d boundaries to %s", len(gdf), dest)
        return dest

    def load_boundaries(
        self,
        geography_type: str,
        vintage_year: int,
        state_fips: str | None = None,
    ) -> "gpd.GeoDataFrame":
        """Load boundaries for a geography type and vintage year."""
        import geopandas as _gpd

        path = self._boundaries_path(geography_type, vintage_year)
        if not path.exists():
            raise FileNotFoundError(
                f"No boundaries for {geography_type}/{vintage_year} at {path}"
            )

        if self.format == "gpkg":
            gdf = _gpd.read_file(str(path))
        else:
            gdf = _gpd.read_parquet(str(path))

        if state_fips:
            gdf = self._filter_by_state(gdf, state_fips, geography_type, vintage_year)

        return gdf

    @staticmethod
    def _filter_by_state(
        gdf: "gpd.GeoDataFrame",
        state_fips: str,
        geography_type: str,
        vintage_year: int,
    ) -> "gpd.GeoDataFrame":
        """Filter to one state, recognising TIGER state-FIPS column variants.

        TIGER layers carry ``STATEFP`` / ``STATEFP20`` / ``STATEFP10`` rather
        than a literal ``state_fips`` column; filtering only on the latter was a
        silent no-op that returned national data. Falls back to a GEOID prefix,
        and raises if ``state_fips`` is requested but no state column is found —
        rather than silently returning every state.
        """
        for col in ("state_fips", "STATEFP", "STATEFP20", "STATEFP10"):
            if col in gdf.columns:
                return gdf[gdf[col].astype(str).str.zfill(2) == str(state_fips).zfill(2)].copy()

        for geoid_col in ("geoid", "GEOID", "GEOID20", "GEOID10"):
            if geoid_col in gdf.columns:
                prefix = gdf[geoid_col].astype(str).str[:2]
                return gdf[prefix == str(state_fips).zfill(2)].copy()

        raise ValueError(
            f"state_fips={state_fips!r} requested for {geography_type}/"
            f"{vintage_year}, but no state-FIPS column (state_fips / STATEFP[20|10]) "
            f"or GEOID column was found to filter on; columns: {list(gdf.columns)}"
        )

    def query_boundaries_at_date(
        self,
        geography_type: str,
        query_date: date,
        state_fips: str | None = None,
    ) -> "gpd.GeoDataFrame":
        """Load the vintage valid for a given date.

        The nearest vintage_year <= ``query_date.year`` is used (then any
        valid_from/valid_to columns are applied). A date that predates every
        stored vintage raises ``ValueError`` rather than silently loading the
        earliest (future) vintage — that would return boundaries that did not
        exist on the query date.
        """
        vintages = self.list_available_vintages(geography_type)
        if not vintages:
            raise FileNotFoundError(
                f"No vintages found for {geography_type}"
            )

        # Pick the most recent vintage on or before query_date. A date before
        # the earliest vintage has no valid answer — fail loudly.
        candidates = [v for v in vintages if v <= query_date.year]
        if not candidates:
            raise ValueError(
                f"{geography_type}: query date {query_date.isoformat()} predates "
                f"the earliest available vintage ({min(vintages)}); no boundaries "
                f"were valid on that date."
            )
        best = max(candidates)

        gdf = self.load_boundaries(geography_type, best, state_fips)

        # Apply valid_from/valid_to filtering if columns exist
        if "valid_from" in gdf.columns and "valid_to" in gdf.columns:
            from .query import temporal_filter
            gdf = temporal_filter(
                gdf, query_date,
                valid_from_col="valid_from",
                valid_to_col="valid_to",
            )

        return gdf

    def list_available_vintages(self, geography_type: str) -> list[int]:
        """List vintage years available on disk for a geography type."""
        dir_path = self.root / "boundaries" / geography_type
        if not dir_path.exists():
            return []

        ext = ".gpkg" if self.format == "gpkg" else ".parquet"
        vintages = []
        for p in dir_path.glob(f"*{ext}"):
            try:
                vintages.append(int(p.stem))
            except ValueError:
                continue
        return sorted(vintages)

    # ------------------------------------------------------------------
    # Demographics
    # ------------------------------------------------------------------

    def save_demographics(
        self,
        snapshots: "pd.DataFrame",
        geography_type: str,
        dataset: str = "acs5",
        year: int | None = None,
    ) -> Path:
        """Persist demographic snapshot data as Parquet."""
        if year is None:
            if "year" in snapshots.columns and not snapshots.empty:
                year = int(snapshots["year"].iloc[0])
            else:
                raise ValueError("year must be provided or present in a non-empty DataFrame")

        dest = self._demographics_path(geography_type, dataset, year)
        _ensure_cache_directory(dest.parent)
        with atomic_write_path(dest) as tmp:
            snapshots.to_parquet(str(tmp), index=False)
        log.info("Saved %d demographic rows to %s", len(snapshots), dest)
        return dest

    def load_demographics(
        self,
        geography_type: str,
        year: int | None = None,
        dataset: str = "acs5",
    ) -> "pd.DataFrame":
        """Load demographic data. If year is None, loads all available years."""
        import pandas as _pd

        base = self.root / "demographics" / geography_type
        if not base.exists():
            raise FileNotFoundError(
                f"No demographics for {geography_type} at {base}"
            )

        if year is not None:
            path = self._demographics_path(geography_type, dataset, year)
            if not path.exists():
                raise FileNotFoundError(
                    f"No demographics for {geography_type}/{dataset}_{year}"
                )
            return _pd.read_parquet(str(path))

        # Load all matching files
        pattern = f"{dataset}_*.parquet"
        frames = []
        for p in sorted(base.glob(pattern)):
            frames.append(_pd.read_parquet(str(p)))
        if not frames:
            raise FileNotFoundError(
                f"No {dataset} demographics found for {geography_type}"
            )
        return _pd.concat(frames, ignore_index=True)

    # ------------------------------------------------------------------
    # Time Series
    # ------------------------------------------------------------------

    def save_timeseries(
        self,
        series: "pd.DataFrame",
        geography_type: str,
        variable_code: str | None = None,
        dataset: str = "acs5",
    ) -> Path:
        """Persist pre-computed time-series data as Parquet."""
        if variable_code is None:
            if "variable_code" in series.columns and not series.empty:
                variable_code = str(series["variable_code"].iloc[0])
            else:
                raise ValueError(
                    "variable_code must be provided or present in a non-empty DataFrame"
                )

        dest = self._timeseries_path(geography_type, variable_code, dataset)
        _ensure_cache_directory(dest.parent)
        with atomic_write_path(dest) as tmp:
            series.to_parquet(str(tmp), index=False)
        log.info("Saved %d timeseries rows to %s", len(series), dest)
        return dest

    def load_timeseries(
        self,
        geography_type: str,
        variable_code: str,
        dataset: str = "acs5",
    ) -> "pd.DataFrame":
        """Load pre-computed time-series data."""
        import pandas as _pd

        path = self._timeseries_path(geography_type, variable_code, dataset)
        if not path.exists():
            raise FileNotFoundError(
                f"No timeseries for {geography_type}/{variable_code}_{dataset}"
            )
        return _pd.read_parquet(str(path))

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _boundaries_path(self, geography_type: str, vintage_year: int) -> Path:
        ext = ".gpkg" if self.format == "gpkg" else ".parquet"
        return self.root / "boundaries" / geography_type / f"{vintage_year}{ext}"

    def _demographics_path(
        self, geography_type: str, dataset: str, year: int
    ) -> Path:
        return (
            self.root / "demographics" / geography_type / f"{dataset}_{year}.parquet"
        )

    def _timeseries_path(
        self, geography_type: str, variable_code: str, dataset: str
    ) -> Path:
        return (
            self.root / "timeseries" / geography_type
            / f"{variable_code}_{dataset}.parquet"
        )


# ------------------------------------------------------------------
# Module-level convenience functions
# ------------------------------------------------------------------


def get_temporal_store(
    root_dir: str | Path | None = None,
    format: str = "parquet",
) -> TemporalDataStore:
    """Get or create the singleton TemporalDataStore."""
    global _SINGLETON
    if _SINGLETON is None or (root_dir is not None):
        with _SINGLETON_LOCK:
            if _SINGLETON is None or (root_dir is not None):
                _SINGLETON = TemporalDataStore(root_dir=root_dir, format=format)
    return _SINGLETON


def save_boundaries(
    gdf: "gpd.GeoDataFrame",
    geography_type: str,
    vintage_year: int,
    **kwargs,
) -> Path:
    """Save boundaries via the default store.

    Args:
        gdf: GeoDataFrame of boundaries to persist.
        geography_type: Type of geography (e.g. "county", "tract").
        vintage_year: Census vintage year.
        **kwargs: Forwarded to get_temporal_store(). Accepts root_dir
            and format.
    """
    return get_temporal_store(**kwargs).save_boundaries(gdf, geography_type, vintage_year)


def load_boundaries(
    geography_type: str,
    vintage_year: int,
    state_fips: str | None = None,
    **kwargs,
) -> "gpd.GeoDataFrame":
    """Load boundaries via the default store.

    Args:
        geography_type: Type of geography (e.g. "county", "tract").
        vintage_year: Census vintage year.
        state_fips: Optional state FIPS code to filter results.
        **kwargs: Forwarded to get_temporal_store(). Accepts root_dir
            and format.
    """
    return get_temporal_store(**kwargs).load_boundaries(
        geography_type, vintage_year, state_fips
    )


def query_boundaries_at_date(
    geography_type: str,
    query_date: date,
    state_fips: str | None = None,
    **kwargs,
) -> "gpd.GeoDataFrame":
    """Query boundaries at a date via the default store.

    Args:
        geography_type: Type of geography (e.g. "county", "tract").
        query_date: Date for which to find matching boundaries.
        state_fips: Optional state FIPS code to filter results.
        **kwargs: Forwarded to get_temporal_store(). Accepts root_dir
            and format.
    """
    return get_temporal_store(**kwargs).query_boundaries_at_date(
        geography_type, query_date, state_fips
    )


def save_demographics(
    snapshots: "pd.DataFrame",
    geography_type: str,
    dataset: str = "acs5",
    year: int | None = None,
    **kwargs,
) -> Path:
    """Save demographics via the default store.

    Args:
        snapshots: DataFrame of demographic snapshot data.
        geography_type: Type of geography (e.g. "county", "tract").
        dataset: Dataset identifier (default "acs5").
        year: Year of the snapshot. Inferred from DataFrame if omitted.
        **kwargs: Forwarded to get_temporal_store(). Accepts root_dir
            and format.
    """
    return get_temporal_store(**kwargs).save_demographics(
        snapshots, geography_type, dataset, year
    )


def load_demographics(
    geography_type: str,
    year: int | None = None,
    dataset: str = "acs5",
    **kwargs,
) -> "pd.DataFrame":
    """Load demographics via the default store.

    Args:
        geography_type: Type of geography (e.g. "county", "tract").
        year: Year to load. If None, loads all available years.
        dataset: Dataset identifier (default "acs5").
        **kwargs: Forwarded to get_temporal_store(). Accepts root_dir
            and format.
    """
    return get_temporal_store(**kwargs).load_demographics(
        geography_type, year, dataset
    )
