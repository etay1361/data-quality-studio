"""Tabular export to CSV and XLSX (core.exporting.tabular_export)."""

import datetime as dt
import io
from decimal import Decimal

import numpy as np
import openpyxl
import pandas as pd
import pytest

from core.cleaning.pipeline import fingerprint
from core.common.data_types import ImportOptions
from core.common.exceptions import ExportError
from core.exporting import tabular_export as export
from core.ingestion.file_reader import SourceFile, read_dataset

DATA = pd.DataFrame(
    {
        "code": pd.array(["007", "0042", None], dtype="str"),
        "city": pd.array(["תל אביב", "Zürich", '=HYPERLINK("x")'], dtype="str"),
        "amount": [1 / 3, -5.0, np.nan],
        "paid": [True, False, True],
        "when": pd.to_datetime(["2025-03-14 10:00", "2025-03-15", None], format="ISO8601"),
    },
    index=[10, 20, 30],  # row labels are never written
)


def csv_text(frame: pd.DataFrame) -> str:
    return export.csv_export(frame, "orders").data.decode("utf-8")


def read_xlsx(frame: pd.DataFrame, **options) -> list[list]:
    file = export.xlsx_export(frame, "orders", **options)
    sheet = openpyxl.load_workbook(io.BytesIO(file.data)).active
    return [[(cell.value, cell.data_type) for cell in row] for row in sheet.iter_rows()]


# --- CSV -----------------------------------------------------------------------------


def test_csv_is_utf8_with_a_byte_order_mark_and_crlf() -> None:
    file = export.csv_export(DATA, "Paid orders")
    assert file.data.startswith(b"\xef\xbb\xbf") and file.mime == "text/csv"
    assert file.file_name == "Paid_orders.csv"
    text = file.data.decode("utf-8-sig")
    lines = text.split("\r\n")
    assert lines[0] == "code,city,amount,paid,when"  # names and order kept; no index
    assert lines[1] == "007,תל אביב,0.3333333333333333,True,2025-03-14 10:00:00"
    # Missing is empty; the formula is escaped, and the quotes are doubled as CSV requires.
    assert lines[3].startswith(""",\"'=HYPERLINK(""x"")\",""")
    assert len(lines) == 5 and lines[-1] == ""  # every row: the full table


@pytest.mark.parametrize(
    "text",
    ["=1+1", "+1", "-1", "@SUM(A1)", "\t=1", "\rx", "\nx", "  =1", " +cmd", "\t"],
)
def test_risky_text_is_escaped_in_csv(text) -> None:
    frame = pd.DataFrame({"t": pd.array([text], dtype="str")})
    assert export.needs_formula_escape(text)
    file = export.csv_export(frame, "x")
    assert pd.read_csv(io.BytesIO(file.data), encoding="utf-8-sig", dtype=str)["t"][0] == f"'{text}"
    assert "1 text cell and 0 column names" in " ".join(file.notes)


@pytest.mark.parametrize("text", ["a=b", "5-1", "", "   ", "Paris", "e-mail", "50%"])
def test_ordinary_text_is_not_escaped(text) -> None:
    assert not export.needs_formula_escape(text)


def test_numbers_and_headers() -> None:
    frame = pd.DataFrame({"=evil": [-5, 3], "ok": pd.array(["-x", "y"], dtype="str")})
    file = export.csv_export(frame, "x")
    text = file.data.decode("utf-8-sig").split("\r\n")
    assert text[0] == "'=evil,ok"  # a header is protected too
    assert text[1] == "-5,'-x"  # a negative number is never changed; text is
    assert "1 text cell and 1 column name" in " ".join(file.notes)
    assert "column types are not kept" in file.notes[0]


