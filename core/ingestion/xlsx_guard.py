"""Resource checks of an XLSX workbook before openpyxl reads it (Milestone 6.6).

An XLSX file is a ZIP archive of XML parts. A file within the 20 MB upload limit can
expand to hundreds of megabytes of XML and millions of cells (realistic worksheet XML
compresses about 13 times; crafted files far more), and openpyxl and pandas hold every
cell, and the whole shared-strings table, in memory. So nothing is handed to openpyxl
until these checks pass, and the checks themselves are bounded:

- ``check_archive`` (before any workbook loading, including the worksheet list): the
  archive opens and is not encrypted or damaged, its member count and every member's
  *declared* size are within limits, and each part openpyxl loads up front (the
  workbook, its relationships, content types, styles, theme, and shared strings) is
  decompressed in a stream that stops at its limit, so its *actual* size is checked,
  not only the declared one; the shared strings are counted as they stream. XML with a
  document type declaration is refused (Office never writes one).
- ``scan_worksheet`` (once the worksheet is chosen, before it is read): the worksheet's
  XML is streamed, its actual size capped, and its cells counted with the effective
  grid that pandas builds (the rows and columns up to the last cell with a value,
  however sparse); the scan stops as soon as a limit is exceeded. It also counts
  formula cells without a saved (cached) result, which are imported as empty.

A high compression ratio alone is never a reason to refuse: only sizes and counts are.
Metadata (ZIP sizes, the worksheet's declared dimension) is never trusted alone.
Refusals say what is too large and what to do. Nothing is ever truncated.
"""

import io
import posixpath
import re
import zipfile
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import IO, Final
from xml.etree import ElementTree
from xml.parsers import expat

from core.common.exceptions import FileReadError, ImportOptionsError

MIB: Final = 2**20
UNREADABLE: Final = (
    "The file could not be read as an XLSX workbook. It may be corrupt, "
    "password-protected, or saved in a different format such as XLS. "
    "Open it in a spreadsheet application, save it as .xlsx, and try again."
)
_MAIN: Final = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_REL: Final = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_DOC_REL: Final = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_CELL_REF: Final = re.compile(r"([A-Z]{1,3})([0-9]{1,7})$")
_CHUNK: Final = 1 * MIB
_CSV_ADVICE: Final = "Save the worksheet as CSV (UTF-8) and import that instead."


@dataclass(frozen=True)
class XlsxLimits:
    """Bounds of what an imported workbook may hold (see docs/ARCHITECTURE.md)."""

    max_members: int = 2_000
    max_declared_total_bytes: int = 1_024 * MIB  # all members, as the archive declares
    max_member_bytes: int = 512 * MIB  # any one member, declared or actual
    max_shared_strings_bytes: int = 256 * MIB  # loaded whole by openpyxl
    max_shared_strings: int = 3_000_000
    max_part_bytes: int = 64 * MIB  # workbook, styles, theme, relationships, ...
    max_worksheet_bytes: int = 512 * MIB  # the chosen worksheet's XML, actually read
    max_cells: int = 3_000_000  # the effective grid: last row × last column with values


LIMITS: Final = XlsxLimits()


@dataclass(frozen=True)
class WorksheetScan:
    """What the chosen worksheet holds, from its XML (not from its metadata)."""

    rows: int  # the last row with a value
    columns: int  # the last column with a value
    cells: int  # cells with a value or a formula
    uncached_formula_rows: tuple[tuple[int, int], ...] = field(default=())
    """(worksheet row, number of formula cells without a saved result in it)."""

    def uncached_formulas_from(self, row: int) -> int:
        """Formula cells without a saved result in ``row`` and below (the imported data,
        its header row included)."""
        return sum(count for number, count in self.uncached_formula_rows if number >= row)


# --- The archive ---------------------------------------------------------------------


