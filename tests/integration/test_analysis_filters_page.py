"""The Filters & Sorting work area through the full app (AppTest)."""

import re
from collections.abc import Callable, MutableMapping

import pytest
from streamlit.testing.v1 import AppTest

from core.cleaning.columns import DeleteColumns
from core.cleaning.pipeline import fingerprint
from core.common.analysis_types import SourceRef, WorkArea
from core.common.data_types import ImportOptions
from core.common.filter_types import FilterOperator
from core.ingestion.file_reader import SourceFile, read_dataset
from state import (
    cleaning_manager,
    dataset_manager,
    export_manager,
    session_manager,
    workspace_manager,
)
from views.analysis_filters import DRAFT_KEY

PAGE = "views/analysis_page.py"
CSV = "order_id,city,amount\nO1,Paris,10\nO2,Rome,20\nO3,paris,30\nO1,Paris,10\nO4,Oslo,5\n"


class Store(MutableMapping):
    """AppTest's session state with ``pop``, for calling the managers from a test."""

    def __init__(self, state) -> None:
        self.state = state

    def __getitem__(self, key):
        return self.state[key]

    def __setitem__(self, key, value) -> None:
        self.state[key] = value

    def __delitem__(self, key) -> None:
        del self.state[key]

    def __iter__(self):
        return iter(list(self.state.keys()))

    def __len__(self) -> int:
        return len(list(self.state.keys()))

    def __contains__(self, key) -> bool:
        return key in self.state


def check(app: AppTest) -> AppTest:
    assert not app.exception, [exception.value for exception in app.exception]
    return app


def open_page(make_app: Callable[[], AppTest], csv: str = CSV) -> AppTest:
    store: dict = {}
    session_manager.initialize_session(store)
    dataset_manager.import_dataset(
        store, read_dataset(SourceFile("orders.csv", csv.encode()), ImportOptions())
    )
    app = make_app()
    for key, value in store.items():
        app.session_state[key] = value
    app.run()
    app.switch_page(PAGE)
    return check(app.run())


@pytest.fixture
def page(make_app) -> AppTest:
    return open_page(make_app)


def section(app: AppTest):
    return next(e for e in app.expander if e.label == WorkArea.FILTERS.label)


def text(node, kind: str) -> str:
    joined = "\n".join(str(element.value) for element in getattr(node, kind))
    return re.sub(r"\\(.)", r"\1", joined)


def widget(app: AppTest, kind: str, suffix: str):
    return next(w for w in getattr(app, kind) if str(w.key).endswith(suffix))


def click(app: AppTest, suffix: str) -> AppTest:
    return check(widget(app, "button", suffix).click().run())


def metrics(app: AppTest) -> dict[str, str]:
    return {m.label: m.value for m in section(app).metric}


def add_condition(app: AppTest, column: str, operator: FilterOperator, value: str | None = None):
    click(app, ".filters.add")
    rows = app.session_state[DRAFT_KEY]["conditions"]
    prefix = f".filters.c{rows[-1]}"
    check(widget(app, "selectbox", f"{prefix}.column").set_value(column).run())
    check(widget(app, "selectbox", f"{prefix}.operator").set_value(operator).run())
    if value is not None:
        check(widget(app, "text_input", f"{prefix}.value").input(value).run())
    return prefix


def result_rows(app: AppTest) -> list:
    (table,) = [d for d in section(app).dataframe]
    return table.value["order_id"].tolist()


# --- Running -------------------------------------------------------------------------


def download_button(app: AppTest, suffix: str):
    return next(e for e in app.get("download_button") if e.proto.id.endswith(suffix))


def file_named(downloads, extension: str) -> str:
    (name,) = [n for n in downloads.names() if n.endswith(extension)]
    return name


def test_nothing_runs_until_asked_and_empty_settings_keep_every_row(page: AppTest) -> None:
    assert "Nothing has been run yet" in text(section(page), "caption")
    assert workspace_manager.get_result(page.session_state, WorkArea.FILTERS) is None
    click(page, ".filters.run")
    assert "Filters applied: 5 of 5 rows." in text(section(page), "success")
    assert metrics(page) == {
        "Input rows": "5",
        "Result rows": "5",
        "Excluded rows": "0 (0.0%)",
    }
    assert "Applied: All rows" in text(section(page), "caption")
    assert result_rows(page) == ["O1", "O2", "O3", "O1", "O4"]


