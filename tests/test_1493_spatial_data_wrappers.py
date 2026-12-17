"""Offline regressions for the public Census boundary wrappers in #1493.

The real ``CensusDataSource`` runs end to end: input validation, state
normalization, vintage discovery and state filtering. Only TIGER directory
discovery and the shapefile download are replaced, so no network is used.
"""

import logging

import geopandas as gpd
import pytest
import requests
from shapely.geometry import box

from siege_utilities.geo import spatial_data as sd

ROWS = [("06", "001"), ("06", "037"), ("48", "201"), ("36", "061")]
LOGGER = "siege_utilities.geo.spatial_data"


class StubDiscovery:
    """Answers TIGER discovery questions for 2020 only and records URLs."""

    def __init__(self, timeout=None):
        self.requested = []

    def get_available_years(self, force_refresh=False):
        return [2020]

    def discover_boundary_types(self, year):
        return {"state": "STATE", "county": "COUNTY", "tract": "TRACT"}

    def get_optimal_year(self, year, geographic_level):
        return 2020

    def construct_download_url(self, year, geographic_level, state_fips=None, congress_number=None):
        self.requested.append((year, geographic_level, state_fips))
        scope = state_fips or "us"
        return f"https://www2.census.gov/geo/tiger/TIGER{year}/{geographic_level.upper()}/tl_{year}_{scope}_{geographic_level}.zip"

    def validate_download_url(self, url):
        return True


def _national_frame(url, geographic_level):
    return gpd.GeoDataFrame(
        {"STATEFP": [s for s, _ in ROWS], "COUNTYFP": [c for _, c in ROWS]},
        geometry=[box(-120 + i, 35, -119 + i, 36) for i in range(len(ROWS))],
        crs="EPSG:4269",
    )


@pytest.fixture
def census(monkeypatch):
    monkeypatch.setattr(
        requests.sessions.Session, "request",
        lambda *args, **kwargs: pytest.fail("network access in an offline test"),
    )
    monkeypatch.setattr(sd, "CensusDirectoryDiscovery", StubDiscovery)
    source = sd.CensusDataSource()
    monkeypatch.setattr(source, "_download_and_process_tiger", _national_frame)
    monkeypatch.setattr(sd, "_census_source", source)
    return source


def test_census_source_has_no_download_dataset_method():
    # The issue's falsifier: the module wrapper cannot delegate to it.
    assert not hasattr(sd.CensusDataSource, "download_dataset")
    assert "download_dataset" in sd.__all__


@pytest.mark.parametrize("state", ["48", "TX", "Texas"])
def test_download_dataset_returns_the_requested_state(census, state):
    gdf = sd.download_dataset(2020, "county", state)

    assert sorted(gdf["STATEFP"]) == ["48"]
    assert census.discovery.requested == [(2020, "county", "48")]


def test_download_dataset_national_request_returns_every_state(census):
    gdf = sd.download_dataset(2020, "county")

    assert sorted(set(gdf["STATEFP"])) == ["06", "36", "48"]
    assert census.discovery.requested == [(2020, "county", None)]


def test_download_dataset_honours_output_crs(census):
    gdf = sd.download_dataset(2020, "county", "06", crs="EPSG:3857")

    assert gdf.crs.to_epsg() == 3857
    assert sorted(gdf["STATEFP"]) == ["06", "06"]


def test_download_dataset_invalid_state_returns_none_and_logs_the_stage(census, caplog):
    with caplog.at_level(logging.ERROR, logger=LOGGER):
        gdf = sd.download_dataset(2020, "county", "ZZ")

    assert gdf is None
    assert census.discovery.requested == []
    errors = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(errors) == 1
    assert "input_validation" in errors[0]
    assert "ZZ" in errors[0]


def test_download_dataset_state_level_without_state_returns_none(census, caplog):
    with caplog.at_level(logging.ERROR, logger=LOGGER):
        gdf = sd.download_dataset(2020, "tract")

    assert gdf is None
    assert census.discovery.requested == []
    assert any("input_validation" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("identifier,fips", [
    ("TX", "48"), ("Texas", "48"), ("48", "48"), ("CA", "06"), ("California", "06"),
])
def test_get_geographic_boundaries_state_identifier_selects_the_state(census, identifier, fips):
    # Already fixed on develop by #1727; pinned here so the wrapper cannot
    # regress to sending the state into county_fips.
    with pytest.warns(DeprecationWarning, match="get_geographic_boundaries"):
        gdf = sd.get_geographic_boundaries(2020, "county", state_identifier=identifier)

    assert set(gdf["STATEFP"]) == {fips}
    assert census.discovery.requested == [(2020, "county", fips)]


def test_get_geographic_boundaries_state_identifier_takes_precedence(census):
    with pytest.warns(DeprecationWarning, match="get_geographic_boundaries"):
        gdf = sd.get_geographic_boundaries(2020, "county", state_fips="06", state_identifier="TX")

    assert set(gdf["STATEFP"]) == {"48"}


def test_get_geographic_boundaries_invalid_state_identifier_returns_none(census):
    with pytest.warns(DeprecationWarning, match="get_geographic_boundaries"):
        gdf = sd.get_geographic_boundaries(2020, "county", state_identifier="ZZ")

    assert gdf is None
    assert census.discovery.requested == []
