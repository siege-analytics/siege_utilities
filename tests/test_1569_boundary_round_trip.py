"""#1569: stage_census_boundaries and load_census_boundaries compose.

A fixture provider replaces the Census download; staging and loading run for
real on a PandasEngine with a local staging directory.
"""

from unittest.mock import MagicMock

import geopandas as gpd
import pytest
from shapely.geometry import box

from siege_utilities.engines.dataframe_engine import PandasEngine, SparkEngine
from siege_utilities.geo import boundary_sources

# Projected (EPSG:5070, metres) fixture geometry, so a lost or wrong CRS shows up.
COUNTIES = gpd.GeoDataFrame(
    {"geoid": ["06001", "06037", "48201"], "statefp": ["06", "06", "48"]},
    geometry=[box(-2_000_000, 1_700_000 + i * 10_000, -1_990_000, 1_710_000 + i * 10_000) for i in range(3)],
    crs="EPSG:5070",
)


@pytest.fixture
def provider(monkeypatch):
    calls = []

    def get_boundary(level, identifier=None, **kwargs):
        calls.append((level, identifier, kwargs.get("year")))
        if identifier is None:
            return COUNTIES.copy()
        frame = COUNTIES[COUNTIES["statefp"] == identifier].copy()
        return frame.assign(tractce=["000100"] * len(frame))

    fake = MagicMock()
    fake.get_boundary.side_effect = get_boundary
    monkeypatch.setattr(
        "siege_utilities.geo.providers.boundary_providers.CensusTIGERProvider", lambda: fake,
    )
    return calls


def test_pandas_round_trip_stage_then_load_by_state(provider, tmp_path):
    engine = PandasEngine()
    base = str(tmp_path / "tiger")

    path = boundary_sources.stage_census_boundaries(engine, "county", 2020, base)
    loaded = boundary_sources.load_census_boundaries(engine, "county", 2020, state_fips="48", s3_base=base)

    assert path == f"{base}/county/2020/data.parquet"
    assert loaded["geoid"].tolist() == ["48201"]
    assert loaded["state_fips"].tolist() == ["48"]
    # The CRS survived staging: the EPSG:5070 metres were transformed, not relabelled.
    assert loaded.crs is not None
    minx, miny, maxx, maxy = loaded.total_bounds
    assert -180 <= minx <= maxx <= 180 and -90 <= miny <= maxy <= 90


def test_load_filters_on_tiger_statefp_when_no_canonical_column(provider, tmp_path):
    engine = PandasEngine()
    base = str(tmp_path / "tiger")
    target = tmp_path / "tiger" / "county" / "2020" / "data.parquet"
    target.parent.mkdir(parents=True)
    COUNTIES.to_parquet(target)  # staged by an older release: statefp only

    loaded = boundary_sources.load_census_boundaries(engine, "county", 2020, state_fips="06", s3_base=base)

    assert loaded["geoid"].tolist() == ["06001", "06037"]


def test_load_without_a_state_column_raises_instead_of_returning_every_state(provider, tmp_path):
    engine = PandasEngine()
    target = tmp_path / "tiger" / "county" / "2020" / "data.parquet"
    target.parent.mkdir(parents=True)
    COUNTIES.drop(columns="statefp").to_parquet(target)

    with pytest.raises(ValueError, match="no state column"):
        boundary_sources.load_census_boundaries(
            engine, "county", 2020, state_fips="06", s3_base=str(tmp_path / "tiger"),
        )


@pytest.mark.parametrize("boundary_type", ["tract", "blockgroup", "block_group"])
def test_state_scoped_types_stage_and_load_per_state(provider, tmp_path, boundary_type):
    engine = PandasEngine()
    base = str(tmp_path / "tiger")
    canonical = "block_group" if boundary_type == "blockgroup" else boundary_type

    path = boundary_sources.stage_census_boundaries(engine, boundary_type, 2020, base, state_fips="6")
    loaded = boundary_sources.load_census_boundaries(engine, boundary_type, 2020, state_fips="06", s3_base=base)

    assert loaded["state_fips"].tolist() == ["06", "06"]
    assert provider == [(canonical, "06", 2020)]
    assert path == f"{base}/{canonical}/2020/state-06/data.parquet"
    assert loaded["geoid"].tolist() == ["06001", "06037"]


@pytest.mark.parametrize("call", ["stage", "load"])
def test_state_scoped_type_without_state_fips_raises(provider, tmp_path, call):
    engine = PandasEngine()
    with pytest.raises(ValueError, match="per state"):
        if call == "stage":
            boundary_sources.stage_census_boundaries(engine, "tract", 2020, str(tmp_path))
        else:
            boundary_sources.load_census_boundaries(engine, "tract", 2020, s3_base=str(tmp_path))


@pytest.mark.parametrize("bad_code", ["006", "CA"])
def test_malformed_state_scope_raises_before_fetch(provider, tmp_path, bad_code):
    with pytest.raises(ValueError, match="one or two ASCII digits"):
        boundary_sources.stage_census_boundaries(PandasEngine(), "tract", 2020, str(tmp_path), state_fips=bad_code)
    assert provider == []


def test_national_type_with_state_fips_at_stage_raises(provider, tmp_path):
    with pytest.raises(ValueError, match="national layer"):
        boundary_sources.stage_census_boundaries(PandasEngine(), "county", 2020, str(tmp_path), state_fips="06")


def test_durable_local_stage_is_not_overwritten_unless_asked(provider, tmp_path):
    engine = PandasEngine()
    base = str(tmp_path / "tiger")
    path = boundary_sources.stage_census_boundaries(engine, "county", 2020, base)
    COUNTIES.iloc[:1].to_parquet(path)  # distinguish preservation from replacement

    with pytest.raises(FileExistsError, match="overwrite=True"):
        boundary_sources.stage_census_boundaries(engine, "county", 2020, base)
    assert gpd.read_parquet(path)["geoid"].tolist() == ["06001"]
    again = boundary_sources.stage_census_boundaries(engine, "county", 2020, base, overwrite=True)

    assert again == path
    assert gpd.read_parquet(path)["geoid"].tolist() == COUNTIES["geoid"].tolist()
    assert sorted(p.name for p in (tmp_path / "tiger" / "county" / "2020").iterdir()) == ["data.parquet"]


def test_spark_round_trip_filters_national_layer_and_keeps_crs(provider, real_spark_session, tmp_path):
    engine = SparkEngine(spark=real_spark_session)
    base = str(tmp_path / "tiger")
    boundary_sources.stage_census_boundaries(engine, "county", 2020, base)
    loaded = boundary_sources.load_census_boundaries(engine, "county", 2020, state_fips="48", s3_base=base)
    rows = loaded.select("geoid", "state_fips", "crs").collect()
    assert [tuple(row) for row in rows] == [("48201", "48", "EPSG:5070")]


def test_spark_staging_keeps_state_and_crs_columns(provider):
    engine = MagicMock()

    path = boundary_sources.stage_census_boundaries(engine, "tract", 2020, "s3a://b/tiger", state_fips="48")

    staged = engine._session.createDataFrame.call_args.args[0]
    assert path == "s3a://b/tiger/tract/2020/state-48/data.parquet"
    assert staged["state_fips"].tolist() == ["48"]
    assert staged["crs"].tolist() == ["EPSG:5070"]
    assert staged["geometry"].str.startswith("POLYGON").all()
