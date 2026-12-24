"""A ``[geo]``-only install has no parquet engine (pyarrow/fastparquet). #1994
fixed the crosswalk cache; #2006 extends the same policy to the remaining geo
parquet sites via :mod:`siege_utilities.geo._parquet_engine`:

- **cache** paths (``pl_downloader`` segment/geo caches) treat a missing engine
  as a cache miss — one warning, re-derive the data, skip the write — so an
  optional-engine gap never turns a fetch into a failure;
- **store** paths (``TemporalDataStore``, ``stage_census_boundaries`` local
  staging) raise the named :class:`ParquetEngineMissing`, because dropping
  persisted data silently is worse than failing loudly.

The no-engine condition is reproduced honestly: pyarrow and fastparquet are
removed from ``sys.modules`` and blocked from re-import, so ``parquet_engine_
available`` is genuinely false and ``pd.read_parquet`` / ``DataFrame.to_parquet``
raise the real ``ImportError`` ("Unable to find a usable engine") pandas raises
in that case — nothing here stubs the engine check itself.
"""

import builtins
import sys

import pytest

pd = pytest.importorskip("pandas")

from siege_utilities.geo._parquet_engine import (
    ParquetEngineMissing,
    ensure_parquet_engine,
    parquet_engine_available,
    read_cache_or_miss,
    require_engine,
    write_cache_or_skip,
)


@pytest.fixture
def no_parquet_engine(monkeypatch):
    """Genuinely make pyarrow/fastparquet unimportable for the test body."""
    blocked = {"pyarrow", "fastparquet"}
    for name in list(sys.modules):
        if name.split(".")[0] in blocked:
            monkeypatch.delitem(sys.modules, name, raising=False)
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name.split(".")[0] in blocked:
            raise ImportError(f"blocked {name!r} for #2006 test")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    # Sanity: the engine really is gone inside the fixture.
    assert parquet_engine_available() is False


# --- unit: the shared helper's policy ----------------------------------------

def test_engine_available_when_installed():
    assert parquet_engine_available() is True
    ensure_parquet_engine()  # must not raise when an engine is present


def test_ensure_raises_named_error_without_engine(no_parquet_engine):
    with pytest.raises(ParquetEngineMissing) as exc:
        ensure_parquet_engine()
    assert "pyarrow" in str(exc.value) and "fastparquet" in str(exc.value)


def test_parquet_engine_missing_is_an_importerror():
    # Callers that already catch ImportError (the pre-#2006 behaviour) keep
    # working — the named type only adds an actionable message.
    assert issubclass(ParquetEngineMissing, ImportError)


def test_read_cache_or_miss_returns_value_then_none(caplog):
    assert read_cache_or_miss(lambda: "data", what="t") == "data"

    def boom():
        raise ImportError("Unable to find a usable engine")

    with caplog.at_level("WARNING"):
        assert read_cache_or_miss(boom, what="geo cache") is None
    assert "cache miss" in caplog.text.lower() or "re-deriving" in caplog.text.lower()


def test_read_cache_or_miss_propagates_other_errors():
    # A corrupt file / IO error is NOT a cache miss — it must surface.
    def corrupt():
        raise ValueError("parquet file is corrupt")

    with pytest.raises(ValueError):
        read_cache_or_miss(corrupt, what="t")


def test_require_engine_converts_and_passes_through():
    assert require_engine(lambda: 42) == 42

    def missing():
        raise ImportError("Unable to find a usable engine")

    with pytest.raises(ParquetEngineMissing):
        require_engine(missing)

    def already_named():
        raise ParquetEngineMissing("x")

    with pytest.raises(ParquetEngineMissing):
        require_engine(already_named)


def test_write_cache_or_skip_true_then_false(caplog):
    assert write_cache_or_skip(lambda: None, what="t") is True

    def boom():
        raise ImportError("Unable to find a usable engine")

    with caplog.at_level("WARNING"):
        assert write_cache_or_skip(boom, what="geo cache") is False
    assert "skip" in caplog.text.lower()


# --- site: TemporalDataStore (store path → raise) ----------------------------

