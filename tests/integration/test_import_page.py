"""Import page workflow through the full app (AppTest), including negative paths."""

from collections.abc import Callable
from datetime import datetime

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from core.ingestion.file_reader import MAX_FILE_SIZE_BYTES
from state import dataset_manager, session_manager
from ui.components import format_file_size, inline_code

CONFIRM = "import.confirm"
SOURCE = "import.source"

# 25 data rows, so the preview limit (10) is visible.
ORDERS_CSV = "order_id,region,amount\n" + "".join(
    f"A-{i},{'North' if i % 2 else 'South'},{i * 10}.5\n" for i in range(1, 26)
)


def text(app: AppTest, kind: str) -> str:
    return "\n".join(str(element.value) for element in getattr(app, kind))


def check(app: AppTest) -> AppTest:
    assert not app.exception, [exception.value for exception in app.exception]
    return app


def upload(app: AppTest, name: str, content: bytes) -> AppTest:
    app.file_uploader[0].upload(name, content, "application/octet-stream")
    return check(app.run())


def active(app: AppTest) -> dataset_manager.ManagedDataset | None:
    return app.session_state[session_manager.ACTIVE_DATASET_KEY]


def subheaders(app: AppTest) -> list[str]:
    return [element.value for element in app.subheader]


@pytest.fixture
def app(make_app: Callable[[], AppTest]) -> AppTest:
    return check(make_app().run())


@pytest.fixture
def workbook(make_xlsx) -> bytes:
    return make_xlsx(
        {
            "Notes": [["Exported by the finance team"], [], ["key", "value"], ["fx", 1.1]],
            "Orders": [
                ["order_id", "ordered_at", "amount"],
                [1, datetime(2025, 3, 1), 10.0],
                [2, datetime(2025, 3, 2), 12.5],
            ],
        }
    )


# --- Empty state ---------------------------------------------------------------------


def test_initial_page_waits_for_a_source_and_shows_no_results(app: AppTest) -> None:
    assert subheaders(app) == ["1. Choose a source"]
    assert "Nothing is imported until you confirm" in text(app, "markdown")
    assert len(app.dataframe) == len(app.metric) == len(app.success) == 0
    assert len(app.file_uploader) == 1
    assert active(app) is None


# --- CSV -----------------------------------------------------------------------------


def test_csv_upload_shows_preview_and_metadata_without_importing(app: AppTest) -> None:
    upload(app, "orders.csv", ORDERS_CSV.encode())

    assert subheaders(app) == [
        "1. Choose a source",
        "2. Configure",
        "3. Preview",
        "4. Confirm import",
    ]
    preview = app.dataframe[1].value
    assert preview.shape == (10, 3)
    assert preview["order_id"].tolist() == [f"A-{i}" for i in range(1, 11)]
    metrics = {metric.label: metric.value for metric in app.metric}
    assert metrics == {
        "Data rows": "25",
        "Columns": "3",
        "File size": format_file_size(len(ORDERS_CSV.encode())),
        "Format": "CSV · UTF-8",
    }
    assert "First 10 of 25 data rows" in text(app, "caption")
    columns = app.dataframe[2].value
    assert columns["Column"].tolist() == ["order_id", "region", "amount"]
    assert columns["Inferred type"].tolist() == ["Text", "Text", "Decimal"]

    assert active(app) is None  # nothing is imported before confirmation
    assert not app.button(key=CONFIRM).disabled


def test_raw_file_rows_are_shown_for_header_selection(app: AppTest) -> None:
    upload(app, "report.csv", b"Sales export\nregion,units\nNorth,4\n")
    raw = app.dataframe[0].value
    assert raw.index.tolist() == [1, 2, 3]
    assert raw.iloc[0, 0] == "Sales export"


def test_confirmed_csv_import_becomes_the_active_dataset(app: AppTest) -> None:
    upload(app, "orders.csv", ORDERS_CSV.encode())
    check(app.button(key=CONFIRM).click().run())

    assert "Imported ` orders.csv `: 25 rows × 3 columns" in text(app, "success")
    dataset = active(app)
    assert isinstance(dataset, dataset_manager.ManagedDataset)
    assert dataset.metadata.source_name == "orders.csv"
    assert dataset.metadata.is_sample is False
    assert dataset.original.shape == (25, 3)
    pd.testing.assert_frame_equal(dataset.original, dataset.cleaned)

    metrics = {metric.label: metric.value for metric in app.metric}
    assert metrics["Rows"] == "25"
    assert "Original v1 · Cleaned v1" in text(app, "caption")
    # The form is reset for a possible next import.
    assert app.radio(key=SOURCE).value == "upload"
    assert subheaders(app) == ["1. Choose a source"]
    assert app.file_uploader[0].value is None


