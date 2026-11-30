"""The Group By & Aggregations work area through the full app (AppTest)."""

import re
from collections.abc import Callable, MutableMapping

import pytest
from streamlit.testing.v1 import AppTest

from core.common.aggregation_types import AggFunction
from core.common.analysis_types import InputChoice, SourceRef, WorkArea
from core.common.data_types import ImportOptions
from core.common.filter_types import FilterCondition, FilterConfig, FilterOperator
from core.ingestion.file_reader import SourceFile, read_dataset
from state import dataset_manager, session_manager, workspace_manager
from views.analysis_group_by import DRAFT_KEY

PAGE = "views/analysis_page.py"
CSV = "order_id,city,amount\nO1,Paris,10\nO2,Rome,20\nO3,Paris,30\nO4,,5\nO5,Rome,\n"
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
    app = make_app()
    for key, value in store.items():
        app.session_state[key] = value
    app.run()
    app.switch_page(PAGE)
    return check(app.run())


def section(app: AppTest):
    return next(e for e in app.expander if e.label == WorkArea.GROUP_BY.label)


def text(node, kind: str) -> str:
    joined = "\n".join(str(element.value) for element in getattr(node, kind))
    return re.sub(r"\\(.)", r"\1", joined)


def widget(app: AppTest, kind: str, suffix: str):
    return next(w for w in getattr(app, kind) if str(w.key).endswith(suffix))


def click(app: AppTest, suffix: str) -> AppTest:
    return check(widget(app, "button", suffix).click().run())


def group_by_city(app: AppTest) -> None:
    check(widget(app, "multiselect", ".group_by.by").set_value(["city"]).run())


def add_measure(app: AppTest, function: AggFunction, column: str | None = None, name: str = ""):
    click(app, ".group_by.add")
    prefix = f".group_by.m{app.session_state[DRAFT_KEY]['measures'][-1]}"
    check(widget(app, "selectbox", f"{prefix}.function").set_value(function).run())
    if column is not None:
        check(widget(app, "selectbox", f"{prefix}.column").set_value(column).run())
    if name:
        check(widget(app, "text_input", f"{prefix}.name").input(name).run())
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


def test_nothing_runs_until_asked_and_the_groups_are_shown(page: AppTest) -> None:
    assert "Nothing has been run yet" in text(section(page), "caption")
    assert widget(page, "button", ".group_by.run").disabled  # no grouping column yet
    assert "sample standard deviation" in text(section(page), "caption")  # disclosed
    group_by_city(page)
    add_measure(page, F.SUM, "amount")
    assert workspace_manager.get_result(page.session_state, WorkArea.GROUP_BY) is None
    click(page, ".group_by.run")
    assert "Grouped 5 rows into 3 groups." in text(section(page), "success")
    assert metrics(page) == {"Input rows": "5", "Groups": "3"}
    table = result_table(page)
    assert list(table.columns) == ["city", "Row count", "Sum of amount"]
    assert table["Row count"].tolist() == [2, 2, 1]  # Paris, Rome, missing city
    assert table["Sum of amount"].tolist()[:2] == [40, 20]
    assert "Computed from Cleaned · v1" in text(section(page), "caption")
    assert "Applied: By city: Row count; Sum of amount · reads the source" in text(
        section(page), "caption"
    )


def test_only_fitting_columns_are_offered(page: AppTest) -> None:
    click(page, ".group_by.add")
    prefix = f".group_by.m{page.session_state[DRAFT_KEY]['measures'][-1]}"
    check(widget(page, "selectbox", f"{prefix}.function").set_value(F.SUM).run())
    assert widget(page, "selectbox", f"{prefix}.column").options == ["amount"]  # no text
    check(widget(page, "selectbox", f"{prefix}.function").set_value(F.DISTINCT_COUNT).run())
    options = widget(page, "selectbox", f"{prefix}.column").options
    assert options == ["order_id", "city", "amount"]


def test_output_names_must_be_unique(page: AppTest) -> None:
    group_by_city(page)
    add_measure(page, F.SUM, "amount")
    add_measure(page, F.SUM, "amount")
    assert "already used by “Sum of amount”" in text(section(page), "error")
    assert widget(page, "button", ".group_by.run").disabled
    add_measure(page, F.MEAN, "amount", name="city")
    assert "already used by “city”" in text(section(page), "error")


