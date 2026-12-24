"""#2323 engine-bypass exemptions: the duck-typed ``.toPandas()`` materialisation
utilities must NOT require ``pyspark``.

``spark_to_pandas``, ``export_pyspark_df_to_excel`` and ``print_debug_table``
each call ``.toPandas()`` on a passed-in object. They are duck-typed: they work
on anything exposing ``.toPandas()`` and import no pyspark. Routing them through
``SparkEngine().to_pandas(df)`` would reintroduce a hard pyspark dependency
(``SparkEngine.__init__`` imports pyspark and raises ``ImportError`` when it is
absent) for zero behavioural gain — there is no backend branch to remove.

This test pins that contract: each utility runs with ``pyspark`` imports
actively blocked, so a future "route it through the engine" regression reds
here. See ``docs/engines/INVARIANTS.md`` -> "Engine-bypass exemptions (#2323)".
"""
import builtins
import sys

import pandas as pd
import pytest

# Imported at module scope (no pyspark required) BEFORE the import-blocking
# fixture is active, so collection itself never trips the block.
from siege_utilities.databricks.dataframe_bridge import spark_to_pandas
from siege_utilities.distributed.spark_utils import (
    export_pyspark_df_to_excel,
    print_debug_table,
)


class _FakeToPandasDF:
    """An object exposing only ``.toPandas()`` (and ``.limit()``) — no pyspark."""

    def __init__(self, pdf: pd.DataFrame) -> None:
        self._pdf = pdf

    def toPandas(self) -> pd.DataFrame:  # noqa: N802 — mirrors Spark's API name
        return self._pdf.copy()

    def limit(self, n: int) -> "_FakeToPandasDF":
        return _FakeToPandasDF(self._pdf.head(int(n)))


@pytest.fixture
def no_pyspark(monkeypatch):
    """Make any runtime ``import pyspark`` raise.

    A regression that routes these utilities through ``SparkEngine`` (whose
    ``__init__`` imports pyspark) fails loudly under this fixture.
    """
    real_import = builtins.__import__

    def blocked(name, *args, **kwargs):
        if name == "pyspark" or name.startswith("pyspark."):
            raise ImportError("No module named 'pyspark' (blocked by #2323 test)")
        return real_import(name, *args, **kwargs)

    for mod in [m for m in list(sys.modules) if m == "pyspark" or m.startswith("pyspark.")]:
        monkeypatch.delitem(sys.modules, mod, raising=False)
    monkeypatch.setattr(builtins, "__import__", blocked)


def test_spark_to_pandas_is_duck_typed_without_pyspark(no_pyspark):
    pdf = pd.DataFrame({"a": [1, 2, 3], "b": ["x", "y", "z"]})
    out = spark_to_pandas(_FakeToPandasDF(pdf))
    pd.testing.assert_frame_equal(out, pdf)


def test_spark_to_pandas_limit_is_duck_typed_without_pyspark(no_pyspark):
    pdf = pd.DataFrame({"a": [1, 2, 3]})
    out = spark_to_pandas(_FakeToPandasDF(pdf), limit=2)
    assert list(out["a"]) == [1, 2]


def test_export_excel_is_duck_typed_without_pyspark(no_pyspark, tmp_path):
    pytest.importorskip("openpyxl")
    out = tmp_path / "o.xlsx"
    export_pyspark_df_to_excel(
        _FakeToPandasDF(pd.DataFrame({"a": [1, 2]})), file_name=str(out)
    )
    assert out.exists() and out.stat().st_size > 0


def test_print_debug_table_is_duck_typed_without_pyspark(no_pyspark):
    pytest.importorskip("tabulate")
    # Side-effect only (logs); must not raise and must not import pyspark.
    print_debug_table(_FakeToPandasDF(pd.DataFrame({"a": [1]})), "title")