def check_archive(content: bytes, limits: XlsxLimits = LIMITS) -> None:
    """Refuse a workbook whose archive or up-front parts exceed ``limits``."""
    archive = _open(content)
    with archive:
        members = archive.infolist()
        if len(members) > limits.max_members:
            raise FileReadError(
                f"The workbook contains {len(members):,} parts (the limit is "
                f"{limits.max_members:,}), more than a spreadsheet needs. {_CSV_ADVICE}"
            )
        declared = 0
        for member in members:
            if member.flag_bits & 0x1:
                raise FileReadError(
                    "The workbook is encrypted or password-protected. Remove the "
                    "password in Excel and upload it again."
                )
            if member.file_size > limits.max_member_bytes:
                raise FileReadError(_too_large(member.filename, member.file_size, limits))
            declared += member.file_size
        if declared > limits.max_declared_total_bytes:
            raise FileReadError(
                f"The workbook would expand to {declared / MIB:,.0f} MiB (the limit is "
                f"{limits.max_declared_total_bytes / MIB:,.0f} MiB). {_CSV_ADVICE}"
            )
        names = {member.filename for member in members}
        for name in _upfront_parts(archive, names):
            cap = (
                limits.max_shared_strings_bytes
                if name.endswith("sharedStrings.xml")
                else limits.max_part_bytes
            )
            with _bounded(archive, name, cap) as stream:
                if name.endswith("sharedStrings.xml"):
                    _count_shared_strings(stream, limits)
                else:
                    for _ in _elements(stream):
                        pass


def _open(content: bytes) -> zipfile.ZipFile:
    try:
        return zipfile.ZipFile(io.BytesIO(content))
    except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError, OSError) as error:
        raise FileReadError(UNREADABLE) from error


def _upfront_parts(archive: zipfile.ZipFile, names: set[str]) -> list[str]:
    """The parts openpyxl reads when it opens a workbook (before any worksheet)."""
    parts = [n for n in ("[Content_Types].xml", "_rels/.rels") if n in names]
    workbook = _workbook_part(archive, names)
    parts.append(workbook)
    folder = posixpath.dirname(workbook)
    rels = posixpath.join(folder, "_rels", posixpath.basename(workbook) + ".rels")
    if rels in names:
        parts.append(rels)
        for target in _relationship_targets(archive, rels, folder).values():
            if target in names and not _is_worksheet(target):
                parts.append(target)
    return list(dict.fromkeys(parts))


def _workbook_part(archive: zipfile.ZipFile, names: set[str]) -> str:
    if "_rels/.rels" in names:
        for target in _relationship_targets(archive, "_rels/.rels", "").values():
            if target.endswith(".xml") and target in names and "workbook" in target.lower():
                return target
    if "xl/workbook.xml" in names:
        return "xl/workbook.xml"
    raise FileReadError(
        "The file is not a valid XLSX workbook (it has no workbook part). Save it again "
        "from Excel as .xlsx and upload it again."
    )


def _relationship_targets(archive: zipfile.ZipFile, rels: str, folder: str) -> dict[str, str]:
    targets = {}
    with _bounded(archive, rels, LIMITS.max_part_bytes) as stream:
        for element in _elements(stream):
            if element.tag == f"{_REL}Relationship":
                target = element.get("Target", "")
                if element.get("TargetMode") == "External" or not target:
                    continue
                path = (
                    target.lstrip("/") if target.startswith("/") else posixpath.join(folder, target)
                )
                targets[element.get("Id", "")] = posixpath.normpath(path)
    return targets


def _is_worksheet(target: str) -> bool:
    return "/worksheets/" in target or "/chartsheets/" in target or "/dialogsheets/" in target


def _count_shared_strings(stream: IO[bytes], limits: XlsxLimits) -> None:
    count, table = 0, None
    for event, element in _events(stream):
        if event == "start":
            if table is None:
                table = element  # the <sst> root: entries are detached once counted
            continue
        if element.tag == f"{_MAIN}si":
            count += 1
            table.remove(element)
            if count > limits.max_shared_strings:
                raise FileReadError(
                    f"The workbook's shared text table holds more than "
                    f"{limits.max_shared_strings:,} entries, too many to read safely. "
                    f"{_CSV_ADVICE}"
                )


def _too_large(name: str, size: int, limits: XlsxLimits) -> str:
    return (
        f"A part of the workbook ({name}) expands to {size / MIB:,.0f} MiB, more than the "
        f"{limits.max_member_bytes / MIB:,.0f} MiB that can be read safely. {_CSV_ADVICE}"
    )


# --- The chosen worksheet ------------------------------------------------------------


