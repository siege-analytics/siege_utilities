"""Tabular export for report tables and arguments.

Renders report tables — a ``survey.models.Chain`` (via ``.to_dataframe()``), a
pandas ``DataFrame``, a mapping, or a list of records — to CSV or XLSX, either
returned as ``bytes`` or written atomically to a path. Also exports a list of
:class:`~siege_utilities.reporting.pages.page_models.Argument` objects as a
multi-section workbook/sheet.

CSV uses the stdlib; XLSX uses openpyxl (a core dependency). Path writes go
through :func:`siege_utilities.files.operations.atomic_write_path`, never a
direct final-path write.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import TYPE_CHECKING, Any, List, Optional, Sequence, Union

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .pages.page_models import Argument

__all__ = [
    "EMPHASIS_COLUMN",
    "SUPPORTED_TABULAR_FORMATS",
    "export_arguments",
    "export_table",
    "split_emphasis",
    "table_to_dataframe",
]

SUPPORTED_TABULAR_FORMATS = ("csv", "xlsx")

#: Reserved DataFrame column carrying a per-row emphasis hint for the HTML
#: renderer (values like "chosen" / "dim"). It is a rendering hint, not data, so
#: it is stripped from CSV/XLSX exports and from the displayed HTML table.
EMPHASIS_COLUMN = "__emphasis__"


def split_emphasis(df):
    """Split a DataFrame into (display_df, emphasis_list).

    If the reserved :data:`EMPHASIS_COLUMN` is present, it is removed from the
    returned DataFrame and its normalized lowercase values are returned as a
    per-row list; otherwise the list is ``None``.
    """
    if EMPHASIS_COLUMN not in df.columns:
        return df, None
    emphasis = []
    for value in df[EMPHASIS_COLUMN].tolist():
        # None, or a float NaN (``value != value``), means "no emphasis".
        if value is None or (isinstance(value, float) and value != value):
            emphasis.append(None)
        else:
            emphasis.append(str(value).strip().lower() or None)
    return df.drop(columns=[EMPHASIS_COLUMN]), emphasis


def table_to_dataframe(table: Any):
    """Coerce a report table to a flat pandas ``DataFrame``.

    Accepts a ``Chain`` (anything exposing ``to_dataframe()``), a ``DataFrame``,
    a mapping, a list of rows/records, or ``None``. A named index (e.g. a
    ``Chain``'s row-variable categories) is promoted to a leading column so it
    survives a flat export.
    """
    import pandas as pd

    if table is None:
        return pd.DataFrame()
    if isinstance(table, pd.DataFrame):
        df = table
    elif hasattr(table, "to_dataframe"):
        df = table.to_dataframe()
    elif isinstance(table, dict):
        df = pd.DataFrame(table)
    elif isinstance(table, (list, tuple)):
        df = pd.DataFrame(list(table))
    else:
        raise TypeError(f"cannot convert table of type {type(table).__name__} to a DataFrame")

    if df.index.name is not None:
        df = df.reset_index()
    return df


def export_table(
    table: Any, fmt: str, path: Optional[Union[str, Path]] = None
) -> bytes:
    """Export a single table (Chain/DataFrame/records) to ``fmt`` bytes.

    Args:
        table: The table to export (see :func:`table_to_dataframe`).
        fmt: ``"csv"`` or ``"xlsx"``.
        path: If given, the bytes are also written atomically to this path.

    Returns:
        The document bytes.
    """
    fmt = _check_fmt(fmt)
    df, _ = split_emphasis(table_to_dataframe(table))
    if fmt == "csv":
        data = _dataframe_csv_bytes(df)
    else:
        data = _dataframes_xlsx_bytes([("Table", df)])
    _maybe_write(data, path)
    return data


def export_arguments(
    arguments: Union["Argument", Sequence["Argument"]],
    fmt: str,
    path: Optional[Union[str, Path]] = None,
) -> bytes:
    """Export one or more ``Argument`` objects' tables to ``fmt`` bytes.

    CSV concatenates the sections (headline + table) into one document; XLSX
    writes one worksheet per argument.

    Args:
        arguments: A single ``Argument`` or a sequence of them.
        fmt: ``"csv"`` or ``"xlsx"``.
        path: If given, the bytes are also written atomically to this path.

    Returns:
        The document bytes.
    """
    fmt = _check_fmt(fmt)
    args = _as_list(arguments)
    if fmt == "csv":
        data = _arguments_csv_bytes(args)
    else:
        sheets = [(getattr(a, "headline", None) or f"Item {i}",
                   split_emphasis(table_to_dataframe(a.table))[0])
                  for i, a in enumerate(args, start=1)]
        data = _dataframes_xlsx_bytes(sheets)
    _maybe_write(data, path)
    return data


# --------------------------------------------------------------------------- csv

# Spreadsheet formula-injection triggers: a cell whose text starts with one of
# these is prefixed with a single quote so Excel/Sheets treat it as text, not a
# live formula (CWE-1236). Applied to both CSV and XLSX output.
_FORMULA_TRIGGERS = ("=", "+", "-", "@", "\t", "\r", "\n")


def _formula_guard(value: Any) -> Any:
    if isinstance(value, str) and value[:1] in _FORMULA_TRIGGERS:
        return "'" + value
    return value


def _guard_row(values) -> list:
    return [_formula_guard(v) for v in values]


def _dataframe_csv_bytes(df) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    if not df.empty:
        writer.writerow(_guard_row(str(c) for c in df.columns))
        for row in df.itertuples(index=False, name=None):
            writer.writerow(_guard_row(row))
    return buffer.getvalue().encode("utf-8")


def _arguments_csv_bytes(args: List["Argument"]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    for index, arg in enumerate(args):
        if index:
            writer.writerow([])
        headline = getattr(arg, "headline", None)
        if headline:
            writer.writerow(_guard_row([headline]))
        narrative = getattr(arg, "narrative", None)
        if narrative:
            writer.writerow(_guard_row([narrative]))
        df, _ = split_emphasis(table_to_dataframe(arg.table))
        if not df.empty:
            writer.writerow(_guard_row(str(c) for c in df.columns))
            for row in df.itertuples(index=False, name=None):
                writer.writerow(_guard_row(row))
        for link in (getattr(arg, "links", None) or []):
            writer.writerow(_guard_row([f"{link.kind or 'link'}: {link.label}", link.url]))
    return buffer.getvalue().encode("utf-8")


# --------------------------------------------------------------------------- xlsx

def _dataframes_xlsx_bytes(sheets: Sequence) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    workbook = Workbook()
    workbook.remove(workbook.active)
    used: set = set()
    for index, (title, df) in enumerate(sheets, start=1):
        sheet = workbook.create_sheet(title=_safe_sheet_title(title, index, used))
        _write_dataframe_sheet(sheet, df, Font)
    if not workbook.sheetnames:
        workbook.create_sheet(title="Table")
    stream = io.BytesIO()
    workbook.save(stream)
    return stream.getvalue()


def _write_dataframe_sheet(sheet, df, Font) -> None:
    import pandas as pd

    if df.empty:
        return
    headers = [str(c) for c in df.columns]
    for col, header in enumerate(headers, start=1):
        cell = sheet.cell(row=1, column=col, value=_formula_guard(header))
        cell.font = Font(bold=True)
    row_cursor = 2
    for record in df.itertuples(index=False, name=None):
        for col, value in enumerate(record, start=1):
            sheet.cell(row=row_cursor, column=col, value=_cell_value(value, pd))
        row_cursor += 1


def _cell_value(value: Any, pd) -> Any:
    if value is None:
        return None
    if isinstance(value, str):
        return _formula_guard(value)
    if isinstance(value, (int, float, bool)):
        return value
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return _formula_guard(str(value))


def _safe_sheet_title(raw: Any, index: int, used: set) -> str:
    cleaned = "".join("_" if ch in "[]:*?/\\" else ch for ch in str(raw)).strip()
    cleaned = (cleaned or f"Item {index}")[:28]
    title = cleaned
    suffix = 1
    while title.lower() in used:
        title = f"{cleaned[:25]}_{suffix}"
        suffix += 1
    used.add(title.lower())
    return title


# --------------------------------------------------------------------------- helpers

def _check_fmt(fmt: str) -> str:
    fmt = fmt.lower()
    if fmt not in SUPPORTED_TABULAR_FORMATS:
        raise ValueError(
            f"unsupported tabular format {fmt!r}; expected one of {SUPPORTED_TABULAR_FORMATS}"
        )
    return fmt


def _as_list(arguments) -> list:
    if isinstance(arguments, (list, tuple)):
        return list(arguments)
    return [arguments]


def _maybe_write(data: bytes, path: Optional[Union[str, Path]]) -> None:
    if path is None:
        return
    from siege_utilities.files.operations import atomic_write_path

    with atomic_write_path(path) as tmp:
        tmp.write_bytes(data)
