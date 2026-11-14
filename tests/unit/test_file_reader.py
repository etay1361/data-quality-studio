"""CSV and XLSX reading rules (core/ingestion/file_reader.py)."""

from datetime import datetime

import pandas as pd
import pytest

from core.common.data_types import ColumnKind, FileType, ImportOptions
from core.common.exceptions import FileReadError, ImportOptionsError, InvalidFileError
from core.ingestion.file_reader import (
    MAX_FILE_SIZE_BYTES,
    MAX_FILE_SIZE_MB,
    SourceFile,
    build_dataset,
    detect_file_type,
    list_worksheets,
    load_source,
    preview_raw_rows,
    read_dataset,
    validate_source,
)

ORDERS_CSV = (
    "order_id,order_date,customer,amount,quantity,paid\n"
    "A-1,2025-01-03,Acme Ltd,120.50,2,True\n"
    'A-2,2025-01-04,"Smith, Jones & Co",80.00,1,False\n'
    "A-3,2025-01-05,Globex,,3,True\n"
)


def csv_source(text: str, name: str = "orders.csv", encoding: str = "utf-8") -> SourceFile:
    return SourceFile(name=name, content=text.encode(encoding))


def read_csv(text: str, header_row: int = 1):
    return read_dataset(csv_source(text), ImportOptions(header_row=header_row))


def kinds(parsed) -> dict[str, ColumnKind]:
    return {column.name: column.kind for column in parsed.columns}


# --- File type and size --------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("data.csv", FileType.CSV),
        ("DATA.CSV", FileType.CSV),
        ("report.v2.xlsx", FileType.XLSX),
        ("Report.XLSX", FileType.XLSX),
    ],
)
def test_supported_file_types_are_detected(name: str, expected: FileType) -> None:
    assert detect_file_type(name) is expected


@pytest.mark.parametrize("name", ["data.xls", "data.txt", "data.json", "data.csv.zip", "data"])
def test_unsupported_file_types_are_rejected(name: str) -> None:
    with pytest.raises(InvalidFileError, match=r"\.csv or \.xlsx"):
        detect_file_type(name)


def test_empty_file_is_rejected() -> None:
    with pytest.raises(InvalidFileError, match="empty"):
        validate_source(SourceFile("empty.csv", b""))


def test_size_limit_is_20_mb_and_enforced_on_the_server() -> None:
    assert MAX_FILE_SIZE_MB == 20
    assert MAX_FILE_SIZE_BYTES == 20 * 1024 * 1024
    at_limit = SourceFile("big.csv", b"a" * MAX_FILE_SIZE_BYTES)
    assert validate_source(at_limit) is FileType.CSV
    with pytest.raises(InvalidFileError, match="maximum supported size is 20 MB"):
        validate_source(SourceFile("big.csv", b"a" * (MAX_FILE_SIZE_BYTES + 1)))


