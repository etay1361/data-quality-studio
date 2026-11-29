"""Saved results management on the Analysis page (AppTest)."""

import re
from collections.abc import Callable, MutableMapping

import pytest
from streamlit.testing.v1 import AppTest

from core.common.aggregation_types import AggFunction, GroupConfig, Measure
from core.common.analysis_types import SourceRef, WorkArea
from core.common.chart_types import ChartConfig, ChartType
from core.common.data_types import ImportOptions
from core.common.filter_types import FilterConfig
from core.ingestion.file_reader import SourceFile, read_dataset
from state import dataset_manager, session_manager, workspace_manager
from views.analysis_artifacts import EXPORT_KEY

PAGE = "views/analysis_page.py"
CSV = "order_id,city,amount\nO1,Paris,10\nO2,Rome,20\nO3,Paris,30\n"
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
    """Orders (a table), Revenue by city (a table computed from Orders), and a chart."""
    store: dict = {}
    session_manager.initialize_session(store)
    dataset_manager.import_dataset(
        store, read_dataset(SourceFile("orders.csv", CSV.encode()), ImportOptions())
    )
    workspace_manager.run_filters(store, SourceRef.cleaned(), FilterConfig())
    orders = workspace_manager.save_table(store, WorkArea.FILTERS, "Orders")
    by_city = GroupConfig(("city",), (Measure(F.SUM, "amount", "Revenue"),))
    workspace_manager.run_group_by(store, SourceRef.saved_table(orders.artifact_id), by_city)
    workspace_manager.save_table(store, WorkArea.GROUP_BY, "Revenue by city")
    chart = ChartConfig(ChartType.BAR, category="city", measure=Measure(F.ROW_COUNT, None, "n"))
    workspace_manager.run_chart(store, SourceRef.cleaned(), chart)
    workspace_manager.save_chart(store, "Orders chart")
    app = make_app()
    for key, value in store.items():
        app.session_state[key] = value
    app.run()
    app.switch_page(PAGE)
    return check(app.run())


def text(node, kind: str) -> str:
    joined = "\n".join(str(element.value) for element in getattr(node, kind))
    return re.sub(r"\\(.)", r"\1", joined)


def widget(app: AppTest, kind: str, suffix: str):
    return next(w for w in getattr(app, kind) if str(w.key).endswith(suffix))


def click(app: AppTest, suffix: str) -> AppTest:
    return check(widget(app, "button", suffix).click().run())


def overview(app: AppTest):
    (table,) = [d for d in app.dataframe if "Name" in d.value.columns]
    return table.value


def choose(app: AppTest, name: str) -> AppTest:
    return check(widget(app, "selectbox", ".artifacts.choice").set_value(_id(app, name)).run())


def _id(app: AppTest, name: str) -> str:
    return next(
        a.artifact_id
        for a in workspace_manager.list_artifact_summaries(app.session_state)
        if a.name == name
    )


def test_overview_memory_search_and_filters(page: AppTest) -> None:
    assert overview(page)["Name"].tolist() == ["Orders", "Revenue by city", "Orders chart"]
    (memory,) = page.get("progress")
    assert "Analysis memory: about" in memory.proto.text and "3 saved" in memory.proto.text
    check(widget(page, "text_input", ".artifacts.search").input("ORDERS").run())
    assert overview(page)["Name"].tolist() == ["Orders", "Orders chart"]  # any case
    check(widget(page, "selectbox", ".artifacts.kind").set_value("Charts").run())
    assert overview(page)["Name"].tolist() == ["Orders chart"]
    assert "1 of 3 saved results shown." in text(page, "caption")


def test_details_show_dependencies_and_users(page: AppTest) -> None:
    choose(page, "Orders")
    assert "Used by (directly or through others): the saved Revenue by city" in text(
        page, "caption"
    )
    choose(page, "Revenue by city")
    assert "Saved table “Orders”" in text(page, "markdown")
    assert "Steps after that input: Group By & Aggregations" in text(page, "markdown")


def test_rename_keeps_identity_and_updates_the_source_list(page: AppTest) -> None:
    orders = _id(page, "Orders")
    choose(page, "Orders")
    check(widget(page, "text_input", f".artifacts.rename.{orders}").input("All orders").run())
    click(page, ".artifacts.rename_button")
    assert "Renamed “Orders” to “All orders”" in text(page, "success")
    assert _id(page, "All orders") == orders
    assert "Saved table: All orders" in widget(page, "selectbox", ".source").options
    choose(page, "Revenue by city")
    assert "Saved table “Orders” (now named “All orders”)" in text(page, "markdown")
    choose(page, "All orders")
    check(widget(page, "text_input", f".artifacts.rename.{orders}").input("revenue BY city").run())
    click(page, ".artifacts.rename_button")
    assert "already exists" in text(page, "error")


def test_deletion_is_confirmed_names_dependents_and_keeps_them(page: AppTest) -> None:
    orders = _id(page, "Orders")
    check(widget(page, "selectbox", ".source").set_value(SourceRef.saved_table(orders)).run())
    choose(page, "Orders")
    click(page, ".artifacts.delete")
    warning = text(page, "warning")
    assert "Delete “Orders”? This cannot be undone." in warning
    assert "the saved Revenue by city" in warning and "keep their snapshots" in warning
    assert "the page's selected source now" in warning
    click(page, ".artifacts.delete_no")
    assert _id(page, "Orders") == orders  # cancelled: nothing changed
    click(page, ".artifacts.delete")
    click(page, ".artifacts.delete_yes")
    assert "Deleted “Orders”." in text(page, "success")
    assert overview(page)["Name"].tolist() == ["Revenue by city", "Orders chart"]
    assert widget(page, "selectbox", ".source").value == SourceRef.cleaned()
    choose(page, "Revenue by city")
    assert 'The saved table "Orders" it used was deleted.' in text(page, "warning")
    assert "Saved table “Orders” (deleted)" in text(page, "markdown")


def test_charts_are_drawn_again_and_tables_export_their_snapshot(page: AppTest) -> None:
    choose(page, "Orders chart")
    assert "Drawn from its saved chart data and settings" in text(page, "caption")
    assert len(page.get("plotly_chart")) >= 1
    choose(page, "Orders")
    click(page, ".artifacts.prepare.csv")
    prepared = page.session_state[EXPORT_KEY]
    assert prepared["result_id"] == _id(page, "Orders")
    lines = prepared["files"]["csv"].data.decode("utf-8-sig").split("\r\n")
    assert lines[:2] == ["order_id,city,amount", "O1,Paris,10"]
