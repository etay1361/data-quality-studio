"""CSV and XLSX reading (PRODUCT_SPEC.md, section 4; DEVELOPMENT_PLAN.md, task 2.1).

Reading happens in stages so the import page can change the header row and column
types without re-reading the whole file:

1. ``load_source`` validates the file and reads it once: CSV text is decoded, and an
   XLSX worksheet is read into a grid of cell values.
2. ``read_table`` applies the selected header row and returns a ``RawTable``.
3. ``type_table`` applies column types (``core.ingestion.column_types``) and returns a
   ``ParsedDataset``.

``build_dataset`` runs stages 2 and 3; ``read_dataset`` runs all three.
``preview_raw_rows`` shows rows as they appear in the file so the user can choose
the header row.

Reading rules:

- CSV files must be UTF-8 encoded (a byte-order mark is allowed) and use commas as
  separators. Files that are not valid UTF-8 are rejected instead of guessed at.
- Malformed CSV quoting, and data rows with more values than the header row, are
  errors. Nothing is silently truncated or shifted.
- Data rows with fewer values than the header row are completed with missing values.
- Blank rows below the header row are skipped, and so are columns that have neither
  a header nor any value. Both are reported in ``ParsedDataset.notices``.
- Empty header cells receive generated names ("Column 3"); duplicate names are made
  unique ("price (2)"). Both are reported in the notices.
- Only empty cells are missing values. Text such as ``N/A`` or ``null`` is kept as
  text, in CSV and XLSX alike, and reported in the notices.
- CSV cells are read as the exact text in the file. A column is converted to numbers
  or booleans only when that loses nothing (no leading zeros, at most 15 significant
  digits, no surrounding spaces); see ``core.ingestion.column_types``. The user may
  keep any column as text or, with a stated loss, convert a numeric-looking column.
- XLSX cells keep the types stored in the workbook (numbers, text, dates).
"""

import csv
import io
import math
import warnings
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time
from pathlib import PurePath
from types import MappingProxyType
from typing import Final

import openpyxl
import pandas as pd

from core.common.data_types import (
    ColumnSchema,
    ColumnTypePlan,
    FileType,
    ImportOptions,
    ImportType,
)
from core.common.exceptions import FileReadError, ImportOptionsError, InvalidFileError
from core.ingestion.column_types import apply_column_types, missing_marker_cells
from core.ingestion.schema_detection import describe_columns
from core.ingestion.xlsx_guard import UNREADABLE, WorksheetScan, check_archive, scan_worksheet

MAX_FILE_SIZE_MB: Final = 20
MAX_FILE_SIZE_BYTES: Final = MAX_FILE_SIZE_MB * 1024 * 1024
SUPPORTED_EXTENSIONS: Final = MappingProxyType({".csv": FileType.CSV, ".xlsx": FileType.XLSX})
CSV_ENCODING_LABEL: Final = "UTF-8"
RAW_PREVIEW_ROW_LIMIT: Final = 20

# utf-8-sig accepts files with or without a UTF-8 byte-order mark.
_CSV_CODEC: Final = "utf-8-sig"
_XLSX_UNREADABLE: Final = UNREADABLE  # one message for the reader and the guard


@dataclass(frozen=True)
class SourceFile:
    """An uploaded or bundled file: its name and raw bytes."""

    name: str
    content: bytes = field(repr=False)

    @property
    def size(self) -> int:
        return len(self.content)


@dataclass(frozen=True, eq=False)
class LoadedSource:
    """A validated file, read once and ready for header-row selection.

    CSV sources hold the decoded text; XLSX sources hold the selected worksheet as a
    grid of cell values with one row per worksheet row.
    """

    source_name: str
    file_type: FileType
    file_size_bytes: int
    sheet_name: str | None
    encoding: str | None
    text: str | None = field(default=None, repr=False)
    grid: pd.DataFrame | None = field(default=None, repr=False)
    worksheet: WorksheetScan | None = None  # XLSX: what the guard's scan found


