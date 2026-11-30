"""Tabular export to CSV and XLSX (PRODUCT_SPEC.md, section 10; ARCHITECTURE.md, 8.6).

Pure functions that write a whole table in memory, used by the Analysis page's quick
export and the Export page. The data is only read, so they may run outside the page's
script thread (deferred downloads). ``preflight`` says, without writing the file, whether
an export is possible and which notes it will carry: it counts with the same functions
the writers use, so a file's notes always match its preflight. Every column is
written, in order, with its name; row labels (the DataFrame index) are not written.

CSV (approved):
- UTF-8 with a byte-order mark, so spreadsheet programs read accents correctly; the
  importer accepts it. Lines end with CRLF (RFC 4180).
- Missing values are empty cells; numbers keep their full precision; booleans are True
  and False; dates and times are ISO 8601 (with the offset when they have a time zone).
- Formula protection: a text cell or column name that a spreadsheet could run as a
  formula (it starts with =, +, -, or @, possibly after spaces, or with a tab, carriage
  return, or line feed) is written with a leading apostrophe ('). Text cells are found
  by their values in every column that can hold text (object, string, category, and
  other non-numeric types), whatever the column's storage type. This changes those
  values, and the result says how many were changed. Numbers are never changed, so a
  negative number stays negative.
- CSV stores text only: column types are not kept, so importing the file again reads
  types from the text and may not give back the same types.

XLSX (approved):
- Text is always written as literal text, never as a formula, so it is not escaped and
  stays exactly as it is (leading zeros included). Column names are text too.
- Excel limits are checked first and the export is refused, never truncated: 1,048,576
  rows including the header row, 16,384 columns, 32,767 characters per cell, and no
  control characters that XLSX cannot store. XLSX is also refused above 2,000,000 cells
  (rows × columns; provisional, to be benchmarked in Phase 6.6), because writing it holds
  the whole workbook in memory; CSV has no such limit.
- Excel keeps about 15 significant digits: whole numbers with more than 15 digits (for
  example long identifiers stored as numbers) are written as text so no digit is lost,
  and so are exact decimals (``Decimal`` values) with more than 15 significant digits or
  outside Excel's number range; other exact decimals are numbers. Floating-point
  decimals are written as numbers and Excel shows at most 15 significant digits.
- Dates and times without a time zone are Excel dates; those with a time zone are ISO
  8601 text with their offset, because Excel has no time zones. Infinite numbers are
  written as text. Each such case is counted in the result's notes.
"""

import datetime as dt
import io
import math
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

import numpy as np
import openpyxl
import pandas as pd
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

from core.common.exceptions import ExportError

CSV_MIME: Final = "text/csv"
XLSX_MIME: Final = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_XLSX_ROWS: Final = 1_048_576  # including the header row
MAX_XLSX_COLUMNS: Final = 16_384
MAX_CELL_CHARS: Final = 32_767
MAX_XLSX_CELLS: Final = 2_000_000  # provisional (D2); re-evaluated in Phase 6.6
EXCEL_DIGITS: Final = 15
EXCEL_MIN_EXPONENT: Final = -307  # Excel numbers lie between about 1E-307 and 9.99E+307
EXCEL_MAX_EXPONENT: Final = 307
FORMULA_STARTS: Final = ("=", "+", "-", "@")
CONTROL_STARTS: Final = ("\t", "\r", "\n")
_SHEET_FORBIDDEN: Final = re.compile(r"[\[\]:*?/\\]")
_FILE_FORBIDDEN: Final = re.compile(r"[^\w.-]+", re.UNICODE)


@dataclass(frozen=True)
class ExportFile:
    """A finished export: its bytes, a file name, the media type, and what changed."""

    data: bytes
    file_name: str
    mime: str
    notes: tuple[str, ...] = ()


def needs_formula_escape(text: str) -> bool:
    """Whether a spreadsheet could run this text as a formula (see the module docs)."""
    if not text:
        return False
    if text.startswith(CONTROL_STARTS):
        return True
    stripped = text.lstrip()
    return bool(stripped) and stripped.startswith(FORMULA_STARTS)


