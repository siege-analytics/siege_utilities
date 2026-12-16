"""Table data utilities for the reporting module."""

from __future__ import annotations

from typing import Any, List, Optional, Union

__all__ = ["sort_table_data"]

# Currency symbols removed before a formatted number is parsed (#1602).
_CURRENCY_SYMBOLS = "$€£¥₹₩"  # $ € £ ¥ ₹ ₩
_UNICODE_MINUS = "−"


def _number_from_text(text: str) -> Optional[float]:
    """Parse a formatted number such as ``"$1,200"``, ``"(1,234)"`` or ``"45%"``.

    Accepts currency symbols, thousands separators, a percent sign, the
    Unicode minus sign and accounting negatives in parentheses. Returns
    None for text that is not a number.
    """
    cleaned = text.strip().replace(_UNICODE_MINUS, "-")
    negative = cleaned.startswith("(") and cleaned.endswith(")")
    if negative:
        cleaned = cleaned[1:-1]
    for symbol in _CURRENCY_SYMBOLS + ",%":
        cleaned = cleaned.replace(symbol, "")
    cleaned = cleaned.strip().rstrip("s")
    try:
        value = float(cleaned)
    except ValueError:
        return None
    return -value if negative else value


def _is_missing(value: Any) -> bool:
    """Whether *value* is None or a NaN-like value (NaN, NaT, pandas NA)."""
    if value is None:
        return True
    try:
        return bool(value != value)
    except (TypeError, ValueError):  # pandas.NA cannot be converted to bool
        return True


def sort_table_data(
    table_data: List[List],
    sort_by: Optional[Union[int, str]] = None,
    sort_order: str = "asc",
    has_header: bool = True,
) -> List[List]:
    """Sort table rows by a column.

    Args:
        table_data: Table as list of lists. First row may be headers.
        sort_by: Column index (int) or header name (str) to sort by.
            ``None`` preserves existing order.
        sort_order: ``'asc'`` or ``'desc'``.
        has_header: Whether the first row is a header row.

    Numbers sort by value, including text such as ``"$1,200"``,
    ``"(1,234)"`` (negative), ``"−5"`` or ``"45%"``; other text sorts after
    numbers in ascending order, case-insensitively. Rows whose value is None
    or NaN always come last, in input order, whichever the sort order.

    Returns:
        A new list with rows sorted. The header row (if present) stays first.

    Raises:
        ValueError: If *sort_order* is not ``'asc'`` or ``'desc'``,
            or *sort_by* names a column not found in the header.
        IndexError: If *sort_by* is an int outside the column range.
    """
    if sort_by is None:
        return list(table_data)

    if sort_order not in ("asc", "desc"):
        raise ValueError(
            f"sort_order must be 'asc' or 'desc', got {sort_order!r}"
        )

    if not table_data:
        return list(table_data)

    if has_header:
        header = table_data[0]
        rows = table_data[1:]
    else:
        header = None
        rows = list(table_data)

    if isinstance(sort_by, str):
        if header is None:
            raise ValueError(
                "sort_by is a column name but has_header=False"
            )
        try:
            col_idx = [str(h) for h in header].index(sort_by)
        except ValueError:
            raise ValueError(
                f"Column {sort_by!r} not found in headers {header}"
            ) from None
    else:
        col_idx = sort_by
        if table_data and (col_idx < 0 or col_idx >= len(table_data[0])):
            raise IndexError(
                f"sort_by index {col_idx} out of range for "
                f"{len(table_data[0])} columns"
            )

    def _sort_key(row):
        val = row[col_idx]
        if isinstance(val, str):
            number = _number_from_text(val)
            return (1, val.lower()) if number is None else (0, number)
        return (0, val)

    # Missing values are kept out of the sort and always go last, in both
    # directions; reversing a key that puts them last would put them first,
    # and NaN compares false with everything (#1602).
    present = [row for row in rows if not _is_missing(row[col_idx])]
    missing = [row for row in rows if _is_missing(row[col_idx])]
    sorted_rows = sorted(present, key=_sort_key, reverse=(sort_order == "desc")) + missing

    if header is not None:
        return [header] + sorted_rows
    return sorted_rows
