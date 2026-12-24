"""
Pure-Python services for building demographic time series.

Ports the core logic from django/services/timeseries_service.py to work
with DataFrames and TemporalDataStore instead of Django ORM.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:
    import pandas as pd
    from .store import TemporalDataStore

from ..schemas.demographics import (
    DemographicSnapshotSchema,
    DemographicTimeSeriesSchema,
)

__all__ = [
    'TemporalDemographicService',
    'TemporalTimeseriesBuilder',
    'TimeseriesBuildResult',
]

log = logging.getLogger(__name__)


@dataclass
class TimeseriesBuildResult:
    """Result of a time-series build run."""

    variable_code: str
    geography_type: str
    records_created: int = 0
    records_skipped: int = 0
    errors: list[str] = field(default_factory=list)

    @property
    def total_processed(self) -> int:
        return self.records_created + self.records_skipped

    @property
    def success(self) -> bool:
        return len(self.errors) == 0


class TemporalTimeseriesBuilder:
    """Pure-Python equivalent of django/services/timeseries_service.py.

    Builds DemographicTimeSeriesSchema instances from snapshot DataFrames,
    computing the same statistics (mean, std_dev, CAGR, trend_direction)
    as the Django service.

    Example:
        builder = TemporalTimeseriesBuilder(store=store, dataset='acs5')
        results = builder.build(
            variables=['B01001_001E'],
            years=[2015, 2016, 2017, 2018, 2019, 2020],
            geography_type='tract',
        )
    """

    def __init__(
        self,
        store: Optional["TemporalDataStore"] = None,
        dataset: str = "acs5",
    ) -> None:
        self.store = store
        self.dataset = dataset

    def build(
        self,
        variables: list[str],
        years: list[int],
        geography_type: str,
        snapshots_df: Optional["pd.DataFrame"] = None,
    ) -> list[TimeseriesBuildResult]:
        """Build time-series schemas from snapshot data.

        Args:
            variables: Census variable codes (e.g. ['B01001_001E'])
            years: Years to include in the series
            geography_type: Geography level name
            snapshots_df: Pre-loaded snapshots DataFrame with columns:
                boundary_id, year, values (dict column), moe_values (dict column).
                If None, loads from self.store. Snapshots keep the Census API
                names (see ``TemporalDemographicService.build_snapshots``), so
                the MOE of an ACS estimate ``..._NNNE`` is looked up under
                ``..._NNNM``; if that key is absent, under the variable's own
                code, for snapshots that key MOEs by estimate. A stored MOE
                that is not a usable margin (text such as ``"***"``, or a
                negative Census jam value) is reported as ``None``, with one
                warning per call naming the variables affected; a numeric
                string is coerced.

        Returns:
            List of TimeseriesBuildResult (one per variable), with
            created DemographicTimeSeriesSchema instances accessible
            via result.series. A missing stored year fails every requested
            variable with an error per year and creates no series.
        """
        import pandas as _pd

        years_sorted = sorted(years)

        if snapshots_df is None:
            if self.store is None:
                raise ValueError(
                    "Either snapshots_df or a store must be provided"
                )
            frames = []
            missing_years = []
            for y in years_sorted:
                try:
                    df = self.store.load_demographics(
                        geography_type, year=y, dataset=self.dataset
                    )
                    frames.append(df)
                except FileNotFoundError:
                    missing_years.append(y)
            if missing_years or not frames:
                return [
                    TimeseriesBuildResult(
                        variable_code=v, geography_type=geography_type,
                        errors=[f"Missing snapshot year {y} for {geography_type}"
                                for y in missing_years]
                        or [f"No snapshot data found for {geography_type}"],
                    )
                    for v in variables
                ]
            snapshots_df = _pd.concat(frames, ignore_index=True)

        results = []
        # Grouped once, on the first variable, and reused for every variable,
        # instead of filtering the whole frame per boundary per variable (#1891).
        boundary_ids = None
        boundary_positions: list[list[int]] = []
        unusable_moe_count = 0
        unusable_moe_variables: list[str] = []
        for variable in variables:
            # build_snapshots keeps API names: an estimate ``..._NNNE`` has its
            # MOE under ``..._NNNM`` (#1477). Other names keep their own key.
            moe_keys = (
                [variable[:-1] + "M", variable] if variable.endswith("E") else [variable]
            )
            result = TimeseriesBuildResult(
                variable_code=variable,
                geography_type=geography_type,
            )
            series_list: list[DemographicTimeSeriesSchema] = []

            if boundary_ids is None:
                boundary_ids = snapshots_df["boundary_id"].unique()
                boundary_positions = self._positions_by_boundary(
                    snapshots_df, boundary_ids
                )
            for bid, positions in zip(boundary_ids, boundary_positions):
                # A missing id (None/NaN) gets no positions and so no rows, as
                # the previous ``== bid`` filter matched none for it.
                bid_rows = snapshots_df.take(positions)

                values_by_year: dict[int, float | int] = {}
                moe_by_year: dict[int, float | int] = {}

                for _, row in bid_rows.iterrows():
                    raw_yr = row["year"]
                    if raw_yr is None or (isinstance(raw_yr, float) and raw_yr != raw_yr):
                        continue
                    yr = int(raw_yr)
                    if yr not in years_sorted:
                        continue
                    vals = row.get("values", {})
                    if isinstance(vals, dict) and variable in vals:
                        val = vals[variable]
                        if val is not None:
                            values_by_year[yr] = val
                            moe_vals = row.get("moe_values", {})
                            if isinstance(moe_vals, dict):
                                for key in moe_keys:
                                    if key in moe_vals:
                                        moe_by_year[yr] = moe_vals[key]
                                        break

                if len(values_by_year) < 2:
                    result.records_skipped += 1
                    continue

                s_years = sorted(values_by_year.keys())
                s_values = [values_by_year[y] for y in s_years]
                s_moe, unusable = self._usable_moe_list(
                    [moe_by_year.get(y) for y in s_years]
                )
                if unusable:
                    unusable_moe_count += unusable
                    if variable not in unusable_moe_variables:
                        unusable_moe_variables.append(variable)

                mean_val = sum(s_values) / len(s_values)
                std_dev = self._std_dev(s_values, mean_val)
                elapsed_years = s_years[-1] - s_years[0]
                cagr = self._cagr(s_values[0], s_values[-1], elapsed_years)
                trend = self._trend_direction(s_values)

                ts = DemographicTimeSeriesSchema(
                    boundary_type=geography_type,
                    boundary_id=str(bid),
                    variable_code=variable,
                    dataset=self.dataset,
                    start_year=s_years[0],
                    end_year=s_years[-1],
                    years=s_years,
                    values=s_values,
                    moe_values=s_moe,
                    mean_value=mean_val,
                    std_dev=std_dev,
                    cagr=cagr,
                    trend_direction=trend,
                )
                series_list.append(ts)
                result.records_created += 1

            result.series = series_list  # type: ignore[attr-defined]
            results.append(result)
            log.info(
                "Timeseries %s: created=%d, skipped=%d",
                variable, result.records_created, result.records_skipped,
            )

        if unusable_moe_count:
            log.warning(
                "%d MOE values were not usable margins (non-numeric, such as "
                "the Census annotation '***', or a negative Census jam value) "
                "and are reported as None in the series of: %s",
                unusable_moe_count, ", ".join(unusable_moe_variables),
            )
        return results

    @staticmethod
    def _usable_moe_list(raw: list[Any]) -> tuple[list[Any], int]:
        """Apply the shared usable-MOE rule to one series' stored MOEs.

        Uses the same rule as the crosswalk processor
        (``siege_utilities.geo._acs_moe.usable_moe``): a numeric string is
        coerced to a float; a non-numeric value or a negative Census jam value
        becomes ``None``. A usable number keeps its stored value and type.
        Returns the MOE list and how many stored values were unusable.
        """
        import pandas as _pd

        from .._acs_moe import usable_moe

        stored = _pd.Series(raw, dtype=object)
        usable = usable_moe(stored)
        moe: list[Any] = []
        for original, number in zip(raw, usable.tolist()):
            if math.isnan(number):
                moe.append(None)
            elif isinstance(original, (int, float)) and not isinstance(original, bool):
                moe.append(original)
            else:
                moe.append(number)
        return moe, int((stored.notna() & usable.isna()).sum())

    @staticmethod
    def _positions_by_boundary(
        snapshots_df: "pd.DataFrame", boundary_ids: Any
    ) -> list[list[int]]:
        """Row positions for each entry of ``boundary_ids``, in frame order.

        One pass over the ``boundary_id`` column replaces a full-frame filter
        per boundary. ``pd.factorize`` (unsorted) groups equal ids with the
        same hash-table equivalence ``unique()`` uses and gives missing ids
        (None/NaN) no group. Each entry of ``boundary_ids`` is matched to its
        group with ``Index.get_indexer`` (pandas' own lookup, so numpy and
        pandas scalar types of the same id match); a missing id matches no
        group and gets an empty list. Only integer positions are kept; callers
        ``take()`` them, which keeps the frame's columns and dtypes exactly as
        the previous boolean-filtered sub-frame did.

        Supported id dtypes include int64 and nullable ``Int64``, float (with
        NaN), ``bool``, ``object``/``string`` (with ``pd.NA``), tz-naive and
        tz-aware datetimes, and ``category`` (including unused categories); the
        row index need not be unique or default. For exotic ids where
        ``get_indexer`` cannot build a usable index — concretely overlapping
        ``Interval`` ids — this falls back to the previous per-id elementwise
        ``==`` match so the
        result matches the old loop rather than raising an internal pandas
        error (#1897). Tuple ids are grouped by equality (``factorize``), not
        compared element-wise as a bare ``== tuple`` once did.
        """
        import numpy as _np
        import pandas as _pd

        codes, uniques = _pd.factorize(snapshots_df["boundary_id"], sort=False)
        groups: list[list[int]] = [[] for _ in range(len(uniques))]
        for pos, code in enumerate(codes):
            if code >= 0:
                groups[code].append(pos)
        try:
            group_of_id = _pd.Index(uniques).get_indexer(boundary_ids)
        except _pd.errors.InvalidIndexError:
            # Exotic id types can make the uniques Index unindexable — concretely
            # overlapping Interval ids, where IntervalIndex.get_indexer raises.
            # Fall back to the previous per-id elementwise ``==`` match, which
            # these cases worked under, instead of surfacing an internal pandas
            # error (#1897). The fallback preserves the old semantics exactly,
            # including duplicate matches across equal scalars. (A general guard
            # for any InvalidIndexError, not just the interval case.)
            column = snapshots_df["boundary_id"]
            return [
                list(_np.flatnonzero(_np.asarray(column == bid, dtype=bool)))
                for bid in boundary_ids
            ]
        return [groups[g] if g >= 0 else [] for g in group_of_id]

    @staticmethod
    def _std_dev(values: list, mean: float) -> float:
        """Population standard deviation (matches Django TimeseriesService)."""
        if len(values) < 2:
            return 0.0
        variance = sum((v - mean) ** 2 for v in values) / len(values)
        return math.sqrt(variance)

    @staticmethod
    def _cagr(
        start_value: float, end_value: float, periods: int
    ) -> float | None:
        """Compound annual growth rate as a **fraction** per year.

        ``0.0096`` means 0.96%/yr. This is the unit stored in the
        ``DemographicTimeSeries.cagr`` FloatField and matches
        :meth:`TimeseriesService._cagr`. It differs by a factor of 100 from
        :func:`siege_utilities.geo.timeseries.change_metrics._calculate_cagr`,
        whose ``*_cagr_<start>_<end>`` column is a **percentage** (#1890).
        """
        if periods <= 0 or start_value <= 0:
            return None
        ratio = end_value / start_value
        if ratio < 0:
            # A negative end (for example a raw Census sentinel such as
            # -666666666) makes the fractional power a complex number the cagr
            # FloatField cannot store, so CAGR is undefined. Mirrors
            # TimeseriesService._cagr, which the docstring says this matches
            # (#1923 b).
            return None
        try:
            return ratio ** (1 / periods) - 1
        except (ZeroDivisionError, ValueError) as exc:
            log.warning("CAGR computation failed: %s", exc)
            return None

    @staticmethod
    def _trend_direction(values: list) -> str:
        """Classify trend (matches Django TimeseriesService)."""
        if len(values) < 2:
            return "stable"
        mid = len(values) // 2
        first_half = sum(values[:mid]) / mid
        second_half = sum(values[mid:]) / (len(values) - mid)
        pct_change = (
            (second_half - first_half) / first_half if first_half != 0 else 0
        )
        if pct_change > 0.05:
            return "increasing"
        elif pct_change < -0.05:
            return "decreasing"
        return "stable"


class TemporalDemographicService:
    """Build demographic snapshots from Census API data.

    Converts raw Census API DataFrames into DemographicSnapshotSchema
    instances and optionally persists them via TemporalDataStore.
    """

    def __init__(
        self,
        store: Optional["TemporalDataStore"] = None,
        api_key: str | None = None,
    ) -> None:
        self.store = store
        self.api_key = api_key

    def build_snapshots(
        self,
        df: "pd.DataFrame",
        geography_type: str,
        year: int,
        dataset: str = "acs5",
        geoid_column: str = "GEOID",
        variable_columns: list[str] | None = None,
    ) -> list[DemographicSnapshotSchema]:
        """Convert a Census API DataFrame to snapshot schema instances.

        Args:
            df: DataFrame from Census API (columns: GEOID + variable codes)
            geography_type: Geography level name
            year: Census/ACS year
            dataset: Census dataset
            geoid_column: Column containing GEOIDs
            variable_columns: Explicit list of variable columns. If None,
                uses all columns except geoid_column and 'NAME'.

        Returns:
            List of DemographicSnapshotSchema instances. ``values`` and
            ``moe_values`` keep the API column names: estimates under
            ``..._NNNE`` and their MOEs under ``..._NNNM``.
        """
        if variable_columns is None:
            exclude = {geoid_column, "NAME", "name", "state", "county", "tract"}
            variable_columns = [
                c for c in df.columns if c not in exclude
            ]

        estimate_cols = [c for c in variable_columns if c.endswith("E")]
        moe_cols = [c for c in variable_columns if c.endswith("M")]

        snapshots = []
        for _, row in df.iterrows():
            geoid = str(row[geoid_column])

            values: dict[str, float | int | str] = {}
            for col in estimate_cols:
                val = row.get(col)
                if val is not None and str(val) != "nan":
                    if hasattr(val, "item"):
                        val = val.item()
                    values[col] = val

            moe_values: dict[str, float | int | str] = {}
            for col in moe_cols:
                val = row.get(col)
                if val is not None and str(val) != "nan":
                    if hasattr(val, "item"):
                        val = val.item()
                    moe_values[col] = val

            snapshot = DemographicSnapshotSchema(
                boundary_type=geography_type,
                boundary_id=geoid,
                year=year,
                dataset=dataset,
                values=values,
                moe_values=moe_values,
            )
            snapshots.append(snapshot)

        return snapshots