def _may_hold_text(dtype) -> bool:
    """Whether a column of this type can hold text cells.

    Only numeric, boolean, date/time, and duration columns cannot; every other column
    (object, string, category, and any other type) is checked value by value, so text is
    protected and validated whatever the column's storage type.
    """
    return not (
        pd.api.types.is_numeric_dtype(dtype)
        or pd.api.types.is_bool_dtype(dtype)
        or pd.api.types.is_datetime64_any_dtype(dtype)
        or pd.api.types.is_timedelta64_dtype(dtype)
    )


def file_stem(name: str) -> str:
    """A safe file name from a user-visible name ("Paid orders" -> "Paid_orders")."""
    stem = _FILE_FORBIDDEN.sub("_", name).strip("._")
    return stem[:100] or "export"


# --- CSV -----------------------------------------------------------------------------


def _risky_cells(column: pd.Series) -> np.ndarray | None:
    """Which cells of a column a spreadsheet could run as a formula (None: none can)."""
    if not _may_hold_text(column.dtype):
        return None
    values = column.to_numpy(dtype=object)
    return np.fromiter(
        (isinstance(v, str) and needs_formula_escape(v) for v in values),
        dtype=bool,
        count=len(values),
    )


def _csv_notes(escaped_cells: int, escaped_headers: int) -> tuple[str, ...]:
    notes = ["CSV stores text only: column types are not kept."]
    if escaped_cells or escaped_headers:
        notes.append(
            f"{escaped_cells:,} text {_plural(escaped_cells, 'cell')} and {escaped_headers:,} "
            f"column {_plural(escaped_headers, 'name')} that a spreadsheet could run as a "
            "formula (starting with =, +, -, or @, or a tab or line break) were written "
            "with a leading apostrophe (')."
        )
    return tuple(notes)


def csv_export(data: pd.DataFrame, name: str) -> ExportFile:
    """The whole table as CSV (UTF-8 with a byte-order mark; see the module docs)."""
    frame = data.copy(deep=False)  # only escaped columns are replaced below
    escaped_cells = 0
    for position in range(frame.shape[1]):
        risky = _risky_cells(frame.iloc[:, position])
        if risky is not None and risky.any():
            values = frame.iloc[:, position].to_numpy(dtype=object)
            escaped_cells += int(risky.sum())
            fixed = np.array(
                [f"'{v}" if r else v for v, r in zip(values, risky, strict=True)], dtype=object
            )
            frame.isetitem(position, pd.Series(fixed, index=frame.index, dtype=object))
    headers = [str(label) for label in frame.columns]
    escaped_headers = sum(needs_formula_escape(h) for h in headers)
    frame.columns = [f"'{h}" if needs_formula_escape(h) else h for h in headers]
    buffer = io.StringIO()
    frame.to_csv(buffer, index=False, lineterminator="\r\n")
    notes = _csv_notes(escaped_cells, escaped_headers)
    return ExportFile(
        data=("﻿" + buffer.getvalue()).encode("utf-8"),
        file_name=f"{file_stem(name)}.csv",
        mime=CSV_MIME,
        notes=notes,
    )


# --- XLSX ----------------------------------------------------------------------------


def xlsx_problems(data: pd.DataFrame) -> tuple[str, ...]:
    """Why this table cannot be written as XLSX (empty when it can)."""
    problems = []
    if len(data) + 1 > MAX_XLSX_ROWS:
        problems.append(
            f"XLSX holds at most {MAX_XLSX_ROWS - 1:,} rows plus the header row; this table "
            f"has {len(data):,} rows. Use CSV, or filter to fewer rows."
        )
    if data.shape[1] > MAX_XLSX_COLUMNS:
        problems.append(
            f"XLSX holds at most {MAX_XLSX_COLUMNS:,} columns; this table has "
            f"{data.shape[1]:,}. Use CSV."
        )
    cells = len(data) * data.shape[1]
    if cells > MAX_XLSX_CELLS:
        problems.append(
            f"XLSX export is limited to {MAX_XLSX_CELLS:,} cells (rows × columns), because "
            f"the whole workbook is built in memory; this table has {cells:,}. Use CSV, or "
            "export fewer rows or columns."
        )
    texts = [str(label) for label in data.columns]
    for position in range(data.shape[1]):
        column = data.iloc[:, position]
        if _may_hold_text(column.dtype):
            texts.extend(v for v in column.to_numpy(dtype=object) if isinstance(v, str))
    too_long = sum(len(text) > MAX_CELL_CHARS for text in texts)
    if too_long:
        problems.append(
            f"{too_long:,} text {_plural(too_long, 'value')} are longer than the "
            f"{MAX_CELL_CHARS:,} characters an XLSX cell holds. Use CSV."
        )
    illegal = sum(bool(ILLEGAL_CHARACTERS_RE.search(text)) for text in texts)
    if illegal:
        problems.append(
            f"{illegal:,} text {_plural(illegal, 'value')} contain control characters that "
            "XLSX cannot store. Use CSV."
        )
    return tuple(problems)


