"""Resource checks of XLSX workbooks before openpyxl reads them (Milestone 6.6)."""

import io
import struct
import tracemalloc
import zipfile

import pytest

from core.common.exceptions import FileReadError, ImportOptionsError
from core.ingestion import xlsx_guard
from core.ingestion.xlsx_guard import XlsxLimits, check_archive, scan_worksheet
from tests.xlsx_builder import FORMULAS, MAIN, sheet, workbook


def test_a_normal_workbook_passes_and_is_measured() -> None:
    content = workbook(FORMULAS)
    check_archive(content)
    scan = scan_worksheet(content, "Data")
    assert (scan.rows, scan.columns) == (4, 6)  # G2 has no value: not in the grid
    assert scan.cells == 10


def test_only_formulas_without_a_cached_result_are_counted() -> None:
    scan = scan_worksheet(workbook(FORMULAS), "Data")
    assert scan.uncached_formula_rows == ((1, 1), (2, 1), (4, 1))
    assert scan.uncached_formulas_from(1) == 3
    assert scan.uncached_formulas_from(2) == 2  # the title row above the header: not imported
    assert scan.uncached_formulas_from(5) == 0


def test_cells_without_references_are_placed_in_order() -> None:
    rows = "<row><c><v>1</v></c><c><v>2</v></c></row><row><c><f>A1</f></c></row>"
    scan = scan_worksheet(workbook(rows), "Data")
    assert (scan.rows, scan.columns, scan.uncached_formula_rows) == (2, 2, ((2, 1),))


def test_the_effective_grid_counts_sparse_far_cells() -> None:
    rows = (
        '<row r="1"><c r="A1"><v>1</v></c></row>'
        '<row r="1048576"><c r="XFD1048576"><v>1</v></c></row>'
    )
    with pytest.raises(ImportOptionsError, match="1,048,576 rows × 16,384 columns"):
        scan_worksheet(workbook(rows), "Data")


def test_the_grid_limit_stops_the_scan_early() -> None:
    rows = "".join(
        f'<row r="{n}"><c r="A{n}"><v>{n}</v></c><c r="B{n}"><v>1</v></c></row>'
        for n in range(1, 2001)
    )
    limits = XlsxLimits(max_cells=1_000)
    with pytest.raises(ImportOptionsError, match="more than 1,000 cells") as refused:
        scan_worksheet(workbook(rows), "Data", limits)
    assert "save it as CSV" in str(refused.value)  # what to do instead


def test_a_high_compression_ratio_alone_is_accepted() -> None:
    rows = "<row><c><v>0</v></c></row>" * 50_000  # identical rows: very compressible
    content = workbook(rows)
    xml_bytes = sum(i.file_size for i in zipfile.ZipFile(io.BytesIO(content)).infolist())
    assert xml_bytes / len(content) > 20  # highly compressible
    check_archive(content)
    assert scan_worksheet(content, "Data").rows == 50_000


@pytest.mark.parametrize(
    ("limits", "message"),
    [
        (XlsxLimits(max_members=3), "parts"),
        (XlsxLimits(max_member_bytes=100), "expands to"),
        (XlsxLimits(max_declared_total_bytes=500), "would expand to"),
        (XlsxLimits(max_shared_strings=2), "shared text table holds more than 2"),
        (XlsxLimits(max_shared_strings_bytes=100), "sharedStrings.xml"),
        (XlsxLimits(max_part_bytes=150), "more than 0 MiB"),
    ],
)
def test_archive_limits_refuse_with_the_reason(limits, message) -> None:
    content = workbook("", strings=["a", "b", "c", "d"])
    with pytest.raises(FileReadError, match=message):
        check_archive(content, limits)


def test_the_worksheet_size_is_capped_while_it_is_read() -> None:
    rows = "".join(f'<row r="{n}"><c r="A{n}"><v>{n}</v></c></row>' for n in range(1, 5001))
    with pytest.raises(FileReadError, match="sheet1.xml"):
        scan_worksheet(workbook(rows), "Data", XlsxLimits(max_worksheet_bytes=10_000))