def test_conditions_are_typed_and_run_explicitly(page: AppTest) -> None:
    before = fingerprint(dataset_manager.get_cleaned(page.session_state))
    prefix = add_condition(page, "city", FilterOperator.EQUALS, "Paris")
    check(widget(page, "checkbox", f"{prefix}.case").check().run())
    assert workspace_manager.get_result(page.session_state, WorkArea.FILTERS) is None  # not run
    click(page, ".filters.run")
    assert metrics(page)["Result rows"] == "3"
    assert metrics(page)["Excluded rows"] == "2 (40.0%)"
    assert 'Applied: city equals "Paris" (ignoring case)' in text(section(page), "caption")
    assert "Computed from Cleaned · v1" in text(section(page), "caption")
    assert fingerprint(dataset_manager.get_cleaned(page.session_state)) == before


def test_invalid_values_are_explained_and_block_running(page: AppTest) -> None:
    add_condition(page, "amount", FilterOperator.AT_LEAST, "1,000")
    assert "is not a number" in text(section(page), "error")
    assert widget(page, "button", ".filters.run").disabled
    prefix = add_condition(page, "amount", FilterOperator.BETWEEN)
    check(widget(page, "text_input", f"{prefix}.value").input("30").run())
    check(widget(page, "text_input", f"{prefix}.upper").input("10").run())
    assert "lower bound is greater than the upper bound" in text(section(page), "error")


def test_draft_changes_do_not_touch_the_result(page: AppTest) -> None:
    prefix = add_condition(page, "city", FilterOperator.EQUALS, "Paris")
    click(page, ".filters.run")
    check(widget(page, "text_input", f"{prefix}.value").input("Rome").run())
    assert "The settings changed since this result was computed" in text(section(page), "info")
    assert metrics(page)["Result rows"] == "2"  # still the earlier result
    check(widget(page, "text_input", f"{prefix}.value").input("").run())
    assert "settings above are incomplete" in text(section(page), "info")
    click(page, ".filters.reset")  # back to the applied settings
    rows = page.session_state[DRAFT_KEY]["conditions"]
    assert widget(page, "text_input", f".filters.c{rows[-1]}.value").value == "Paris"
    assert "settings changed" not in text(section(page), "info")


def test_clearing_settings_is_not_removing_filters(page: AppTest) -> None:
    add_condition(page, "city", FilterOperator.EQUALS, "Rome")
    click(page, ".filters.run")
    click(page, ".filters.clear")
    assert page.session_state[DRAFT_KEY]["conditions"] == []
    assert metrics(page)["Result rows"] == "1"  # the applied filters stay
    click(page, ".filters.remove_applied")
    assert "results computed from them become Outdated" in text(section(page), "warning")
    click(page, ".filters.remove_no")
    assert workspace_manager.get_result(page.session_state, WorkArea.FILTERS) is not None
    click(page, ".filters.remove_applied")
    click(page, ".filters.remove_yes")
    assert workspace_manager.get_result(page.session_state, WorkArea.FILTERS) is None
    assert "Nothing has been run yet" in text(section(page), "caption")


def test_conditions_that_no_longer_fit_are_flagged_never_dropped(page: AppTest) -> None:
    prefix = add_condition(page, "city", FilterOperator.EQUALS, "Paris")
    click(page, ".filters.run")
    store = Store(page.session_state)
    cleaning_manager.apply_preview(
        store, cleaning_manager.create_preview(store, DeleteColumns(("city",)))
    )
    check(page.run())
    assert 'column "city" is not in this source' in text(section(page), "error")
    assert widget(page, "selectbox", f"{prefix}.column").value == "city"  # kept as it was
    assert widget(page, "button", ".filters.run").disabled
    assert "Cleaned changed from v1 to v2" in text(section(page), "warning")


def test_a_result_from_another_source_says_so(page: AppTest) -> None:
    click(page, ".filters.run")
    source = widget(page, "selectbox", ".source")
    check(source.set_value(SourceRef.original()).run())
    assert "not from the source selected now" in text(section(page), "info")