def xlsx_export(data: pd.DataFrame, name: str, sheet_name: str | None = None) -> ExportFile:
    """The whole table as XLSX (see the module docs). Raises ``ExportError`` when an
    Excel limit would be exceeded; nothing is truncated."""
    problems = xlsx_problems(data)
    if problems:
        raise ExportError(" ".join(problems))
    workbook = openpyxl.Workbook(write_only=True)
    sheet = workbook.create_sheet(title=_sheet_title(sheet_name or name))
    counts = dict.fromkeys(_XLSX_NOTE_KEYS, 0)
    sheet.append([_text_cell(sheet, str(label)) for label in data.columns])
    columns = [data.iloc[:, i].to_numpy(dtype=object) for i in range(data.shape[1])]
    for row in range(len(data)):
        sheet.append([_cell(sheet, column[row], counts) for column in columns])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return ExportFile(
        data=buffer.getvalue(),
        file_name=f"{file_stem(name)}.xlsx",
        mime=XLSX_MIME,
        notes=_xlsx_notes(counts),
    )


_XLSX_NOTE_KEYS: Final = ("long_integers", "long_decimals", "zoned_dates", "infinite", "other")


def _xlsx_notes(counts: dict[str, int]) -> tuple[str, ...]:
    notes = []
    if counts["long_integers"]:
        notes.append(
            f"{counts['long_integers']:,} whole {_plural(counts['long_integers'], 'number')} "
            f"with more than {EXCEL_DIGITS} digits were written as text, because Excel keeps "
            f"only {EXCEL_DIGITS} significant digits."
        )
    if counts["long_decimals"]:
        notes.append(
            f"{counts['long_decimals']:,} exact decimal "
            f"{_plural(counts['long_decimals'], 'number')} with more than {EXCEL_DIGITS} "
            "significant digits, or outside Excel's number range, were written as text so no "
            "digit is lost."
        )
    if counts["zoned_dates"]:
        notes.append(
            f"{counts['zoned_dates']:,} {_plural(counts['zoned_dates'], 'date')} with a time "
            "zone were written as ISO 8601 text with their offset; Excel has no time zones."
        )
    if counts["infinite"]:
        notes.append(f"{counts['infinite']:,} infinite numbers were written as text.")
    if counts["other"]:
        notes.append(f"{counts['other']:,} other values were written as their text.")
    notes.append(
        f"Other decimals are numbers; Excel shows at most {EXCEL_DIGITS} significant digits."
    )
    return tuple(notes)


def _xlsx_value(value: object) -> tuple[object, bool, str | None]:
    """How XLSX stores a value: the value written, whether it is written as literal
    text, and the note it counts toward (None for none). The writer and the preflight
    both use this, so their counts always agree."""
    if value is None or value is pd.NaT or value is pd.NA:
        return None, False, None
    if isinstance(value, float | np.floating) and math.isnan(value):
        return None, False, None
    if isinstance(value, str):
        return value, True, None
    if isinstance(value, bool | np.bool_):
        return bool(value), False, None
    if isinstance(value, int | np.integer):
        number = int(value)
        if abs(number) >= 10**EXCEL_DIGITS:
            return str(number), True, "long_integers"
        return number, False, None
    if isinstance(value, float | np.floating):
        if math.isinf(value):
            return str(float(value)), True, "infinite"
        return float(value), False, None
    if isinstance(value, Decimal):
        if not value.is_finite():
            return str(value), True, "infinite"
        if not _fits_excel_number(value):
            return str(value), True, "long_decimals"
        return float(value), False, None
    if isinstance(value, pd.Timestamp | dt.datetime):
        if value.tzinfo is not None:
            return value.isoformat(), True, "zoned_dates"
        return pd.Timestamp(value).to_pydatetime(), False, None
    if isinstance(value, dt.date):
        return value, False, None
    if isinstance(value, pd.Timedelta | dt.timedelta):
        return pd.Timedelta(value).to_pytimedelta(), False, None
    return str(value), True, "other"


