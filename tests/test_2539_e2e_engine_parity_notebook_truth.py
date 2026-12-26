"""Pin the real assertions in the engine-parity E2E notebook (#2539 B2/P2).

Guards against decay into an "it ran" demo: the journey must keep asserting
cross-engine result parity (pandas == DuckDB == Spark via assert_frame_equal)
and must keep showcasing the 9.0.0 BREAKING #2008 Spark-writer change (the
analytics save_as_spark defaults to errorifexists, raises on an existing path,
and only mode='overwrite' replaces it).
"""

from __future__ import annotations

from pathlib import Path

import nbformat
import pytest


NOTEBOOK = (
    Path(__file__).resolve().parents[1]
    / "notebooks/e2e/02_engine_parity_pipeline.ipynb"
)


@pytest.fixture(scope="module")
def code() -> dict[str, str]:
    if not NOTEBOOK.exists():
        pytest.skip(f"{NOTEBOOK} not present")
    nb = nbformat.read(NOTEBOOK, as_version=4)
    nbformat.validate(nb)
    return {cell.id: cell.source for cell in nb.cells if cell.cell_type == "code"}


def test_pandas_pipeline_uses_engine_abstraction(code: dict[str, str]) -> None:
    src = code["pandas-pipeline"]
    assert "get_engine(Engine.PANDAS)" in src
    assert ".groupby_agg(" in src
    assert ".join(" in src


def test_duckdb_asserts_parity_with_pandas(code: dict[str, str]) -> None:
    src = code["duckdb-pipeline"]
    assert "get_engine(Engine.DUCKDB)" in src
    assert "query_to_pandas(" in src
    assert "pd.testing.assert_frame_equal(pandas_ranking, duckdb_ranking" in src


def test_spark_leg_is_real_session_and_asserts_parity(code: dict[str, str]) -> None:
    src = code["spark-pipeline"]
    # A real local SparkSession and the real SparkEngine, not a schematic.
    assert "SparkSession.builder.master(" in src
    assert "SparkEngine(spark)" in src
    assert "spark_engine.groupby_agg(" in src and "spark_engine.join(" in src
    assert "pd.testing.assert_frame_equal(pandas_ranking, spark_ranking" in src


def test_2008_writer_breaking_change_asserted(code: dict[str, str]) -> None:
    src = code["writer-2008"]
    # The named analytics Spark writer, driven on the live session.
    assert "GoogleAnalyticsConnector()" in src
    assert "connector.save_as_spark(payload, output_path, spark_session=spark)" in src
    # Default must be errorifexists, a second write must raise, overwrite is the opt-in.
    assert 'parameters["mode"].default == "errorifexists"' in src
    assert 'assert refused, "#2008' in src
    assert 'mode="overwrite"' in src
    # Unknown modes rejected up front.
    assert "_validate_spark_write_mode(" in src