@dataclass(frozen=True, eq=False)
class RawTable:
    """A file with its header row applied, before column types are applied.

    For CSV, ``data`` holds the exact cell text with ``None`` for empty cells; for XLSX
    it holds the cell values with the types stored in the workbook.
    """

    data: pd.DataFrame = field(repr=False)
    source_name: str
    file_type: FileType
    file_size_bytes: int
    header_row: int
    sheet_name: str | None
    encoding: str | None
    notices: tuple[str, ...]
    uncached_formula_cells: int = 0  # XLSX, in the header row and below


@dataclass(frozen=True, eq=False)
class ParsedDataset:
    """The result of reading a file with specific import options. Not yet imported.

    ``column_types`` describes how each CSV column was typed and which other types
    the user may choose; it is empty for XLSX files.
    """

    data: pd.DataFrame = field(repr=False)
    source_name: str
    file_type: FileType
    file_size_bytes: int
    options: ImportOptions
    encoding: str | None
    columns: tuple[ColumnSchema, ...]
    notices: tuple[str, ...]
    column_types: tuple[ColumnTypePlan, ...] = ()
    uncached_formula_cells: int = 0
    """XLSX formula cells (header row and below) with no saved result: imported as
    empty cells, because a workbook is read with the values its formulas last had."""

    @property
    def row_count(self) -> int:
        return len(self.data)

    @property
    def column_count(self) -> int:
        return len(self.data.columns)


# --- Validation ----------------------------------------------------------------------


def detect_file_type(file_name: str) -> FileType:
    """Return the file type from the file extension, or raise ``InvalidFileError``."""
    suffix = PurePath(file_name).suffix.lower()
    try:
        return SUPPORTED_EXTENSIONS[suffix]
    except KeyError:
        raise InvalidFileError(
            "Unsupported file type. Upload a .csv or .xlsx file."
            if suffix
            else "The file has no extension. Upload a .csv or .xlsx file."
        ) from None


def validate_source(source: SourceFile) -> FileType:
    """Check the file type, that the file is not empty, and the 20 MB size limit."""
    file_type = detect_file_type(source.name)
    if source.size == 0:
        raise InvalidFileError("The file is empty (0 bytes).")
    if source.size > MAX_FILE_SIZE_BYTES:
        raise InvalidFileError(
            f"The file is {source.size / (1024 * 1024):.1f} MB. "
            f"The maximum supported size is {MAX_FILE_SIZE_MB} MB."
        )
    return file_type


# --- Stage 1: load -------------------------------------------------------------------


def list_worksheets(source: SourceFile) -> tuple[str, ...]:
    """Return the names of the worksheets in an XLSX workbook, in workbook order."""
    if validate_source(source) is not FileType.XLSX:
        raise ImportOptionsError("Only XLSX workbooks contain worksheets.")
    check_archive(source.content)  # before openpyxl reads anything (Milestone 6.6)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            workbook = openpyxl.load_workbook(
                io.BytesIO(source.content), read_only=True, data_only=True
            )
    except Exception as error:  # openpyxl raises many unrelated types for bad input
        raise FileReadError(_XLSX_UNREADABLE) from error
    try:
        names = tuple(sheet.title for sheet in workbook.worksheets)
    finally:
        workbook.close()
    if not names:
        raise FileReadError("The workbook contains no worksheets.")
    return names


def load_source(source: SourceFile, *, sheet_name: str | None = None) -> LoadedSource:
    """Validate and read a file. XLSX files need ``sheet_name``; CSV files must not."""
    file_type = validate_source(source)
    if file_type is FileType.CSV:
        if sheet_name is not None:
            raise ImportOptionsError("CSV files have no worksheets.")
        return LoadedSource(
            source_name=source.name,
            file_type=file_type,
            file_size_bytes=source.size,
            sheet_name=None,
            encoding=CSV_ENCODING_LABEL,
            text=_decode_csv(source.content),
        )
    if sheet_name is None:
        raise ImportOptionsError("Select a worksheet.")
    if sheet_name not in list_worksheets(source):
        raise ImportOptionsError("The selected worksheet does not exist in this workbook.")
    scan = scan_worksheet(source.content, sheet_name)  # refuses it before it is read
    return LoadedSource(
        source_name=source.name,
        file_type=file_type,
        file_size_bytes=source.size,
        sheet_name=sheet_name,
        encoding=None,
        grid=_read_worksheet(source.content, sheet_name),
        worksheet=scan,
    )