def test_header_row_change_updates_the_preview(app: AppTest) -> None:
    upload(app, "report.csv", b"Sales export\n\nregion,units\nNorth,4\nSouth,6\n")
    assert "Row 3 has 2 values, but header row 1 has 1 columns" in text(app, "error")
    assert len(app.button) == 0  # no confirmation without a valid preview

    check(app.number_input[0].set_value(3).run())
    assert not app.error
    assert app.dataframe[1].value.to_dict("list") == {"region": ["North", "South"], "units": [4, 6]}
    assert "using row 3 as the header" in text(app, "caption")


def test_configuration_change_after_preview_blocks_the_confirmation(app: AppTest) -> None:
    upload(app, "report.csv", b"title\nregion,units\nNorth,4\n")
    app.number_input[0].set_value(2).run()
    assert app.dataframe[1].value.columns.tolist() == ["region", "units"]

    # The user changes the header row and clicks Import before the preview refreshes:
    # the click still carries the configuration of the preview that was on screen.
    app.number_input[0].set_value(1)
    app.button(key=CONFIRM).click()
    check(app.run())

    assert active(app) is None
    assert "settings changed before the import was confirmed" in text(app, "error")


def test_sidebar_and_dataset_survive_reruns_and_navigation(app: AppTest) -> None:
    upload(app, "orders.csv", ORDERS_CSV.encode())
    check(app.button(key=CONFIRM).click().run())
    dataset_id = active(app).metadata.dataset_id

    check(app.run())
    check(app.switch_page("views/analysis_page.py").run())
    check(app.switch_page("views/import_page.py").run())

    assert active(app).metadata.dataset_id == dataset_id
    assert "Dataset loaded" in "\n".join(m.value for m in app.sidebar.markdown)
    assert "` orders.csv `" in [m.value for m in app.sidebar.markdown]
    assert "Active dataset" in text(app, "markdown")
    assert len(app.success) == 0  # the success message is shown once


# --- XLSX ----------------------------------------------------------------------------


def test_xlsx_worksheet_and_header_selection(app: AppTest, workbook: bytes) -> None:
    upload(app, "finance.xlsx", workbook)
    sheet = app.selectbox[0]
    assert sheet.label == "Worksheet"
    assert sheet.options == ["Notes", "Orders"]
    assert sheet.value == "Notes"
    assert "Row 1 has" not in text(app, "error")
    # Row 1 of "Notes" is a title; column B has values below it, so it gets a generated name.
    assert app.dataframe[1].value.columns.tolist() == ["Exported by the finance team", "Column 2"]

    check(app.number_input[0].set_value(3).run())
    assert app.dataframe[1].value.to_dict("list") == {"key": ["fx"], "value": [1.1]}

    check(app.selectbox[0].select("Orders").run())
    # A different worksheet starts again from header row 1.
    assert app.number_input[0].value == 1
    preview = app.dataframe[1].value
    assert preview.columns.tolist() == ["order_id", "ordered_at", "amount"]
    assert "First 2 of 2 data rows, using row 1 as the header" in text(app, "caption")
    assert {metric.label: metric.value for metric in app.metric}["Format"] == "XLSX"

    check(app.button(key=CONFIRM).click().run())
    metadata = active(app).metadata
    assert metadata.options.sheet_name == "Orders"
    assert metadata.options.header_row == 1
    assert metadata.row_count == 2


def test_csv_has_no_worksheet_choice(app: AppTest) -> None:
    upload(app, "orders.csv", ORDERS_CSV.encode())
    assert app.selectbox[0].disabled
    assert app.selectbox[0].options == ["Not applicable to CSV files"]


