from typing import Any, Optional, Union, Tuple, Dict, TYPE_CHECKING
import errno
import os
import pathlib
from pathlib import Path
import logging
import re
import urllib.parse
import uuid

from siege_utilities.core.logging import get_logger, log_info, log_warning, log_error, log_debug
from siege_utilities.core._http import redact_secrets

if TYPE_CHECKING:
    from pyspark.sql import DataFrame, SparkSession, Column

# Preserve Python builtins before PySpark wildcard import shadows them
py_round = round

try:
    from pyspark.sql import DataFrame, SparkSession, Column
    # PySpark's published surface is star-import-shaped (every doc / example
    # uses it); replacing with explicit imports would mean tracking every
    # F.col / when / lit / DataType across this large module on every
    # PySpark version bump. Suppress the unavoidable F403/F405 here rather
    # than fighting the upstream convention.
    from pyspark.sql.types import *  # noqa: F401, F403
    from pyspark.sql.functions import *  # noqa: F401, F403
    from pyspark.sql.utils import AnalysisException as _SparkAnalysisException
    try:
        from py4j.protocol import Py4JJavaError as _Py4JError
    except ImportError:
        _Py4JError = _SparkAnalysisException
    PYSPARK_AVAILABLE = True
except ImportError:
    PYSPARK_AVAILABLE = False
    DataFrame = None
    SparkSession = None
    Column = None
    _SparkAnalysisException = Exception
    _Py4JError = Exception

try:
    from tabulate import tabulate
except ImportError:
    tabulate = None

logger = logging.getLogger(__name__)

__all__ = [
    'DEBUG_SUBDIRECTORY',
    'PYSPARK_AVAILABLE',
    'RESULTS_OUTPUT_DELIMITER',
    'RESULTS_OUTPUT_FORMAT',
    'atomic_write_with_staging',
    'backup_full_dataframe',
    'clean_and_reorder_bbox',
    'compute_walkability',
    'create_unique_staging_directory',
    'ensure_literal',
    'export_prepared_df_as_csv_to_path_using_delimiter',
    'export_pyspark_df_to_excel',
    'flatten_json_column_and_join_back_to_df',
    'get_row_count',
    'mark_valid_geocode_data',
    'move_column_to_front_of_dataframe',
    'pivot_summary_table_for_bools',
    'pivot_summary_with_metrics',
    'prepare_dataframe_for_export',
    'prepare_summary_dataframe',
    'print_debug_table',
    'read_parquet_to_df',
    'register_temp_table',
    'repartition_and_cache',
    'reproject_geom_columns',
    'sanitise_dataframe_column_names',
    'tabulate_null_vs_not_null',
    'validate_geocode_data',
    'validate_geometry',
    'walkability_config',
    'write_df_to_parquet',
]

RESULTS_OUTPUT_FORMAT = 'csv'
RESULTS_OUTPUT_DELIMITER = ','
DEBUG_SUBDIRECTORY = Path('debug_output')

def sanitise_dataframe_column_names(df: "DataFrame") -> "DataFrame":
    """
    Cleans dataframe column names by converting them to lowercase and replacing
    slashes/spaces with underscores.

    Args:
        df (DataFrame): Input Spark DataFrame.

    Returns:
        DataFrame: Sanitised DataFrame.
    """
    log_info(f'Sanitising column names for dataframe {df}')
    # Two source columns can normalize to the same string (e.g. "Store Name"
    # and "store/name" -> "store_name"). Emitting both unchanged created a
    # DataFrame with duplicate column names, which makes every later reference
    # to that name ambiguous (#1591). De-duplicate deterministically by
    # suffixing the 2nd+ occurrence with _2, _3, ... (order preserved).
    seen: dict[str, int] = {}
    new_names = []
    for c in df.columns:
        base = c.lower().strip().replace('/', '_').replace(' ', '_')
        if base not in seen:
            seen[base] = 1
            new_names.append(base)
        else:
            seen[base] += 1
            candidate = f'{base}_{seen[base]}'
            while candidate in seen:
                seen[base] += 1
                candidate = f'{base}_{seen[base]}'
            seen[candidate] = 1
            new_names.append(candidate)
            log_info(f"Column name collision on '{base}'; renamed to '{candidate}'")
    df = df.toDF(*new_names)
    log_info(f'Successfully sanitised columns for dataframe {df}: {list(df.columns)}')
    return df


def tabulate_null_vs_not_null(df: "DataFrame", column_name: str) -> "DataFrame":
    """
    Returns a dataframe showing the count of null and non-null values for a given column.

    Args:
        df (DataFrame): Input Spark DataFrame.
        column_name (str): Name of the column to analyze.

    Returns:
        DataFrame: Resulting DataFrame with null vs non-null counts.
    """
    NULL_COLUMNS_NAME = f'{column_name}_null_count'
    NOT_NULL_COLUMNS_NAME = f'{column_name}_not_null_count'
    # Aggregate over the WHOLE frame — one row with the overall null and
    # not-null tally. Grouping by `column_name` (the column being counted)
    # produced one row per distinct value, each trivially all-null or
    # all-not-null, which is not the documented overall tabulation (#1591).
    result_df = df.agg(
        sum(when(col(column_name).isNull(), 1).otherwise(0)).alias(NULL_COLUMNS_NAME),
        sum(when(col(column_name).isNotNull(), 1).otherwise(0)).alias(NOT_NULL_COLUMNS_NAME),
    )
    result_df.show(truncate=False)
    return result_df


def get_row_count(df: "DataFrame") -> int:
    """
    Returns the count of rows in the dataframe.

    Args:
        df (DataFrame): Input Spark DataFrame.

    Returns:
        int: Row count.
    """
    count = df.count()
    log_info(f'Row count for dataframe: {count}')
    return count


def repartition_and_cache(df: "DataFrame", partitions: int=100) -> "DataFrame":
    """
    Repartitions and caches a dataframe.

    Args:
        df (DataFrame): Input Spark DataFrame.
        partitions (int, optional): Number of partitions. Default is 100.

    Returns:
        DataFrame: Repartitioned and cached DataFrame.
    """
    df = df.repartition(partitions).cache()
    log_info(f'Dataframe repartitioned to {partitions} partitions and cached.')
    return df


def register_temp_table(df: "DataFrame", table_name: str) -> None:
    """
    Registers a temporary view from a dataframe.

    Args:
        df (DataFrame): Input Spark DataFrame.
        table_name (str): Name for the temporary view.
    """
    df.createOrReplaceTempView(table_name)
    log_info(f"Temporary view '{table_name}' registered.")


def move_column_to_front_of_dataframe(df: "DataFrame", column_name: str
    ) -> "DataFrame":
    """Reorder *df* so *column_name* is the leftmost column.

    The Spark schema order is what most CSV / parquet readers surface
    first, and downstream consumers (notebook displays, exports) read
    left-to-right. Moving the join key / identifier to the front makes
    the rest of the pipeline more readable without changing semantics.

    Parameters
    ----------
    df : pyspark.sql.DataFrame
        Input DataFrame. Not mutated.
    column_name : str
        Name of the column to move to position 0. Must be present in
        ``df.columns`` (raises ``AnalysisException`` from the underlying
        ``select`` otherwise).

    Returns
    -------
    pyspark.sql.DataFrame
        New DataFrame with the same rows and columns as ``df`` but
        ``column_name`` in the first position. The original ``df`` is
        unchanged. The new schema is printed via ``.printSchema()`` as
        a side effect (for interactive inspection).
    """
    columns = list(df.columns)
    new_column_order = [column_name] + [c for c in columns if c != column_name]
    df_reordered = df.select(*new_column_order)
    df_reordered.printSchema()
    return df_reordered


_SPARK_WRITE_MODES = frozenset({'append', 'overwrite', 'ignore', 'error', 'errorifexists'})


def _validate_spark_write_mode(mode) -> str:
    """Return ``mode`` lower-cased if it is a documented Spark save mode.

    Spark matches save modes case-insensitively, so ``'Overwrite'`` is
    accepted and normalized. Anything else raises before a write starts,
    rather than reaching the JVM with an unrecognized mode.

    Raises:
        ValueError: ``mode`` is not a string naming one of
            ``_SPARK_WRITE_MODES``.
    """
    if not isinstance(mode, str) or mode.lower() not in _SPARK_WRITE_MODES:
        raise ValueError(
            f"Invalid Spark write mode {mode!r}; expected one of "
            f"{sorted(_SPARK_WRITE_MODES)}"
        )
    return mode.lower()


def write_df_to_parquet(df: "DataFrame", path: str,
    mode: str='errorifexists') -> None:
    """
    Writes a DataFrame to a Parquet file.

    The default does not destroy existing data: if ``path`` already exists
    Spark raises ``AnalysisException`` and leaves it untouched. Pass
    ``mode='overwrite'`` to replace an existing path deliberately.

    Args:
        df (DataFrame): Input Spark DataFrame.
        path (str): Output path.
        mode (str): Spark save mode, case-insensitive: ``'errorifexists'``
            (default; alias ``'error'``), ``'overwrite'``, ``'append'`` or
            ``'ignore'`` (skip the write if the path exists).

    Raises:
        ValueError: ``mode`` is not a recognized Spark save mode. Raised
            before any write.
        pyspark.sql.utils.AnalysisException: ``path`` exists and ``mode`` is
            ``'errorifexists'``/``'error'``. Other Spark write errors
            propagate unchanged.
    """
    mode = _validate_spark_write_mode(mode)
    df.write.mode(mode).parquet(path)
    if mode == 'ignore':
        # Spark does not report whether 'ignore' skipped an existing path.
        log_info(f"Parquet write to {path} finished with mode 'ignore'; "
            "nothing was written if the path already existed")
    else:
        log_info(f"Dataframe written to parquet at {path} with mode '{mode}'")


