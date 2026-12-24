"""Tests for siege_utilities.integrations.parsons._adapter.

Every code path in ``parsons_table_to_dataframe`` and
``dataframe_to_parsons_table`` is exercised. Round-trip fidelity across
the 8 canonical shapes from the P0-3 spike is verified. The error paths
(pandas missing, parsons missing, generic petl failure) each have a
targeted test — SU-4b compliance.
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from typing import Any
from unittest import mock

import pytest

pd = pytest.importorskip("pandas")

# The whole adapter is a no-op if Parsons isn't installed.
parsons = pytest.importorskip("parsons")
from parsons import Table  # noqa: E402

from siege_utilities.connectors._protocol import ConnectorError  # noqa: E402
from siege_utilities.integrations.parsons._adapter import (  # noqa: E402
    dataframe_to_parsons_table,
    parsons_table_to_dataframe,
)


# ---------------------------------------------------------------------------
# Round-trip fidelity — 8 canonical shapes from P0-3 spike
# ---------------------------------------------------------------------------


def _case_empty() -> Table:
    return Table([[]])


def _case_empty_headers() -> Table:
    return Table([["col_a", "col_b"]])


def _case_single_row() -> Table:
    return Table([["name", "count"], ["alpha", 1]])


def _case_large() -> Table:
    rows = [["id", "value"]] + [[i, i * 2] for i in range(1_000)]
    return Table(rows)


def _case_mixed_types() -> Table:
    return Table([
        ["i", "f", "s", "d", "none_col", "b", "lst", "dct"],
        [1, 2.5, "hello", datetime(2026, 1, 1, tzinfo=timezone.utc), None, True, [1, 2, 3], {"key": "value"}],
        [2, 3.14, "world", datetime(2026, 6, 15, tzinfo=timezone.utc), None, False, [], {}],
    ])


def _case_weird_columns() -> Table:
    return Table([
        ["col with spaces", "unicode_名前", "select", "from", "where"],
        [1, "a", "x", "y", "z"],
        [2, "b", "x2", "y2", "z2"],
    ])


def _case_duplicate_columns() -> Table:
    return Table([["col", "col"], [1, 2], [3, 4]])


def _case_all_none_column() -> Table:
    return Table([
        ["id", "always_none"],
        [1, None],
        [2, None],
    ])


CASES = [
    ("empty", _case_empty),
    ("empty_headers", _case_empty_headers),
    ("single_row", _case_single_row),
    ("large_1k", _case_large),
    ("mixed_types", _case_mixed_types),
    ("weird_columns", _case_weird_columns),
    ("duplicate_columns", _case_duplicate_columns),
    ("all_none_column", _case_all_none_column),
]


@pytest.mark.parametrize("name,factory", CASES, ids=[c[0] for c in CASES])
def test_table_to_dataframe_preserves_records(name: str, factory: Any) -> None:
    """Every canonical shape survives Table -> DataFrame.

    ``mixed_types`` and ``duplicate_columns`` are excluded from this
    scaffold-based check — round-trip fidelity for both is verified by
    :func:`test_dataframe_to_table_roundtrip_via_dataframe` below, which
    uses ``pd.testing.assert_frame_equal`` (NaN + dtype-aware). Here we
    would false-fail on:

    - ``mixed_types``: pandas rewrites ``datetime.datetime(tz=UTC)`` as
      ``Timestamp(tz='UTC')``. Semantically identical, distinct ``repr``.
    - ``duplicate_columns``: pandas emits a UserWarning that duplicate
      columns are dropped when materializing to records, so
      ``df.to_dict(orient='records')`` loses the second ``col``.
    """
    if name in ("mixed_types", "duplicate_columns"):
        pytest.skip(
            f"records-based check does not model pandas' {name} rewrite; "
            f"round-trip fidelity is asserted in the assert_frame_equal test"
        )

    original = factory()
    original_records = list(original.to_dicts())

    df = parsons_table_to_dataframe(original)

    assert isinstance(df, pd.DataFrame)
    df_records = df.to_dict(orient="records")

    # Convert every value to str for NaN-tolerant record equality
    # (float('nan') != float('nan') under ==).
    assert _record_repr(df_records) == _record_repr(original_records)


@pytest.mark.parametrize("name,factory", CASES, ids=[c[0] for c in CASES])
def test_dataframe_to_table_roundtrip_via_dataframe(name: str, factory: Any) -> None:
    """DataFrame -> Table survives Table -> DataFrame the second time."""
    original = factory()
    df = parsons_table_to_dataframe(original)

    reconstructed_table = dataframe_to_parsons_table(df)
    assert isinstance(reconstructed_table, Table)

    df2 = parsons_table_to_dataframe(reconstructed_table)
    # DataFrame equality is dtype-aware; use pd.testing so NaN cells are
    # treated as equal.
    pd.testing.assert_frame_equal(df, df2, check_dtype=True)


def _record_repr(records: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Convert every value to str for NaN-tolerant record equality."""
    return [{k: repr(v) for k, v in row.items()} for row in records]


