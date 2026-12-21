"""Import page workflow through the full app (AppTest), including negative paths."""

from collections.abc import Callable
from datetime import datetime

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from core.ingestion.file_reader import MAX_FILE_SIZE_BYTES
from core.profiling.profiler import profile_dataset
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


TYPE_EDITOR_COLUMNS = ["Column", "Read as", "Import as"]


def workflow_tables(app: AppTest) -> list:
    """The import workflow's tables, in order (not the Dataset Explorer's)."""
    explorer = {
        id(table)
        for expander in app.expander
        if expander.label == "Dataset Explorer"
        for table in expander.dataframe
    }
    return [table for table in app.dataframe if id(table) not in explorer]


def preview(app: AppTest) -> pd.DataFrame:
    """The data preview: the first table after the raw rows that is not the type editor."""
    frames = [frame.value for frame in workflow_tables(app)[1:]]
    return next(frame for frame in frames if list(frame.columns) != TYPE_EDITOR_COLUMNS)


def columns_table(app: AppTest) -> pd.DataFrame:
    return next(frame.value for frame in app.dataframe if "Inferred type" in frame.value.columns)


def subheaders(app: AppTest) -> list[str]:
    return [element.value for element in app.subheader]


@pytest.fixture
def app(make_app: Callable[[], AppTest]) -> AppTest:
    # A new session opens on Home (Version 1.1.0); these tests start on the Import page.
    return check(make_app().run().switch_page("views/import_page.py").run())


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
    table = preview(app)
    assert table.shape == (10, 3)
    assert table["order_id"].tolist() == [f"A-{i}" for i in range(1, 11)]
    metrics = {metric.label: metric.value for metric in app.metric}
    assert metrics == {
        "Data rows": "25",
        "Columns": "3",
        "File size": format_file_size(len(ORDERS_CSV.encode())),
        "Format": "CSV · UTF-8",
    }
    assert "First 10 of 25 data rows" in text(app, "caption")
    columns = columns_table(app)
    assert columns["Column"].tolist() == ["order_id", "region", "amount"]
    assert columns["Inferred type"].tolist() == ["Text", "Text", "Decimal"]

    assert active(app) is None  # nothing is imported before confirmation
    assert not app.button(key=CONFIRM).disabled


def test_raw_file_rows_are_shown_for_header_selection(app: AppTest) -> None:
    upload(app, "report.csv", b"Sales export\nregion,units\nNorth,4\n")
    raw = workflow_tables(app)[0].value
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
    assert preview(app).to_dict("list") == {"region": ["North", "South"], "units": [4, 6]}
    assert "using row 3 as the header" in text(app, "caption")


def test_configuration_change_after_preview_blocks_the_confirmation(app: AppTest) -> None:
    upload(app, "report.csv", b"title\nregion,units\nNorth,4\n")
    app.number_input[0].set_value(2).run()
    assert preview(app).columns.tolist() == ["region", "units"]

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
    assert preview(app).columns.tolist() == ["Exported by the finance team", "Column 2"]

    check(app.number_input[0].set_value(3).run())
    assert preview(app).to_dict("list") == {"key": ["fx"], "value": [1.1]}

    check(app.selectbox[0].select("Orders").run())
    # A different worksheet starts again from header row 1.
    assert app.number_input[0].value == 1
    table = preview(app)
    assert table.columns.tolist() == ["order_id", "ordered_at", "amount"]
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
    assert preview(app).columns.tolist() == ["**col**", "<i>b</i>"]
    check(app.button(key=CONFIRM).click().run())
    assert f"Imported {inline_code(name)}" in text(app, "success")
    assert inline_code(name) == f"`` {name} ``"
    assert inline_code(name) in [m.value for m in app.sidebar.markdown]


# --- Column types (leading zeros and lossless conversion) ----------------------------

CODES_CSV = (
    "customer_code,zip,amount,status\n007,02134,10.5,N/A\n001234,10001,20,ok\n00045,90210,,late\n"
)


