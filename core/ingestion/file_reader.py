"""CSV and XLSX reading (PRODUCT_SPEC.md, section 4; DEVELOPMENT_PLAN.md, task 2.1).

Reading happens in two stages so the import page can change the header row without
re-reading the whole file:

1. ``load_source`` validates the file and reads it once: CSV text is decoded, and an
   XLSX worksheet is read into a grid of cell values.
2. ``build_dataset`` applies the selected header row and returns a ``ParsedDataset``.

``read_dataset`` runs both stages. ``preview_raw_rows`` shows rows as they appear in
the file so the user can choose the header row.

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
- Value types are inferred by pandas. Empty cells and pandas' standard missing-value
  markers (for example ``NA``, ``N/A``, ``null``) are read as missing values.
"""

import csv
import io
import math
import warnings
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time
from pathlib import PurePath
from types import MappingProxyType
from typing import Final

import openpyxl
import pandas as pd

from core.common.data_types import ColumnSchema, FileType, ImportOptions
from core.common.exceptions import FileReadError, ImportOptionsError, InvalidFileError
from core.ingestion.schema_detection import describe_columns

MAX_FILE_SIZE_MB: Final = 20
MAX_FILE_SIZE_BYTES: Final = MAX_FILE_SIZE_MB * 1024 * 1024
SUPPORTED_EXTENSIONS: Final = MappingProxyType({".csv": FileType.CSV, ".xlsx": FileType.XLSX})
CSV_ENCODING_LABEL: Final = "UTF-8"
RAW_PREVIEW_ROW_LIMIT: Final = 20

# utf-8-sig accepts files with or without a UTF-8 byte-order mark.
_CSV_CODEC: Final = "utf-8-sig"
_XLSX_UNREADABLE: Final = (
    "The file could not be read as an XLSX workbook. It may be corrupt, "
    "password-protected, or saved in a different format such as XLS. "
    "Open it in a spreadsheet application, save it as .xlsx, and try again."
)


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


@dataclass(frozen=True, eq=False)
class ParsedDataset:
    """The result of reading a file with specific import options. Not yet imported."""

    data: pd.DataFrame = field(repr=False)
    source_name: str
    file_type: FileType
    file_size_bytes: int
    options: ImportOptions
    encoding: str | None
    columns: tuple[ColumnSchema, ...]
    notices: tuple[str, ...]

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
    return LoadedSource(
        source_name=source.name,
        file_type=file_type,
        file_size_bytes=source.size,
        sheet_name=sheet_name,
        encoding=None,
        grid=_read_worksheet(source.content, sheet_name),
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
            grid = pd.read_excel(
                io.BytesIO(content), sheet_name=sheet_name, header=None, engine="openpyxl"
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


def build_dataset(loaded: LoadedSource, *, header_row: int) -> ParsedDataset:
    """Apply the header row to a loaded file and return the parsed dataset."""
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
    return ParsedDataset(
        data=data,
        source_name=loaded.source_name,
        file_type=loaded.file_type,
        file_size_bytes=loaded.file_size_bytes,
        options=ImportOptions(header_row=header_row, sheet_name=loaded.sheet_name),
        encoding=loaded.encoding,
        columns=describe_columns(data),
        notices=tuple(notices),
    )


def read_dataset(source: SourceFile, options: ImportOptions) -> ParsedDataset:
    """Validate, read, and parse a file in one step."""
    loaded = load_source(source, sheet_name=options.sheet_name)
    return build_dataset(loaded, header_row=options.header_row)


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

    # The csv module has already split the records; pandas re-reads them only to
    # infer value types, using the same rules as pandas.read_csv.
    buffer = io.StringIO()
    csv.writer(buffer, lineterminator="\n").writerows(data_records)
    buffer.seek(0)
    data = pd.read_csv(
        buffer,
        header=None,
        names=range(width),
        index_col=False,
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
