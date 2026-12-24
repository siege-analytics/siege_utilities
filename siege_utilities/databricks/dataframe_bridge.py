"""Bridges for Pandas/GeoPandas and Spark DataFrames."""

import warnings
from typing import Any, Optional

import pandas as pd

from .session import get_active_spark_session

__all__ = [
    "geopandas_to_spark",
    "pandas_to_spark",
    "spark_to_geopandas",
    "spark_to_pandas",
]



def pandas_to_spark(dataframe: pd.DataFrame, spark: Optional[Any] = None) -> Any:
    """Convert a Pandas DataFrame to a Spark DataFrame."""
    if spark is None:
        spark = get_active_spark_session(create_if_missing=True)
    return spark.createDataFrame(dataframe)


def spark_to_pandas(dataframe: Any, limit: Optional[int] = None) -> pd.DataFrame:
    """Convert a Spark DataFrame to a Pandas DataFrame, with optional limit."""
    if limit is not None:
        dataframe = dataframe.limit(int(limit))
    # #2323 engine-bypass exemption: duck-typed .toPandas() materialisation.
    # Routing through SparkEngine().to_pandas() would add a hard pyspark import
    # (SparkEngine.__init__ imports pyspark) while calling the identical
    # .toPandas() underneath — a dependency regression, no backend branch to
    # remove. See docs/engines/INVARIANTS.md "Engine-bypass exemptions".
    return dataframe.toPandas()


def _validate_geometry_format(geometry_format: str) -> str:
    """Validate supported geometry format names."""
    clean_format = geometry_format.lower().strip()
    if clean_format not in {"wkt", "wkb_hex"}:
        raise ValueError("geometry_format must be one of: wkt, wkb_hex")
    return clean_format


def geopandas_to_spark(
    dataframe: Any,
    spark: Optional[Any] = None,
    geometry_column: str = "geometry",
    geometry_format: str = "wkt",
    crs_column: str = "geometry_crs",
) -> Any:
    """
    Convert a GeoPandas DataFrame to Spark using a serializable geometry column.

    Geometry is serialized as WKT or WKB hex to avoid runtime-specific geospatial
    library requirements on Spark clusters.
    """
    try:
        import geopandas as gpd
    except ImportError as exc:
        raise ImportError("GeoPandas not available. Install with: pip install geopandas") from exc

    geom_format = _validate_geometry_format(geometry_format)
    if not isinstance(dataframe, gpd.GeoDataFrame):
        raise TypeError("dataframe must be a GeoPandas GeoDataFrame")
    if geometry_column not in dataframe.columns:
        raise ValueError(f"geometry column not found: {geometry_column}")

    pdf = pd.DataFrame(dataframe.copy())

    if geom_format == "wkt":
        pdf[geometry_column] = dataframe[geometry_column].apply(
            lambda geom: None if geom is None else geom.wkt
        )
    else:
        pdf[geometry_column] = dataframe[geometry_column].apply(
            lambda geom: None if geom is None else geom.wkb_hex
        )

    # The CRS is a single value for the whole frame. Append it as an
    # explicitly string-typed literal column rather than assigning it into
    # the pandas frame: when the CRS is None the column is all-null and
    # Spark's type inference raises CANNOT_DETERMINE_TYPE (#1338).
    from pyspark.sql.functions import lit
    from pyspark.sql.types import StringType

    crs_value = str(dataframe.crs) if dataframe.crs else None
    if crs_column in pdf.columns:
        pdf = pdf.drop(columns=[crs_column])
    sdf = pandas_to_spark(pdf, spark=spark)
    return sdf.withColumn(crs_column, lit(crs_value).cast(StringType()))