def test_multi_column_sorting(page: AppTest) -> None:
    click(page, ".filters.add_sort")
    row = page.session_state[DRAFT_KEY]["sort"][-1]
    check(widget(page, "selectbox", f".filters.s{row}.column").set_value("amount").run())
    check(widget(page, "radio", f".filters.s{row}.descending").set_value(True).run())
    click(page, ".filters.add_sort")
    second = page.session_state[DRAFT_KEY]["sort"][-1]
    check(widget(page, "selectbox", f".filters.s{second}.column").set_value("order_id").run())
    click(page, ".filters.run")
    assert result_rows(page) == ["O3", "O2", "O1", "O1", "O4"]
    click(page, f".filters.s{second}.move-1")  # order_id first now
    click(page, ".filters.run")
    assert result_rows(page) == ["O1", "O1", "O2", "O3", "O4"]


def test_an_unexpected_run_failure_is_shown_and_keeps_the_result(
    page: AppTest, monkeypatch, caplog
) -> None:
    prefix = add_condition(page, "city", FilterOperator.EQUALS, "Paris")
    click(page, ".filters.run")
    result_id = workspace_manager.get_result(page.session_state, WorkArea.FILTERS).result_id

    def broken(*_args, **_kwargs):
        raise RuntimeError("internal detail: boom")

    monkeypatch.setattr(workspace_manager, "apply_filters", broken)
    check(widget(page, "text_input", f"{prefix}.value").input("Rome").run())
    click(page, ".filters.run")  # check(): no exception reaches the page
    errors = text(section(page), "error")
    assert "The filters were not run because of an unexpected error" in errors
    assert "boom" not in errors and "Traceback" not in errors  # no internals shown
    assert workspace_manager.get_result(page.session_state, WorkArea.FILTERS).result_id == result_id
    assert metrics(page)["Result rows"] == "2"  # the previous result ("Paris") is kept
    assert widget(page, "text_input", f"{prefix}.value").value == "Rome"  # the draft too
    assert "Filters & Sorting run failed" in caplog.text  # logged with its type and place,
    assert "builtins.RuntimeError at" in caplog.text and "boom" not in caplog.text  # no message


def test_an_unexpected_save_failure_is_shown_and_saves_nothing(
    page: AppTest, monkeypatch, caplog
) -> None:
    add_condition(page, "city", FilterOperator.EQUALS, "Paris")
    click(page, ".filters.run")
    result_id = workspace_manager.get_result(page.session_state, WorkArea.FILTERS).result_id
    options = widget(page, "selectbox", ".source").options

    def broken(*_args, **_kwargs):
        raise RuntimeError("internal detail: boom")

    monkeypatch.setattr(workspace_manager, "save_table", broken)
    check(widget(page, "text_input", ".filters.save_name").input("Paris orders").run())
    click(page, ".filters.save")
    errors = text(section(page), "error")
    assert "The table was not saved because of an unexpected error" in errors
    assert "boom" not in errors
    assert widget(page, "selectbox", ".source").options == options  # nothing was saved
    assert workspace_manager.get_result(page.session_state, WorkArea.FILTERS).result_id == result_id
    assert "Saving the Filters & Sorting result failed" in caplog.text


def test_one_of_offers_the_distinct_values(page: AppTest) -> None:
    prefix = add_condition(page, "city", FilterOperator.ONE_OF)
    picker = widget(page, "multiselect", f"{prefix}.pick")
    assert picker.options == ["Oslo", "Paris", "paris", "Rome"]
    check(picker.set_value(["Oslo", "Rome"]).run())
    click(page, ".filters.run")
    assert result_rows(page) == ["O2", "O4"]


# --- Saving and exporting ------------------------------------------------------------


def test_saving_a_result_as_a_named_table(page: AppTest) -> None:
    prefix = add_condition(page, "city", FilterOperator.EQUALS, "Paris")
    click(page, ".filters.run")
    result_id = workspace_manager.get_result(page.session_state, WorkArea.FILTERS).result_id
    selected = widget(page, "selectbox", ".source").value
    check(widget(page, "text_input", ".filters.save_name").input("Paris orders").run())
    click(page, ".filters.save")
    assert "Saved “Paris orders”" in text(section(page), "success")
    # Review finding 4: the source list (drawn above) lists the table at once, with no
    # further interaction; the selection, the draft, and the result stay; nothing runs.
    assert "Saved table: Paris orders" in widget(page, "selectbox", ".source").options
    assert widget(page, "selectbox", ".source").value == selected
    assert widget(page, "text_input", f"{prefix}.value").value == "Paris"
    assert workspace_manager.get_result(page.session_state, WorkArea.FILTERS).result_id == result_id
    check(page.run())
    assert "Saved “Paris orders”" not in text(section(page), "success")  # shown once
    check(widget(page, "text_input", ".filters.save_name").input("PARIS ORDERS").run())
    click(page, ".filters.save")
    assert "already exists" in text(section(page), "error")