def read_parquet_to_df(spark: "SparkSession", path: str) -> "DataFrame":
    """
    Reads a Parquet file into a Spark DataFrame.

    Args:
        spark (SparkSession): Active Spark session.
        path (str): Path to the Parquet file.

    Returns:
        DataFrame: Loaded DataFrame.
    """
    df = spark.read.parquet(path)
    log_info(f'Successfully read parquet from {path}')
    return df


def flatten_json_column_and_join_back_to_df(df: "DataFrame", json_column: str,
    prefix: str='json_column_', logger: Optional[Any]=None, drop_original:
    bool=True, explode_arrays: bool=False, flatten_level: str='shallow',
    verbose: bool=False, sample_size: int=5, show_samples: bool=True
    ) ->DataFrame:
    """
    Flattens a JSON column in a Spark DataFrame, extracting fields and adding them as columns.

    The schema is inferred from every non-empty value in the column, not from
    a sample: a key that appears in any row becomes a column (null where it is
    absent), and values of different types are widened as Spark's JSON reader
    widens them (``1`` and ``2.5`` give a double; ``1`` and ``"X1"`` give a
    string). A value that is not valid JSON yields nulls for its row; such
    rows are counted and reported in one warning. Inference reads the whole
    column, so it costs a pass over the data. No temporary view is created.

    Args:
        df (DataFrame): The input Spark DataFrame.
        json_column (str): The name of the column containing JSON strings.
        prefix (str, optional): Prefix to add to the flattened column names. Defaults to ``"json_column_"``.
        logger (Optional[Any], optional): Logger object for logging messages. Defaults to None.
        drop_original (bool, optional): Whether to drop the original JSON column after flattening. Defaults to True.
        explode_arrays (bool, optional): Whether to explode array columns. Defaults to False.
        flatten_level (str, optional):  "shallow" or "deep" flattening. Defaults to "shallow".
        verbose (bool, optional): Controls whether to log detailed messages. Defaults to False.
        sample_size (int, optional): Number of rows shown when ``show_samples``
            is True. It no longer limits schema inference. Defaults to 5.
        show_samples (bool, optional): Whether to display sample data. Defaults to True.

    Returns:
        DataFrame: The DataFrame with the JSON column flattened.

    Raises:
        ValueError: If the column has no non-empty values, if every value is
            corrupt JSON, or if Spark cannot infer or apply the schema.
        RuntimeError: If deep flattening or array explosion fails.
    """

    def _log_info(message):
        """Log a message using the info level."""
        if logger:
            logger.info(message)
        else:
            log_info(message)

    def _log_warning(message):
        """Log a message using the warning level."""
        if logger:
            logger.warning(message)
        else:
            log_warning(message)
    if verbose:
        _log_info(
            f'Flattening JSON in column: {json_column} with prefix: {prefix}')
    if show_samples:
        # Show the sample directly; no temporary view is registered (#1581).
        sample_df = df.filter(col(json_column).isNotNull()).select(json_column
            ).limit(sample_size)
        _log_info(f'Sample of JSON data in {json_column}:')
        sample_df.show(truncate=False)
    values = df.filter(col(json_column).isNotNull() & (length(trim(col(
        json_column))) > 2)).select(json_column)
    if values.limit(1).count() == 0:
        raise ValueError(
            f"No valid JSON data available in column {json_column!r}; "
            f"cannot infer schema for flattening"
        )
    # Infer from every value, not one sample (#1581): Spark's JSON reader
    # unions the keys and widens conflicting types across all records.
    corrupt_column = '_corrupt_record'
    _log_info(f'Inferring schema from every value in column {json_column}')
    try:
        inferred_schema = df.sparkSession.read.json(
            values.rdd.map(lambda row: row[0])).schema
    except (_SparkAnalysisException, _Py4JError) as e:
        raise ValueError(
            f"Could not infer a JSON schema for column {json_column!r}: {redact_secrets(str(e))}"
        ) from e
    # Drop Spark's corrupt-record marker from the inferred schema. NOTE: a user
    # JSON field literally named ``_corrupt_record`` collides with this marker
    # and is dropped here too (pre-existing, #2187 NIT-1). This is pathological
    # and harmless for well-formed input — a successful parse leaves the marker
    # null, so no false "corrupt rows" warning is raised — but the user field is
    # not surfaced as a flattened column.
    data_fields = [field for field in inferred_schema.fields
        if field.name != corrupt_column]
    if not data_fields:
        raise ValueError(
            f"All JSON values in column {json_column!r} are corrupt; "
            f"cannot infer schema for flattening"
        )
    _log_info(f'Inferred schema: {StructType(data_fields)}')
    # Parse with a corrupt-record field so rows that are not valid JSON are
    # counted and reported instead of silently becoming nulls.
    parse_schema = StructType(data_fields + [StructField(corrupt_column,
        StringType(), True)])
    try:
        df_with_json = df.withColumn('parsed_json', from_json(col(
            json_column), parse_schema, {'mode': 'PERMISSIVE',
            'columnNameOfCorruptRecord': corrupt_column}))
        unparsed_rows = df_with_json.filter(col(
            f'parsed_json.{corrupt_column}').isNotNull()).count()
    except (_SparkAnalysisException, _Py4JError) as e:
        raise ValueError(
            f"Could not parse column {json_column!r} with its inferred "
            f"schema: {redact_secrets(str(e))}"
        ) from e
    if unparsed_rows:
        _log_warning(
            f"{unparsed_rows} row(s) in column {json_column!r} are not valid "
            f"JSON; their flattened fields are null"
        )
    df_with_json = df_with_json.withColumn('parsed_json', col(
        'parsed_json').dropFields(corrupt_column))
    columns_to_extract = df_with_json.select('parsed_json.*').columns
    result_df = df_with_json
    if flatten_level == 'shallow':
        for field in columns_to_extract:
            result_df = result_df.withColumn(f'{prefix}{field}', col(
                f'parsed_json.{field}'))
    else:

        def flatten_struct(df: "DataFrame", struct_col: str, prefix: str,
            flatten_level: str) ->DataFrame:
            """Recursively flattens all struct and array fields in a column."""
            try:
                schema = df.select(struct_col).schema[0].dataType
                if isinstance(schema, StructType):
                    for field in schema.fields:
                        field_name = field.name
                        full_field = f'{struct_col}.{field_name}'
                        new_col_name = f'{prefix}{field_name}'
                        if isinstance(field.dataType, StructType):
                            if flatten_level == 'deep':
                                df = flatten_struct(df.withColumn(
                                    new_col_name, col(full_field)),
                                    new_col_name, f'{new_col_name}_',
                                    flatten_level)
                            else:
                                df = df.withColumn(new_col_name, col(
                                    full_field))
                        elif isinstance(field.dataType, ArrayType
                            ) and isinstance(field.dataType.elementType,
                            StructType):
                            df = df.withColumn(new_col_name, col(full_field))
                            if flatten_level == 'deep':
                                df = flatten_struct(df, new_col_name,
                                    f'{new_col_name}_', flatten_level)
                        else:
                            df = df.withColumn(new_col_name, col(full_field))
                    df = df.drop(struct_col)
                return df
            except (_SparkAnalysisException, _Py4JError, AttributeError, KeyError) as e:
                raise RuntimeError(f'Error in flatten_struct: {redact_secrets(str(e))}') from e
        result_df = flatten_struct(df_with_json, 'parsed_json', prefix,
            flatten_level)
    if explode_arrays:
        try:
            # Select genuine array columns by their top-level type. A
            # substring match on the dtype string wrongly matches struct
            # columns whose nested schema merely mentions an array (e.g. the
            # intermediate parsed_json struct), which then fails explode().
            array_columns = [
                field.name for field in result_df.schema.fields
                if isinstance(field.dataType, ArrayType)
            ]
            for array_column in array_columns:
                result_df = result_df.withColumn(array_column,
                    explode_outer(col(array_column)))
        except (_SparkAnalysisException, _Py4JError, AttributeError, TypeError) as e:
            raise RuntimeError(f'Error exploding arrays: {redact_secrets(str(e))}') from e
    columns_to_drop = ['parsed_json']
    if drop_original:
        columns_to_drop.append(json_column)
    result_df = result_df.drop(*columns_to_drop)
    _log_info(
        f'Finished flattening JSON column {json_column}. Drop original: {drop_original}'
        )
    if verbose:
        _log_info('Columns after flattening:')
        _log_info(str(result_df.columns))
    return result_df


def validate_geocode_data(df, lat_col_name: str, lon_col_name: str):
    """Filters out rows with invalid geographic coordinates using string-based column names.

    Rejects the exact (0, 0) failed-geocode sentinel; single-zero coordinates
    within world ranges remain valid.

    Raises:
        ValueError: If *lat_col_name* or *lon_col_name* is not in the DataFrame.
    """
    if lat_col_name not in df.columns or lon_col_name not in df.columns:
        raise ValueError(
            f'Columns {lat_col_name}, {lon_col_name} not found in DataFrame')
    return df.filter(df[lat_col_name].isNotNull() & df[lon_col_name].
        isNotNull() & df[lat_col_name].between(-90, 90) & df[lon_col_name].
        between(-180, 180) &
        ~((df[lat_col_name] == 0) & (df[lon_col_name] == 0)))


