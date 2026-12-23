"""Pin the CAGR unit contract across the three code paths (#1890).

Two paths return a *fraction* (the unit stored in
``DemographicTimeSeries.cagr``); ``change_metrics`` returns a *percentage*
(its ``*_cagr_<start>_<end>`` column). The paths differ by a documented
factor of 100; this test pins each unit on the same input so a future
silent change to any path fails here.

The Django ``TimeseriesService`` import pulls ``django.contrib.gis`` and so
needs GDAL; where GDAL is absent (the "geo without GDAL" lane) that one
path is skipped, while the GDAL-free temporal and change_metrics paths —
which carry the same fraction / percentage contract — are always checked.
"""
import pandas as pd
import pytest

from siege_utilities.geo.temporal.services import TemporalTimeseriesBuilder
from siege_utilities.geo.timeseries.change_metrics import _calculate_cagr

try:  # django.contrib.gis needs GDAL; only this path requires it
    from siege_utilities.geo.django.services.timeseries_service import TimeseriesService
except Exception:  # noqa: BLE001 - skip the Django path where GDAL is unavailable
    TimeseriesService = None


def _pct_path(start, end, years):
    return float(_calculate_cagr(pd.Series([float(start)]), pd.Series([float(end)]), years).iloc[0])


@pytest.mark.parametrize(
    "start, end, years, frac, pct",
    [
        (100.0, 200.0, 1, 1.0, 100.0),   # doubling in one year: +100%/yr
        (1000.0, 1331.0, 3, 0.10, 10.0),  # 1.1**3: exactly +10%/yr
    ],
)
def test_cagr_unit_contract(start, end, years, frac, pct):
    # Fraction path (GDAL-free): DemographicTimeSeries.cagr convention.
    assert TemporalTimeseriesBuilder._cagr(start, end, years) == pytest.approx(frac)
    # Percentage path: change_metrics DataFrame column.
    assert _pct_path(start, end, years) == pytest.approx(pct)
    # The documented relationship: percentage == fraction * 100.
    assert _pct_path(start, end, years) == pytest.approx(
        TemporalTimeseriesBuilder._cagr(start, end, years) * 100
    )
    # Django fraction path, same unit as temporal, where GDAL is available.
    if TimeseriesService is not None:
        assert TimeseriesService._cagr(start, end, years) == pytest.approx(frac)