def test_exports_are_built_on_click_from_the_exact_result(page: AppTest, downloads) -> None:
    click(page, ".filters.run")
    name = file_named(downloads, ".csv")
    data = downloads.fetch(name)  # on another thread, as the server does
    assert data.decode("utf-8-sig").count("\r\n") == 6  # header and every row
    assert "column types are not kept" in text(section(page), "caption")  # notes first
    assert download_button(page, ".filters.download.csv").proto.ignore_rerun
    assert downloads.fetch(file_named(downloads, ".xlsx"))[:2] == b"PK"
    add_condition(page, "city", FilterOperator.EQUALS, "Rome")
    click(page, ".filters.run")  # a new result: the next files are built from it
    assert downloads.fetch(name).decode("utf-8-sig").count("\r\n") == 2  # header, Rome

    def holds_bytes(value, depth=0) -> bool:
        if isinstance(value, bytes | bytearray):
            return True
        if depth < 4 and isinstance(value, dict):
            return any(holds_bytes(v, depth + 1) for v in value.values())
        if depth < 4 and isinstance(value, list | tuple):
            return any(holds_bytes(v, depth + 1) for v in value)
        return False

    state = page.session_state
    assert not any(holds_bytes(state[key]) for key in list(state.keys()))  # nothing kept


def test_an_empty_result_is_valid_saveable_and_exportable(page: AppTest, downloads) -> None:
    add_condition(page, "city", FilterOperator.EQUALS, "Nowhere")
    click(page, ".filters.run")
    assert "No rows match" in text(section(page), "info")
    assert metrics(page) == {"Input rows": "5", "Result rows": "0", "Excluded rows": "5 (100.0%)"}
    check(widget(page, "text_input", ".filters.save_name").input("Empty").run())
    click(page, ".filters.save")
    assert "Saved “Empty”" in text(section(page), "success")
    assert downloads.fetch("Filtered_Cleaned_v1.xlsx")[:2] == b"PK"


def test_a_new_dataset_clears_the_draft(page: AppTest) -> None:
    add_condition(page, "city", FilterOperator.EQUALS, "Paris")
    click(page, ".filters.run")
    assert export_manager.CHECK_KEY in page.session_state  # export checks, cached
    parsed = read_dataset(SourceFile("other.csv", b"a\n1\n"), ImportOptions())
    dataset_manager.import_dataset(Store(page.session_state), parsed, confirm_replace=True)
    check(page.run())
    assert DRAFT_KEY not in page.session_state or page.session_state[DRAFT_KEY]["conditions"] == []
    assert export_manager.CHECK_KEY not in page.session_state
    assert "Nothing has been run yet" in text(section(page), "caption")


def test_a_refused_export_is_explained_and_changes_nothing(
    page: AppTest, monkeypatch, downloads
) -> None:
    from core.exporting import tabular_export

    monkeypatch.setattr(tabular_export, "MAX_XLSX_ROWS", 3)  # 5 rows + header: too many
    click(page, ".filters.run")
    result_id = workspace_manager.get_result(page.session_state, WorkArea.FILTERS).result_id
    assert "XLSX is not available: XLSX holds at most 2 rows plus the header row" in text(
        section(page), "caption"
    )
    assert download_button(page, ".filters.download.xlsx").disabled  # never offered
    assert [n for n in downloads.names() if n.endswith(".xlsx")] == []
    assert workspace_manager.get_result(page.session_state, WorkArea.FILTERS).result_id == result_id
    assert downloads.fetch(file_named(downloads, ".csv"))  # CSV is still available


def test_an_outdated_result_is_exported_under_an_outdated_name(page: AppTest, downloads) -> None:
    # Regression: the warning said the name shows it, but quick export names had no suffix.
    from core.cleaning.duplicates import RemoveDuplicateRows

    click(page, ".filters.run")
    store = Store(page.session_state)
    cleaning_manager.apply_preview(
        store, cleaning_manager.create_preview(store, RemoveDuplicateRows())
    )
    check(page.run())
    assert "its name says so" in text(section(page), "warning")
    assert "Filtered_Cleaned_v1_Outdated.csv" in downloads.names()
    assert (
        downloads.fetch("Filtered_Cleaned_v1_Outdated.csv").decode("utf-8-sig").count("\r\n") == 6
    )
