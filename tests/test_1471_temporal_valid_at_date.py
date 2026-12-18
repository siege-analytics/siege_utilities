"""Regression tests for temporal 'valid at date D' semantics (#1471).

temporal_filter / query_boundaries_at_date used to return boundaries not valid
at the query date (all rows, or a future vintage) instead of nothing; and
load_boundaries' state filter was a silent no-op on TIGER STATEFP columns.
"""

from datetime import date

import geopandas as gpd
import pytest
from shapely.geometry import box

pytest.importorskip("pyarrow", reason="pyarrow required for Parquet store")

from siege_utilities.geo.temporal.query import temporal_filter
from siege_utilities.geo.temporal.store import TemporalDataStore


def _dated():
    # Two versions of AL-7; neither valid on 2020-01-01.
    return gpd.GeoDataFrame(
        {
            "id": ["AL-7 2021", "AL-7 2023"],
            "valid_from": ["2021-11-04", "2023-10-05"],
            "valid_to": ["2023-10-04", None],
            "vintage_year": [2021, 2023],
        },
        geometry=[box(0, 0, 1, 1), box(0, 0, 2, 2)],
        crs="EPSG:4326",
    )


class TestTemporalFilterItem1:
    def test_no_row_valid_returns_empty_without_vintage(self):
        g = _dated().drop(columns=["vintage_year"])
        # Pre-fix: returned both rows (gdf.copy() fallthrough).
        assert len(temporal_filter(g, date(2020, 1, 1), vintage_year_col=None)) == 0

    def test_date_columns_authoritative_no_future_vintage(self):
        # Date columns present but none valid → empty; must NOT fall back to the
        # 2021 vintage (a plan enacted 21 months after the query date).
        assert len(temporal_filter(_dated(), date(2020, 1, 1))) == 0

    def test_valid_row_is_returned(self):
        res = temporal_filter(_dated(), date(2022, 1, 1))
        assert res["id"].tolist() == ["AL-7 2021"]


class TestQueryBeforeEarliestItem2:
    def test_before_earliest_vintage_raises(self, tmp_path):
        store = TemporalDataStore(root_dir=tmp_path)
        bnd = gpd.GeoDataFrame(
            {"geoid": ["06"], "state_fips": ["06"], "vintage_year": [2020]},
            geometry=[box(-124, 32, -114, 42)], crs="EPSG:4326",
        )
        store.save_boundaries(bnd, "state", 2020)
        with pytest.raises(ValueError, match="predates"):
            store.query_boundaries_at_date("state", date(2005, 1, 1))


class TestStateFilterItem3:
    def _gdf(self, col):
        return gpd.GeoDataFrame(
            {col: ["06", "48"], "name": ["CA", "TX"]},
            geometry=[box(0, 0, 1, 1), box(1, 1, 2, 2)], crs="EPSG:4326",
        )

    def test_statefp_column_is_recognised(self):
        # Pre-fix: only a literal 'state_fips' column was honoured, so a TIGER
        # STATEFP layer came back national (silent no-op).
        out = TemporalDataStore._filter_by_state(self._gdf("STATEFP"), "06", "state", 2020)
        assert out["name"].tolist() == ["CA"]

    def test_statefp20_and_geoid_prefix(self):
        assert TemporalDataStore._filter_by_state(
            self._gdf("STATEFP20"), "48", "state", 2020)["name"].tolist() == ["TX"]
        assert TemporalDataStore._filter_by_state(
            self._gdf("GEOID"), "06", "state", 2020)["name"].tolist() == ["CA"]

    def test_missing_state_column_raises(self):
        g = gpd.GeoDataFrame(
            {"name": ["CA", "TX"]},
            geometry=[box(0, 0, 1, 1), box(1, 1, 2, 2)], crs="EPSG:4326",
        )
        with pytest.raises(ValueError, match="no state-FIPS column"):
            TemporalDataStore._filter_by_state(g, "06", "state", 2020)
