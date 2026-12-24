"""Boundary data source convenience functions (engine-agnostic).

Thin wrappers that know about specific data sources — Census TIGER, GADM,
RDH redistricting plans. These call ``engine.load_polygons()`` with the
correct paths and parameters.

Works with ANY DataFrameEngine (Pandas, DuckDB, Spark, PostGIS).
For custom boundary sources, call ``engine.load_polygons()`` directly.

Usage::

    from siege_utilities.engines.dataframe_engine import get_engine, Engine
    from siege_utilities.geo.boundary_sources import load_census_boundaries

    engine = get_engine(Engine.SPARK, enable_sedona=True)

    # Load congressional districts via the engine
    districts = load_census_boundaries(engine, "cd", year=2020)

    # Assign addresses to districts
    enriched = engine.assign_boundaries(addresses, districts)
"""

from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path
from typing import Any, Optional

__all__ = [
    'CENSUS_BOUNDARY_TYPES',
    'load_census_boundaries',
    'load_gadm_boundaries',
    'load_rdh_boundaries',
    'stage_census_boundaries',
]

logger = logging.getLogger(__name__)

CENSUS_BOUNDARY_TYPES = {
    "state", "county", "tract", "block_group", "block", "place",
    "zcta", "cd", "sldu", "sldl", "vtd", "cbsa",
}

# Older spellings accepted for a boundary type (#1569): CensusDataSource only
# knows ``block_group``.
_BOUNDARY_TYPE_ALIASES = {"blockgroup": "block_group"}

# Types that TIGER publishes per state (CensusDataSource.state_required_levels):
# they are fetched, staged and loaded one state at a time, under a per-state path.
_STATE_SCOPED_TYPES = frozenset({"tract", "block_group", "block", "place", "sldu", "sldl", "vtd"})

# Staged state-code columns, in order of preference: the canonical column that
# staging writes, then the lowercased TIGER columns of CensusDataSource.
_STATE_COLUMNS = ("state_fips", "statefp", "statefp20", "statefp10")


def _canonical_boundary_type(boundary_type: str) -> str:
    canonical = _BOUNDARY_TYPE_ALIASES.get(boundary_type, boundary_type)
    if canonical not in CENSUS_BOUNDARY_TYPES:
        raise ValueError(
            f"Unknown Census boundary type: {boundary_type!r}. "
            f"Valid: {sorted(CENSUS_BOUNDARY_TYPES)}"
        )
    return canonical


def _staged_path(base: str, boundary_type: str, year: int, state_fips: Optional[str]) -> str:
    """Staging location: one dataset per type and year, per state for state-scoped types."""
    if state_fips is None:
        return f"{base}/{boundary_type}/{year}/data.parquet"
    # Avoid Hive-style key=value directories: Arrow would infer an integer
    # partition that conflicts with the zero-padded string column in the file.
    return f"{base}/{boundary_type}/{year}/state-{state_fips}/data.parquet"


def _state_scope(boundary_type: str, year: int, state_fips: Optional[str], action: str) -> Optional[str]:
    """Resolve the staged dataset's scope; a national load can still filter by state."""
    # TIGER last published a national congressional district file in 2021.
    per_state = boundary_type in _STATE_SCOPED_TYPES or (boundary_type == "cd" and year >= 2022)
    if not per_state:
        if action == "stage" and state_fips is not None:
            raise ValueError(
                f"{boundary_type!r} is a national layer for {year}: stage it without state_fips and "
                f"filter with load_census_boundaries(..., state_fips=...)"
            )
        return None
    if not state_fips:
        raise ValueError(
            f"{boundary_type!r} boundaries are published per state: pass state_fips to {action} them"
        )
    code = str(state_fips)
    if not (code.isascii() and code.isdigit() and len(code) <= 2):
        raise ValueError("state_fips must be one or two ASCII digits")
    return code.zfill(2)


def _is_remote(base: str) -> bool:
    return "://" in base


