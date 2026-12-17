"""#1841: stage_census_boundaries never overwrites an existing staged target unless asked.

A fake Spark-like engine records the write mode the function requests (the
reviewer's fixture), and a real local Spark session checks that a second
default write to the same path fails while overwrite=True replaces it.
"""

import shutil
from pathlib import Path
from unittest.mock import MagicMock

import geopandas as gpd
import pytest
from shapely.geometry import box

from siege_utilities.geo import boundary_sources


@pytest.fixture
def tiger(monkeypatch):
    frame = gpd.GeoDataFrame({"GEOID": ["06"]}, geometry=[box(0, 0, 1, 1)], crs="EPSG:4269")
    provider = MagicMock()
    provider.get_boundary.return_value = frame
    monkeypatch.setattr(
        "siege_utilities.geo.providers.boundary_providers.CensusTIGERProvider",
        lambda: provider,
    )
    return frame


class _RecordingSparkEngine:
    """Spark-like engine: records the DataFrameWriter mode and the target path."""

    def __init__(self):
        self.modes = []
        self.paths = []
        writer = MagicMock()
        writer.mode.side_effect = lambda mode: self.modes.append(mode) or writer
        writer.parquet.side_effect = lambda path: self.paths.append(path)
        self._session = MagicMock()
        self._session.createDataFrame.return_value.write = writer


def test_default_staged_write_does_not_request_overwrite(tiger):
    engine = _RecordingSparkEngine()

    path = boundary_sources.stage_census_boundaries(engine, "state", year=2020, s3_base="s3a://b/tiger")

    assert path == "s3a://b/tiger/state/2020/data.parquet"
    assert engine.modes == ["errorifexists"]
    assert engine.paths == [path]


def test_overwrite_is_an_explicit_opt_in(tiger):
    engine = _RecordingSparkEngine()

    boundary_sources.stage_census_boundaries(engine, "state", year=2020, overwrite=True)

    assert engine.modes == ["overwrite"]


def test_overwrite_must_be_passed_by_keyword(tiger):
    engine = _RecordingSparkEngine()

    with pytest.raises(TypeError):
        boundary_sources.stage_census_boundaries(engine, "state", 2020, "s3a://b/tiger", True)


def test_spark_second_default_stage_fails_and_overwrite_replaces(tiger, real_spark_session, tmp_path):
    from pyspark.sql.utils import AnalysisException

    engine = MagicMock()
    engine._session = real_spark_session
    base = str(tmp_path / "tiger")

    first = boundary_sources.stage_census_boundaries(engine, "state", year=2020, s3_base=base)
    # A different source value distinguishes preservation/replacement from a no-op.
    tiger.loc[0, "GEOID"] = "48"

    with pytest.raises(AnalysisException, match="(?i)already exists"):
        boundary_sources.stage_census_boundaries(engine, "state", year=2020, s3_base=base)
    assert [row.GEOID for row in real_spark_session.read.parquet(first).select("GEOID").collect()] == ["06"]

    second = boundary_sources.stage_census_boundaries(engine, "state", year=2020, s3_base=base, overwrite=True)
    assert first == second
    assert [row.GEOID for row in real_spark_session.read.parquet(second).select("GEOID").collect()] == ["48"]


def test_local_staging_writes_a_new_file_and_ignores_overwrite(tiger):
    engine = object()  # no _session: the pandas path

    first = boundary_sources.stage_census_boundaries(engine, "state", year=2020)
    second = boundary_sources.stage_census_boundaries(engine, "state", year=2020, overwrite=True)
    try:
        assert first != second  # each call writes its own new temporary file
        assert Path(first).is_file() and Path(second).is_file()
    finally:
        # The caller owns the returned temporary directories.
        for path in (first, second):
            shutil.rmtree(Path(path).parent, ignore_errors=True)
