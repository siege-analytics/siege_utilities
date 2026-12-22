"""#1546: engine INVARIANTS parity for join collisions and NaN filtering.

- join: a non-key column present on both sides is renamed with `_x`/`_y`
  on every engine (pandas/DuckDB via merge suffixes; Spark by renaming before
  the join). docs/engines/INVARIANTS.md #join.
- filter: NaN/NA in the condition is treated as False on every engine, instead
  of raising `ValueError: Cannot mask with non-boolean array containing NA`.
  docs/engines/INVARIANTS.md #filter.

pandas and DuckDB are exercised against real frames. The Spark join is driven
through a JVM-free stand-in frame (the method only touches `.columns`,
`.withColumnRenamed` and `.join`), so the rename behaviour is checked without a
SparkSession; a live-Spark parity check runs under CI where pyspark is present.
"""

import numpy as np
import pandas as pd
import pytest

from siege_utilities.engines.dataframe_engine import (
    PandasEngine,
    DuckDBEngine,
    PostGISEngine,
    SparkEngine,
)

PANDAS_FAMILY = [PandasEngine, DuckDBEngine, PostGISEngine]


def _pandas_family_engine(cls):
    # PostGISEngine.__init__ needs a connection; join/filter never use it.
    return cls.__new__(cls)


class TestJoinSuffixParity:
    @pytest.mark.parametrize("cls", PANDAS_FAMILY)
    def test_collision_uses_left_right_suffixes(self, cls):
        eng = _pandas_family_engine(cls)
        left = pd.DataFrame({"k": [1], "v": [10]})
        right = pd.DataFrame({"k": [1], "v": [20]})
        out = eng.join(left, right, on="k")
        assert list(out.columns) == ["k", "v_x", "v_y"]
        assert out["v_x"].iloc[0] == 10
        assert out["v_y"].iloc[0] == 20

    def test_spark_renames_colliding_nonkey_columns(self):
        """SparkEngine must rename colliding non-key columns to _x/_y
        BEFORE joining, so the result is not an unselectable ambiguous frame."""

        class _FakeSparkDF:
            def __init__(self, columns, log):
                self.columns = list(columns)
                self._log = log

            def withColumnRenamed(self, old, new):  # noqa: N802 - Spark API
                self._log.append(("rename", old, new))
                cols = [new if c == old else c for c in self.columns]
                return _FakeSparkDF(cols, self._log)

            def join(self, other, on, how):  # noqa: N802 - Spark API
                keys = [on] if isinstance(on, str) else list(on)
                self._log.append(("join", tuple(self.columns), tuple(other.columns), how))
                out = list(self.columns) + [c for c in other.columns if c not in keys]
                return _FakeSparkDF(out, self._log)

        log = []
        eng = SparkEngine.__new__(SparkEngine)
        left = _FakeSparkDF(["k", "v"], log)
        right = _FakeSparkDF(["k", "v"], log)
        result = eng.join(left, right, on="k", how="inner")
        assert list(result.columns) == ["k", "v_x", "v_y"]
        assert ("rename", "v", "v_x") in log
        assert ("rename", "v", "v_y") in log

    def test_spark_no_rename_without_collision(self):
        class _FakeSparkDF:
            def __init__(self, columns, log):
                self.columns = list(columns)
                self._log = log

            def withColumnRenamed(self, old, new):  # noqa: N802
                self._log.append(("rename", old, new))
                return self

            def join(self, other, on, how):  # noqa: N802
                self._log.append(("join",))
                return self

        log = []
        eng = SparkEngine.__new__(SparkEngine)
        eng.join(_FakeSparkDF(["k", "a"], log), _FakeSparkDF(["k", "b"], log), on="k")
        assert not any(e[0] == "rename" for e in log)


class TestFilterNaNAsFalse:
    @pytest.mark.parametrize("cls", PANDAS_FAMILY)
    def test_object_mask_with_nan_is_false(self, cls):
        eng = _pandas_family_engine(cls)
        df = pd.DataFrame({"name": ["ax", "b", None, "cx"]})
        cond = df["name"].str.contains("x")  # NaN where name is None
        assert cond.isna().any()  # precondition: the mask has NaN
        out = eng.filter(df, cond)
        assert out["name"].tolist() == ["ax", "cx"]

    @pytest.mark.parametrize("cls", PANDAS_FAMILY)
    def test_float_mask_with_nan_is_false(self, cls):
        eng = _pandas_family_engine(cls)
        df = pd.DataFrame({"name": ["a", "b", "c", "d"]})
        cond = pd.Series([1.0, np.nan, 0.0, 1.0])
        out = eng.filter(df, cond)
        assert out["name"].tolist() == ["a", "d"]

    def test_plain_boolean_mask_unaffected(self):
        eng = PandasEngine()
        df = pd.DataFrame({"name": ["a", "b", "c"]})
        out = eng.filter(df, pd.Series([True, False, True]))
        assert out["name"].tolist() == ["a", "c"]

    def test_object_ndarray_mask_with_none(self):
        eng = PandasEngine()
        df = pd.DataFrame({"name": ["a", "b", "c", "d"]})
        mask = np.array([True, None, False, True], dtype=object)
        out = eng.filter(df, mask)
        assert out["name"].tolist() == ["a", "d"]