def test_size_limit_applies_to_reading() -> None:
    oversized = SourceFile("big.csv", b"a\n" + b"1\n" * (MAX_FILE_SIZE_BYTES // 2))
    with pytest.raises(InvalidFileError):
        read_dataset(oversized, ImportOptions())


# --- Valid CSV -----------------------------------------------------------------------


def test_valid_csv_is_read_with_inferred_types() -> None:
    parsed = read_csv(ORDERS_CSV)
    assert parsed.file_type is FileType.CSV
    assert parsed.encoding == "UTF-8"
    assert parsed.source_name == "orders.csv"
    assert parsed.file_size_bytes == len(ORDERS_CSV.encode())
    assert (parsed.row_count, parsed.column_count) == (3, 6)
    assert parsed.notices == ()
    assert list(parsed.data.columns) == [
        "order_id",
        "order_date",
        "customer",
        "amount",
        "quantity",
        "paid",
    ]
    assert kinds(parsed) == {
        "order_id": ColumnKind.TEXT,
        "order_date": ColumnKind.TEXT,  # dates are not converted at import
        "customer": ColumnKind.TEXT,
        "amount": ColumnKind.DECIMAL,
        "quantity": ColumnKind.INTEGER,
        "paid": ColumnKind.BOOLEAN,
    }
    assert parsed.data["customer"].tolist() == ["Acme Ltd", "Smith, Jones & Co", "Globex"]
    assert parsed.data["amount"].tolist()[:2] == [120.5, 80.0]
    assert pd.isna(parsed.data.loc[2, "amount"])


def test_utf8_byte_order_mark_is_not_part_of_the_first_column_name() -> None:
    parsed = read_dataset(
        SourceFile("bom.csv", "﻿city,country\nMünchen,Deutschland\n".encode()),
        ImportOptions(),
    )
    assert list(parsed.data.columns) == ["city", "country"]
    assert parsed.data.loc[0, "city"] == "München"


def test_windows_line_endings_quotes_and_embedded_newlines() -> None:
    text = 'id,comment\r\n1,"He said ""hi"""\r\n2,"line one\r\nline two"\r\n3,plain\r\n'
    parsed = read_csv(text)
    assert parsed.row_count == 3
    assert parsed.data["comment"].tolist() == ['He said "hi"', "line one\r\nline two", "plain"]


def test_only_empty_cells_are_missing_and_markers_stay_text() -> None:
    parsed = read_csv("name,score\nAna,NA\nBen,\nCy,null\nDee,7\n")
    assert parsed.data["score"].isna().tolist() == [False, True, False, False]
    assert parsed.data["score"].tolist()[::2] == ["NA", "null"]  # not silently missing
    assert any("kept as text, not treated as missing" in notice for notice in parsed.notices)


# --- Malformed CSV -------------------------------------------------------------------


def test_non_utf8_csv_is_rejected_with_guidance() -> None:
    source = csv_source("name\nJosé\n", encoding="cp1252")
    with pytest.raises(FileReadError, match="not valid UTF-8.*CSV UTF-8"):
        read_dataset(source, ImportOptions())


def test_binary_content_is_rejected() -> None:
    with pytest.raises(FileReadError):
        read_dataset(SourceFile("image.csv", b"\x89PNG\r\n\x1a\n\x00\x00"), ImportOptions())
    with pytest.raises(FileReadError, match="binary"):
        read_dataset(SourceFile("nul.csv", b"a,b\n1,\x002\n"), ImportOptions())


def test_whitespace_only_file_has_no_data() -> None:
    with pytest.raises(FileReadError, match="no data"):
        read_dataset(SourceFile("blank.csv", b" \n\n \r\n"), ImportOptions())


def test_unbalanced_quotes_are_reported_instead_of_swallowing_rows() -> None:
    with pytest.raises(FileReadError, match="malformed near line"):
        read_csv('id,comment\n1,"unterminated\n2,next\n3,last\n')


def test_row_with_one_extra_value_is_an_error_not_a_shifted_index() -> None:
    # pandas.read_csv would silently turn the first column into the index here.
    with pytest.raises(FileReadError, match="Row 2 has 3 values, but header row 1 has 2"):
        read_csv("a,b\n1,2,3\n4,5,6\n")


def test_any_row_with_extra_values_is_an_error() -> None:
    with pytest.raises(FileReadError, match="Row 4 has 3 values"):
        read_csv("a,b\n1,2\n3,4\n5,6,7\n")


def test_short_rows_are_completed_with_missing_values_and_reported() -> None:
    parsed = read_csv("a,b,c\n1,2,3\n4\n5,6\n")
    assert parsed.data["c"].isna().tolist() == [False, True, True]
    assert parsed.data["b"].isna().tolist() == [False, True, False]
    assert any("2 rows had fewer values than the header row" in n for n in parsed.notices)


def test_semicolon_separated_file_is_read_as_a_single_column() -> None:
    """Only commas are separators; the preview makes a single wide column visible."""
    parsed = read_csv("a;b\n1;2\n")
    assert list(parsed.data.columns) == ["a;b"]


# --- Header row ----------------------------------------------------------------------


REPORT_CSV = (
    "Quarterly sales export\n"
    "Generated 2025-04-01\n"
    "region,units,revenue\n"
    "North,10,1200.5\n"
    "\n"
    "South,7,830\n"
)


def test_header_row_selects_column_names_and_skips_rows_above() -> None:
    parsed = read_csv(REPORT_CSV, header_row=3)
    assert list(parsed.data.columns) == ["region", "units", "revenue"]
    assert parsed.data.to_dict("list") == {
        "region": ["North", "South"],
        "units": [10, 7],
        "revenue": [1200.5, 830.0],
    }
    assert parsed.options == ImportOptions(header_row=3, sheet_name=None)
    assert "1 blank row below the header row skipped." in parsed.notices


def test_header_row_numbers_count_blank_lines_like_the_raw_preview() -> None:
    text = "\nid,name\n1,Ana\n"
    rows = preview_raw_rows(load_source(csv_source(text)))
    assert rows == [[], ["id", "name"], ["1", "Ana"]]
    assert list(read_csv(text, header_row=2).data.columns) == ["id", "name"]


def test_wrong_header_row_reveals_a_structure_error() -> None:
    with pytest.raises(FileReadError, match="Row 3 has 3 values, but header row 1 has 1"):
        read_csv(REPORT_CSV, header_row=1)


def test_header_row_beyond_the_file_is_rejected() -> None:
    with pytest.raises(ImportOptionsError, match="Row 9 does not exist. The file has 6 rows."):
        read_csv(REPORT_CSV, header_row=9)


def test_empty_header_row_is_rejected() -> None:
    with pytest.raises(ImportOptionsError, match="Row 5 is empty"):
        read_csv(REPORT_CSV, header_row=5)


def test_header_without_data_rows_is_rejected() -> None:
    with pytest.raises(ImportOptionsError, match="no data rows below header row 1"):
        read_csv("a,b\n\n\n")


@pytest.mark.parametrize("header_row", [0, -1, True, 1.0, "1"])
def test_header_row_must_be_a_positive_whole_number(header_row: object) -> None:
    loaded = load_source(csv_source(ORDERS_CSV))
    with pytest.raises(ImportOptionsError, match="whole number of 1 or more"):
        build_dataset(loaded, header_row=header_row)  # type: ignore[arg-type]


def test_csv_files_have_no_worksheets() -> None:
    with pytest.raises(ImportOptionsError, match="no worksheets"):
        read_dataset(csv_source(ORDERS_CSV), ImportOptions(sheet_name="Sheet1"))


# --- Column names --------------------------------------------------------------------


def test_empty_header_cells_get_generated_names_when_the_column_has_values() -> None:
    parsed = read_csv("id,,score\n1,x,5\n2,y,6\n")
    assert list(parsed.data.columns) == ["id", "Column 2", "score"]
    assert parsed.data["Column 2"].tolist() == ["x", "y"]
    assert any('"Column 2"' in notice for notice in parsed.notices)


def test_duplicate_names_are_made_unique_without_losing_columns() -> None:
    parsed = read_csv("price,price,price (2)\n1,2,3\n")
    assert list(parsed.data.columns) == ["price", "price (2)", "price (2) (2)"]
    assert parsed.data.iloc[0].tolist() == [1, 2, 3]
    assert any("duplicate column name" in notice for notice in parsed.notices)


def test_columns_without_header_or_values_are_left_out_and_reported() -> None:
    parsed = read_csv("a,b,,\n1,2,,\n3,4,,\n")
    assert list(parsed.data.columns) == ["a", "b"]
    assert any("2 columns with no header and no values" in n for n in parsed.notices)


def test_column_names_keep_surrounding_whitespace_and_symbols() -> None:
    parsed = read_csv(" name ,**bold**,<b>x</b>\n1,2,3\n")
    assert list(parsed.data.columns) == [" name ", "**bold**", "<b>x</b>"]


# --- Raw preview ---------------------------------------------------------------------


def test_raw_preview_shows_rows_as_stored_and_respects_the_limit() -> None:
    loaded = load_source(csv_source(REPORT_CSV))
    assert preview_raw_rows(loaded, limit=3) == [
        ["Quarterly sales export"],
        ["Generated 2025-04-01"],
        ["region", "units", "revenue"],
    ]
    assert len(preview_raw_rows(loaded)) == 6


def test_full_dataset_is_kept_beyond_the_preview_size() -> None:
    text = "n\n" + "".join(f"{i}\n" for i in range(250))
    parsed = read_csv(text)
    assert parsed.row_count == 250
    assert parsed.data["n"].tolist() == list(range(250))


# --- XLSX ----------------------------------------------------------------------------


@pytest.fixture
def workbook(make_xlsx) -> bytes:
    return make_xlsx(
        {
            "Summary": [["Sales summary"], [], ["metric", "value"], ["total", 1234]],
            "Orders": [
                ["order_id", "ordered_at", "amount", "status"],
                [1, datetime(2025, 1, 3, 9, 30), 120.5, "paid"],
                [2, datetime(2025, 1, 4), 80, "open"],
                [3, datetime(2025, 1, 5), None, "paid"],
            ],
            "Empty": [],
        }
    )


def xlsx(content: bytes) -> SourceFile:
    return SourceFile("sales.xlsx", content)


def test_worksheets_are_listed_in_workbook_order(workbook: bytes) -> None:
    assert list_worksheets(xlsx(workbook)) == ("Summary", "Orders", "Empty")


def test_valid_xlsx_worksheet_is_read_with_types(workbook: bytes) -> None:
    parsed = read_dataset(xlsx(workbook), ImportOptions(sheet_name="Orders"))
    assert parsed.file_type is FileType.XLSX
    assert parsed.encoding is None
    assert parsed.options == ImportOptions(header_row=1, sheet_name="Orders")
    assert (parsed.row_count, parsed.column_count) == (3, 4)
    assert kinds(parsed) == {
        "order_id": ColumnKind.INTEGER,
        "ordered_at": ColumnKind.DATETIME,
        "amount": ColumnKind.DECIMAL,
        "status": ColumnKind.TEXT,
    }
    assert parsed.data["ordered_at"].iloc[0] == pd.Timestamp("2025-01-03 09:30")
    assert parsed.data["status"].tolist() == ["paid", "open", "paid"]


def test_worksheet_selection_reads_only_that_worksheet(workbook: bytes) -> None:
    parsed = read_dataset(xlsx(workbook), ImportOptions(sheet_name="Summary", header_row=3))
    assert parsed.data.to_dict("list") == {"metric": ["total"], "value": [1234]}


def test_xlsx_header_row_is_the_worksheet_row_number(workbook: bytes) -> None:
    loaded = load_source(xlsx(workbook), sheet_name="Summary")
    rows = preview_raw_rows(loaded)
    assert rows[0][0] == "Sales summary"
    assert rows[2] == ["metric", "value"]
    with pytest.raises(ImportOptionsError, match="Row 2 is empty"):
        build_dataset(loaded, header_row=2)


def test_raw_preview_formats_worksheet_values_as_text(workbook: bytes) -> None:
    rows = preview_raw_rows(load_source(xlsx(workbook), sheet_name="Orders"))
    assert rows[1] == ["1", "2025-01-03 09:30:00", "120.5", "paid"]
    assert rows[2] == ["2", "2025-01-04", "80", "open"]
    assert rows[3][2] == ""


def test_mixed_worksheet_column_is_reported_as_mixed(make_xlsx) -> None:
    content = make_xlsx({"Data": [["code"], [1], ["A7"], [3]]})
    parsed = read_dataset(xlsx(content), ImportOptions(sheet_name="Data"))
    assert parsed.columns[0].kind is ColumnKind.MIXED
    assert parsed.data["code"].tolist() == [1, "A7", 3]


def test_numeric_and_date_header_cells_become_readable_names(make_xlsx) -> None:
    content = make_xlsx({"Data": [["region", 2024, datetime(2025, 1, 1)], ["North", 5, 6]]})
    parsed = read_dataset(xlsx(content), ImportOptions(sheet_name="Data"))
    assert list(parsed.data.columns) == ["region", "2024", "2025-01-01"]


def test_blank_worksheet_rows_below_the_header_are_skipped(make_xlsx) -> None:
    content = make_xlsx({"Data": [["a", "b"], [1, 2], [], [None, None], [3, 4]]})
    parsed = read_dataset(xlsx(content), ImportOptions(sheet_name="Data"))
    assert parsed.data.to_dict("list") == {"a": [1, 3], "b": [2, 4]}
    assert "2 blank rows below the header row skipped." in parsed.notices


def test_empty_worksheet_is_rejected(workbook: bytes) -> None:
    with pytest.raises(ImportOptionsError, match="worksheet is empty"):
        read_dataset(xlsx(workbook), ImportOptions(sheet_name="Empty"))


def test_missing_worksheet_is_rejected(workbook: bytes) -> None:
    with pytest.raises(ImportOptionsError, match="does not exist"):
        read_dataset(xlsx(workbook), ImportOptions(sheet_name="Archive"))


def test_xlsx_requires_a_worksheet(workbook: bytes) -> None:
    with pytest.raises(ImportOptionsError, match="Select a worksheet"):
        read_dataset(xlsx(workbook), ImportOptions())


def test_xlsx_header_row_beyond_the_worksheet_is_rejected(workbook: bytes) -> None:
    with pytest.raises(ImportOptionsError, match="The worksheet has 4 rows"):
        read_dataset(xlsx(workbook), ImportOptions(sheet_name="Orders", header_row=5))


@pytest.mark.parametrize(
    "content",
    [
        b"PK\x03\x04 truncated zip archive",
        b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64,  # legacy XLS (OLE) signature
        b"order_id,amount\n1,2\n",  # a CSV renamed to .xlsx
    ],
    ids=["corrupt-zip", "legacy-xls", "renamed-csv"],
)
def test_corrupt_or_wrong_format_workbooks_are_rejected(content: bytes) -> None:
    with pytest.raises(FileReadError, match="could not be read as an XLSX workbook"):
        list_worksheets(xlsx(content))
    with pytest.raises(FileReadError, match="could not be read as an XLSX workbook"):
        read_dataset(xlsx(content), ImportOptions(sheet_name="Sheet1"))
