"""Cross-engine Spark parity for ``read_csv`` and ``read_parquet`` (#2437).

The read property suite (``test_read_invariants.py``) exercised ``read_csv`` /
``read_parquet`` for PandasEngine and DuckDBEngine; the SparkEngine leg carried
the suite-wide *"Spark side belongs in Phase 3"* deferral. Spark is the most
divergent back-end (JVM reader, its own type inference), so an unverified read
is where a silent cross-engine divergence hides. This module closes the read
gap for SparkEngine against the PandasEngine reference oracle.

Design mirrors the established SparkEngine ``filter``/``join`` parity probe
(``test_spark_parity_invariants.py``):

* **Fixed representative frames, not Hypothesis.** A live ``SparkSession`` costs
  5-10 s to start; the session-scoped ``real_spark_session`` fixture amortises
  that once per run, but per-example Spark jobs would still dominate wall-clock.
  The frames below are chosen to exercise what actually diverges across readers:
  integers, signed floats, a boundary ``0``, and a leading-zero ID column.
* **PandasEngine is the reference oracle.** Both engines read the same file and
  are normalised to a pandas row **multiset** via ``Counter`` before comparison.
  Order is never asserted (INVARIANTS.md: read order is not guaranteed).

Per INVARIANTS.md: ``read_parquet`` has **no tolerance** (parquet is
self-describing, so a divergence is a bug), hence exact row-multiset parity.
``read_csv`` has documented tolerance for numeric dtype inference, so the Spark
leg is read with ``inferSchema=True`` to match pandas' numeric inference before
the row sets are compared.

A third test pins the #1546 contract that is unique to SparkEngine.read_csv:
with its default ``inferSchema=False`` every column reads as a string, so a
ZIP/FIPS/GEOID column keeps its leading zeros instead of being silently coerced
to an int that drops them.

Skips cleanly without pyspark (the fixture ``importorskip``s it), so the
core-only and geo-without-GDAL CI lanes are unaffected. Tamper-verified RED
against a reader that drops rows and against the leading-zero coercion before
landing.
"""

from __future__ import annotations

from collections import Counter

import pytest

pd = pytest.importorskip("pandas")

from siege_utilities.engines.dataframe_engine import (  # noqa: E402
    PandasEngine,
    SparkEngine,
)

pytestmark = pytest.mark.requires_spark


def _pandas_engine():
    return PandasEngine()


# A boundary value (0) and both signs sit in the frame so a reader that drops
# or mangles a row changes the multiset.
_NUMERIC_FRAME = pd.DataFrame(
    {
        "id": [1, 2, 3, 4],
        "value": [1.5, -2.0, 0.0, 3.25],
    }
)


def _numeric_counter(df) -> Counter:
    return Counter((int(r.id), round(float(r.value), 6)) for r in df.itertuples())


# --------------------------------------------------------------------------
# read_parquet — self-describing, no tolerance (INVARIANTS.md)
# --------------------------------------------------------------------------


def test_read_parquet_spark_agrees_with_pandas(tmp_path, real_spark_session):
    pytest.importorskip("pyarrow")
    path = tmp_path / "rt.parquet"
    _NUMERIC_FRAME.to_parquet(path, index=False)

    pandas_back = _pandas_engine().read_parquet(str(path))

    spark_engine = SparkEngine(spark=real_spark_session)
    spark_back = spark_engine.to_pandas(spark_engine.read_parquet(str(path)))

    assert _numeric_counter(pandas_back) == _numeric_counter(spark_back), (
        "read_parquet: pandas != spark\n"
        f"  pandas: {pandas_back.to_dict('records')}\n"
        f"  spark : {spark_back.to_dict('records')}"
    )


# --------------------------------------------------------------------------
# read_csv — documented numeric-inference tolerance; read Spark with
# inferSchema=True so both engines infer numeric before the multiset compare.
# --------------------------------------------------------------------------


def test_read_csv_spark_agrees_with_pandas(tmp_path, real_spark_session):
    path = tmp_path / "rt.csv"
    _NUMERIC_FRAME.to_csv(path, index=False)

    pandas_back = _pandas_engine().read_csv(str(path))

    spark_engine = SparkEngine(spark=real_spark_session)
    spark_back = spark_engine.to_pandas(
        spark_engine.read_csv(str(path), inferSchema=True)
    )

    assert _numeric_counter(pandas_back) == _numeric_counter(spark_back), (
        "read_csv(inferSchema=True): pandas != spark\n"
        f"  pandas: {pandas_back.to_dict('records')}\n"
        f"  spark : {spark_back.to_dict('records')}"
    )


# --------------------------------------------------------------------------
# read_csv — #1546 leading-zero contract (SparkEngine-specific behaviour).
# --------------------------------------------------------------------------


def test_read_csv_spark_default_preserves_leading_zeros(tmp_path, real_spark_session):
    """INVARIANTS.md / #1546: SparkEngine.read_csv now defaults to
    ``inferSchema=False``, so a ZIP/FIPS/GEOID column keeps its leading zeros
    (forcing inference to True silently coerces ``"06037"`` to the int ``6037``
    and drops them). Pin the preserved string values by content so a revert of
    the default is caught."""
    path = tmp_path / "geoids.csv"
    path.write_text("geoid,name\n06037,LA\n01001,Autauga\n48201,Harris\n")

    spark_engine = SparkEngine(spark=real_spark_session)
    spark_back = spark_engine.to_pandas(spark_engine.read_csv(str(path)))

    got = Counter(
        (str(r.geoid), str(r.name)) for r in spark_back.itertuples()
    )
    assert got == Counter(
        {("06037", "LA"): 1, ("01001", "Autauga"): 1, ("48201", "Harris"): 1}
    ), (
        "default read_csv must preserve leading-zero GEOIDs as strings; got "
        f"{spark_back.to_dict('records')}"
    )