def _decode_csv(content: bytes) -> str:
    try:
        text = content.decode(_CSV_CODEC)
    except UnicodeDecodeError as error:
        raise FileReadError(
            f"The file is not valid UTF-8 text (invalid byte at position {error.start:,}). "
            "It may use a different encoding or not be a CSV file. "
            "Save it as 'CSV UTF-8' and upload it again."
        ) from error
    if "\x00" in text:
        raise FileReadError("The file contains binary data and is not a CSV text file.")
    if not text.strip():
        raise FileReadError("The file contains no data.")
    return text


def _read_worksheet(content: bytes, sheet_name: str) -> pd.DataFrame:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            # Only empty cells are missing: text such as "N/A" stays text.
            grid = pd.read_excel(
                io.BytesIO(content),
                sheet_name=sheet_name,
                header=None,
                engine="openpyxl",
                keep_default_na=False,
                na_values=[""],
            )
    except Exception as error:  # see list_worksheets
        raise FileReadError(_XLSX_UNREADABLE) from error
    if grid.empty or grid.isna().all(axis=None):
        raise ImportOptionsError("The selected worksheet is empty.")
    return grid


# --- Raw preview ---------------------------------------------------------------------


def preview_raw_rows(loaded: LoadedSource, limit: int = RAW_PREVIEW_ROW_LIMIT) -> list[list[str]]:
    """Return the first rows exactly as they appear in the file, as text.

    Item ``i`` is row ``i + 1``, which is the number to use as the header row.
    """
    if loaded.file_type is FileType.CSV:
        return _csv_records(_text(loaded), limit=limit)
    return [
        [_cell_text(value) for value in row]
        for row in _grid(loaded).head(limit).itertuples(index=False, name=None)
    ]


# --- Stage 2: build ------------------------------------------------------------------


def build_dataset(
    loaded: LoadedSource,
    *,
    header_row: int,
    column_types: Mapping[str, ImportType] | None = None,
) -> ParsedDataset:
    """Apply the header row and column types to a loaded file."""
    return type_table(read_table(loaded, header_row=header_row), column_types)


def read_table(loaded: LoadedSource, *, header_row: int) -> RawTable:
    """Apply the header row to a loaded file; column types are applied by ``type_table``."""
    if isinstance(header_row, bool) or not isinstance(header_row, int) or header_row < 1:
        raise ImportOptionsError("The header row must be a whole number of 1 or more.")
    if loaded.file_type is FileType.CSV:
        data, header, row_notices = _build_csv(_text(loaded), header_row)
    else:
        data, header, row_notices = _build_xlsx(_grid(loaded), header_row)

    # Columns with neither a header nor any value carry no information (for example
    # trailing separators in CSV, or formatted but unused worksheet columns).
    dropped = [
        position
        for position, cell in enumerate(header, start=1)
        if not cell.strip() and data.iloc[:, position - 1].isna().all()
    ]
    kept = [position for position in range(1, len(header) + 1) if position not in dropped]
    names, notices = _column_names([header[position - 1] for position in kept], kept)
    data = data.iloc[:, [position - 1 for position in kept]].set_axis(names, axis=1)

    notices.extend(row_notices)
    if dropped:
        notices.append(
            f"{_count(len(dropped), 'column')} with no header and no values "
            f"({_positions(dropped)}) {'was' if len(dropped) == 1 else 'were'} left out."
        )
    markers, example = missing_marker_cells(data)
    if markers:
        notices.append(
            f"{_count(markers, 'cell')} {'contains' if markers == 1 else 'contain'} text "
            f'often used for missing values, for example "{example}". '
            f"{'It was' if markers == 1 else 'They were'} kept as text, not treated as "
            "missing. Profiling reports such values; Cleaning can replace them."
        )
    return RawTable(
        data=data,
        source_name=loaded.source_name,
        file_type=loaded.file_type,
        file_size_bytes=loaded.file_size_bytes,
        header_row=header_row,
        sheet_name=loaded.sheet_name,
        encoding=loaded.encoding,
        notices=tuple(notices),
        uncached_formula_cells=(
            0 if loaded.worksheet is None else loaded.worksheet.uncached_formulas_from(header_row)
        ),
    )