def test_text_in_category_and_other_column_types_is_escaped() -> None:
    # Review finding 1: a category column was written unescaped ("c\r\n=1+1\r\nok").
    frame = pd.DataFrame(
        {
            "c": pd.Series(["=1+1", "ok", None, "@SUM(A1)"], dtype="category"),
            "n": pd.Series([-1, 2, 3, -4], dtype="category"),  # numbers in a category: kept
            "p": pd.Series([pd.Period("2025-03", "M")] * 4),  # no text: nothing to escape
            "x": [-1.5, 2.0, 3.0, -4.0],
            "b": [True, False, True, False],
            "w": pd.to_datetime(["2025-03-14"] * 4),
        }
    )
    file = export.csv_export(frame, "x")
    lines = file.data.decode("utf-8-sig").split("\r\n")
    assert lines[1] == "'=1+1,-1,2025-03,-1.5,True,2025-03-14"
    assert lines[2] == "ok,2,2025-03,2.0,False,2025-03-14"
    assert lines[3].startswith(",3,") and lines[4].startswith("'@SUM(A1),-4,")
    assert "2 text cells and 0 column names" in " ".join(file.notes)
    assert frame["c"].dtype == "category" and frame["c"][0] == "=1+1"  # the data is unchanged


def test_csv_round_trips_through_the_importer_as_text() -> None:
    file = export.csv_export(DATA.drop(columns=["city"]), "x")
    parsed = read_dataset(SourceFile("x.csv", file.data), ImportOptions()).data
    assert list(parsed.columns) == ["code", "amount", "paid", "when"]
    assert parsed["code"].tolist()[:2] == ["007", "0042"]  # leading zeros kept
    # Every digit is written; with 16 significant digits the importer keeps it as text
    # (it converts numbers of at most 15 digits): CSV does not round-trip types.
    assert parsed["amount"].tolist()[0] == repr(1 / 3)
    assert parsed["paid"].tolist() == [True, False, True]


def test_zero_rows_still_have_their_header() -> None:
    assert csv_text(DATA.iloc[:0]).lstrip("﻿") == "code,city,amount,paid,when\r\n"
    assert read_xlsx(DATA.iloc[:0])[0][0] == ("code", "s")
    assert len(read_xlsx(DATA.iloc[:0])) == 1


def test_exports_never_change_the_data() -> None:
    before = fingerprint(DATA)
    export.csv_export(DATA, "x")
    export.xlsx_export(DATA, "x")
    assert fingerprint(DATA) == before


# --- XLSX ----------------------------------------------------------------------------


def test_xlsx_keeps_text_literal_and_types() -> None:
    rows = read_xlsx(DATA)
    assert [value for value, _ in rows[0]] == ["code", "city", "amount", "paid", "when"]
    assert rows[1][0] == ("007", "s")  # leading zeros: text
    assert rows[3][1] == ('=HYPERLINK("x")', "s")  # literal text, never a formula
    assert rows[1][2] == (1 / 3, "n") and rows[2][2] == (-5.0, "n")
    assert rows[1][3] == (True, "b")
    assert rows[1][4][0] == dt.datetime(2025, 3, 14, 10, 0)
    assert rows[3][0][0] is None and rows[3][2][0] is None  # missing: empty cells


def test_xlsx_headers_are_literal_text() -> None:
    rows = read_xlsx(pd.DataFrame({"=SUM(A1)": [1]}))
    assert rows[0][0] == ("=SUM(A1)", "s")


def test_long_integers_and_zoned_dates_are_written_as_text() -> None:
    frame = pd.DataFrame(
        {
            "id": [1234567890123456789, 42],
            "at": pd.to_datetime(["2025-03-14 10:00", "2025-03-15 00:00"]).tz_localize(
                "Europe/Paris"
            ),
            "x": [float("inf"), 1.0],
        }
    )
    file = export.xlsx_export(frame, "x")
    rows = read_xlsx(frame)
    assert rows[1][0] == ("1234567890123456789", "s") and rows[2][0] == (42, "n")
    assert rows[1][1] == ("2025-03-14T10:00:00+01:00", "s")
    assert rows[1][2] == ("inf", "s")
    notes = " ".join(file.notes)
    assert "1 whole number with more than 15 digits" in notes
    assert "2 dates with a time zone" in notes and "1 infinite numbers" in notes