def _cell(sheet, value: object, counts: dict[str, int]) -> object:
    written, as_text, note = _xlsx_value(value)
    if note is not None:
        counts[note] += 1
    return _text_cell(sheet, written) if as_text else written


# --- Preflight -----------------------------------------------------------------------


@dataclass(frozen=True)
class ExportPreflight:
    """What an export would be, found without writing it: its file name and media
    type, why it cannot be made (empty when it can), and the notes it will carry."""

    file_name: str
    mime: str
    problems: tuple[str, ...]
    notes: tuple[str, ...]


def preflight(data: pd.DataFrame, name: str, fmt: str) -> ExportPreflight:
    """Check an export without building it (``fmt`` is "csv" or "xlsx")."""
    if fmt == "csv":
        escaped_cells = 0
        for position in range(data.shape[1]):
            risky = _risky_cells(data.iloc[:, position])
            if risky is not None:
                escaped_cells += int(risky.sum())
        escaped_headers = sum(needs_formula_escape(str(label)) for label in data.columns)
        return ExportPreflight(
            f"{file_stem(name)}.csv", CSV_MIME, (), _csv_notes(escaped_cells, escaped_headers)
        )
    if fmt != "xlsx":
        raise ValueError(f"unknown export format: {fmt!r}")
    problems = xlsx_problems(data)
    if problems:
        return ExportPreflight(f"{file_stem(name)}.xlsx", XLSX_MIME, problems, ())
    counts = dict.fromkeys(_XLSX_NOTE_KEYS, 0)
    for position in range(data.shape[1]):
        _count_xlsx_notes(data.iloc[:, position], counts)
    return ExportPreflight(f"{file_stem(name)}.xlsx", XLSX_MIME, (), _xlsx_notes(counts))


def _count_xlsx_notes(column: pd.Series, counts: dict[str, int]) -> None:
    """Add one column's notes, exactly as ``_xlsx_value`` counts them: typed columns at
    once (whole numbers, floats, true/false, dates, and text), others value by value."""
    dtype = column.dtype
    present = column.dropna()
    if pd.api.types.is_bool_dtype(dtype) or isinstance(dtype, pd.StringDtype):
        return
    if pd.api.types.is_timedelta64_dtype(dtype):
        return
    if pd.api.types.is_datetime64_any_dtype(dtype):
        if isinstance(dtype, pd.DatetimeTZDtype):
            counts["zoned_dates"] += len(present)
        return
    if pd.api.types.is_integer_dtype(dtype):
        values = present.to_numpy()
        counts["long_integers"] += int(
            ((values >= 10**EXCEL_DIGITS) | (values <= -(10**EXCEL_DIGITS))).sum()
        )
        return
    if pd.api.types.is_float_dtype(dtype):
        counts["infinite"] += int(np.isinf(present.to_numpy(dtype=np.float64)).sum())
        return
    for value in column.to_numpy(dtype=object):
        note = _xlsx_value(value)[2]
        if note is not None:
            counts[note] += 1


def build(data: pd.DataFrame, name: str, fmt: str, sheet_name: str | None = None) -> bytes:
    """The file's bytes (``fmt`` is "csv" or "xlsx"); for deferred downloads."""
    if fmt == "csv":
        return csv_export(data, name).data
    if fmt == "xlsx":
        return xlsx_export(data, name, sheet_name=sheet_name).data
    raise ValueError(f"unknown export format: {fmt!r}")


def _fits_excel_number(value: Decimal) -> bool:
    """Whether an Excel number holds this finite decimal without changing it: at most 15
    significant digits (trailing zeros do not count) within Excel's number range."""
    if value.is_zero():
        return True
    exact = value.normalize()
    return len(exact.as_tuple().digits) <= EXCEL_DIGITS and (
        EXCEL_MIN_EXPONENT <= exact.adjusted() <= EXCEL_MAX_EXPONENT
    )


def _text_cell(sheet, text: str) -> WriteOnlyCell:
    """A cell that Excel reads as literal text, never as a formula."""
    cell = WriteOnlyCell(sheet, value=text)
    cell.data_type = "s"
    return cell


def _sheet_title(name: str) -> str:
    title = _SHEET_FORBIDDEN.sub("_", name).strip("'")
    return title[:31] or "Data"


def _plural(count: int, word: str) -> str:
    return word if count == 1 else f"{word}s"