def type_table(
    table: RawTable, column_types: Mapping[str, ImportType] | None = None
) -> ParsedDataset:
    """Apply column types to a table and return the dataset ready for import.

    CSV columns get conservative automatic types, replaced by ``column_types`` where
    the user chose otherwise. XLSX cells keep their workbook types, so ``column_types``
    must be empty for XLSX.
    """
    plans: tuple[ColumnTypePlan, ...] = ()
    if table.file_type is FileType.CSV:
        data, plans = apply_column_types(table.data, column_types)
    else:
        if column_types:
            raise ImportOptionsError(
                "Column types can be changed only for CSV files. XLSX cells keep the "
                "types stored in the workbook."
            )
        data = table.data
    overrides = tuple(sorted((plan.name, plan.chosen) for plan in plans if plan.overridden))
    return ParsedDataset(
        data=data,
        source_name=table.source_name,
        file_type=table.file_type,
        file_size_bytes=table.file_size_bytes,
        options=ImportOptions(
            header_row=table.header_row, sheet_name=table.sheet_name, column_types=overrides
        ),
        encoding=table.encoding,
        columns=describe_columns(data),
        notices=table.notices,
        column_types=plans,
        uncached_formula_cells=table.uncached_formula_cells,
    )


def read_dataset(source: SourceFile, options: ImportOptions) -> ParsedDataset:
    """Validate, read, and parse a file in one step, with the options' column types."""
    loaded = load_source(source, sheet_name=options.sheet_name)
    return build_dataset(
        loaded, header_row=options.header_row, column_types=dict(options.column_types)
    )


def _build_csv(text: str, header_row: int) -> tuple[pd.DataFrame, list[str], list[str]]:
    records = _csv_records(text)
    _check_header_row(header_row, len(records), unit="file")
    header = records[header_row - 1]
    _check_header_not_empty(header, header_row)
    width = len(header)

    data_records: list[list[str]] = []
    blank_rows = short_rows = 0
    for row_number, record in enumerate(records[header_row:], start=header_row + 1):
        if not record:
            blank_rows += 1
            continue
        if len(record) > width:
            raise FileReadError(
                f"Row {row_number} has {len(record)} values, but header row {header_row} has "
                f"{width} columns. Check that row {header_row} is the header row and that "
                "the file uses commas as separators."
            )
        short_rows += len(record) < width
        data_records.append(record)
    _check_has_data(len(data_records), header_row)

    # The csv module has already split the records; pandas re-reads them as exact
    # text (no type inference, no stripping). Only empty cells, and cells missing from
    # short rows, are missing values. Types are applied later, without loss.
    buffer = io.StringIO()
    csv.writer(buffer, lineterminator="\n").writerows(data_records)
    buffer.seek(0)
    data = pd.read_csv(
        buffer,
        header=None,
        names=range(width),
        index_col=False,
        dtype=object,
        keep_default_na=False,
        na_values=[""],
        skip_blank_lines=False,
        low_memory=False,
    )
    if len(data) != len(data_records):  # defensive: never return a silently altered table
        raise FileReadError("The CSV file could not be read consistently.")

    notices = []
    if blank_rows:
        notices.append(f"{_count(blank_rows, 'blank row')} below the header row skipped.")
    if short_rows:
        notices.append(
            f"{_count(short_rows, 'row')} had fewer values than the header row; "
            "the missing cells are empty."
        )
    return data, list(header), notices