def mark_valid_geocode_data(df, lat_col_name: str, lon_col_name: str,
    output_col_name: str='is_valid'):
    """
    Adds a boolean flag column to the DataFrame indicating whether the geographic coordinates are valid.

    A set of coordinates is considered valid if:

    - The latitude and longitude columns are not null.
    - The latitude is between -90 and 90.
    - The longitude is between -180 and 180.
    - The pair is not exactly (0, 0), the failed-geocode sentinel. A single
      zero coordinate remains valid.

    Unlike filtering functions, this function preserves all rows in the DataFrame by simply marking
    each row with a True (valid) or False (invalid) value in the new output column.

    Parameters:
      df (DataFrame): The Spark DataFrame containing geocode data.
      lat_col_name (str): The name of the latitude column.
      lon_col_name (str): The name of the longitude column.
      output_col_name (str, optional): The name of the output column to store the validity flag.
                                       Defaults to "is_valid".

    Raises:
      ValueError: If *lat_col_name* or *lon_col_name* is not in the DataFrame.

    Returns:
      DataFrame: A new DataFrame with an additional column indicating geocode validity.
    """
    if lat_col_name not in df.columns or lon_col_name not in df.columns:
        raise ValueError(
            f"Columns '{lat_col_name}', '{lon_col_name}' not found in DataFrame"
            )
    return df.withColumn(output_col_name, col(lat_col_name).isNotNull() &
        col(lon_col_name).isNotNull() & col(lat_col_name).between(-90, 90) &
        col(lon_col_name).between(-180, 180) &
        ~((col(lat_col_name) == 0) & (col(lon_col_name) == 0)))


def clean_and_reorder_bbox(df, bbox_col):
    """Normalize a bracketed bounding-box string column into Sedona array form.

    Parameters
    ----------
    df : pyspark.sql.DataFrame
        Input DataFrame containing a bounding-box string column.
    bbox_col : str
        Name of the string column holding the bbox. Each value is
        expected to be a comma-separated list optionally wrapped in
        ``[...]``, in the order:
        ``min_latitude, max_latitude, min_longitude, max_longitude``.

    Returns
    -------
    pyspark.sql.DataFrame
        The input DataFrame extended with several derived columns
        (``{bbox_col}_cleaned``, ``_split``, ``_min_lat``, ``_max_lat``,
        ``_min_lon``, ``_max_lon``) and a final
        ``{bbox_col}_reordered`` column containing an array in the
        Sedona-canonical ``[min_lon, min_lat, max_lon, max_lat]`` order.
        The original column is preserved.

    Notes
    -----
    Sedona spatial predicates expect coordinates in ``(lon, lat)``
    order, but many upstream data sources emit ``(lat, lon)`` first —
    this helper adapts the input to what Sedona will accept without
    manual reordering per pipeline.
    """
    cleaned_bbox_col_name = f'{bbox_col}_cleaned'
    split_bbox_col_name = f'{bbox_col}_split'
    min_lat_col_name = f'{bbox_col}_min_lat'
    max_lat_col_name = f'{bbox_col}_max_lat'
    min_lon_col_name = f'{bbox_col}_min_lon'
    max_lon_col_name = f'{bbox_col}_max_lon'
    reordered_bbox_col_name = f'{bbox_col}_reordered'
    df = df.withColumn(cleaned_bbox_col_name, translate(col(bbox_col), '[]',
        '')).withColumn(split_bbox_col_name, split(col(
        cleaned_bbox_col_name), ',')).withColumn(min_lat_col_name, col(
        split_bbox_col_name)[0].cast('double')).withColumn(max_lat_col_name,
        col(split_bbox_col_name)[1].cast('double')).withColumn(min_lon_col_name
        , col(split_bbox_col_name)[2].cast('double')).withColumn(
        max_lon_col_name, col(split_bbox_col_name)[3].cast('double')
        ).withColumn(reordered_bbox_col_name, array(col(min_lon_col_name),
        col(min_lat_col_name), col(max_lon_col_name), col(max_lat_col_name)))
    return df


def ensure_literal(value) -> Column:
    """
    Convert any value to a Spark literal (Column) unless it is already a Spark Column.

    Parameters:
      value: Any value to be converted.

    Returns:
      A pyspark.sql.Column containing the value (or its Spark literal),
      unless the value is already a Column.
    """
    if isinstance(value, Column):
        return value
    return lit(value)





def reproject_geom_columns(df, geom_columns, source_srid, target_srid):
    """
    Reprojects geometry columns using the three-argument version of ST_Transform:
    ST_Transform(geom, 'source_srid', 'target_srid')

    Only reprojects if the current SRID is not equal to the target.

    Parameters:
      df (DataFrame): Spark DataFrame containing the geometry columns.
      geom_columns (list): List of column names (strings) to reproject.
      source_srid (str): The source CRS (e.g. "EPSG:4326").
      target_srid (str): The target CRS (e.g. "EPSG:27700").

    Raises:
      ValueError: If *source_srid* or *target_srid* is not a valid EPSG identifier.

    Returns:
      DataFrame: The DataFrame with each specified geometry column conditionally reprojected.

    Raises:
      ValueError: If a geometry column name is not a safe identifier present on
        *df*, or if *source_srid*/*target_srid* is not a valid EPSG identifier.
    """
    import re
    from siege_utilities.core.sql_safety import validate_sql_identifier_in
    _EPSG_RE = re.compile(r"^(?:EPSG:)?\d+$")
    if not _EPSG_RE.match(source_srid):
        raise ValueError(f"Invalid source_srid: {source_srid!r}")
    if not _EPSG_RE.match(target_srid):
        raise ValueError(f"Invalid target_srid: {target_srid!r}")

    # Each geom_col is interpolated into a Spark SQL expr(); validate it as a
    # safe identifier that actually exists on the DataFrame so a crafted column
    # name cannot inject SQL (#1563). SRIDs are already structurally checked
    # above and interpolated as EPSG-only ints/strings.
    df_columns = list(df.columns)
    for geom_col in geom_columns:
        validate_sql_identifier_in(geom_col, df_columns, "geometry column")

    log_debug('Starting reproject_geom_columns')
    target_srid_int = int(target_srid.split(':')[-1])
    for geom_col in geom_columns:
        df = df.withColumn(geom_col, expr(
            f"CASE WHEN ST_SRID({geom_col}) = {target_srid_int} THEN {geom_col} ELSE ST_Transform({geom_col}, '{source_srid}', '{target_srid}') END"
            ))
    return df


def prepare_dataframe_for_export(df, logger_func=None):
    """
    Prepares a DataFrame for export (e.g., to CSV) by:
      - Converting binary columns to Base64-encoded strings.
      - Casting simple scalar fields (non-string, non-complex) to strings.
      - Dropping intermediate columns (e.g., 'parsed_json') if present.
      - Converting complex (StructType/ArrayType) columns to JSON strings.
      - Handling null values appropriately.

    Args:
        df: Spark DataFrame to prepare
        logger_func: Optional logging function (defaults to print)

    Returns:
        The transformed DataFrame with all columns as strings or JSON strings.
    """
    from pyspark.sql.types import BinaryType, StringType, StructType, ArrayType, IntegerType, LongType, DoubleType, FloatType, BooleanType, DateType, TimestampType
    from pyspark.sql.functions import base64, col, to_json, when, isnan, isnull
    _log = logger_func if logger_func else log_info
    try:
        _log('Preparing DataFrame for export...')
        original_columns = len(df.columns)
        binary_columns = [field.name for field in df.schema.fields if
            isinstance(field.dataType, BinaryType)]
        if binary_columns:
            _log(f'   Converting {len(binary_columns)} binary columns to Base64'
                )
            for bcol in binary_columns:
                df = df.withColumn(bcol, base64(col(bcol)))
        simple_fields = []
        for field in df.schema.fields:
            if not isinstance(field.dataType, StringType) and not isinstance(
                field.dataType, (StructType, ArrayType)
                ) and field.name != 'parsed_json':
                simple_fields.append(field)
        if simple_fields:
            _log(f'   Converting {len(simple_fields)} scalar fields to strings')
            for field in simple_fields:
                field_name = field.name
                casted = col(field_name).cast(StringType())
                # isnan only accepts FLOAT/DOUBLE; applied to boolean, date,
                # or timestamp columns it raises an AnalysisException, so
                # guard the NaN branch to floating-point columns only.
                if isinstance(field.dataType, (FloatType, DoubleType)):
                    new_column = when(col(field_name).isNull(), '').when(
                        isnan(col(field_name)), '').otherwise(casted)
                else:
                    new_column = when(col(field_name).isNull(), '').otherwise(
                        casted)
                df = df.withColumn(field_name, new_column)
        intermediate_columns = ['parsed_json']
        columns_to_drop = [col_name for col_name in intermediate_columns if
            col_name in df.columns]
        if columns_to_drop:
            _log(f'   Dropping {len(columns_to_drop)} intermediate columns: {columns_to_drop}'
                )
            df = df.drop(*columns_to_drop)

        def identify_complex_columns(dframe):
            """Utility function: identify complex columns."""
            complex_cols = []
            for field in dframe.schema.fields:
                if isinstance(field.dataType, (StructType, ArrayType)):
                    complex_cols.append(field.name)
            return complex_cols
        complex_columns = identify_complex_columns(df)
        if complex_columns:
            _log(f'   Converting {len(complex_columns)} complex columns to JSON: {complex_columns}'
                )
            for column_name in complex_columns:
                df = df.withColumn(column_name, when(col(column_name).
                    isNull(), '').otherwise(to_json(col(column_name))))
        remaining_complex = identify_complex_columns(df)
        if remaining_complex:
            log_warning(f'Some complex columns could not be converted: {remaining_complex}'
                )
        else:
            _log('All columns successfully prepared for export')
        final_columns = len(df.columns)
        _log(f'   DataFrame prepared: {original_columns} -> {final_columns} columns'
            )
        return df
    except (_SparkAnalysisException, _Py4JError, ValueError, TypeError, AttributeError, KeyError) as e:
        log_error(f'Error preparing DataFrame for export: {e}')
        raise