def test_zip_metadata_that_lies_is_not_trusted() -> None:
    content = bytearray(workbook(FORMULAS))
    # Declare a smaller size for the worksheet in the central directory and local header.
    archive = zipfile.ZipFile(io.BytesIO(bytes(content)))
    info = archive.getinfo("xl/worksheets/sheet1.xml")
    central = bytes(content).rfind(b"PK\x01\x02", 0, len(content))
    while central != -1:
        name_length = struct.unpack_from("<H", content, central + 28)[0]
        if content[central + 46 : central + 46 + name_length] == b"xl/worksheets/sheet1.xml":
            struct.pack_into("<I", content, central + 24, 10)  # uncompressed size: 10 bytes
            break
        central = bytes(content).rfind(b"PK\x01\x02", 0, central)
    struct.pack_into("<I", content, info.header_offset + 22, 10)
    with pytest.raises(FileReadError, match="malformed"):
        scan_worksheet(bytes(content), "Data")


@pytest.mark.parametrize(
    "prolog",
    [
        '<?xml version="1.0"?><!DOCTYPE worksheet [<!ENTITY a "aaaa">]>',
        '<?xml version="1.0"?><!--' + "x" * 70_000 + '--><!DOCTYPE worksheet [<!ENTITY a "a">]>',
        '<?xml version="1.0"?><!DOCTYPE worksheet SYSTEM "file:///etc/passwd">',
    ],
    ids=["entities", "after a long comment", "external"],
)
def test_document_type_declarations_are_refused_before_parsing(prolog) -> None:
    content = workbook(
        "", sheet_xml=sheet('<row r="1"><c r="A1"><v>1</v></c></row>', prolog=prolog)
    )
    with pytest.raises(FileReadError, match="document type declaration"):
        scan_worksheet(content, "Data")
    shared_bomb = prolog + f'<sst xmlns="{MAIN}"><si><t>a</t></si></sst>'
    with pytest.raises(FileReadError, match="document type declaration"):
        check_archive(workbook("", extra={"xl/sharedStrings.xml": shared_bomb}))


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"not a zip at all", "could not be read as an XLSX workbook"),
        (workbook("", extra={"xl/workbook.xml": "<workbook><sheets>"}), "malformed"),
        (workbook('<row r="1"><c r="1A"><v>1</v></c></row>'), "malformed"),
    ],
    ids=["not an archive", "broken XML", "bad cell reference"],
)
def test_damaged_workbooks_are_refused(content, message) -> None:
    with pytest.raises(FileReadError, match=message):
        check_archive(content)
        scan_worksheet(content, "Data")


def test_encrypted_members_are_refused() -> None:
    content = bytearray(workbook(""))
    central = bytes(content).find(b"PK\x01\x02")
    flags = struct.unpack_from("<H", content, central + 8)[0]
    struct.pack_into("<H", content, central + 8, flags | 0x1)
    with pytest.raises(FileReadError, match="encrypted or password-protected"):
        check_archive(bytes(content))


def test_a_missing_worksheet_is_reported() -> None:
    with pytest.raises(ImportOptionsError, match="does not exist"):
        scan_worksheet(workbook(""), "Other")


def scan_memory(rows: int) -> tuple[int, int, int]:
    """(worksheet XML bytes, peak traced bytes while scanning, bytes left afterwards)."""
    content = workbook(
        "".join(
            f'<row r="{n}">'
            + "".join(f'<c r="{c}{n}"><v>{n}</v></c>' for c in "ABCDEFGHIJ")
            + "</row>"
            for n in range(1, rows + 1)
        )
    )
    xml = zipfile.ZipFile(io.BytesIO(content)).getinfo("xl/worksheets/sheet1.xml").file_size
    tracemalloc.start()
    try:
        scan = scan_worksheet(content, "Data")
        left, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert scan.cells == rows * 10
    return xml, peak, left


def test_scanning_memory_is_bounded_by_its_stream_buffers() -> None:
    # Measured: about 9 MiB at most (a few 1 MiB buffers), flat from 9 to 37 MiB of XML.
    xml, peak, left = scan_memory(30_000)
    assert xml > 8 * 2**20 and peak < 12 * 2**20
    assert left < 2**20  # nothing kept once the scan returns


def test_limits_are_the_documented_defaults() -> None:
    limits = xlsx_guard.LIMITS
    assert limits.max_cells == 3_000_000
    assert limits.max_member_bytes == limits.max_worksheet_bytes == 512 * 2**20