def test_applied_filters_are_used_only_when_current_and_of_this_source(page: AppTest) -> None:
    group_by_city(page)
    choice = widget(page, "radio", ".group_by.input")
    check(choice.set_value(InputChoice.APPLIED_FILTERS).run())
    assert "No filters are applied" in text(section(page), "warning")
    assert widget(page, "button", ".group_by.run").disabled  # never falls back
    store = Store(page.session_state)
    rome = FilterConfig(conditions=(FilterCondition("city", FilterOperator.EQUALS, value="Rome"),))
    workspace_manager.run_filters(store, SourceRef.cleaned(), rome)
    check(page.run())
    assert "No filters are applied" not in text(section(page), "warning")
    click(page, ".group_by.run")
    assert metrics(page) == {"Input rows": "2", "Groups": "1"}
    assert "reads the applied filters" in text(section(page), "caption")
    check(widget(page, "radio", ".group_by.input").set_value(InputChoice.SOURCE).run())
    assert "The settings changed since this result was computed. Run Group By" in text(
        section(page), "info"
    )


def test_draft_changes_do_not_touch_the_result_and_reset_restores(page: AppTest) -> None:
    group_by_city(page)
    prefix = add_measure(page, F.SUM, "amount", name="Total")
    click(page, ".group_by.run")
    result_id = workspace_manager.get_result(page.session_state, WorkArea.GROUP_BY).result_id
    check(widget(page, "text_input", f"{prefix}.name").input("Revenue").run())
    assert "settings changed" in text(section(page), "info")
    assert (
        workspace_manager.get_result(page.session_state, WorkArea.GROUP_BY).result_id == result_id
    )
    click(page, ".group_by.clear")
    assert page.session_state[DRAFT_KEY]["measures"] == []
    assert widget(page, "button", ".group_by.run").disabled
    click(page, ".group_by.reset")
    rows = page.session_state[DRAFT_KEY]["measures"]
    assert widget(page, "multiselect", ".group_by.by").value == ["city"]
    assert widget(page, "text_input", f".group_by.m{rows[-1]}.name").value == "Total"
    assert "settings changed" not in text(section(page), "info")


def test_saving_and_exporting_the_result(page: AppTest, downloads) -> None:
    group_by_city(page)
    click(page, ".group_by.run")
    result_id = workspace_manager.get_result(page.session_state, WorkArea.GROUP_BY).result_id
    check(widget(page, "text_input", ".group_by.save_name").input("Orders by city").run())
    click(page, ".group_by.save")
    assert "Saved “Orders by city”" in text(section(page), "success")
    assert "Saved table: Orders by city" in widget(page, "selectbox", ".source").options  # at once
    assert widget(page, "selectbox", ".source").value == SourceRef.cleaned()
    current = workspace_manager.get_result(page.session_state, WorkArea.GROUP_BY)
    assert current.result_id == result_id
    lines = downloads.fetch("Grouped_Cleaned_v1.csv").decode("utf-8-sig").split("\r\n")
    assert lines[:2] == ["city,Row count", "Paris,2"] and len(lines) == 5  # every group


def test_an_unexpected_failure_keeps_the_previous_result(
    page: AppTest, monkeypatch, caplog
) -> None:
    group_by_city(page)
    click(page, ".group_by.run")
    result_id = workspace_manager.get_result(page.session_state, WorkArea.GROUP_BY).result_id

    def broken(*_args, **_kwargs):
        raise RuntimeError("internal detail: boom")

    monkeypatch.setattr(workspace_manager, "group_by", broken)
    add_measure(page, F.MAX, "amount")
    click(page, ".group_by.run")
    errors = text(section(page), "error")
    assert "Group By was not run because of an unexpected error" in errors
    assert "boom" not in errors
    assert (
        workspace_manager.get_result(page.session_state, WorkArea.GROUP_BY).result_id == result_id
    )
    assert "Group By run failed" in caplog.text


def test_one_group_is_said_in_the_singular(page: AppTest) -> None:
    check(widget(page, "multiselect", ".group_by.by").set_value(["order_id", "city"]).run())
    store = Store(page.session_state)
    one = FilterConfig(conditions=(FilterCondition("order_id", FilterOperator.EQUALS, value="O1"),))
    workspace_manager.run_filters(store, SourceRef.cleaned(), one)
    check(page.run())
    check(widget(page, "radio", ".group_by.input").set_value(InputChoice.APPLIED_FILTERS).run())
    click(page, ".group_by.run")
    assert "Grouped 1 row into 1 group." in text(section(page), "success")