# ---------------------------------------------------------------------------
# Error paths — each raise in the adapter is exercised
# ---------------------------------------------------------------------------


class TestAdapterErrorPaths:
    def test_table_to_dataframe_wraps_generic_exception(self) -> None:
        broken = mock.MagicMock(spec=Table)
        broken.to_dataframe.side_effect = ValueError("petl blew up")

        with pytest.raises(ConnectorError) as exc_info:
            parsons_table_to_dataframe(broken)

        assert isinstance(exc_info.value.__cause__, ValueError)
        assert "parsons-adapter" in str(exc_info.value)

    def test_table_to_dataframe_wraps_import_error(self) -> None:
        broken = mock.MagicMock(spec=Table)
        broken.to_dataframe.side_effect = ImportError("pandas missing")

        with pytest.raises(ConnectorError) as exc_info:
            parsons_table_to_dataframe(broken)

        # ImportError branch adds the parsons-* extras hint.
        assert "parsons-*" in str(exc_info.value)
        assert isinstance(exc_info.value.__cause__, ImportError)

    def test_table_to_dataframe_rejects_non_dataframe_return(self) -> None:
        """If parsons' ``Table.to_dataframe()`` ever returns a non-DataFrame
        (API drift), we fail loud as ConnectorError rather than hand a
        surprise type to the caller. (#1168 item C.)"""
        broken = mock.MagicMock(spec=Table)
        # Simulate a future parsons returning e.g. a list of records.
        broken.to_dataframe.return_value = [{"a": 1}]

        with pytest.raises(ConnectorError) as exc_info:
            parsons_table_to_dataframe(broken)

        msg = str(exc_info.value)
        assert "not a pandas.DataFrame" in msg
        assert "list" in msg  # names the offending type
        # Contract violation, not an underlying exception — no chained cause.
        assert exc_info.value.__cause__ is None

    def test_table_to_dataframe_accepts_real_dataframe(self) -> None:
        """A genuine DataFrame return passes the isinstance guard unchanged."""
        t = Table([["name", "n"], ["a", 1], ["b", 2]])
        df = parsons_table_to_dataframe(t)
        assert isinstance(df, pd.DataFrame)
        assert list(df.columns) == ["name", "n"]

    def test_dataframe_to_table_wraps_generic_exception(self) -> None:
        df = pd.DataFrame({"a": [1, 2, 3]})
        with mock.patch("parsons.Table.from_dataframe", side_effect=RuntimeError("bad")):
            with pytest.raises(ConnectorError) as exc_info:
                dataframe_to_parsons_table(df)

        assert isinstance(exc_info.value.__cause__, RuntimeError)
        assert "parsons-adapter" in str(exc_info.value)

    def test_dataframe_to_table_wraps_missing_parsons(self) -> None:
        """The deferred ``from parsons import Table`` failing is translated
        to ConnectorError rather than leaking a bare ImportError.

        This targets the FIRST try/except in ``dataframe_to_parsons_table``
        (the deferred ``from parsons import Table`` import), which is a
        DISTINCT code path from the ``Table.from_dataframe()`` call covered
        by :meth:`test_dataframe_to_table_wraps_generic_exception`.

        Mechanism: setting ``sys.modules['parsons'] = None`` makes
        ``import parsons`` raise ``ImportError`` per the CPython import
        protocol ("import of parsons halted; None in sys.modules") — the
        exact shape a genuinely-uninstalled parsons produces at the
        deferred import site. The prior version of this test shadowed
        ``parsons`` with a truthy ``MagicMock`` (so the import SUCCEEDED)
        and forced the error from a patched ``from_dataframe``, meaning it
        silently exercised the second branch, not the import branch it
        claimed to. (#1168 item D.)
        """
        df = pd.DataFrame({"a": [1]})

        with mock.patch.dict(sys.modules, {"parsons": None}):
            with pytest.raises(ConnectorError) as exc_info:
                dataframe_to_parsons_table(df)

        assert isinstance(exc_info.value.__cause__, ImportError)
        # ImportError branch surfaces the "which extra to install" hint.
        assert "parsons-*" in str(exc_info.value)
