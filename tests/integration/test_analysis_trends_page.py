"""The Trend Analysis work area through the full app (AppTest)."""

import re
from collections.abc import Callable, MutableMapping

import pytest
from streamlit.testing.v1 import AppTest

from core.cleaning.conversion import ConvertType
from core.common.aggregation_types import AggFunction
from core.common.analysis_types import InputChoice, SourceRef, WorkArea
from core.common.data_types import ImportOptions
from core.common.filter_types import FilterCondition, FilterConfig, FilterOperator
from core.common.trend_types import Period
from core.ingestion.file_reader import SourceFile, read_dataset
from state import cleaning_manager, dataset_manager, session_manager, workspace_manager
from views.analysis_trends import DRAFT_KEY

PAGE = "views/analysis_page.py"
CSV = (
    "order_id,city,day,amount\n"
    "O1,Paris,2024-01-05,10\n"
    "O2,Rome,2024-01-20,20\n"
    "O3,Paris,2024-03-02,30\n"
    "O4,Oslo,,5\n"
)
F = AggFunction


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


@pytest.fixture
def page(make_app: Callable[[], AppTest]) -> AppTest:
    store: dict = {}
    session_manager.initialize_session(store)
    dataset_manager.import_dataset(
        store, read_dataset(SourceFile("orders.csv", CSV.encode()), ImportOptions())
    )
    convert = ConvertType(("day",), "datetime")
    cleaning_manager.apply_preview(store, cleaning_manager.create_preview(store, convert))
    app = make_app()
    for key, value in store.items():
        app.session_state[key] = value
    app.run()
    app.switch_page(PAGE)
    return check(app.run())


def section(app: AppTest):
    return next(e for e in app.expander if e.label == WorkArea.TRENDS.label)


def text(node, kind: str) -> str:
    joined = "\n".join(str(element.value) for element in getattr(node, kind))
    return re.sub(r"\\(.)", r"\1", joined)


def widget(app: AppTest, kind: str, suffix: str):
    return next(w for w in getattr(app, kind) if str(w.key).endswith(suffix))


def click(app: AppTest, suffix: str) -> AppTest:
    return check(widget(app, "button", suffix).click().run())


def set_value(app: AppTest, kind: str, suffix: str, value) -> AppTest:
    return check(widget(app, kind, suffix).set_value(value).run())


def measure(app: AppTest, function: AggFunction, column: str | None = None) -> str:
    click(app, ".trends.add")
    prefix = f".trends.m{app.session_state[DRAFT_KEY]['measures'][-1]}"
    set_value(app, "selectbox", f"{prefix}.function", function)
    if column is not None:
        set_value(app, "selectbox", f"{prefix}.column", column)
    return prefix


def result_table(app: AppTest):
    (table,) = list(section(app).dataframe)
    return table.value


def metrics(app: AppTest) -> dict[str, str]:
    return {m.label: m.value for m in section(app).metric}


def download_button(app: AppTest, suffix: str):
    return next(e for e in app.get("download_button") if e.proto.id.endswith(suffix))


def file_named(downloads, extension: str) -> str:
    (name,) = [n for n in downloads.names() if n.endswith(extension)]
    return name


def test_nothing_runs_until_asked_and_periods_are_explicit(page: AppTest) -> None:
    assert "Nothing has been run yet" in text(section(page), "caption")
    assert "ISO weeks (Monday to Sunday)" in text(section(page), "caption")  # disclosed
    assert widget(page, "selectbox", ".trends.date").options == ["day"]  # dates only
    measure(page, F.SUM, "amount")
    assert workspace_manager.get_result(page.session_state, WorkArea.TRENDS) is None
    click(page, ".trends.run")
    assert "Computed 3 periods from 4 rows." in text(section(page), "success")
    assert metrics(page) == {
        "Input rows": "4",
        "Periods": "3",
        "Periods with no data": "1",
        "Rows without a date": "1",
    }
    table = result_table(page)
    assert list(table.columns) == [
        "Period",
        "Period start",
        "Status",
        "Row count",
        "Sum of amount",
    ]
    assert table["Status"].tolist() == ["Partial", "No data", "Partial"]
    assert "Partial periods: 2024-01, 2024-03" in text(section(page), "warning")
    assert "1 row has no date and is in no period." in text(section(page), "info")
    assert "Applied: Monthly by day: Row count; Sum of amount · reads the source" in text(
        section(page), "caption"
    )