def prepare_summary_dataframe(data_tuples, column_names=None,
    logger_func=None):
    """
    Helper function to create summary DataFrames with consistent string types.
    Prevents type merging errors by ensuring all values are strings.

    Args:
        data_tuples: List of tuples with data
        column_names: Column names for the DataFrame
        logger_func: Optional logging function

    Raises:
        RuntimeError: If no active Spark session is found.

    Returns:
        Spark DataFrame with all string columns
    """
    if column_names is None:
        column_names = ['metric', 'value']
    _log = logger_func if logger_func else log_info
    try:
        string_data = []
        for row in data_tuples:
            string_row = tuple(str(value) if value is not None else '' for
                value in row)
            string_data.append(string_row)
        from pyspark.sql.types import StructType, StructField, StringType
        schema = StructType([StructField(col_name, StringType(), True) for
            col_name in column_names])
        from pyspark.sql import SparkSession
        spark = SparkSession.getActiveSession()
        if spark is None:
            raise RuntimeError('No active Spark session found')
        df = spark.createDataFrame(string_data, schema)
        _log(f'Created summary DataFrame with {len(data_tuples)} rows')
        return df
    except (_SparkAnalysisException, _Py4JError, ValueError, TypeError, AttributeError) as e:
        log_error(f'Error creating summary DataFrame: {e}')
        raise


def export_pyspark_df_to_excel(df, file_name='output.xlsx', sheet_name='Sheet1'
    ):
    """
    Converts a PySpark DataFrame to a Pandas DataFrame and exports it to an Excel file.

    Parameters:
        spark_df (pyspark.sql.DataFrame): The PySpark DataFrame to export.
        file_name (str): The name of the output Excel file.
        sheet_name (str): The sheet name in the Excel file.
    """
    from siege_utilities.files.operations import atomic_write_path
    # #2323 engine-bypass exemption: duck-typed .toPandas() materialisation
    # (works on any .toPandas()-capable object, no pyspark import required).
    # Routing through SparkEngine().to_pandas() would hard-couple this to a
    # pyspark import for zero behavioural gain. See INVARIANTS.md exemptions.
    pandas_df = df.toPandas()
    # Write to a temp sibling and atomically replace, so an interrupted export
    # (crash, kill, serialization error) cannot leave a truncated .xlsx at the
    # final path (#1707). atomic_write_path preserves the target's suffix on the
    # temp, so pandas still selects the Excel engine from the extension.
    with atomic_write_path(file_name) as tmp:
        pandas_df.to_excel(tmp, sheet_name=sheet_name, index=False)
    log_info(f'DataFrame successfully exported to {file_name}')


def pivot_summary_table_for_bools(df, columns, spark):
    """
    Generate a pivot table summary for given boolean flag columns in a DataFrame.

    The pivot table includes three metrics:

    - "Count": Sum of rows where the flag is True.
    - "Percentage (%)": Percentage relative to total records.
    - "Total": The total number of records (repeated for each column).

    All numeric values are converted to float to ensure a consistent type.

    Parameters:
      df (DataFrame): The source Spark DataFrame.
      columns (list): List of column names (assumed to be boolean flags) to summarize.
      spark (SparkSession): The active Spark session.

    Returns:
      DataFrame: A Spark DataFrame representing the pivot table.
    """
    from pyspark.sql import functions as F
    total_records = df.count()
    total_records_float = float(total_records)
    agg_exprs = [F.sum(F.when(F.col(col_name), 1).otherwise(0)).alias(
        col_name) for col_name in columns]
    # #2323 engine-bypass exemption: Spark-API-coupled transform. The F.sum/
    # F.when aggregation has no engine-agnostic equivalent; routing the
    # .collect() through DataFrameEngine would require reimplementing Spark
    # semantics and change behaviour. Spark-only by contract. See INVARIANTS.md.
    agg_results = df.agg(*agg_exprs).collect()[0]
    # SUM over zero rows is NULL, so an empty frame yields None here;
    # float(None) used to raise TypeError (#1591). Treat a missing count as 0.
    counts = {
        col: (float(agg_results[col]) if agg_results[col] is not None else 0.0)
        for col in columns
    }
    percentages = {col: (py_round(counts[col] /
        total_records_float * 100, 2) if total_records > 0 else 0.0) for
        col in columns}
    pivot_data = [{'Metric': 'Count', **counts}, {'Metric':
        'Percentage (%)', **percentages}, {'Metric': 'Total', **{col:
        total_records_float for col in columns}}]
    pivot_df = spark.createDataFrame(pivot_data)
    return pivot_df


def pivot_summary_with_metrics(df, group_col, pivot_col, spark):
    """
    Generate a pivot summary for a categorical column against one or more grouping columns,
    including rows for "Count", "Percentage (%)", and "Total" for each group.

    Parameters:
      df (DataFrame): The source Spark DataFrame.
      group_col (str or list): The column name (or list of column names) used for grouping.
                               For example, "geocode_granularity" or ["state", "region"].
      pivot_col (str): The categorical column to pivot on (e.g., "final_geocode_choice").
      spark (SparkSession): The active Spark session.

    Returns:
      DataFrame: A Spark DataFrame in which each original group appears as three rows:
                 one for the counts, one for the percentages, and one for the total count.
                 The non-grouping columns represent each distinct pivot column value.
    """
    if not isinstance(group_col, list):
        group_cols = [group_col]
    else:
        group_cols = group_col
    from functools import reduce

    pivot_df = df.groupBy(*group_cols).pivot(pivot_col).count()
    total_df = df.groupBy(*group_cols).count().withColumnRenamed('count',
        'Total')
    # Join NULL-SAFE on the grouping columns: a plain equi-join uses `=`, and
    # NULL = NULL is false, so any group whose grouping value is NULL was
    # silently dropped from the summary (#1591). `eqNullSafe` (<=>) matches
    # NULL to NULL. Select pivot_df's columns plus the Total so the shared
    # group columns are not duplicated by the condition-based join.
    join_cond = reduce(
        lambda a, b: a & b,
        [pivot_df[c].eqNullSafe(total_df[c]) for c in group_cols],
    )
    agg_df = pivot_df.join(total_df, join_cond, 'inner').select(
        pivot_df['*'], total_df['Total']
    )
    pivot_categories = [c for c in agg_df.columns if c not in group_cols +
        ['Total']]
    rows = []
    # #2323 engine-bypass exemption: Spark-API-coupled transform. The pivot()
    # and null-safe (eqNullSafe) join above have no engine-agnostic equivalent;
    # routing this .collect() through DataFrameEngine would reimplement Spark
    # semantics and change behaviour. Spark-only by contract. See INVARIANTS.md.
    for row in agg_df.collect():
        group_vals = {col: row[col] for col in group_cols}
        total_val = row['Total']
        count_dict = {'Metric': 'Count'}
        for cat in pivot_categories:
            count_dict[cat] = float(row[cat]) if row[cat] is not None else 0.0
        count_dict.update(group_vals)
        percent_dict = {'Metric': 'Percentage (%)'}
        for cat in pivot_categories:
            count_val = float(row[cat]) if row[cat] is not None else 0.0
            percent = py_round(count_val / total_val * 100 if total_val > 0
                 else 0.0, 2)
            percent_dict[cat] = percent
        percent_dict.update(group_vals)
        total_dict = {'Metric': 'Total'}
        for cat in pivot_categories:
            total_dict[cat] = float(total_val)
        total_dict.update(group_vals)
        rows.extend([count_dict, percent_dict, total_dict])
    out_cols = group_cols + ['Metric'] + sorted(pivot_categories)
    final_df = spark.createDataFrame(rows)
    return final_df.select(*out_cols)


def export_prepared_df_as_csv_to_path_using_delimiter(df: "DataFrame",
    write_path: pathlib.Path, delimiter: str=',',
    mode: str='errorifexists') -> None:
    """
    Exports DataFrame **with necessary transformations** to ensure Spark compatibility.

    :param df: Target DataFrame
    :param write_path: Pathlib object for export destination
    :param delimiter: CSV delimiter (default is comma)
    :param mode: Spark save mode, case-insensitive. The default
        ``'errorifexists'`` (alias ``'error'``) refuses to replace an existing
        ``write_path``; pass ``'overwrite'`` to replace it deliberately, or
        ``'append'``/``'ignore'``.
    :raises ValueError: ``mode`` is not a recognized Spark save mode. Raised
        before the DataFrame is prepared or written.
    :raises pyspark.sql.utils.AnalysisException: ``write_path`` exists and
        ``mode`` is ``'errorifexists'``/``'error'``; the existing output is
        left untouched. Other Spark write errors propagate unchanged.

    Applies `prepare_dataframe_for_export()` to prevent Spark export issues.
    """
    mode = _validate_spark_write_mode(mode)
    prepared_df = prepare_dataframe_for_export(df)
    prepared_df.coalesce(1).write.format(RESULTS_OUTPUT_FORMAT).option(
        'header', 'true').option('delimiter', delimiter).mode(mode
        ).save(str(write_path))
    if mode == 'ignore':
        # Spark does not report whether 'ignore' skipped an existing path.
        log_info(f"Export for step {write_path.stem} finished with mode 'ignore'; "
            'nothing was written if the path already existed')
    else:
        log_info(f'Data successfully exported for step: {write_path.stem}')


def print_debug_table(spark_df, title):
    """Log a Spark DataFrame as a formatted table for interactive debugging.

    Converts ``spark_df`` to pandas, formats it with ``tabulate`` in
    ``psql`` grid style, and logs it via :func:`log_info` under the
    given ``title``.

    Parameters
    ----------
    spark_df : pyspark.sql.DataFrame
        DataFrame to display. Should be small enough to fit in driver
        memory (calls ``.toPandas()`` internally).
    title : str
        Header line printed before the table.

    Returns
    -------
    None
        Side effect only — writes to the configured logger.

    Raises
    ------
    ImportError
        If the optional ``tabulate`` dependency is not installed. The
        error message names the ``pip install`` command that unblocks
        the call site.
    """
    if tabulate is None:
        raise ImportError("tabulate is required for print_debug_table: pip install tabulate")
    # #2323 engine-bypass exemption: duck-typed .toPandas() materialisation
    # (no pyspark import required). Routing through SparkEngine().to_pandas()
    # would hard-couple this to pyspark for zero gain. See INVARIANTS.md.
    pdf = spark_df.toPandas()
    table_str = tabulate(pdf, headers='keys', tablefmt='psql', showindex=False)
    log_info(title)
    log_info(f'\n{title}:\n')
    log_info(table_str)
    log_info('\n')