def _build_xlsx(grid: pd.DataFrame, header_row: int) -> tuple[pd.DataFrame, list[str], list[str]]:
    _check_header_row(header_row, len(grid), unit="worksheet")
    header = [_cell_text(value) for value in grid.iloc[header_row - 1]]
    _check_header_not_empty(header, header_row)

    body = grid.iloc[header_row:]
    blank = body.isna().all(axis=1)
    body = body.loc[~blank]
    _check_has_data(len(body), header_row)

    notices = []
    data = body.reset_index(drop=True).infer_objects()
    if blank_rows := int(blank.sum()):
        notices.append(f"{_count(blank_rows, 'blank row')} below the header row skipped.")
    return data, header, notices


# --- Helpers -------------------------------------------------------------------------


def _csv_records(text: str, limit: int | None = None) -> list[list[str]]:
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    records: list[list[str]] = []
    try:
        for record in reader:
            records.append(record)
            if limit is not None and len(records) >= limit:
                break
    except csv.Error as error:
        raise FileReadError(
            f"The CSV file is malformed near line {reader.line_num:,} ({error}). "
            "Check for unbalanced quotation marks."
        ) from error
    return records


def _column_names(header: Sequence[str], positions: Sequence[int]) -> tuple[list[str], list[str]]:
    """Return unique column names for the header cells, plus notices about changes.

    ``positions`` are the 1-based file column positions of the header cells.
    """
    generated: list[int] = []
    renamed = 0
    names: list[str] = []
    used: set[str] = set()
    for position, cell in zip(positions, header, strict=True):
        base = cell
        if not cell.strip():
            base = f"Column {position}"
            generated.append(position)
        name, suffix = base, 2
        while name in used:
            name, suffix = f"{base} ({suffix})", suffix + 1
        renamed += name != base
        used.add(name)
        names.append(name)

    notices = []
    if generated:
        notices.append(
            f"{_count(len(generated), 'header cell')} {'was' if len(generated) == 1 else 'were'} "
            f'empty; generated names such as "Column {generated[0]}" were used '
            f"({_positions(generated)})."
        )
    if renamed:
        notices.append(
            f"{_count(renamed, 'duplicate column name')} {'was' if renamed == 1 else 'were'} "
            'made unique by adding a number, for example "(2)".'
        )
    return names, notices


def _check_header_row(header_row: int, available: int, *, unit: str) -> None:
    if header_row > available:
        raise ImportOptionsError(
            f"Row {header_row} does not exist. The {unit} has {_count(available, 'row')}."
        )


def _check_header_not_empty(header: Sequence[str], header_row: int) -> None:
    if not any(cell.strip() for cell in header):
        raise ImportOptionsError(
            f"Row {header_row} is empty. Choose the row that contains the column names."
        )


def _check_has_data(row_count: int, header_row: int) -> None:
    if row_count == 0:
        raise ImportOptionsError(f"There are no data rows below header row {header_row}.")


def _cell_text(value: object) -> str:
    """Format a worksheet cell value as the text a user would recognize."""
    if value is None or value is pd.NaT or (isinstance(value, float) and math.isnan(value)):
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, datetime):
        return value.date().isoformat() if value.time() == time() else value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _text(loaded: LoadedSource) -> str:
    if loaded.text is None:
        raise ValueError("CSV source has no text")
    return loaded.text


def _grid(loaded: LoadedSource) -> pd.DataFrame:
    if loaded.grid is None:
        raise ValueError("XLSX source has no grid")
    return loaded.grid


def _count(number: int, noun: str) -> str:
    return f"{number:,} {noun}{'' if number == 1 else 's'}"


def _positions(positions: Sequence[int]) -> str:
    shown = ", ".join(str(position) for position in positions[:5])
    more = f" and {len(positions) - 5:,} more" if len(positions) > 5 else ""
    label = "column position" if len(positions) == 1 else "column positions"
    return f"{label} {shown}{more}"