def test_changes_and_moving_averages(page: AppTest) -> None:
    check(widget(page, "checkbox", ".trends.changes").check().run())
    set_value(page, "number_input", ".trends.window", 1)
    assert "at least 2 periods" in text(section(page), "error")
    assert widget(page, "button", ".trends.run").disabled
    set_value(page, "number_input", ".trends.window", 2)
    click(page, ".trends.run")
    columns = list(result_table(page).columns)
    assert columns[3:] == [
        "Row count",
        "Row count change",
        "Row count % change",
        "Row count moving average (2)",
    ]
    assert "1 percentage change is missing because the previous period's value was 0." in text(
        section(page), "info"
    )


def test_a_source_without_dates_says_so(page: AppTest) -> None:
    set_value(page, "selectbox", ".source", SourceRef.original())  # day is text there
    # The earlier choice stays and is flagged, never silently replaced.
    assert widget(page, "selectbox", ".trends.date").options == ["day (not a date here)"]
    assert '"day" holds Text values, not dates' in text(section(page), "error")
    assert widget(page, "button", ".trends.run").disabled


def test_applied_filters_are_used_only_when_current(page: AppTest) -> None:
    set_value(page, "radio", ".trends.input", InputChoice.APPLIED_FILTERS)
    assert "No filters are applied" in text(section(page), "warning")
    assert widget(page, "button", ".trends.run").disabled  # never falls back
    paris = FilterConfig(
        conditions=(FilterCondition("city", FilterOperator.EQUALS, value="Paris"),)
    )
    workspace_manager.run_filters(Store(page.session_state), SourceRef.cleaned(), paris)
    check(page.run())
    click(page, ".trends.run")
    assert metrics(page)["Input rows"] == "2"
    assert "reads the applied filters" in text(section(page), "caption")


def test_draft_changes_do_not_touch_the_result_and_reset_restores(page: AppTest) -> None:
    set_value(page, "selectbox", ".trends.period", Period.QUARTER)
    check(widget(page, "checkbox", ".trends.changes").check().run())
    click(page, ".trends.run")
    result_id = workspace_manager.get_result(page.session_state, WorkArea.TRENDS).result_id
    set_value(page, "selectbox", ".trends.period", Period.WEEK)
    assert "The settings changed since this result was computed. Run the trend" in text(
        section(page), "info"
    )
    assert workspace_manager.get_result(page.session_state, WorkArea.TRENDS).result_id == result_id
    click(page, ".trends.clear")
    assert widget(page, "selectbox", ".trends.period").value == Period.MONTH
    assert widget(page, "button", ".trends.run").disabled  # no measures left
    click(page, ".trends.reset")
    assert widget(page, "selectbox", ".trends.period").value == Period.QUARTER
    assert widget(page, "checkbox", ".trends.changes").value is True
    assert "settings changed" not in text(section(page), "info")


def test_saving_and_exporting_the_trend(page: AppTest, downloads) -> None:
    click(page, ".trends.run")
    result_id = workspace_manager.get_result(page.session_state, WorkArea.TRENDS).result_id
    check(widget(page, "text_input", ".trends.save_name").input("Monthly orders").run())
    click(page, ".trends.save")
    assert "Saved “Monthly orders”" in text(section(page), "success")
    assert "Saved table: Monthly orders" in widget(page, "selectbox", ".source").options
    assert workspace_manager.get_result(page.session_state, WorkArea.TRENDS).result_id == result_id
    lines = downloads.fetch("Trend_of_Cleaned_v2.csv").decode("utf-8-sig").split("\r\n")
    assert lines[:2] == ["Period,Period start,Status,Row count", "2024-01,2024-01-01,Partial,2"]


def test_an_unexpected_failure_keeps_the_previous_result(page, monkeypatch, caplog) -> None:
    click(page, ".trends.run")
    result_id = workspace_manager.get_result(page.session_state, WorkArea.TRENDS).result_id

    def broken(*_args, **_kwargs):
        raise RuntimeError("internal detail: boom")

    monkeypatch.setattr(workspace_manager, "trend", broken)
    set_value(page, "selectbox", ".trends.period", Period.YEAR)
    click(page, ".trends.run")
    errors = text(section(page), "error")
    assert "The trend was not run because of an unexpected error" in errors
    assert "boom" not in errors
    assert workspace_manager.get_result(page.session_state, WorkArea.TRENDS).result_id == result_id
    assert "Trend Analysis run failed" in caplog.text


# --- The Date column selector (UX-004) -------------------------------------------------