def test_store_parquet_construction_raises_without_engine(no_parquet_engine, tmp_path):
    from siege_utilities.geo.temporal.store import TemporalDataStore

    with pytest.raises(ParquetEngineMissing):
        TemporalDataStore(root_dir=tmp_path, format="parquet")


def test_store_gpkg_construction_is_unaffected(no_parquet_engine, tmp_path):
    # The guard is scoped to the parquet format: a gpkg store needs no parquet
    # engine, so it must still construct. (Tamper control: a format-blind guard
    # would fail this.)
    from siege_utilities.geo.temporal.store import TemporalDataStore

    store = TemporalDataStore(root_dir=tmp_path, format="gpkg")
    assert store.format == "gpkg"


# --- site: stage_census_boundaries local staging (store path → raise) --------

def test_stage_local_staging_raises_without_engine(no_parquet_engine, tmp_path, monkeypatch):
    gpd = pytest.importorskip("geopandas")
    box = pytest.importorskip("shapely.geometry").box
    from siege_utilities.geo import boundary_sources
    from siege_utilities.geo.providers import boundary_providers

    gdf = gpd.GeoDataFrame(
        {"statefp": ["06"], "name": ["x"]},
        geometry=[box(-1, -1, 1, 1)],
        crs="EPSG:4326",
    )
    monkeypatch.setattr(
        boundary_providers.CensusTIGERProvider, "get_boundary",
        lambda self, *a, **k: gdf,
    )

    # A plain object (no ``_session``) selects the non-Spark local-staging path,
    # and a local directory base makes it the durable-write branch.
    with pytest.raises(ParquetEngineMissing):
        boundary_sources.stage_census_boundaries(
            engine=object(),
            boundary_type="state",
            year=2020,
            s3_base=str(tmp_path / "tiger"),
        )


# --- site: pl_downloader caches (cache path → miss + re-derive, no crash) ----

def test_geo_cache_read_falls_through_to_reparse_without_engine(
    no_parquet_engine, tmp_path, monkeypatch
):
    from siege_utilities.geo.census_files import pl_downloader

    dl = pl_downloader.PLFileDownloader(cache_dir=tmp_path)
    # A cache file that _is_cache_valid accepts (exists, fresh).
    cache_file = next(iter([
        dl.cache_dir / f"geo_v{pl_downloader._PL_CACHE_SCHEMA_VERSION}_RI_2020.parquet"
    ]))
    cache_file.write_bytes(b"not-a-real-parquet")  # read would need an engine

    reparsed = pd.DataFrame({"LOGRECNO": [1, 2], "STUSAB": ["RI", "RI"]})

    class _FakeArchive:
        url = "http://example/pl.zip"

        def path(self):
            return tmp_path / "pl.zip"

        def cleanup(self):
            pass

    monkeypatch.setattr(dl, "_build_geo_url", lambda s, y: "http://example/pl.zip")
    monkeypatch.setattr(dl, "_archive_once", lambda url: _FakeArchive())
    monkeypatch.setattr(dl, "_parse_geo_archive", lambda p, y, u: reparsed)

    out = dl._get_geographic_file("RI", 2020)  # must not raise
    pd.testing.assert_frame_equal(out, reparsed)
    # The write was skipped (no engine), so the bogus cache is left untouched.
    assert cache_file.read_bytes() == b"not-a-real-parquet"


def test_geo_cache_roundtrips_with_engine_present(tmp_path, monkeypatch):
    # Positive control: with an engine, a valid cache is read back as-is.
    from siege_utilities.geo.census_files import pl_downloader

    dl = pl_downloader.PLFileDownloader(cache_dir=tmp_path)
    cache_file = (
        dl.cache_dir / f"geo_v{pl_downloader._PL_CACHE_SCHEMA_VERSION}_RI_2020.parquet"
    )
    cached = pd.DataFrame({"LOGRECNO": [7, 8], "STUSAB": ["RI", "RI"]})
    cached.to_parquet(cache_file, index=False)

    def _should_not_parse(*a, **k):
        raise AssertionError("re-parsed despite a valid, readable cache")

    monkeypatch.setattr(dl, "_parse_geo_archive", _should_not_parse)
    out = dl._get_geographic_file("RI", 2020)
    pd.testing.assert_frame_equal(out, cached)
