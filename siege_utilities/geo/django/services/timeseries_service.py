"""
Service for populating DemographicTimeSeries from multi-year Census data.

Fetches Census data across multiple years for a given geography level,
computes trend statistics (CAGR, std_dev, trend direction), and bulk-creates
DemographicTimeSeries records.
"""

import logging
import math
import numbers
from dataclasses import dataclass, field
from typing import List, Optional

from siege_utilities.geo.census.variable_registry import _acs_scalar

from ._bulk import bulk_insert_counted

log = logging.getLogger(__name__)

__all__ = [
    'TimeseriesResult',
    'TimeseriesService',
]


def _resolve_observation(value, moe):
    """Return ``(value, moe)`` for one snapshot, or None for an ACS jam value.

    A jam value (``-666666666`` and the other ACS sentinels) is a suppressed
    or unavailable estimate, not a number, so it is a missing observation and
    never enters the mean, std-dev, CAGR or trend (#1403). In the MOE,
    ``-555555555`` (a controlled estimate) becomes 0.0 and any other jam value
    None.
    """
    resolved = _acs_scalar(value)
    if resolved is None:
        return None
    return resolved, _acs_scalar(moe, moe=True)


@dataclass
class TimeseriesResult:
    """Result of a timeseries population run."""

    variable_code: str
    geography_level: str
    records_created: int = 0
    records_updated: int = 0
    records_skipped: int = 0
    errors: list = field(default_factory=list)

    @property
    def total_processed(self) -> int:
        return self.records_created + self.records_updated + self.records_skipped

    @property
    def success(self) -> bool:
        return len(self.errors) == 0


