"""XLSX import safety through the reader and the Import page (Milestone 6.6): workbooks
are checked before openpyxl reads them, oversized ones are refused with the reason, and
formula cells without a saved result are counted and announced, never changed."""

from collections.abc import Callable

import openpyxl
import pytest
from streamlit.testing.v1 import AppTest

from core.common.data_types import ImportOptions
from core.common.exceptions import FileReadError, ImportOptionsError
from core.ingestion import file_reader
from core.ingestion.file_reader import SourceFile, list_worksheets, load_source, read_dataset
from tests.xlsx_builder import MAIN, shared, sheet, workbook

TITLE_AND_DATA = (
    '<row r="1"><c r="A1" t="s"><v>1</v></c><c r="B1"><f>TODAY()</f></c></row>'
    '<row r="2"><c r="A2" t="s"><v>0</v></c><c r="B2" t="inlineStr"><is><t>total</t></is></c></row>'
    '<row r="3"><c r="A3"><v>1</v></c><c r="B3"><f>A3*2</f><v>2</v></c></row>'
    '<row r="4"><c r="A4"><v>2</v></c><c r="B4"><f>A4*2</f></c></row>'
    '<row r="5"><c r="A5"><v>3</v></c><c r="B5"><f>A5*2</f></c></row>'
)


def formulas_workbook() -> bytes:
    return workbook(TITLE_AND_DATA, strings=["id", "Orders report"])


def test_formula_cells_without_a_result_are_counted_for_the_imported_rows() -> None:
    parsed = read_dataset(
        SourceFile("report.xlsx", formulas_workbook()),
        ImportOptions(header_row=2, sheet_name="Data"),
    )
    assert parsed.uncached_formula_cells == 2  # B4 and B5; B1 is above the header row
    assert parsed.data["total"].tolist()[0] == 2  # a cached result is kept as it was
    assert parsed.data["total"].isna().tolist() == [False, True, True]  # imported as empty
    whole = read_dataset(
        SourceFile("report.xlsx", formulas_workbook()),
        ImportOptions(header_row=1, sheet_name="Data"),
    )
    assert whole.uncached_formula_cells == 3


def test_a_workbook_saved_by_excel_has_no_warning(make_xlsx) -> None:
    parsed = read_dataset(
        SourceFile("orders.xlsx", make_xlsx({"Orders": [["id", "amount"], [1, 10], [2, 20]]})),
        ImportOptions(sheet_name="Orders"),
    )
    assert parsed.uncached_formula_cells == 0


def test_the_archive_is_checked_before_openpyxl_opens_it(monkeypatch) -> None:
    def never(*args, **kwargs):
        raise AssertionError("openpyxl must not read a refused workbook")

    monkeypatch.setattr(openpyxl, "load_workbook", never)
    bomb = '<?xml version="1.0"?><!DOCTYPE sst [<!ENTITY a "a">]>' + shared(["x"])[38:]
    content = workbook("", extra={"xl/sharedStrings.xml": bomb})
    with pytest.raises(FileReadError, match="document type declaration"):
        list_worksheets(SourceFile("book.xlsx", content))


def test_an_oversized_worksheet_is_refused_before_it_is_read(monkeypatch) -> None:
    def never(*args, **kwargs):
        raise AssertionError("pandas must not read a refused worksheet")

    monkeypatch.setattr(file_reader, "_read_worksheet", never)
    far = '<row r="1"><c r="A1"><v>1</v></c></row><row r="200000"><c r="Z200000"><v>1</v></c></row>'
    with pytest.raises(ImportOptionsError, match="200,000 rows × 26 columns") as refused:
        load_source(SourceFile("sparse.xlsx", workbook(far)), sheet_name="Data")
    assert "3,000,000 cells" in str(refused.value)


def test_malformed_workbooks_are_refused_with_a_clear_reason() -> None:
    broken = workbook("", sheet_xml=sheet("<row><c><v>1</v></row>"))
    with pytest.raises(FileReadError, match="malformed|could not be read as an XLSX"):
        load_source(SourceFile("broken.xlsx", broken), sheet_name="Data")
    with pytest.raises(FileReadError, match="could not be read as an XLSX workbook"):
        list_worksheets(SourceFile("fake.xlsx", b"PK\x03\x04 not really a zip"))


# --- The Import page -----------------------------------------------------------------


@pytest.fixture
def app(make_app: Callable[[], AppTest]) -> AppTest:
    # A new session opens on Home (Version 1.1.0); these tests start on the Import page.
    return make_app().run().switch_page("views/import_page.py").run()


def check(app: AppTest) -> AppTest:
    assert not app.exception, [exception.value for exception in app.exception]
    return app


def test_the_import_page_warns_about_formula_cells_without_results(app: AppTest) -> None:
    app.file_uploader[0].upload("report.xlsx", formulas_workbook(), "application/octet-stream")
    check(app.run())
    warnings = "\n".join(str(w.value) for w in app.warning)
    assert "**3 formula cells have no saved result** in this worksheet (row 1 and below)" in (
        warnings
    )
    assert "open the workbook in Excel or LibreOffice, let it recalculate" in warnings
    check(app.number_input[0].set_value(2).run())
    warnings = "\n".join(str(w.value) for w in app.warning)
    assert "**2 formula cells have no saved result** in this worksheet (row 2 and below)" in (
        warnings
    )
    captions = "\n".join(str(c.value) for c in app.caption)
    assert "2 formula cells without a saved result will be empty" in captions
    check(app.button(key="import.confirm").click().run())  # the import is allowed


def test_the_import_page_explains_a_refused_workbook(app: AppTest) -> None:
    far = '<row r="1"><c r="A1"><v>1</v></c></row><row r="300000"><c r="T300000"><v>1</v></c></row>'
    app.file_uploader[0].upload("big.xlsx", workbook(far), "application/octet-stream")
    check(app.run())
    errors = "\n".join(str(e.value) for e in app.error)
    assert "too large to import" in errors and "save it as CSV" in errors
    assert not [b for b in app.button if b.key == "import.confirm" and not b.disabled]


def test_shared_strings_are_namespaced_as_excel_writes_them() -> None:
    assert MAIN in shared(["a"])  # the builder writes real SpreadsheetML