def load_census_boundaries(
    engine: Any,
    boundary_type: str,
    year: int = 2020,
    state_fips: Optional[str] = None,
    s3_base: str = "s3a://boundaries/tiger",
) -> Any:
    """Load Census TIGER boundaries via any DataFrameEngine.

    Parameters
    ----------
    engine : DataFrameEngine
        Any engine instance (Pandas, DuckDB, Spark, PostGIS).
    boundary_type : str
        One of: state, county, tract, block_group (``blockgroup`` is
        accepted), block, place, zcta, cd, sldu, sldl, vtd, cbsa.
    year : int
        Census vintage year (default 2020).
    state_fips : str, optional
        2-digit state FIPS. For a national type the staged layer is filtered
        on its state column (``state_fips``, or TIGER's ``statefp`` /
        ``statefp20`` / ``statefp10``); a layer without one raises
        ``ValueError``. State-scoped types (tract, block_group, block, place,
        sldu, sldl, vtd, and cd from 2022 onward) require it. CD vintages
        through 2021 are staged nationally and may be filtered on load.
    s3_base : str
        Base path for staged GeoParquet, the same one given to
        :func:`stage_census_boundaries`.

    Returns
    -------
    Engine-native DataFrame with geometry column.
    """
    boundary_type = _canonical_boundary_type(boundary_type)
    scoped_state = _state_scope(boundary_type, year, state_fips, "load")
    path = _staged_path(s3_base, boundary_type, year, scoped_state)

    try:
        df = engine.load_polygons(path, format="parquet")
    except (OSError, ValueError, RuntimeError, ImportError) as e:
        raise FileNotFoundError(
            f"Census boundaries not staged at {path}. "
            f"Run stage_census_boundaries() first."
        ) from e

    # A national layer is filtered on its state column; never skipped silently.
    if state_fips and scoped_state is None:
        columns = list(getattr(df, "columns", []))
        column = next((c for c in _STATE_COLUMNS if c in columns), None)
        if column is None:
            raise ValueError(
                f"Staged {boundary_type} boundaries at {path} have no state column "
                f"(looked for {list(_STATE_COLUMNS)}); cannot filter by state_fips"
            )
        df = engine.filter(df, df[column] == str(state_fips).zfill(2))

    return df


def load_gadm_boundaries(
    engine: Any,
    level: int = 0,
    country: Optional[str] = None,
    s3_base: str = "s3a://boundaries/gadm",
) -> Any:
    """Load staged GADM boundaries; read failures raise RuntimeError.

    Parameters
    ----------
    engine : DataFrameEngine
    level : int
        Admin level 0-5 (0=countries, 1=states/provinces, etc.)
    country : str, optional
        ISO 3166-1 alpha-3 country code to filter.
    s3_base : str
        Base path for staged GADM data.
    """
    path = f"{s3_base}/admin{level}/data.parquet"

    try:
        df = engine.load_polygons(path)
    except (OSError, ValueError, RuntimeError, ImportError) as exc:
        raise RuntimeError(f"Could not read staged GADM boundaries at {path}") from exc

    if country and hasattr(df, "__getitem__"):
        df = engine.filter(df, df["iso3"] == country.upper())

    return df


def load_rdh_boundaries(
    engine: Any,
    state: str,
    plan_type: str = "enacted",
    s3_base: str = "s3a://boundaries/rdh",
) -> Any:
    """Load Redistricting Data Hub plan boundaries via any engine.

    Parameters
    ----------
    engine : DataFrameEngine
    state : str
        2-letter state abbreviation.
    plan_type : str
        'enacted', 'proposed', 'alternative'.
    """
    path = f"{s3_base}/{state.lower()}/{plan_type}/data.parquet"
    return engine.load_polygons(path)