walkability_config = {'Trivial': {'max': 100, 'label': 'Trivial (<100m)'},
    'Tolerable': {'min': 100, 'max': 250, 'label': 'Tolerable (100-250m)'},
    'Moderate': {'min': 250, 'max': 400, 'label': 'Moderate (250-400m)'},
    'Borderline': {'min': 400, 'max': 500, 'label': 'Borderline (400-500m)'
    }, 'Outside': {'min': 500, 'label': 'Outside (>500m)'}}


def compute_walkability(distance) -> Optional[Dict[str, str]]:
    """Bucket a distance-in-meters into a walkability grade label.

    Used to classify how far one place is from another in pedestrian
    terms — the thresholds come from urban-planning literature:
    Trivial (<100m), Tolerable, Moderate, Borderline, Outside (>500m).
    Returns a ``{"grade": ..., "label": ...}`` dict, or ``None`` when
    *distance* is ``None`` (so the caller's ``.withColumn(... apply
    udf)`` produces a null instead of crashing).

    The actual thresholds live in ``walkability_config`` above for
    audit / per-deployment tweaking.
    """
    if distance is None:
        return None
    if distance < walkability_config['Trivial']['max']:
        return {'grade': 'Trivial', 'label': walkability_config['Trivial']['label']}
    elif distance < walkability_config['Tolerable']['max']:
        return {'grade': 'Tolerable', 'label': walkability_config['Tolerable']['label']}
    elif distance < walkability_config['Moderate']['max']:
        return {'grade': 'Moderate', 'label': walkability_config['Moderate']['label']}
    elif distance < walkability_config['Borderline']['max']:
        return {'grade': 'Borderline', 'label': walkability_config['Borderline']['label']}
    else:
        return {'grade': 'Outside', 'label': walkability_config['Outside']['label']}


# UDF creation moved to function level to avoid module-level PySpark dependency
# new_walkability_udf = F.udf(compute_walkability, MapType(StringType(), StringType()))


def validate_geometry(df, geom_col, step_name):
    """
    Validates a single geometry column.

    Parameters:
    - df (DataFrame): Spark DataFrame containing geometry data.
    - geom_col (str): Name of the geometry column to check.
    - step_name (str): Label for the debug output.
    """
    log_info(f'Validating geometry in step: {step_name} for column: {geom_col}'
        )
    select_columns = []
    if 'postal_code' in getattr(df, 'columns', []):
        select_columns.append('postal_code')
    select_columns.extend([geom_col, expr(
        f'typeof({geom_col})').alias('geometry_type'), expr(
        f'ST_SRID({geom_col})').alias('srid')])
    validation_df = df.select(*select_columns)
    validation_df.show(10, truncate=False)
    log_info(f"Completed validation for '{geom_col}' in step: {step_name}")
    return df


def backup_full_dataframe(df, step_name: str) -> None:
    """Persist an intermediate DataFrame snapshot for post-run inspection.

    A debug-mode helper: long Spark pipelines occasionally need an
    out-of-band snapshot of an intermediate frame (the canonical
    ``.cache()`` lives in memory and dies with the job). This writes
    the snapshot to ``DEBUG_SUBDIRECTORY/{step_name}_full_persisted``
    in the project's standard results output format (see
    ``RESULTS_OUTPUT_FORMAT`` / ``RESULTS_OUTPUT_DELIMITER``) so it can
    be inspected after the run.

    Parameters
    ----------
    df : pyspark.sql.DataFrame
        DataFrame to snapshot. Wide/deep frames are written in full —
        do not use on frames larger than debug-storage budget.
    step_name : str
        Human-readable label used to build the output directory name.
        Ensure uniqueness across steps in the same run.

    Returns
    -------
    None
        Side effect only — writes to ``DEBUG_SUBDIRECTORY`` and emits a
        confirming INFO log line.
    """
    backup_path = DEBUG_SUBDIRECTORY / f'{step_name}_full_persisted'
    df.write.format(RESULTS_OUTPUT_FORMAT).option('header', 'true').option(
        'delimiter', RESULTS_OUTPUT_DELIMITER).save(str(backup_path))
    log_info(f'{step_name}: Full DataFrame successfully backed up.')


def _hadoop_delete_if_exists(fs, path):
    """Delete a Hadoop path, treating a false return as a failure."""
    if fs.exists(path):
        if not fs.delete(path, True) or fs.exists(path):
            raise OSError(f'Failed to delete Hadoop path: {path.toString()}')


def _hadoop_rename(fs, source, destination):
    """Check both Hadoop's boolean result and rename postconditions."""
    if fs.exists(destination):
        raise FileExistsError(f'Rename destination already exists: {destination.toString()}')
    if not fs.rename(source, destination):
        raise OSError(
            f'Failed to rename {source.toString()} to {destination.toString()}'
        )
    if fs.exists(source) or not fs.exists(destination):
        raise OSError(
            f'Incomplete rename of {source.toString()} to {destination.toString()}'
        )


def _hadoop_data_files(fs, directory):
    """Inventory data files, including partitions but excluding Spark markers."""
    if not fs.exists(directory):
        # Spark creates its output directory; a writer that did not is an error.
        raise FileNotFoundError(f'Writer did not create its output directory: {directory.toString()}')
    if not fs.isDirectory(directory):
        raise OSError(f'Not a staged output directory: {directory.toString()}')
    prefix = directory.toUri().getPath().rstrip('/') + '/'
    files = {}
    statuses = fs.listFiles(directory, True)
    while statuses.hasNext():
        status = statuses.next()
        relative = status.getPath().toUri().getPath()[len(prefix):]
        # Underscore-prefixed partition columns produce valid "_key=value" dirs.
        if any(
            part.startswith('.') or (part.startswith('_') and '=' not in part)
            for part in relative.split('/')
        ):
            continue
        files[relative] = status.getLen()
    if not files:
        raise OSError(f'Spark output contains no data files: {directory.toString()}')
    return files


# Hadoop's non-recursive delete of a non-empty directory raises on several
# filesystems (PathIsNotEmptyDirectoryException, or an IOException whose
# message says so) instead of returning False.
_NOT_EMPTY_DIRECTORY_MARKERS = ('pathisnotemptydirectory', 'not empty', 'non-empty', 'non empty')
# A non-empty-directory refusal carries one of these errno values when it
# surfaces as a Python OSError (ENOTEMPTY is 39 on Linux, 66 on BSD/macOS, so
# the symbolic names cover both without a hard-coded number).
_NOT_EMPTY_DIRECTORY_ERRNOS = (errno.ENOTEMPTY, errno.EEXIST)
# A permission/access failure is never a non-empty refusal.
_PERMISSION_DENIED_ERRNOS = (errno.EACCES, errno.EPERM)
# When no errno is available (JVM exceptions, bare messages), these words in
# the class name or message mark a permission failure. Its pathname can
# contain 'not empty' (e.g. a directory literally named that), so it must be
# excluded before the non-empty word search runs.
_PERMISSION_DENIED_MARKERS = (
    'accesscontrolexception', 'accessdeniedexception', 'permission denied')


def _is_not_empty_directory_error(error) -> bool:
    """True only for the 'directory is not empty' refusal of a non-recursive delete.

    Decide by ``errno`` first, so a permission failure whose pathname happens
    to contain words like 'not empty' is never read as a benign refusal
    (which would turn a cleanup error into a silent success). The word search
    is a fallback for JVM exceptions and bare OSErrors that reach Python
    without a recognised ``errno``.
    """
    error_errno = getattr(error, 'errno', None)
    if error_errno in _NOT_EMPTY_DIRECTORY_ERRNOS:
        return True
    if error_errno in _PERMISSION_DENIED_ERRNOS:
        return False
    texts = [type(error).__name__, str(error)]
    java_exception = getattr(error, 'java_exception', None)
    if java_exception is not None:
        texts += [str(java_exception.getClass().getName()), str(java_exception.getMessage())]
    text = ' '.join(texts).lower()
    if any(marker in text for marker in _PERMISSION_DENIED_MARKERS):
        return False
    return any(marker in text for marker in _NOT_EMPTY_DIRECTORY_MARKERS)


def _hadoop_remove_dir_if_empty(fs, directory, description: str = 'staging directory',
        local_path: Optional[str] = None) -> bool:
    """Hadoop's ``os.rmdir``: remove ``directory`` only if it is empty.

    ``fs.delete(directory, False)`` refuses a non-empty directory, by
    returning False or by raising a 'not empty' error depending on the
    filesystem. Either way the directory holds someone else's content and is
    left in place. Any other error propagates. Returns True if removed.

    When ``local_path`` is given (the directory is on the driver's local
    disk), remove it with ``os.rmdir`` instead. Hadoop's non-recursive delete
    of a local directory lists it first and, if the listing is empty, calls
    ``FileUtil.fullyDelete``, which recurses: a child another writer creates
    between the list and the delete is removed too, breaking the guarantee
    that another writer's content stays. ``os.rmdir`` removes only an empty
    directory in one step and never recurses; its ``ENOTEMPTY``/``EEXIST``
    refusal is treated as the non-empty case, and a missing directory (already
    removed) as not-removed, exactly as before.
    """
    if local_path is not None:
        if os.path.islink(local_path):
            # A symlink is never an empty directory to remove here. The caller
            # has already rejected every symlink destination except one to a
            # non-empty directory, which must be moved aside as a backup, not
            # deleted; leave it in place for that rename.
            removed = False
        else:
            try:
                os.rmdir(local_path)
                removed = True
            except FileNotFoundError:
                removed = False
            except OSError as error:
                if error.errno not in _NOT_EMPTY_DIRECTORY_ERRNOS:
                    raise
                removed = False
    else:
        try:
            removed = fs.delete(directory, False)
        except (OSError, _Py4JError) as error:
            if not _is_not_empty_directory_error(error):
                raise
            removed = False
    if not removed:
        log_warning(f'Left {description} {directory.toString()} in place: '
            'it is not empty or was already removed')
    return removed