def worksheet_part(content: bytes, sheet_name: str) -> str:
    """The archive member of the worksheet named ``sheet_name``."""
    archive = _open(content)
    with archive:
        names = {member.filename for member in archive.infolist()}
        workbook = _workbook_part(archive, names)
        folder = posixpath.dirname(workbook)
        rels = posixpath.join(folder, "_rels", posixpath.basename(workbook) + ".rels")
        targets = _relationship_targets(archive, rels, folder) if rels in names else {}
        with _bounded(archive, workbook, LIMITS.max_part_bytes) as stream:
            for element in _elements(stream):
                if element.tag == f"{_MAIN}sheet" and element.get("name") == sheet_name:
                    target = targets.get(element.get(f"{_DOC_REL}id", ""))
                    if target in names:
                        return target
    raise ImportOptionsError("The selected worksheet does not exist in this workbook.")


def scan_worksheet(content: bytes, sheet_name: str, limits: XlsxLimits = LIMITS) -> WorksheetScan:
    """Count the worksheet's cells and effective grid, refusing it above ``limits``.

    Streamed through expat with handlers only (no element objects are built), so the
    scan's memory does not depend on the worksheet's size; it stops at the first limit.
    """
    part = worksheet_part(content, sheet_name)
    archive = _open(content)
    scan = _CellScan(sheet_name, limits)
    with archive, _bounded(archive, part, limits.max_worksheet_bytes) as stream:
        try:
            _check_prolog(stream.peek(_PROLOG_WINDOW)[:_PROLOG_WINDOW])
            parser = expat.ParserCreate(namespace_separator=_SEPARATOR)
            parser.StartElementHandler = scan.start
            parser.EndElementHandler = scan.end
            parser.StartDoctypeDeclHandler = _refuse_doctype  # anywhere, not only the prolog
            while chunk := stream.read(_CHUNK):
                parser.Parse(chunk, False)
            parser.Parse(b"", True)
        except expat.ExpatError as error:
            raise FileReadError(_MALFORMED) from error
        except (zipfile.BadZipFile, EOFError, OSError) as error:
            raise FileReadError(_MALFORMED) from error
    return WorksheetScan(
        scan.last_row, scan.last_column, scan.cells, tuple(sorted(scan.uncached.items()))
    )


_SEPARATOR: Final = "|"
_NS: Final = "http://schemas.openxmlformats.org/spreadsheetml/2006/main" + _SEPARATOR
_ROW, _CELL, _FORMULA, _VALUE, _INLINE = (_NS + n for n in ("row", "c", "f", "v", "is"))


class _CellScan:
    """expat handlers: one cell at a time, with what it holds as bits (1 a formula,
    2 a cached value, 4 an inline string)."""

    def __init__(self, sheet_name: str, limits: XlsxLimits) -> None:
        self.sheet_name, self.limits = sheet_name, limits
        self.row = self.column = self.holds = 0
        self.last_row = self.last_column = self.cells = 0
        self.uncached: Counter[int] = Counter()

    def start(self, name: str, attributes: dict[str, str]) -> None:
        if name == _CELL:
            self.column = _column(attributes.get("r"), self.column + 1)
            self.holds = 0
        elif name == _FORMULA:
            self.holds |= 1
        elif name == _VALUE:
            self.holds |= 2
        elif name == _INLINE:
            self.holds |= 4
        elif name == _ROW:
            self.row = _int(attributes.get("r"), self.row + 1)
            self.column = 0

    def end(self, name: str) -> None:
        if name != _CELL or not self.holds:
            return
        self.cells += 1
        if self.row > self.last_row:
            self.last_row = self.row
        if self.column > self.last_column:
            self.last_column = self.column
        if self.holds == 1:  # a formula without a cached value or inline string
            self.uncached[self.row] += 1
        if self.last_row * self.last_column > self.limits.max_cells:
            raise ImportOptionsError(
                _grid_refusal(self.sheet_name, self.last_row, self.last_column, self.limits)
            )


def _refuse_doctype(*_: object) -> None:
    raise FileReadError(_DOCTYPE)


def _grid_refusal(sheet: str, rows: int, columns: int, limits: XlsxLimits) -> str:
    return (
        f"The worksheet {sheet!r} is too large to import: its values span at least "
        f"{rows:,} rows × {columns:,} columns, more than {limits.max_cells:,} cells. "
        "Remove unused rows and columns (cells far from the data count too), split the "
        f"data into smaller worksheets, or save it as CSV (UTF-8) and import that."
    )