# --- Negative paths ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "content", "message"),
    [
        ("empty.csv", b"", "The file is empty"),
        ("latin1.csv", "name\nJosé\n".encode("cp1252"), "not valid UTF-8"),
        ("broken.csv", b'id,note\n1,"unterminated\n2,x\n', "malformed near line"),
        ("shifted.csv", b"a,b\n1,2,3\n", "Row 2 has 3 values"),
        ("header_only.csv", b"a,b\n", "no data rows below header row 1"),
        ("corrupt.xlsx", b"PK\x03\x04 not really a workbook", "could not be read as an XLSX"),
    ],
)
def test_invalid_files_are_explained_and_cannot_be_imported(
    app: AppTest, name: str, content: bytes, message: str
) -> None:
    upload(app, name, content)
    assert message in text(app, "error")
    assert len(app.button) == 0
    assert active(app) is None
    assert len(app.success) == 0


def test_oversized_file_is_rejected_on_the_server(app: AppTest) -> None:
    upload(app, "huge.csv", b"a\n" + b"1" * MAX_FILE_SIZE_BYTES)
    assert "maximum supported size is 20 MB" in text(app, "error")
    assert len(app.button) == 0


def test_header_row_beyond_the_file_is_explained(app: AppTest) -> None:
    upload(app, "orders.csv", ORDERS_CSV.encode())
    check(app.number_input[0].set_value(40).run())
    assert "Row 40 does not exist. The file has 26 rows." in text(app, "error")
    assert len(app.button) == 0


# --- Replacement ---------------------------------------------------------------------


def test_replacement_requires_confirmation_and_clears_dependent_work(app: AppTest) -> None:
    upload(app, "orders.csv", ORDERS_CSV.encode())
    check(app.button(key=CONFIRM).click().run())
    first_id = active(app).metadata.dataset_id
    scoped_key = session_manager.dataset_scoped_key("cleaning.history")
    app.session_state[scoped_key] = ["a cleaning step"]

    upload(app, "customers.csv", b"customer_id,country\nC-1,Canada\n")
    assert "Importing replaces the active dataset ` orders.csv `" in text(app, "warning")
    assert app.button(key=CONFIRM).label == "Replace and import"
    assert app.button(key=CONFIRM).disabled
    assert active(app).metadata.dataset_id == first_id

    check(app.checkbox[0].check().run())
    assert not app.button(key=CONFIRM).disabled
    check(app.button(key=CONFIRM).click().run())

    metadata = active(app).metadata
    assert metadata.dataset_id != first_id
    assert metadata.source_name == "customers.csv"
    assert scoped_key not in app.session_state
    assert "It replaced the previous dataset." in text(app, "success")


def test_replacement_confirmation_resets_when_the_configuration_changes(app: AppTest) -> None:
    upload(app, "orders.csv", ORDERS_CSV.encode())
    check(app.button(key=CONFIRM).click().run())

    upload(app, "report.csv", b"title\nregion,units\nNorth,4\n")
    check(app.number_input[0].set_value(2).run())
    check(app.checkbox[0].check().run())
    assert not app.button(key=CONFIRM).disabled

    check(app.number_input[0].set_value(1).run())  # a different preview
    check(app.number_input[0].set_value(2).run())  # and back: a new confirmation is needed
    assert not app.error
    assert app.checkbox[0].value is False
    assert app.button(key=CONFIRM).disabled


# --- Sample dataset ------------------------------------------------------------------


def test_sample_dataset_uses_the_same_preview_and_confirmation(app: AppTest) -> None:
    check(app.radio(key=SOURCE).set_value("sample").run())
    assert "Synthetic sample data" in text(app, "markdown")
    assert "no real customer information" in text(app, "markdown")
    assert {metric.label: metric.value for metric in app.metric}["Data rows"] == "1,000"
    assert active(app) is None

    check(app.button(key=CONFIRM).click().run())
    metadata = active(app).metadata
    assert metadata.is_sample is True
    assert (metadata.row_count, metadata.column_count) == (1000, 15)
    assert "synthetic sample" in text(app, "markdown")


# --- Untrusted text ------------------------------------------------------------------


def test_file_and_column_names_are_rendered_literally(app: AppTest) -> None:
    # Markdown-active characters that are valid in file names on every platform.
    name = "_em_ [link](x) $x^2$ ~~del~~ `code` #1.csv"
    upload(app, name, b"**col**,<i>b</i>\n1,2\n")
    assert app.dataframe[1].value.columns.tolist() == ["**col**", "<i>b</i>"]
    check(app.button(key=CONFIRM).click().run())
    assert f"Imported {inline_code(name)}" in text(app, "success")
    assert inline_code(name) == f"`` {name} ``"
    assert inline_code(name) in [m.value for m in app.sidebar.markdown]