def _driver_local_path(path: str) -> str:
    """The driver-local spelling of a ``file:`` or scheme-less path string."""
    text = str(path)
    if text.lower().startswith('file:'):
        # Strip only the scheme and authority, as Hadoop does: '#' and '?'
        # are part of the path, not a fragment or query.
        return re.sub(r'^file:(//[^/]*)?', '', text, flags=re.IGNORECASE) or '/'
    return text


# POSIX NAME_MAX on the common filesystems (ext4, xfs, tmpfs, HDFS). Staging
# derives the hidden sibling ``.<name>_staging_<32hex>`` and backup
# ``<name>_backup_<32hex>`` from the destination's final path component, which
# adds up to 42 characters; a destination name near this limit would make those
# auxiliary names exceed it and fail the write mid-flight (#2076 item 2).
_MAX_STAGED_NAME_COMPONENT = 255
_STAGED_NAME_OVERHEAD = len('.') + len('_staging_') + 32  # the longest suffix (the sibling)


def atomic_write_with_staging(df: "DataFrame", final_destination: str,
    staging_directory: str, file_format: str='csv', delimiter: str=',',
    header: bool=True, mode: str='overwrite', keep_backup: bool=True) -> None:
    """Publish staged Spark output using its Hadoop filesystem.

    Resolve both paths with the Hadoop configuration of the DataFrame's
    JVM-backed Spark session, as ``df.write.save`` does: the SparkContext's
    configuration plus settings made on that session (for example with
    ``spark.conf.set``). Scheme-less paths therefore use the session's
    default filesystem (``fs.defaultFS``), and per-session filesystem
    settings such as credentials apply. Write ``df`` to a new child of
    ``staging_directory`` that this call owns, then rename that whole staged
    directory to the destination. A non-empty existing destination is first
    renamed to a unique sibling backup, which is kept; an empty destination
    directory is removed first and replaced without a backup. Verify nonempty
    data files before and after promotion. On promotion failure, remove
    incomplete output and restore the previous destination. Existing
    contents of ``staging_directory`` are never deleted or published (#1840).

    This is not a transaction: readers may see a brief absence of the
    destination between the backup rename and the publishing rename, and, when
    an existing EMPTY destination is being replaced, between its removal and the
    publishing rename (an empty destination is removed and replaced without a
    backup). How much of it is atomic depends on the filesystem class:

    * HDFS publishes by renaming the staged directory to the destination,
      which is atomic within one HDFS namespace.
    * On the local filesystem (``file:``) the staged output is first moved
      into a hidden sibling of the destination, ``.<name>_staging_<uuid4hex>``
      in the destination's own directory. When the staging directory is on
      another mount, Hadoop's local rename falls back to copying file by
      file, and that copy lands only in the hidden sibling. The destination is
      then replaced by a rename within its own directory, so a reader never
      sees it partially published, and a copy failure leaves it untouched.
    * Object stores such as S3A, GCS and Azure Blob implement a directory
      rename as a copy of every object followed by a delete. Promotion there
      is NOT atomic: readers can see a partially published destination, and a
      failure part-way leaves partial output that recovery then tries to
      remove. Directories are key prefixes there, so whether this call
      "created" the staging directory is a weak notion (see below).
    * For any other filesystem, check whether its ``rename`` is atomic.

    Recovery requires a functioning filesystem. If recovery fails, raise and
    retain the backup for manual repair. On a store whose rename is a copy
    followed by deletes, a failure while the previous destination is being
    moved aside, or while it is being put back, can leave the previous data
    split between the destination and ``<destination>_backup_<id>``. Nothing
    is deleted and the error names both paths; check both before retrying.
    Callers must serialize writes to the destination. Process termination or
    concurrent writers to the same destination cannot be recovered here.

    Parameters
    ----------
    df : pyspark.sql.DataFrame
        DataFrame with a JVM-backed Spark session (Spark Connect is unsupported).
    final_destination : str
        Target path where the completed output should live. Whether an
        existing destination is replaced depends on ``mode``. It must be on
        the same Hadoop filesystem as ``staging_directory``, must not be the
        staging directory or contain it, and must not lie inside this call's
        staging child. Paths are compared fully qualified, so a trailing
        slash or a ``..`` spelling does not hide an overlap. A destination
        inside ``staging_directory`` (beside the child) is allowed. The
        overlap check compares path spellings; on the local filesystem it
        additionally resolves directory symlinks and rechecks containment, so
        a staging directory reached through a link into the destination is
        rejected before anything is moved. On other filesystems only the
        spellings are compared.
    staging_directory : str
        Parent directory for the staging write, on the same Hadoop filesystem
        and with the same URI rules as ``df.write.save``. Each call writes
        into its own new child, ``staging_{uuid4hex}``, and removes only that
        child on success and on failure. Existing contents of
        ``staging_directory`` are never deleted and are never published to
        ``final_destination``. If this call created ``staging_directory``,
        it removes the directory afterwards only when it is empty, with a
        non-recursive delete (Hadoop's ``os.rmdir``; anything another writer
        put there stays). On the local filesystem "created" is decided by
        ``os.makedirs`` itself; Hadoop has no exclusive mkdir, so elsewhere it
        is an existence check before ``mkdirs``, which a concurrent creator
        can race (the non-recursive delete still never removes their files).
        A directory that already existed, including one built by
        :func:`create_unique_staging_directory`, is left in place, empty,
        after each call; remove it yourself. For the same reason, when two
        calls share one freshly created ``staging_directory``, only the call
        that created it removes it, and only if empty at that moment; if the
        other call's child is still present the root is left in place and the
        cleanup warning names it, so a now-empty shared root can remain for the
        caller to remove (#2037 item 2). A scheme-less path here is
        looked up through ``fs.defaultFS``, unlike
        :func:`create_unique_staging_directory`, which creates scheme-less
        paths on the driver's local disk; on a cluster, build the staging
        path from a fully qualified URI.
    file_format : str
        Spark output format, default ``'csv'``; also accepts parquet, JSON and
        other formats supported by the Spark writer.
    delimiter : str
        CSV field delimiter, default ``','``. Ignored for other formats.
    header : bool
        Include the CSV header, default ``True``. Ignored for other formats.
    mode : str
        Save mode, case-insensitive, applied to ``final_destination`` (the
        staging write always goes to a fresh path). ``'overwrite'``
        (default) and ``'append'`` replace an existing destination; a
        non-empty one is first renamed to ``<name>_backup_<uuid>``, which is
        kept, and an empty one is removed and replaced without a backup (if
        publishing then fails it is put back, on the local filesystem with
        its previous permissions). A destination that is a file, or on the
        local filesystem a symbolic link that is not a link to a non-empty
        directory, raises ``NotADirectoryError`` before anything is published
        and is left untouched. A destination spelled with ``..`` is published
        at its lexical reading, as Spark resolves it, even where the
        operating system would resolve it through a symbolic link to another
        directory. ``'append'`` does not
        merge into the destination. ``'error'``/``'errorifexists'`` raise
        ``FileExistsError`` if the destination exists, before anything is
        written. ``'ignore'`` returns without writing if it exists. The
        destination's existence is read through its Hadoop filesystem, which
        resolves ``..`` lexically (as Spark does); on the local filesystem
        the one the OS resolves, including through symlinks, also counts.
        Any other value, including ``'default'`` and ``None`` (which Spark
        reads as errorifexists), raises ``ValueError`` before anything is
        checked or written. The refusing modes check the destination once
        before the write and again immediately before publication, so a
        concurrent writer that creates the destination during the Spark job
        is still refused (``'error'``/``'errorifexists'`` raise
        ``FileExistsError``; ``'ignore'`` discards the staged output and
        returns). The re-check narrows but does not close the race: it is not
        an atomic compare-and-swap, so a creator between the re-check and the
        final rename is not caught. The validated mode is passed to
        ``df.write.mode(...)`` for the staging write, where on a fresh path
        it has no further effect.
    keep_backup : bool
        Default ``True``: when a non-empty destination is renamed aside to
        ``<name>_backup_<uuid>`` (overwrite/append), that backup is kept
        indefinitely, as before. Pass ``False`` to remove the backup once the
        new output has been promoted and verified (#2059). The removal happens
        only on success, after the post-promotion verification above; a failed
        or refused promotion still restores the backup regardless of this flag,
        so ``keep_backup=False`` never leaves the destination missing. If the
        backup cannot be removed, the published output is kept and the retained
        backup path is logged rather than raising. Has no effect when the
        destination was empty or absent (no backup is taken).

    Returns
    -------
    None
        Side effect only; success is logged after verified nonempty promotion.

    Raises
    ------
    ValueError
        ``mode`` is not a string naming one of the five save modes above
        (case-insensitive), for example ``'default'``, ``None`` or ``''``;
        raised before anything is checked or written. Also raised, before
        anything is written, when staging and destination are on different
        filesystems or overlap as described under ``final_destination``, or
        when the destination's final path component is long enough that the
        derived ``.<name>_staging_<uuid>`` / ``<name>_backup_<uuid>`` names
        would exceed the 255-character filesystem component limit (NAME_MAX);
        the message names the limit. Shorten the final path component.
    FileExistsError
        ``final_destination`` exists (checked before the write, and re-checked
        before publication) and ``mode`` is ``'error'`` or ``'errorifexists'``;
        or ``staging_directory`` exists but is not a directory. Nothing is
        written in either case. This differs deliberately from the sibling
        writers :func:`write_df_to_parquet` and the CSV export, which let
        Spark's ``pyspark.sql.utils.AnalysisException`` propagate for an
        existing destination (#2037 item 3): this function owns the
        destination's lifecycle (staging, backup, promotion, recovery) rather
        than delegating the write to Spark, so it raises the standard-library
        ``FileExistsError`` that matches that higher-level contract and does
        not require callers to import a Spark type. Callers that catch both
        should handle ``FileExistsError`` here and ``AnalysisException`` there.
    FileNotFoundError
        The writer did not create its output directory. Spark creates it; a
        custom writer must too.
    NotADirectoryError
        ``mode`` is ``'overwrite'`` or ``'append'`` and ``final_destination``
        is a file, or on the local filesystem a symbolic link that is not a
        link to a non-empty directory. Raised after the staging write and
        before anything is published; the destination is left untouched.
    OSError
        The staged output contains no data files (only markers such as
        ``_SUCCESS``, or nothing); a Hadoop mutation returns False; a rename
        reports success but is incomplete; or promoted data differs from the
        staged file names and sizes. On object stores a failure part-way
        through the copy-based rename can leave partial output before
        recovery runs. A destination parent that cannot be written also
        surfaces here: the publish into it fails with ``PermissionError`` (an
        ``OSError`` subclass, so ``except OSError`` catches it) and the
        destination is left uncreated.
    py4j.protocol.Py4JJavaError
        A Hadoop call raises in the JVM, for example when the local copy
        into the hidden sibling fails part-way (an unreadable part file);
        the Java exception is not converted to ``OSError``. The destination
        is then untouched and the hidden sibling is removed. Callers that
        catch only ``OSError`` do not catch it.
    RuntimeError
        No JVM-backed Spark session is available (Spark Connect is
        unsupported), or recovery fails, including when a rename that is not
        atomic moved the previous destination to its backup only part-way. A
        recovery error identifies the destination and the retained backup
        path and chains the recovery cause. This holds when promotion was
        interrupted too: after a ``KeyboardInterrupt`` or ``SystemExit``
        during promotion, a recovery that fails or cannot proceed, including
        the part-way backup case, raises this ``RuntimeError`` and not the
        interrupt, which stays in the exception chain as the recovery
        error's context.
    Exception
        Spark write and Hadoop API exceptions otherwise propagate unchanged.
        Staging cleanup errors are logged without masking the primary
        failure; after a successful publish, an error removing a staging
        directory this call created propagates, except the filesystem's
        'directory is not empty' refusal, which leaves it in place.
    """
    # Spark writes into a fresh child path below, so it never sees an existing
    # directory; honour the save mode at the final destination instead.
    # Reject anything else first: Spark reads 'default' (and pyspark reads
    # None) as errorifexists, which a fresh child path would never refuse.
    if not isinstance(mode, str) or mode.lower() not in (
            'append', 'overwrite', 'ignore', 'error', 'errorifexists'):
        raise ValueError(
            f"Invalid Spark write mode {mode!r}; expected one of "
            "['append', 'error', 'errorifexists', 'ignore', 'overwrite']"
        )
    mode_key = mode.lower()
    try:
        spark = df.sparkSession
        hadoop_path = spark._jvm.org.apache.hadoop.fs.Path
        # The session's Hadoop configuration, as df.write.save uses: the
        # context's configuration plus settings made on this session.
        conf = spark._jsparkSession.sessionState().newHadoopConf()
    except AttributeError as error:
        raise RuntimeError('A JVM-backed Spark session is required') from error

    staging_root = hadoop_path(str(staging_directory))
    final = hadoop_path(str(final_destination))
    fs = staging_root.getFileSystem(conf)
    final_fs = final.getFileSystem(conf)
    if fs.getUri().toString() != final_fs.getUri().toString():
        raise ValueError('Staging and destination must use the same filesystem')
    # Qualified paths are normalised (scheme, authority, '..', trailing '/'),
    # so every comparison below sees the paths Spark and Hadoop will use.
    staging_root, final = fs.makeQualified(staging_root), fs.makeQualified(final)
    is_local_fs = urllib.parse.urlsplit(fs.getUri().toString()).scheme.lower() == 'file'

    if mode_key in ('error', 'errorifexists', 'ignore'):
        exists = fs.exists(final)
        if is_local_fs and not exists:
            local_final = _driver_local_path(final_destination)
            if not os.path.isabs(local_final):
                # A relative destination resolves against Hadoop's working
                # directory (the JVM's cwd), not Python's. Anchor the raw
                # spelling there before the lexical checks so a stray path
                # under a different Python cwd can neither make a refusing
                # mode skip the write nor reject it. Keep the raw spelling so
                # the '..' and symlink checks below still apply to it.
                working = _driver_local_path(fs.getWorkingDirectory().toUri().getPath())
                local_final = os.path.join(working, local_final)
            exists = (
                os.path.lexists(local_final)
                # '<missing>/../x' is absent to the OS until this call creates
                # '<missing>'; Spark resolves '..' lexically, so look there too.
                or os.path.lexists(os.path.normpath(local_final))
                # A dangling link to the staging directory makes 'link/../x'
                # unresolvable until this call creates its target; resolve the
                # link's target textually to find the path it will name.
                or os.path.lexists(os.path.realpath(local_final)))
        if exists:
            if mode_key == 'ignore':
                log_info(f"{final_destination} already exists; mode='ignore' leaves it "
                    'untouched and writes nothing')
                return
            raise FileExistsError(
                f'{final_destination} already exists and mode={mode!r} refuses to '
                "replace it; pass mode='overwrite' to replace it"
            )

    # Spark gets the child in the caller's own spelling, as df.write.save would.
    work_directory = f"{str(staging_directory).rstrip('/')}/staging_{uuid.uuid4().hex}"
    work = fs.makeQualified(hadoop_path(work_directory))
    # Never let the destination be, or contain, the staging directory, or sit
    # inside this call's child: promotion and cleanup would then move or
    # delete each other's data. A destination beside the child is fine.
    for ancestor, descendant in ((final, staging_root), (work, final)):
        current = descendant
        while current is not None:
            if ancestor.equals(current):
                raise ValueError('Staging and destination must not overlap')
            current = current.getParent()
    if is_local_fs:
        # The lexical check above compares path spellings; a local directory
        # symlink can still route the staging tree inside the destination
        # without any lexical overlap (e.g. '/alias' -> '/real', staging at
        # '/alias/stg', publishing to '/real'). The backup rename would then
        # move the caller's files out of the aliased staging path. Resolve
        # directory aliases and re-check the same containment, still allowing
        # a destination beside the generated child (#2082).
        real_final = os.path.realpath(_driver_local_path(final.toString()))
        real_staging = os.path.realpath(_driver_local_path(staging_root.toString()))
        real_work = os.path.realpath(_driver_local_path(work.toString()))
        for ancestor, descendant in ((real_final, real_staging), (real_work, real_final)):
            if descendant == ancestor or descendant.startswith(ancestor.rstrip('/') + '/'):
                raise ValueError('Staging and destination must not overlap')

    # Fail early, before writing anything, if the destination's final path
    # component is so long that the derived sibling/backup names would exceed
    # the filesystem component limit: otherwise the write runs and only the
    # later sibling rename fails with a raw 'File name too long' (#2076 item 2).
    destination_name = final.getName()
    if len(destination_name) + _STAGED_NAME_OVERHEAD > _MAX_STAGED_NAME_COMPONENT:
        raise ValueError(
            'Destination name is too long to stage safely: its final path '
            'component, plus the staging/backup suffix staging derives from it, '
            f'would exceed the {_MAX_STAGED_NAME_COMPONENT}-character filesystem '
            'component limit (NAME_MAX). Shorten the final path component.'
        )

    # Never delete caller-owned contents (#1840): write into a unique child
    # path this call owns, and remove the parent only if this call made it.
    if is_local_fs:
        # os.makedirs itself decides ownership: no check-then-create race. It
        # runs on the qualified Hadoop path, the same directory that is
        # removed below, whatever the driver's cwd or a '#' or '?' in the URI.
        local_root = staging_root.toUri().getPath()
        try:
            os.makedirs(local_root)
            created_staging_root = True
        except FileExistsError:
            if not os.path.isdir(local_root):
                raise
            created_staging_root = False
    else:
        # Hadoop has no exclusive mkdir; a concurrent creator can win this
        # race, and the non-recursive delete below still keeps their files.
        if fs.exists(staging_root) and not fs.isDirectory(staging_root):
            raise FileExistsError(
                f'Staging path exists and is not a directory: {staging_root.toString()}'
            )
        created_staging_root = not fs.exists(staging_root)
        if created_staging_root and not fs.mkdirs(staging_root):
            raise OSError(f'Failed to create staging directory: {staging_root.toString()}')

    backup = None
    backup_ready = False
    promotion_started = False
    primary_failed = False
    publish_sibling = None
    try:
        log_info(f'Starting staged write to {final.toString()}')
        log_info(f'Using staging directory: {work.toString()}')
        writer = df.write.mode(mode)
        if file_format.lower() == 'csv':
            writer = writer.format('csv').option('header', str(header).lower()
                ).option('delimiter', delimiter)
        elif file_format.lower() in ('parquet', 'json'):
            writer = writer.format(file_format.lower())
        else:
            writer = writer.format(file_format)
        writer.save(work_directory)
        log_info('Successfully wrote data to staging directory')
        staged_files = _hadoop_data_files(fs, work)
        if not fs.mkdirs(final.getParent()):
            raise OSError(f'Failed to create destination parent: {final.toString()}')
        local_final = final.toUri().getPath() if is_local_fs else None
        if fs.exists(final) and not fs.isDirectory(final):
            # As before #1574: a directory cannot replace a file; leave it.
            raise NotADirectoryError(
                f'{final_destination} exists and is not a directory; it was left untouched'
            )
        if (is_local_fs and os.path.islink(local_final)
                and not (os.path.isdir(local_final) and os.listdir(local_final))):
            # As before #1574: only a link to a non-empty directory is moved
            # aside as the backup; any other link (to an empty directory, to a
            # file, or dangling) is not replaced.
            raise NotADirectoryError(
                f'{final_destination} is a symbolic link that is not a non-empty '
                'directory; it was left untouched'
            )
        removed_empty_destination = False
        empty_destination_mode = None
        publish_source = work
        try:
            if is_local_fs:
                # Hadoop's local rename falls back to a file-by-file copy when
                # rename(2) fails, for example across mounts. Land the output
                # in a hidden sibling of the destination first, so any copy
                # happens where readers do not look and the visible step is a
                # rename within the destination's own directory (#1509).
                # Built from a string: Path(parent, child) would parse a ':'
                # in the destination's name as a URI scheme and raise.
                publish_sibling = hadoop_path(
                    f"{final.getParent().toString().rstrip('/')}/"
                    f'.{final.getName()}_staging_{uuid.uuid4().hex}'
                )
                _hadoop_rename(fs, work, publish_sibling)
                publish_source = publish_sibling
            if mode_key in ('error', 'errorifexists', 'ignore') and fs.exists(final):
                # The pre-write existence check passed, but a concurrent writer
                # can create the destination during the Spark job. Re-check
                # immediately before publication so a refusing mode does not
                # replace a destination that appeared meanwhile (#2037 item 1).
                # This narrows the window to this final rename; it is not an
                # atomic compare-and-swap, so it does not close it.
                if mode_key == 'ignore':
                    log_info(f"{final_destination} was created during the write; "
                        "mode='ignore' leaves it untouched and discards the staged output")
                    return
                raise FileExistsError(
                    f'{final_destination} was created during the write and mode={mode!r} '
                    "refuses to replace it; pass mode='overwrite' to replace it"
                )
            if fs.exists(final):
                # An empty destination is replaced without a backup; a
                # non-empty one is renamed to a backup that is kept.
                if is_local_fs:
                    empty_destination_mode = os.stat(local_final).st_mode & 0o7777
                removed_empty_destination = _hadoop_remove_dir_if_empty(
                    fs, final, 'destination', local_path=local_final)
                if not removed_empty_destination:
                    backup = hadoop_path(
                        f"{final.getParent().toString().rstrip('/')}/"
                        f'{final.getName()}_backup_{uuid.uuid4().hex}'
                    )
                    log_info(f'Backing up existing data to {backup.toString()}')
                    _hadoop_rename(fs, final, backup)
                    backup_ready = True
            promotion_started = True
            _hadoop_rename(fs, publish_source, final)
            if _hadoop_data_files(fs, final) != staged_files:
                raise OSError(f'Promoted files differ from staging: {final.toString()}')
        except BaseException as promotion_error:
            try:
                if backup is not None and fs.exists(backup):
                    # A failed backup rename may still have moved the source.
                    # If it did not, leave the original destination untouched.
                    if backup_ready or not fs.exists(final):
                        _hadoop_delete_if_exists(fs, final)
                        _hadoop_rename(fs, backup, final)
                    else:
                        # Only a rename that is not atomic gets here: an object
                        # store's copy-and-delete, or Hadoop's local copy
                        # fallback when rename(2) fails. Both paths exist and
                        # either may be incomplete, or both may be complete.
                        raise OSError(
                            'The backup rename stopped part-way; the previous data '
                            f'may be split between {final.toString()} and '
                            f'{backup.toString()}')
                elif promotion_started:
                    _hadoop_delete_if_exists(fs, final)
                if removed_empty_destination and not fs.exists(final):
                    # Put back the empty destination directory this call removed.
                    if not fs.mkdirs(final):
                        raise OSError(f'Failed to recreate destination: {final.toString()}')
                    if empty_destination_mode is not None:
                        os.chmod(local_final, empty_destination_mode)
            except BaseException as recovery_error:
                backup_location = backup.toString() if backup is not None else 'none'
                raise RuntimeError(
                    f'Promotion failed ({redact_secrets(str(promotion_error))}); recovery failed for '
                    f'{final.toString()}; backup retained at {backup_location}'
                ) from recovery_error
            raise
        if backup is not None:
            if keep_backup:
                log_info(f'Kept the previous destination as {backup.toString()}')
            else:
                # Opt-in cleanup (#2059): remove the backup only now, after the
                # new output has been promoted and verified above. A removal
                # failure keeps the published output and reports the retained
                # backup rather than failing the completed write.
                try:
                    _hadoop_delete_if_exists(fs, backup)
                    log_info(
                        f'Removed the previous destination backup {backup.toString()} '
                        f'after verified promotion'
                    )
                except (OSError, _Py4JError) as backup_cleanup_error:
                    log_warning(
                        f'Promotion succeeded but the backup could not be removed '
                        f'({backup_cleanup_error}); it is retained at '
                        f'{backup.toString()}'
                    )
        log_info(f'Successfully promoted {len(staged_files)} data files to {final.toString()}')
        log_info('Staged write operation completed successfully')
    except BaseException:
        primary_failed = True
        raise
    finally:
        # Only this call's child, and its hidden sibling of the destination,
        # are deleted recursively; the caller's staging directory and
        # anything else in it are never touched.
        for owned in (work, publish_sibling):
            if owned is None:
                continue
            try:
                _hadoop_delete_if_exists(fs, owned)
            except (OSError, _Py4JError) as cleanup_error:
                log_error(f'Error cleaning up staging directory {owned.toString()}: '
                    f'{cleanup_error}')
        if created_staging_root:
            try:
                _hadoop_remove_dir_if_empty(
                    fs, staging_root,
                    local_path=staging_root.toUri().getPath() if is_local_fs else None)
            except (OSError, _Py4JError) as cleanup_error:
                if not primary_failed:
                    raise
                # Never mask the primary failure with a cleanup error.
                log_error(f'Error removing staging directory {staging_root.toString()}: '
                    f'{cleanup_error}')