class TimeseriesService:
    """
    Populate DemographicTimeSeries from multi-year Census snapshots.

    This service reads existing DemographicSnapshot records for a boundary,
    assembles time series, computes statistics, and stores the result
    as a DemographicTimeSeries record.

    Example:
        service = TimeseriesService()
        result = service.populate_timeseries(
            variables=['B01001_001E'],
            years=range(2015, 2023),
            geography_level='tract',
            state_fips='06',
        )
    """

    def __init__(self, dataset: str = 'acs5'):
        """
        Args:
            dataset: Census dataset identifier (acs5, acs1, dec)
        """
        self.dataset = dataset

    def populate_timeseries(
        self,
        variables: List[str],
        years: List[int],
        geography_level: str,
        state_fips: Optional[str] = None,
        update_existing: bool = False,
        batch_size: int = 500,
    ) -> List[TimeseriesResult]:
        """
        Build DemographicTimeSeries records from existing DemographicSnapshots.

        Args:
            variables: List of Census variable codes (e.g., ['B01001_001E'])
            years: List of years to include in the series
            geography_level: Geography level ('tract', 'county', etc.)
            state_fips: Optional state FIPS to filter boundaries
            update_existing: If True, update existing series; else skip
            batch_size: Bulk create batch size

        Returns:
            List of TimeseriesResult (one per variable)
        """
        from django.contrib.contenttypes.models import ContentType

        from ..models.demographics import DemographicSnapshot, DemographicTimeSeries

        # Resolve model from geography level — raises ValueError for
        # unknown levels or missing Django models.
        try:
            model_cls = self._resolve_model(geography_level)
        except ValueError as exc:
            return [
                TimeseriesResult(
                    variable_code=v,
                    geography_level=geography_level,
                    errors=[str(exc)],
                )
                for v in variables
            ]

        content_type = ContentType.objects.get_for_model(model_cls)
        years_sorted = sorted(years)
        results = []

        # Resolve distinct GEOIDs once, even when multiple vintages are loaded.
        qs = model_cls.objects.all()
        if state_fips and hasattr(model_cls, "state_fips"):
            qs = qs.filter(state_fips=state_fips)
        geoid_query = qs.values_list("geoid", flat=True).distinct()
        geoids = list(geoid_query)

        # One snapshot read for the whole level, fanned out to every requested
        # variable (#1923 e). Each row's values JSON already holds all
        # variables, so we keep only the requested variables' resolved scalars
        # -- never the full payload -- which costs far less memory than caching
        # whole snapshots and avoids reading every row once per variable.
        # The DB sort was dropped (#1923 d): each series is sorted from its
        # by-year dict below, so an ORDER BY here is unused work.
        observations = {variable: {} for variable in variables}
        jam_values = {variable: 0 for variable in variables}
        non_numeric = {variable: 0 for variable in variables}
        moe_keys = {variable: self._moe_key(variable) for variable in variables}
        snapshots = DemographicSnapshot.objects.filter(
            content_type=content_type,
            object_id__in=geoid_query,
            dataset=self.dataset,
            year__in=years_sorted,
        )
        for snap in snapshots.iterator():
            for variable in variables:
                raw = snap.values.get(variable)
                if raw is None:
                    continue
                # ACS stores a margin under the sibling 'M' column
                # (B01001_001E -> B01001_001M), not the estimate code (#1923 a).
                # Fall back to the estimate code for snapshots that store the
                # margin there (e.g. the #1752 test path).
                moe_raw = snap.moe_values.get(moe_keys[variable])
                if moe_raw is None:
                    moe_raw = snap.moe_values.get(variable)
                observation = _resolve_observation(raw, moe_raw)
                if observation is None:
                    jam_values[variable] += 1
                    continue
                if (not isinstance(observation[0], numbers.Real)
                        or isinstance(observation[0], bool)):
                    # A value the loader could not parse as a number (#1923 g):
                    # skip it -- naming the GEOID and variable -- instead of
                    # letting a later sum() raise TypeError and stop the run.
                    non_numeric[variable] += 1
                    log.warning(
                        "Snapshot value for variable %s at GEOID %s year %s is "
                        "not numeric (%r); skipping it as a missing observation.",
                        variable, snap.object_id, snap.year, observation[0],
                    )
                    continue
                observations[variable].setdefault(
                    snap.object_id, {})[snap.year] = observation

        for variable in variables:
            result = TimeseriesResult(
                variable_code=variable,
                geography_level=geography_level,
            )
            if jam_values[variable]:
                log.warning(
                    "%d snapshot value(s) of %s are ACS jam values (suppressed or "
                    "not available); they are skipped as missing observations.",
                    jam_values[variable], variable,
                )
            if non_numeric[variable]:
                log.warning(
                    "%d snapshot value(s) of %s are non-numeric; they are skipped "
                    "as missing observations.",
                    non_numeric[variable], variable,
                )

            var_observations = observations[variable]
            to_create = []
            cagr_undefined = 0

            # Bound the existing-series lookup to a GEOID batch rather than
            # loading every stored series for the whole level at once (#1923 c).
            for start in range(0, len(geoids), batch_size):
                batch_geoids = geoids[start: start + batch_size]
                # Match the complete interval key: different variables/GEOIDs
                # can have different available endpoints within the years.
                existing_by_key = {
                    (series.object_id, series.start_year, series.end_year): series
                    for series in DemographicTimeSeries.objects.filter(
                        content_type=content_type,
                        object_id__in=batch_geoids,
                        variable_code=variable,
                        dataset=self.dataset,
                        start_year__in=years_sorted,
                        end_year__in=years_sorted,
                    ).iterator()
                }

                for geoid in batch_geoids:
                    by_year = var_observations.get(geoid, {})
                    if len(by_year) < 2:
                        result.records_skipped += 1
                        continue

                    series_years = sorted(by_year)
                    series_values = [by_year[y][0] for y in series_years]
                    series_moe = [by_year[y][1] for y in series_years]

                    # Compute statistics
                    mean_val = sum(series_values) / len(series_values)
                    std_dev = self._std_dev(series_values, mean_val)
                    try:
                        cagr = self._cagr(
                            series_values[0], series_values[-1],
                            series_years[-1] - series_years[0],
                        )
                    except ValueError:
                        # Non-positive start or negative end (e.g. a Census
                        # sentinel): CAGR is undefined and stored as None.
                        cagr = None
                        cagr_undefined += 1
                    trend = self._trend_direction(series_values)

                    existing = existing_by_key.get(
                        (geoid, series_years[0], series_years[-1]))

                    if existing and not update_existing:
                        result.records_skipped += 1
                        continue

                    if existing and update_existing:
                        existing.years = series_years
                        existing.values = series_values
                        existing.moe_values = series_moe
                        existing.mean_value = mean_val
                        existing.std_dev = std_dev
                        existing.cagr = cagr
                        existing.trend_direction = trend
                        existing.save()
                        result.records_updated += 1
                        continue

                    to_create.append(
                        DemographicTimeSeries(
                            content_type=content_type,
                            object_id=geoid,
                            variable_code=variable,
                            dataset=self.dataset,
                            start_year=series_years[0],
                            end_year=series_years[-1],
                            years=series_years,
                            values=series_values,
                            moe_values=series_moe,
                            mean_value=mean_val,
                            std_dev=std_dev,
                            cagr=cagr,
                            trend_direction=trend,
                        )
                    )

            # Bulk create, counting rows inserted rather than rows offered (#1539)
            if to_create:
                for i in range(0, len(to_create), batch_size):
                    batch = to_create[i: i + batch_size]
                    result.records_created += bulk_insert_counted(
                        DemographicTimeSeries.objects,
                        batch,
                        scope={
                            "content_type": content_type,
                            "variable_code": variable,
                            "dataset": self.dataset,
                            "object_id__in": [series.object_id for series in batch],
                        },
                    )

            results.append(result)
            log.info(
                f"Timeseries {variable}: created={result.records_created}, "
                f"updated={result.records_updated}, skipped={result.records_skipped}, "
                f"cagr_undefined={cagr_undefined}"
            )

        return results

    def _resolve_model(self, geography_level: str):
        """Resolve a geography level string to a Django model class."""
        from django.apps import apps

        LEVEL_TO_MODEL = {
            "state": "State",
            "county": "County",
            "tract": "Tract",
            "block_group": "BlockGroup",
            "block": "Block",
            "place": "Place",
            "zcta": "ZCTA",
            "cd": "CongressionalDistrict",
            "sldu": "StateLegislativeUpper",
            "sldl": "StateLegislativeLower",
            "vtd": "VTD",
        }
        model_name = LEVEL_TO_MODEL.get(geography_level)
        if model_name is None:
            raise ValueError(
                f"Unknown geography level {geography_level!r}; "
                f"expected one of {sorted(LEVEL_TO_MODEL)}"
            )
        try:
            return apps.get_model("siege_geo", model_name)
        except LookupError as exc:
            raise ValueError(
                f"Django model 'siege_geo.{model_name}' for geography "
                f"level {geography_level!r} is not installed"
            ) from exc

    @staticmethod
    def _moe_key(variable: str) -> str:
        """The margin-of-error key for an estimate code.

        The demographic loader stores an ACS margin under its sibling ``M``
        column (``B01001_001E`` -> ``B01001_001M``), not under the estimate
        code (#1923 a). Non-``E`` codes are returned unchanged so the caller's
        estimate-code fallback still applies.
        """
        return (variable[:-1] + "M") if variable.endswith("E") else variable

    @staticmethod
    def _std_dev(values: list, mean: float) -> float:
        """Population standard deviation."""
        if len(values) < 2:
            return 0.0
        variance = sum((v - mean) ** 2 for v in values) / len(values)
        return math.sqrt(variance)

    @staticmethod
    def _cagr(start_value: float, end_value: float, periods: int) -> float:
        """Compound annual growth rate.

        Args:
            start_value: Starting value (must be > 0).
            end_value: Ending value.
            periods: Elapsed calendar years (must be > 0).

        Returns:
            The compound annual growth rate as a **fraction** per year
            (``0.0096`` means 0.96%/yr), the unit stored in the
            ``DemographicTimeSeries.cagr`` FloatField. This matches
            :meth:`TemporalTimeseriesBuilder._cagr`. Note it differs by a
            factor of 100 from
            :func:`siege_utilities.geo.timeseries.change_metrics._calculate_cagr`,
            whose ``*_cagr_<start>_<end>`` column is a **percentage**; do not
            mix a stored ``cagr`` with that column without converting (#1890).

        Raises:
            ValueError: When inputs violate constraints, including a negative
                end value (for example a raw Census sentinel such as
                ``-666666666``), whose fractional power would be a complex
                number that the ``cagr`` FloatField cannot store.
        """
        if periods <= 0:
            raise ValueError(
                f"CAGR requires periods > 0; got {periods}"
            )
        if start_value <= 0:
            raise ValueError(
                f"CAGR requires start_value > 0; got {start_value}"
            )
        ratio = end_value / start_value
        if ratio < 0:
            raise ValueError(
                f"CAGR is undefined for a negative end/start ratio: "
                f"start={start_value}, end={end_value}, periods={periods}"
            )
        try:
            return ratio ** (1 / periods) - 1
        except (ZeroDivisionError, ValueError) as exc:
            raise ValueError(
                f"CAGR computation failed for start={start_value}, "
                f"end={end_value}, periods={periods}: {exc}"
            ) from exc

    @staticmethod
    def _trend_direction(values: list) -> str:
        """Classify trend as increasing, decreasing, or stable."""
        if len(values) < 2:
            return "stable"
        # Simple linear trend: compare first half mean to second half mean
        mid = len(values) // 2
        first_half = sum(values[:mid]) / mid
        second_half = sum(values[mid:]) / (len(values) - mid)
        pct_change = (second_half - first_half) / first_half if first_half != 0 else 0
        if pct_change > 0.05:
            return "increasing"
        elif pct_change < -0.05:
            return "decreasing"
        return "stable"