def test_excel_limits_are_refused_not_truncated(monkeypatch) -> None:
    frame = pd.DataFrame({"a": [1, 2, 3]})
    monkeypatch.setattr(export, "MAX_XLSX_ROWS", 3)  # the header counts as a row
    with pytest.raises(ExportError, match="at most 2 rows plus the header row"):
        export.xlsx_export(frame, "x")
    monkeypatch.setattr(export, "MAX_XLSX_ROWS", 4)
    export.xlsx_export(frame, "x")  # exactly fits
    monkeypatch.setattr(export, "MAX_XLSX_COLUMNS", 0)
    assert "at most 0 columns" in export.xlsx_problems(frame)[0]


def test_long_text_and_control_characters_are_refused(monkeypatch) -> None:
    monkeypatch.setattr(export, "MAX_CELL_CHARS", 3)
    frame = pd.DataFrame({"t": pd.array(["abcd", "ok"], dtype="str")})
    assert "longer than the 3 characters" in export.xlsx_problems(frame)[0]
    monkeypatch.undo()
    bell = pd.DataFrame({"t": pd.array(["a\x07b"], dtype="str")})
    with pytest.raises(ExportError, match="control characters"):
        export.xlsx_export(bell, "x")
    assert export.csv_export(bell, "x").data  # CSV still works


def test_category_text_is_validated_and_literal_in_xlsx(monkeypatch) -> None:
    # Review finding 1: category text skipped the cell-length and control-character checks.
    bell = pd.DataFrame({"c": pd.Series(["a\x07b", "ok"], dtype="category")})
    with pytest.raises(ExportError, match="1 text value contain control characters"):
        export.xlsx_export(bell, "x")
    monkeypatch.setattr(export, "MAX_CELL_CHARS", 3)
    long = pd.DataFrame({"c": pd.Series(["abcd", "ok"], dtype="category")})
    assert "1 text value are longer than the 3 characters" in export.xlsx_problems(long)[0]
    monkeypatch.undo()
    rows = read_xlsx(pd.DataFrame({"c": pd.Series(["=1+1", None, "007"], dtype="category")}))
    assert rows[1][0] == ("=1+1", "s") and rows[3][0] == ("007", "s")  # literal text
    assert rows[2][0][0] is None


def test_exact_decimals_keep_every_digit_in_xlsx() -> None:
    # Review finding 7: Decimal values were written as floats, losing digits silently.
    values = [
        Decimal("0.1"),  # ordinary: a number
        None,
        Decimal("123456789012.345"),  # 15 significant digits: still a number
        Decimal("2.50000000000000000000"),  # trailing zeros do not count: a number
        Decimal("0.1000000000000000000001"),  # 22 significant digits: text
        Decimal("-1234567890.1234567"),  # 17 significant digits, negative: text, literal
        Decimal("1E+400"),  # beyond Excel's number range: text
    ]
    frame = pd.DataFrame({"d": pd.Series(values, dtype=object)})
    file = export.xlsx_export(frame, "x")
    rows = [row[0] for row in read_xlsx(frame)[1:]]
    assert rows[0] == (0.1, "n")
    assert rows[1][0] is None  # missing: an empty cell
    assert rows[2] == (123456789012.345, "n")
    assert rows[3] == (2.5, "n")
    assert rows[4] == ("0.1000000000000000000001", "s")
    assert rows[5] == ("-1234567890.1234567", "s")  # text, never a formula
    assert rows[6] == ("1E+400", "s")
    notes = " ".join(file.notes)
    assert "3 exact decimal numbers with more than 15 significant digits" in notes
    assert Decimal(rows[4][0]) == values[4]  # the exact value, read back


def test_names_for_files_and_sheets() -> None:
    assert export.file_stem("Paid orders / 2025?") == "Paid_orders_2025"
    assert export.file_stem("***") == "export"
    file = export.xlsx_export(pd.DataFrame({"a": [1]}), "x", sheet_name="a[b]:c*d?" * 5)
    title = openpyxl.load_workbook(io.BytesIO(file.data)).active.title
    assert len(title) <= 31 and not set("[]:*?/\\") & set(title)