def stage_census_boundaries(
    engine: Any,
    boundary_type: str,
    year: int = 2020,
    s3_base: str = "s3a://boundaries/tiger",
    *,
    state_fips: Optional[str] = None,
    overwrite: bool = False,
) -> str:
    """Stage Census TIGER boundaries for fast loading.

    Fetches from Census API via CensusTIGERProvider and writes them where
    :func:`load_census_boundaries` with the same ``s3_base`` reads them:
    ``{s3_base}/{boundary_type}/{year}/data.parquet``, or
    ``.../{year}/state-{NN}/data.parquet`` for a state-scoped type.
    A canonical ``state_fips`` column is added when the layer has a TIGER
    state column (``statefp`` / ``statefp20`` / ``statefp10``).

    Parameters
    ----------
    engine : DataFrameEngine
    boundary_type : str
        A Census boundary type; ``blockgroup`` is accepted for ``block_group``.
    year : int
    s3_base : str
        Spark engines write here (an ``s3a://`` URL or any Spark path). For
        other engines, a local directory is a durable staging location: the
        file is written there atomically and its parent directories are
        created. With a remote URL (the default), other engines write a new
        temporary file instead (see Returns).
    state_fips : str, keyword-only
        Required for state-scoped types (tract, block_group, block, place,
        sldu, sldl, vtd, and cd from 2022 onward). National layers, including
        cd through 2021, are staged whole without this argument and filtered on load.
    overwrite : bool, keyword-only
        By default an existing staged dataset is not replaced: Spark writes
        with mode ``errorifexists`` and a durable local write raises
        ``FileExistsError``. Pass ``overwrite=True`` to replace it (#1841).
        A temporary file is always new, so the flag does not apply to it.

    Returns
    -------
    str : The path actually written: the Spark path, the durable local path,
        or a new temporary file (whose temporary directory the caller owns).
        Non-Spark output is GeoParquet, so the source CRS is kept; Spark
        output stores geometry as WKT with the source CRS in a ``crs`` column.
        Use matching writer and reader formats; the Spark WKT dataset is not GeoParquet.
    """
    from siege_utilities.geo.providers.boundary_providers import CensusTIGERProvider

    boundary_type = _canonical_boundary_type(boundary_type)
    scoped_state = _state_scope(boundary_type, year, state_fips, "stage")
    target = _staged_path(s3_base, boundary_type, year, scoped_state)

    provider = CensusTIGERProvider()
    if scoped_state is None:
        gdf = provider.get_boundary(boundary_type, year=year)
    else:
        gdf = provider.get_boundary(boundary_type, scoped_state, year=year)

    if gdf is None or len(gdf) == 0:
        raise ValueError(f"No boundaries returned for {boundary_type}/{year}")

    # A canonical state column, so loading can filter by state (#1569).
    source_state = next((c for c in _STATE_COLUMNS[1:] if c in gdf.columns), None)
    if source_state is not None and "state_fips" not in gdf.columns:
        gdf = gdf.assign(state_fips=gdf[source_state].astype(str).str.zfill(2))

    if hasattr(engine, "_session"):
        # Spark engine: WKT geometry, with the source CRS kept in a column.
        import pandas as pd

        pdf = pd.DataFrame(gdf.drop(columns="geometry"))
        pdf["geometry"] = gdf.geometry.apply(lambda g: g.wkt if g is not None else None)
        pdf["crs"] = gdf.crs.to_string() if gdf.crs is not None else None
        sdf = engine._session.createDataFrame(pdf)
        # Non-destructive by default: replacing staged boundaries is opt-in (#1841).
        sdf.write.mode("overwrite" if overwrite else "errorifexists").parquet(target)
        output_path = target
    elif not _is_remote(s3_base):
        # Durable local staging at the path load_census_boundaries reads.
        from siege_utilities.files.operations import atomic_write_path

        from ._parquet_engine import ensure_parquet_engine

        # Staging persists data; a missing parquet engine must fail loudly with
        # a named error, not deep inside to_parquet (#2006).
        ensure_parquet_engine()
        local_path = Path(target)
        if overwrite:
            with atomic_write_path(local_path) as temporary:
                gdf.to_parquet(temporary)
        else:
            from siege_utilities.files.validation import reject_unsafe_new_file_path

            reject_unsafe_new_file_path(local_path)
            local_path.parent.mkdir(parents=True, exist_ok=True)
            # Publish the finished file only if the name is still unused. A
            # pre-write exists() check alone can lose another writer's data.
            with tempfile.TemporaryDirectory(dir=local_path.parent) as staging:
                ready = Path(staging) / "data.parquet"
                gdf.to_parquet(ready)
                try:
                    os.link(ready, local_path)
                except FileExistsError as exc:
                    raise FileExistsError(
                        f"Census boundaries are already staged at {local_path}; "
                        f"pass overwrite=True to replace them"
                    ) from exc
        output_path = str(local_path)
    else:
        from ._parquet_engine import ensure_parquet_engine

        ensure_parquet_engine()  # named error on a missing engine (#2006)
        local_dir = Path(tempfile.mkdtemp(prefix="siege_boundaries_"))
        local_path = local_dir / "data.parquet"
        try:
            gdf.to_parquet(local_path)
        except Exception:
            local_path.unlink(missing_ok=True)
            local_dir.rmdir()
            raise
        output_path = str(local_path)

    logger.info("Staged %d %s boundaries to %s", len(gdf), boundary_type, output_path)
    return output_path


def _load_gadm_via_provider(engine, level, country):
    """Fallback: load GADM via provider, convert to engine format."""
    from siege_utilities.geo.providers.boundary_providers import GADMProvider
    import pandas as pd

    provider = GADMProvider()
    gdf = provider.get_boundary(str(level), country=country)

    if gdf is None or len(gdf) == 0:
        raise ValueError(f"No GADM boundaries for level={level}, country={country}")

    pdf = pd.DataFrame(gdf.drop(columns="geometry"))
    pdf["geometry"] = gdf.geometry.apply(lambda g: g.wkt if g is not None else None)

    # Return as engine-native format
    if hasattr(engine, "_session"):
        return engine._session.createDataFrame(pdf)
    return pdf