def spark_to_geopandas(
    dataframe: Any,
    geometry_column: str = "geometry",
    geometry_format: str = "wkt",
    crs: Optional[str] = None,
    crs_column: str = "geometry_crs",
) -> Any:
    """
    Convert Spark DataFrame with serialized geometry into GeoPandas DataFrame.

    Supports WKT and WKB hex serialization formats.

    The CRS that ``geopandas_to_spark`` preserves in ``crs_column`` (default
    ``"geometry_crs"``) is restored automatically, so the round-trip keeps its
    spatial reference. When ``crs`` is supplied, geometries with a known stored
    CRS are reprojected to it; equivalent CRS leave coordinates unchanged.
    If the CRS column is missing or entirely null (including an empty frame),
    ``crs`` declares the input coordinates' CRS without transforming them.
    A blank or whitespace-only stored CRS is treated as unknown (absent), so it
    follows the same rule rather than being read as a usable spatial reference.
    Omitting ``crs`` in that case leaves the CRS unknown.

    A mix of null and non-null CRS values, or multiple distinct non-null CRS
    values, raises ``ValueError`` even when ``crs`` is supplied. Resolve missing
    CRS metadata and reproject to a common CRS upstream, or convert each CRS
    group separately. Invalid CRS definitions raise
    ``pyproj.exceptions.CRSError``. The ``crs_column`` metadata column is dropped
    from the result.
    """
    try:
        import geopandas as gpd
        from shapely import wkb, wkt
    except ImportError as exc:
        raise ImportError(
            "GeoPandas and Shapely are required. Install with: pip install geopandas shapely"
        ) from exc

    geom_format = _validate_geometry_format(geometry_format)
    pdf = spark_to_pandas(dataframe)

    if geometry_column not in pdf.columns:
        raise ValueError(f"geometry column not found: {geometry_column}")

    if geom_format == "wkt":
        pdf[geometry_column] = pdf[geometry_column].apply(
            lambda value: None if value is None else wkt.loads(value)
        )
    else:
        pdf[geometry_column] = pdf[geometry_column].apply(
            lambda value: None if value is None else wkb.loads(bytes.fromhex(value))
        )

    # Establish a common source CRS before applying a requested target CRS.
    # Unknown rows cannot inherit the known rows' CRS, even with a target crs.
    source_crs = None
    if crs_column in pdf.columns:
        # A blank or whitespace-only stored CRS is not a usable spatial
        # reference; treat it like absent CRS (null) so a supplied ``crs``
        # labels without transforming, and a blank/known mix is rejected as a
        # null/non-null mix rather than read as a second distinct CRS.
        blank = pdf[crs_column].notna() & (
            pdf[crs_column].astype(str).str.strip() == ""
        )
        if blank.any():
            pdf[crs_column] = pdf[crs_column].mask(blank, other=None)
        distinct = list(pdf[crs_column].dropna().unique())
        if distinct and pdf[crs_column].isna().any():
            raise ValueError(
                f"spark_to_geopandas: {crs_column!r} holds both null and "
                f"non-null CRS values. Rows with unknown CRS cannot inherit "
                f"another row's CRS. "
                f"Supply verified CRS metadata for every row, or split the frame "
                f"by {crs_column!r} and convert each group separately."
            )
        if len(distinct) > 1:
            raise ValueError(
                f"spark_to_geopandas: {crs_column!r} holds multiple distinct CRS "
                f"values {sorted(map(str, distinct))}. Geometries serialized under "
                f"different CRS cannot be combined into one GeoDataFrame without "
                f"reprojection. Reproject to a common CRS upstream, or split the "
                f"frame by {crs_column!r} and convert each group separately."
            )
        if len(distinct) == 1:
            source_crs = distinct[0]
        pdf = pdf.drop(columns=[crs_column])

    result = gpd.GeoDataFrame(
        pdf,
        geometry=geometry_column,
        crs=source_crs if source_crs is not None else crs,
    )
    if source_crs is not None and crs is not None:
        result = result.to_crs(crs)
        _warn_if_non_finite_coords(result, crs)
    return result


def _warn_if_non_finite_coords(result: Any, target_crs: Any) -> None:
    """Warn when a reprojection produced non-finite (infinite) coordinates.

    Reprojecting coordinates that fall outside the target CRS valid area of use
    yields ``Infinity`` silently (e.g. latitudes past ~±85.06 in EPSG:3857).
    The affected geometries are unusable, so surface it instead of returning
    them without a signal. Related: #1949.
    """
    import numpy as np

    geom = result.geometry
    present = geom.notna() & ~geom.is_empty
    if not present.any():
        return
    bounds = result.loc[present].total_bounds  # [minx, miny, maxx, maxy]
    if not np.all(np.isfinite(bounds)):
        warnings.warn(
            f"spark_to_geopandas: reprojection to {target_crs!r} produced "
            f"non-finite (infinite) coordinates. Input coordinates likely fall "
            f"outside the target CRS valid area of use; the affected geometries "
            f"are unusable. Clip or filter coordinates to the target CRS domain "
            f"before converting.",
            RuntimeWarning,
            stacklevel=3,
        )