def _int(text: str | None, default: int) -> int:
    try:
        return int(text) if text is not None else default
    except ValueError:
        raise FileReadError(_MALFORMED) from None


def _column(reference: str | None, default: int) -> int:
    """The column number of a cell reference such as "AB12" (validated once per letters)."""
    if reference is None:
        return default
    letters = reference.rstrip("0123456789")
    number = _COLUMNS.get(letters)
    if number is None or len(letters) == len(reference):
        number = _column_of(reference)
        if len(_COLUMNS) < 20_000:  # bounded: Excel has 16,384 columns
            _COLUMNS[letters] = number
    return number


def _column_of(reference: str) -> int:
    match = _CELL_REF.match(reference)
    if match is None:
        raise FileReadError(_MALFORMED)
    number = 0
    for letter in match.group(1):
        number = number * 26 + ord(letter) - 64
    return number


_COLUMNS: dict[str, int] = {}  # letters → column number (Excel has 16,384 columns)


_DOCTYPE: Final = (
    "The workbook contains XML with a document type declaration, which Excel never "
    "writes, so it is not read. Save it again from Excel as .xlsx."
)
_MALFORMED: Final = (
    "The workbook's XML is malformed, so it cannot be read safely. Open it in Excel, save "
    "it again as .xlsx, and upload it again."
)


# --- Bounded streams and XML ---------------------------------------------------------


class _Bounded(io.RawIOBase):
    """A member's decompressed bytes, refused once more than ``cap`` have been read."""

    def __init__(self, raw: IO[bytes], name: str, cap: int) -> None:
        self.raw, self.name, self.cap, self.read_bytes = raw, name, cap, 0

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        data = self.raw.read(min(len(buffer), _CHUNK))
        self.read_bytes += len(data)
        if self.read_bytes > self.cap:
            raise FileReadError(
                f"A part of the workbook ({self.name}) expands to more than "
                f"{self.cap / MIB:,.0f} MiB, more than can be read safely. {_CSV_ADVICE}"
            )
        buffer[: len(data)] = data
        return len(data)


class _bounded:  # noqa: N801 (a context manager used like a function)
    def __init__(self, archive: zipfile.ZipFile, name: str, cap: int) -> None:
        self.archive, self.name, self.cap = archive, name, cap

    def __enter__(self) -> IO[bytes]:
        try:
            self.raw = self.archive.open(self.name)
        except (KeyError, zipfile.BadZipFile, NotImplementedError, RuntimeError) as error:
            raise FileReadError(_MALFORMED) from error
        self.reader = io.BufferedReader(_Bounded(self.raw, self.name, self.cap), _CHUNK)
        return self.reader

    def __exit__(self, *exc) -> None:
        self.reader.close()  # its buffers are released now, not at garbage collection
        self.raw.close()


def _events(stream: IO[bytes]) -> Iterator[tuple[str, ElementTree.Element]]:
    """Start and end events of well-formed XML without a document type declaration."""
    try:
        _check_prolog(stream.peek(_PROLOG_WINDOW)[:_PROLOG_WINDOW])
        yield from ElementTree.iterparse(stream, events=("start", "end"))
    except ElementTree.ParseError as error:
        raise FileReadError(_MALFORMED) from error
    except (zipfile.BadZipFile, EOFError, OSError) as error:  # damaged compressed data
        raise FileReadError(_MALFORMED) from error


_PROLOG_WINDOW: Final = 64 * 1024
_PROLOG_ITEM: Final = re.compile(rb"\s+|<\?.*?\?>|<!--.*?-->", re.DOTALL)


def _check_prolog(head: bytes) -> None:
    """Refuse a document type declaration (and so any entity declaration) before the
    root element. Office writes only an XML declaration there, in UTF-8."""
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        head = head.decode("utf-16", errors="replace").encode("utf-8")
    head = head.removeprefix(b"\xef\xbb\xbf")
    position = 0
    while position < len(head):
        item = _PROLOG_ITEM.match(head, position)
        if item is None:
            break
        position = item.end()
    rest = head[position:]
    if rest.startswith(b"<!") or (not rest and len(head) >= _PROLOG_WINDOW):
        raise FileReadError(_DOCTYPE)


def _elements(stream: IO[bytes]) -> Iterator[ElementTree.Element]:
    for event, element in _events(stream):
        if event == "end":
            yield element