def create_unique_staging_directory(base_path, operation_name: str = 'operation') -> str:
    """Build a unique staging path; create it only for a driver-local base.

    Parameters
    ----------
    base_path : str or pathlib.Path
        Parent of the staging path. A URI (any scheme of two or more
        characters, with or without ``//authority``: ``s3a://bucket/x``,
        ``hdfs://nn:8020/x``, ``dbfs:/mnt/x``, ``hdfs:/x``, ``file:/x``) is
        returned as a string and nothing is created. As in Hadoop, a leading
        ``name:`` of two or more characters is read as a scheme, so a
        relative ``data:2024/x`` is a URI too. Pass URIs as ``str``: a
        ``pathlib.Path`` drops ``//authority``. A scheme-less path is a
        directory on the **driver's local disk** and must be writable there;
        it is not looked up through ``fs.defaultFS``.
    operation_name : str
        Human-readable label included in the directory name so concurrent
        operations remain distinguishable in logs. Defaults to
        ``'operation'``.

    Returns
    -------
    str
        A unique staging path of the shape
        ``{base_path}/staging_{operation_name}_{uuid4hex}``.

    Raises
    ------
    ValueError
        If ``base_path`` is a URI with no authority or non-root path
        (``s3a://``, ``dbfs:``, ``hdfs:/``, ``file:///``), or a URI held in a
        ``pathlib.Path``.

    Notes
    -----
    Used by :func:`atomic_write_with_staging` to isolate in-progress
    writes from the final destination so partial or failed writes never
    leave a corrupt file at the target path. That function removes only what
    it creates inside this directory. A directory created here (scheme-less
    base) is therefore left in place, empty, after each call; remove it, for
    example with ``os.rmdir``. For a URI base nothing is created here, so
    :func:`atomic_write_with_staging` creates the directory itself and
    removes it again afterwards if it is empty.

    For a URI ``base_path`` the path string is built directly, preserving the
    scheme, any ``//authority`` and the original slashes, and **no directory
    is created on the driver**. Creating it with local ``os``/``pathlib``
    would materialise a literal local ``s3a:/bucket/...`` or ``dbfs:/...``
    tree and never touch the cluster filesystem. The caller's Spark/Hadoop
    write creates it on the correct filesystem.

    A scheme-less ``base_path`` is created eagerly on the driver's local
    disk. On a cluster where ``fs.defaultFS`` is HDFS or DBFS, a path such as
    ``/warehouse/_staging`` is therefore *not* the cluster path that
    :func:`atomic_write_with_staging` would use; pass a fully qualified URI
    (``hdfs://...``, ``dbfs:/...``, ``s3a://...``) for cluster staging. A
    one-letter scheme (``C:/staging``) is a Windows drive and stays local.
    """
    base = str(base_path)
    suffix = f'staging_{operation_name}_{uuid.uuid4().hex}'
    if re.match(r'^[A-Za-z][A-Za-z0-9+.-]+:', base):
        if isinstance(base_path, pathlib.PurePath):
            # Path() collapses 's3a://bucket' to 's3a:/bucket', losing the authority.
            raise ValueError(
                f"Staging base {base!r} is a URI held in a pathlib.Path, which drops "
                "'//authority'; pass the URI as a str"
            )
        # URI path, with or without //authority: string-join only, no mkdir.
        if re.fullmatch(r'[A-Za-z][A-Za-z0-9+.-]+:/*', base):
            raise ValueError(
                f"Staging base URI {base!r} has no authority or non-root path; "
                "pass a base such as 's3a://bucket/_staging' or 'dbfs:/mnt/_staging'"
            )
        return f"{base.rstrip('/')}/{suffix}"
    staging_dir = Path(base) / suffix
    staging_dir.mkdir(parents=True, exist_ok=True)
    return str(staging_dir)