def why_kept_as_text(app: AppTest):
    """The Column types expander and the explanation popover inside it."""
    for block in app.main.children.values():
        if getattr(block, "type", None) != "expander":
            continue
        for child in block.children.values():
            if getattr(child, "type", None) == "popover":
                return block, child
    raise AssertionError("no explanation popover in an expander")


def type_editor(app: AppTest):
    return app.data_editor[0]


def choose_types(app: AppTest, rows: dict[int, str]) -> AppTest:
    """Simulate edits in the Import as column (row positions in the editor)."""
    app.session_state[type_editor(app).key] = {
        "edited_rows": {row: {"Import as": value} for row, value in rows.items()},
        "added_rows": [],
        "deleted_rows": [],
    }
    return app


def test_leading_zero_codes_are_previewed_and_imported_exactly(app: AppTest) -> None:
    upload(app, "codes.csv", CODES_CSV.encode())
    editor = type_editor(app).value
    assert editor["Column"].tolist() == ["customer_code", "zip", "amount"]  # status: no choice
    assert editor["Read as"].tolist() == ["Text", "Text", "Number"]
    assert list(editor.columns) == TYPE_EDITOR_COLUMNS  # explanations are not cut off in a cell
    expander, popover = why_kept_as_text(app)
    assert expander.label.startswith("Column types")  # inside the Column types section
    assert popover.proto.popover.label == "Why these columns stay Text"
    explanations = "\n".join(
        str(element.value) for element in popover.children.values() if element.type == "markdown"
    )
    assert "- ` customer_code `: Kept as text because converting would change values" in (
        explanations
    )
    assert (
        "- ` zip `: Kept as text because converting would change values: 1 value has leading zeros"
        in (explanations)
    )
    assert "- ` amount `:" not in explanations  # converted without loss: nothing to explain
    assert "Column types (3 can be changed)" in [expander.label for expander in app.expander]

    table = preview(app)
    assert table["customer_code"].tolist() == ["007", "001234", "00045"]
    assert table["zip"].tolist() == ["02134", "10001", "90210"]
    assert 'text often used for missing values, for example "N/A"' in text(app, "info")
    assert len(app.warning) == 0  # nothing changes values
    assert not app.button(key=CONFIRM).disabled

    check(app.button(key=CONFIRM).click().run())
    dataset = active(app)
    assert dataset.original["customer_code"].tolist() == ["007", "001234", "00045"]
    assert dataset.original["status"].tolist() == ["N/A", "ok", "late"]
    assert dataset.metadata.options.column_types == ()
    assert (dataset.versions.original, dataset.versions.cleaned) == (1, 1)
    pd.testing.assert_frame_equal(dataset.original, dataset.cleaned)


def test_lossy_conversion_needs_explicit_acceptance(app: AppTest) -> None:
    upload(app, "codes.csv", CODES_CSV.encode())
    check(choose_types(app, {1: "Number"}).run())
    assert preview(app)["zip"].tolist() == [2134, 10001, 90210]
    warning = text(app, "warning")
    assert "will be imported as Number" in warning
    assert "1 value loses its leading zeros" in warning
    assert "` 02134 ` → ` 2134 `" in warning
    assert app.button(key=CONFIRM).disabled  # the change is not accepted yet

    acceptance = next(box for box in app.checkbox if "value changes" in box.label)
    check(acceptance.check().run())
    assert not app.button(key=CONFIRM).disabled
    check(app.button(key=CONFIRM).click().run())
    dataset = active(app)
    assert dataset.original["zip"].tolist() == [2134, 10001, 90210]
    assert dataset.original["customer_code"].tolist() == ["007", "001234", "00045"]
    assert [(name, str(kind)) for name, kind in dataset.metadata.options.column_types] == [
        ("zip", "Number")
    ]
    assert (dataset.versions.original, dataset.versions.cleaned) == (1, 1)


def test_numbers_can_be_kept_as_text_without_acknowledgement(app: AppTest) -> None:
    upload(app, "codes.csv", CODES_CSV.encode())
    check(choose_types(app, {2: "Text"}).run())
    assert preview(app)["amount"].tolist()[:2] == ["10.5", "20"]
    assert len(app.warning) == 0
    check(app.button(key=CONFIRM).click().run())
    assert active(app).original["amount"].tolist()[:2] == ["10.5", "20"]


