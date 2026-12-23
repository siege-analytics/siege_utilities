"""#1546: read_csv(path, schema=...) honoured by every engine.

A caller passes `schema={"zip": "str"}` to keep leading-zero ID columns
(ZIP/FIPS/GEOID) as strings identically on Pandas, DuckDB and Spark, so a
later join to string keys matches everywhere (not only on DuckDB). Without a
schema the per-engine inference differs, which is the documented tolerance.
"""

import pytest

pd = pytest.importorskip("pandas")

_CSV = "zip,fips,amount\n02134,01001,10.50\n90210,06037,20.00\n"
_SCHEMA = {"zip": "str", "fips": "str", "amount": "float"}


@pytest.fixture
def csv_path(tmp_path):
    p = tmp_path / "ids.csv"
    p.write_text(_CSV)
    return str(p)


def _make_engine(name):
    """Build an engine at TEST time (not collection time), skipping cleanly
    when its backend is not installed — DuckDBEngine() raises ImportError on a
    GDAL-less / duckdb-less job, which must not break module collection."""
    from siege_utilities.engines.dataframe_engine import (
        PandasEngine,
        DuckDBEngine,
        PostGISEngine,
    )
    if name == "pandas":
        return PandasEngine()
    if name == "duckdb":
        pytest.importorskip("duckdb")
        return DuckDBEngine()
    if name == "postgis":
        # read_csv never touches the connection; bypass __init__.
        return PostGISEngine.__new__(PostGISEngine)
    raise AssertionError(name)


class TestReadCsvSchemaParity:
    @pytest.mark.parametrize("engine_name", ["pandas", "duckdb", "postgis"])
    def test_schema_preserves_leading_zeros(self, engine_name, csv_path):
        engine = _make_engine(engine_name)
        df = engine.read_csv(csv_path, schema=_SCHEMA)
        out = engine.to_pandas(df)
        assert list(out["zip"]) == ["02134", "90210"]
        assert list(out["fips"]) == ["01001", "06037"]
        assert [round(float(v), 2) for v in out["amount"]] == [10.50, 20.00]

    def test_pandas_and_duckdb_identical_with_schema(self, csv_path):
        pytest.importorskip("duckdb")
        a = _make_engine("pandas").read_csv(csv_path, schema=_SCHEMA)
        b = _make_engine("duckdb").read_csv(csv_path, schema=_SCHEMA)
        assert list(a["zip"]) == list(b["zip"]) == ["02134", "90210"]
        assert list(a["fips"]) == list(b["fips"]) == ["01001", "06037"]

    def test_unknown_dtype_rejected(self, csv_path):
        with pytest.raises(ValueError, match="unsupported dtype"):
            _make_engine("pandas").read_csv(csv_path, schema={"zip": "zipcode"})


class TestReadCsvNoSchemaDocumentedDivergence:
    """Lock the documented no-schema behaviour so it can't drift silently."""

    def test_pandas_infers_and_loses_leading_zeros(self, csv_path):
        df = _make_engine("pandas").read_csv(csv_path)
        # documented tolerance: pandas infers int, zeros gone
        assert list(df["zip"]) == [2134, 90210]

    def test_duckdb_autodetect_keeps_leading_zeros(self, csv_path):
        pytest.importorskip("duckdb")
        df = _make_engine("duckdb").read_csv(csv_path)
        assert list(df["zip"]) == ["02134", "90210"]


class TestDuckDbStillRejectsOtherKwargs:
    def test_header_kwarg_still_raises(self, csv_path):
        pytest.importorskip("duckdb")
        with pytest.raises(NotImplementedError, match="does not yet forward kwargs"):
            _make_engine("duckdb").read_csv(csv_path, header=True)


@pytest.mark.requires_spark
class TestReadCsvSchemaSpark:
    def test_spark_schema_preserves_leading_zeros(self, real_spark_session, csv_path):
        from siege_utilities.engines.dataframe_engine import SparkEngine
        eng = SparkEngine(real_spark_session.newSession())
        df = eng.read_csv(csv_path, schema=_SCHEMA)
        out = df.toPandas()
        assert list(out["zip"]) == ["02134", "90210"]
        assert [round(float(v), 2) for v in out["amount"]] == [10.50, 20.00]

    def test_spark_no_schema_defaults_to_all_string(self, real_spark_session, csv_path):
        """inferSchema now defaults to False (#1546), so leading zeros survive."""
        from siege_utilities.engines.dataframe_engine import SparkEngine
        eng = SparkEngine(real_spark_session.newSession())
        df = eng.read_csv(csv_path)
        assert [f.dataType.simpleString() for f in df.schema.fields] == [
            "string", "string", "string",
        ]
        assert list(df.toPandas()["zip"]) == ["02134", "90210"]