def open_page(make_app, csv: str, converted: tuple[str, ...] = ()) -> AppTest:
    """The Analysis page on a dataset whose ``converted`` columns are Date/time in Cleaned."""
    store: dict = {}
    session_manager.initialize_session(store)
    dataset_manager.import_dataset(
        store, read_dataset(SourceFile("orders.csv", csv.encode()), ImportOptions())
    )
    if converted:
        convert = ConvertType(converted, "datetime")
        cleaning_manager.apply_preview(store, cleaning_manager.create_preview(store, convert))
    app = make_app()
    for key, value in store.items():
        app.session_state[key] = value
    app.run()
    app.switch_page(PAGE)
    return check(app.run())


TWO_DATES = (
    "order_id,ordered,shipped,amount\nO1,2024-01-05,2024-01-07,10\nO2,2024-02-20,2024-03-01,20\n"
)


def test_without_date_columns_the_selector_is_shown_disabled_and_explains(make_app) -> None:
    page = open_page(make_app, "order_id,day,amount\nO1,2024-01-05,10\n")  # day is text
    selector = widget(page, "selectbox", ".trends.date")
    assert selector.label == "Date column"
    assert selector.disabled and selector.options == [] and selector.value is None
    notes = text(section(page), "caption")
    assert "no recognized Date/time column" in notes
    assert "Cleaning page (Convert type)" in notes and "Calculated Columns" in notes
    errors = text(section(page), "error")
    assert "No Date/time column to choose" in errors
    assert "Choose the date column" not in errors  # never asks for the impossible
    assert widget(page, "button", ".trends.run").disabled


def test_a_single_date_column_is_chosen_automatically(page: AppTest) -> None:
    selector = widget(page, "selectbox", ".trends.date")
    assert (selector.options, selector.value, selector.disabled) == (["day"], "day", False)
    assert not widget(page, "button", ".trends.run").disabled
    assert "Date column" not in text(section(page), "error")


def test_several_date_columns_wait_for_an_explicit_choice(make_app) -> None:
    page = open_page(make_app, TWO_DATES, ("ordered", "shipped"))
    selector = widget(page, "selectbox", ".trends.date")
    assert selector.options == ["ordered", "shipped"] and selector.value is None
    assert "Choose the date column." in text(section(page), "error")
    assert widget(page, "button", ".trends.run").disabled
    set_value(page, "selectbox", ".trends.date", "shipped")
    assert not widget(page, "button", ".trends.run").disabled
    check(widget(page, "checkbox", ".trends.changes").check().run())  # another edit
    assert widget(page, "selectbox", ".trends.date").value == "shipped"  # kept
    click(page, ".trends.run")
    assert "Monthly by shipped" in text(section(page), "caption")


def test_switching_sources_revalidates_and_keeps_a_valid_choice(make_app) -> None:
    page = open_page(make_app, TWO_DATES, ("ordered", "shipped"))
    set_value(page, "selectbox", ".trends.date", "shipped")
    set_value(page, "selectbox", ".source", SourceRef.original())  # both are text there
    selector = widget(page, "selectbox", ".trends.date")
    assert selector.options == ["shipped (not a date here)"] and selector.disabled
    assert '"shipped" holds Text values, not dates' in text(section(page), "error")
    assert widget(page, "button", ".trends.run").disabled
    set_value(page, "selectbox", ".source", SourceRef.cleaned())  # valid again
    selector = widget(page, "selectbox", ".trends.date")
    assert (selector.options, selector.value) == (["ordered", "shipped"], "shipped")
    assert not widget(page, "button", ".trends.run").disabled


def test_a_stale_choice_is_flagged_beside_the_valid_columns(make_app) -> None:
    page = open_page(make_app, TWO_DATES, ("ordered", "shipped"))
    set_value(page, "selectbox", ".trends.date", "shipped")
    store = Store(page.session_state)  # a later cleaning step makes shipped text again
    back = ConvertType(("shipped",), "text")
    cleaning_manager.apply_preview(store, cleaning_manager.create_preview(store, back))
    check(page.run())
    selector = widget(page, "selectbox", ".trends.date")
    assert selector.options == ["ordered", "shipped (not a date here)"]
    assert selector.value == "shipped" and not selector.disabled  # never replaced silently
    assert "is not a Date/time column of this input" in text(section(page), "caption")
    assert widget(page, "button", ".trends.run").disabled
    set_value(page, "selectbox", ".trends.date", "ordered")
    assert widget(page, "selectbox", ".trends.date").options == ["ordered"]
    assert not widget(page, "button", ".trends.run").disabled


def test_clearing_the_settings_chooses_the_only_date_again(page: AppTest) -> None:
    click(page, ".trends.clear")
    assert widget(page, "selectbox", ".trends.date").value == "day"
