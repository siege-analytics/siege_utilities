"""Regression tests for #2123 — residual items from the #1493 wrapper fix.

1. The caller's ``year`` must be forwarded (a mutant hard-coding ``year=2020``
   must fail), and the delegate must be called with KEYWORD arguments (so the
   state can never land on the method's 4th positional parameter, county_fips).
2. An empty result must come back labelled with the requested CRS.

Item 4 (the test fake's mis-named 4th parameter) is fixed in
tests/test_geo_spatial_wrapper_contracts.py.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

import siege_utilities.geo.spatial_data as sd


def test_download_data_forwards_year_by_keyword(monkeypatch):
    # A spec-less MagicMock means assert_called_once_with distinguishes
    # positional from keyword calls, so this pins BOTH: the distinctive year
    # 2019 (a hard-coded 2020 would fail) and keyword delegation.
    source = MagicMock()
    source.get_geographic_boundaries.return_value = {"gdf": "x"}
    monkeypatch.setattr(sd, "_get_census_source", lambda: source)
    monkeypatch.setattr(sd, "reproject_if_needed", lambda gdf, crs=None: gdf)

    sd.download_data(2019, "county", crs="EPSG:3857")

    source.get_geographic_boundaries.assert_called_once_with(
        year=2019, geographic_level="county", state_fips=None,
    )


def test_deprecated_wrapper_passes_state_as_keyword(monkeypatch):
    source = MagicMock()
    source.get_geographic_boundaries.return_value = {"gdf": "x"}
    monkeypatch.setattr(sd, "_get_census_source", lambda: source)
    monkeypatch.setattr(sd, "reproject_if_needed", lambda gdf, crs=None: gdf)

    with pytest.warns(DeprecationWarning):
        sd.get_geographic_boundaries(
            2019, "tract", state_fips="06", state_identifier="CA", crs="EPSG:3310",
        )

    # state_identifier wins and is bound to state_fips by keyword — never to
    # the 4th positional parameter (county_fips).
    source.get_geographic_boundaries.assert_called_once_with(
        year=2019, geographic_level="tract", state_fips="CA",
    )


def test_download_data_empty_result_gets_requested_crs(monkeypatch):
    gpd = pytest.importorskip("geopandas")
    empty = gpd.GeoDataFrame({"a": []}, geometry=[], crs="EPSG:4269")

    source = MagicMock()
    source.get_geographic_boundaries.return_value = empty
    monkeypatch.setattr(sd, "_get_census_source", lambda: source)
    # Use the REAL reproject_if_needed (post-#1537 it reprojects empty frames).

    result = sd.download_data(2020, "county", crs="EPSG:3857")

    assert len(result) == 0
    assert result.crs.to_epsg() == 3857