def test_type_choices_that_are_not_offered_are_explained(app: AppTest) -> None:
    upload(app, "codes.csv", CODES_CSV.encode())
    check(choose_types(app, {2: "Boolean"}).run())
    assert 'Column "amount" cannot be imported as Boolean' in text(app, "error")
    assert len(app.button) == 0  # no import from an invalid configuration


def test_type_change_after_preview_blocks_the_confirmation(app: AppTest) -> None:
    upload(app, "codes.csv", CODES_CSV.encode())
    # The user changes a type and clicks Import before the preview refreshes.
    choose_types(app, {2: "Text"})
    check(app.button(key=CONFIRM).click().run())
    assert active(app) is None
    assert "settings changed before the import was confirmed" in text(app, "error")


def test_imported_codes_profile_as_identifiers(app: AppTest) -> None:
    rows = "".join(f"{n:05d},{n * 1.5}\n" for n in range(1, 30))
    upload(app, "codes.csv", f"zip,amount\n{rows}".encode())
    check(app.button(key=CONFIRM).click().run())
    profile = profile_dataset(active(app).original)
    labels = {column.name: column.semantic.label for column in profile.columns}
    assert labels == {"zip": "Likely Identifier", "amount": "Numeric"}


def test_withdrawn_acceptance_blocks_the_import(app: AppTest) -> None:
    upload(app, "codes.csv", CODES_CSV.encode())
    check(choose_types(app, {1: "Number"}).run())
    acceptance = next(box for box in app.checkbox if "value changes" in box.label)
    check(acceptance.check().run())
    # The user clears the acceptance and clicks Import in the same interaction.
    acceptance = next(box for box in app.checkbox if "value changes" in box.label)
    acceptance.uncheck()
    check(app.button(key=CONFIRM).click().run())
    assert active(app) is None
    assert "changes were not accepted. Nothing was imported." in text(app, "error")


def page_order(app: AppTest) -> list:
    """Every element on the main page in document order (expander contents included)."""
    ordered: list = []

    def walk(node) -> None:
        children = getattr(node, "children", None)
        if children is None:
            ordered.append(node)
            return
        for child in children.values():
            walk(child)

    walk(app.main)
    return ordered


def position(elements: list, predicate) -> int:
    return next(index for index, element in enumerate(elements) if predicate(element))


def test_conversion_warning_appears_directly_below_the_type_editor(app: AppTest) -> None:
    upload(app, "codes.csv", CODES_CSV.encode())
    check(choose_types(app, {1: "Number"}).run())
    elements = page_order(app)
    editor = position(elements, lambda e: e.type == "dataframe" and "Import as" in e.value.columns)
    warning = position(elements, lambda e: e.type == "warning" and "will be imported" in e.value)
    preview_caption = position(
        elements, lambda e: e.type == "caption" and str(e.value).startswith("First 3 of 3")
    )
    acceptance = position(elements, lambda e: e.type == "checkbox")
    assert editor < warning < preview_caption < acceptance
    assert warning == editor + 1  # nothing between the editor and its warning
    message = elements[warning].value
    assert "` zip ` will be imported as Number, which changes values." in message
    assert "` 02134 ` → ` 2134 `" in message
    assert app.button(key=CONFIRM).disabled  # acceptance is still required


def test_switching_back_to_text_removes_the_warning_and_acceptance(app: AppTest) -> None:
    upload(app, "codes.csv", CODES_CSV.encode())
    check(choose_types(app, {1: "Number"}).run())
    assert len(app.warning) == 1
    check(choose_types(app, {1: "Text"}).run())
    assert len(app.warning) == 0
    assert not any("value changes" in box.label for box in app.checkbox)
    assert not app.button(key=CONFIRM).disabled
    check(app.button(key=CONFIRM).click().run())
    assert active(app).original["zip"].tolist() == ["02134", "10001", "90210"]
