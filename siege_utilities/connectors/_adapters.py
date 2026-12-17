"""
CRM DataFrame adapters for reporting primitives.

Pure functions that reshape CRM DataFrames into the column conventions
expected by ``reporting/`` chart generators and report builders.
Each adapter is DataFrame-in, DataFrame-out — no side effects.
"""

from __future__ import annotations


import pandas as pd

__all__ = [
    "pipeline_adapter",
    "timeseries_adapter",
    "geographic_adapter",
    "tabular_adapter",
]

#: Stage label for records whose stage is missing (#1445).
NO_STAGE_LABEL = "(no stage)"

_PIPELINE_COLUMNS = ["stage", "count", "total_value", "avg_value"]


def pipeline_adapter(
    df: pd.DataFrame,
    *,
    stage_column: str = "stage",
    value_column: str = "amount",
    stage_order: list[str] | None = None,
) -> pd.DataFrame:
    """Reshape opportunity data into pipeline/funnel chart input.

    Groups by *stage_column*, sums *value_column*, and orders stages
    by *stage_order* (or by descending value if not specified).

    No record is dropped and no stage loses its label (#1445):

    * records with a missing stage are grouped under ``"(no stage)"``
      (:data:`NO_STAGE_LABEL`);
    * with *stage_order*, every listed stage gets a row in that order,
      including stages with no records (``count`` 0, ``total_value`` 0,
      ``avg_value`` NaN); stages present in the data but not listed, and
      ``"(no stage)"``, follow in descending ``total_value`` under their own
      labels.

    The ``stage`` column holds plain strings.

    Returns:
        DataFrame with columns: ``stage``, ``count``, ``total_value``,
        ``avg_value``.
    """
    if df.empty:
        return pd.DataFrame(columns=_PIPELINE_COLUMNS)

    stages = df[stage_column].astype(object).where(df[stage_column].notna(), NO_STAGE_LABEL)
    grouped = df.assign(_stage=stages).groupby("_stage", sort=False).agg(
        count=("_stage", "size"),
        total_value=(value_column, "sum"),
        avg_value=(value_column, "mean"),
    ).reset_index()
    grouped.columns = _PIPELINE_COLUMNS

    if not stage_order:
        return grouped.sort_values("total_value", ascending=False).reset_index(drop=True)

    by_stage = grouped.set_index("stage")
    listed = [
        {
            "stage": stage,
            "count": int(by_stage.at[stage, "count"]) if stage in by_stage.index else 0,
            "total_value": by_stage.at[stage, "total_value"] if stage in by_stage.index else 0.0,
            "avg_value": by_stage.at[stage, "avg_value"] if stage in by_stage.index else float("nan"),
        }
        for stage in stage_order
    ]
    unlisted = grouped[~grouped["stage"].isin(stage_order)].sort_values(
        "total_value", ascending=False,
    )
    return pd.concat(
        [pd.DataFrame(listed, columns=_PIPELINE_COLUMNS), unlisted], ignore_index=True,
    )


def timeseries_adapter(
    df: pd.DataFrame,
    *,
    timestamp_column: str = "timestamp",
    value_column: str | None = None,
    freq: str = "D",
    agg: str = "count",
) -> pd.DataFrame:
    """Reshape activity data into time-series chart input.

    Groups records by *freq* (daily, weekly, monthly) and aggregates.
    If *value_column* is None and *agg* is "count", counts records per
    period.

    Timestamps are parsed as UTC (#1445), so values with different UTC
    offsets, such as Zoho's org-local times across a daylight-saving change
    or rows from several CRMs, are placed on one timeline; naive timestamps
    are taken as UTC. Periods are UTC periods, and ``date`` is UTC-aware.
    Unparseable timestamps are dropped.

    Returns:
        DataFrame with columns: ``date``, ``value``.
    """
    if df.empty:
        return pd.DataFrame(columns=["date", "value"])

    work = df.copy()
    work[timestamp_column] = pd.to_datetime(
        work[timestamp_column], errors="coerce", utc=True,
    )
    work = work.dropna(subset=[timestamp_column])

    if work.empty:
        return pd.DataFrame(columns=["date", "value"])

    work = work.set_index(timestamp_column)

    if value_column and agg != "count":
        resampled = work[value_column].resample(freq).agg(agg)
    else:
        resampled = work.resample(freq).size()

    result = resampled.reset_index()
    result.columns = ["date", "value"]
    return result


def geographic_adapter(
    df: pd.DataFrame,
    *,
    street_column: str = "address_street",
    city_column: str = "address_city",
    state_column: str = "address_state",
    postal_code_column: str = "address_postal_code",
    country_column: str = "address_country",
) -> pd.DataFrame:
    """Extract address components for geocoding and choropleth input.

    Returns a DataFrame with standardized address columns ready for
    ``geo/`` geocoding and boundary lookup.

    Returns:
        DataFrame with columns: ``street``, ``city``, ``state``,
        ``postal_code``, ``country``, plus the original index.
    """
    if df.empty:
        return pd.DataFrame(columns=["street", "city", "state", "postal_code", "country"])

    result = pd.DataFrame({
        "street": df.get(street_column),
        "city": df.get(city_column),
        "state": df.get(state_column),
        "postal_code": df.get(postal_code_column),
        "country": df.get(country_column),
    }, index=df.index)

    result = result.dropna(how="all")
    return result


def tabular_adapter(
    df: pd.DataFrame,
    *,
    columns: list[str] | None = None,
    rename: dict[str, str] | None = None,
    sort_by: str | None = None,
    ascending: bool = True,
    limit: int | None = None,
) -> pd.DataFrame:
    """Prepare any CRM DataFrame for table rendering in PDF/PPTX reports.

    Selects, renames, sorts, and limits columns to produce a
    presentation-ready table.

    Returns:
        DataFrame ready for ``ReportGenerator`` table rendering.
    """
    if df.empty:
        return df

    result = df.copy()

    if columns:
        available = [c for c in columns if c in result.columns]
        result = result[available]

    if rename:
        result = result.rename(columns=rename)

    if sort_by and sort_by in result.columns:
        result = result.sort_values(sort_by, ascending=ascending)

    if limit:
        result = result.head(limit)

    return result.reset_index(drop=True)
