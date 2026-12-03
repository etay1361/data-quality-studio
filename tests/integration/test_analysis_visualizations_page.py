"""The Visualizations work area through the full app (AppTest)."""

import re
from collections.abc import Callable, MutableMapping

import pytest
from streamlit.testing.v1 import AppTest

from core.cleaning.duplicates import RemoveDuplicateRows
from core.common.aggregation_types import AggFunction, GroupConfig, Measure
from core.common.analysis_types import SourceRef, WorkArea
from core.common.chart_types import ChartSource, ChartType, PlotMode, SourceChoice
from core.common.data_types import ImportOptions
from core.ingestion.file_reader import SourceFile, read_dataset
from state import cleaning_manager, dataset_manager, session_manager, workspace_manager

PAGE = "views/analysis_page.py"
ROWS = ["order_id,city,amount"] + [f"O{i},c{i % 30:02d},{i % 7}" for i in range(90)]
CSV = "\n".join([*ROWS, "O1,c01,1"]) + "\n"  # a repeated row: removing it changes Cleaned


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
    return next(e for e in app.expander if e.label == WorkArea.VISUALIZATIONS.label)


def text(node, kind: str) -> str:
    joined = "\n".join(str(element.value) for element in getattr(node, kind))
    return re.sub(r"\\(.)", r"\1", joined)


def widget(app: AppTest, kind: str, suffix: str):
    return next(w for w in getattr(app, kind) if str(w.key).endswith(suffix))


def click(app: AppTest, suffix: str) -> AppTest:
    return check(widget(app, "button", suffix).click().run())


def set_value(app: AppTest, kind: str, suffix: str, value) -> AppTest:
    return check(widget(app, kind, suffix).set_value(value).run())


def charts(app: AppTest) -> list:
    return list(section(app).get("plotly_chart"))


def bar_by_city(app: AppTest) -> None:
    set_value(app, "selectbox", ".charts.w.category", "city")
    click(app, ".charts.run")


def result(app: AppTest):
    return workspace_manager.get_result(app.session_state, WorkArea.VISUALIZATIONS)


def test_nothing_is_drawn_until_asked_then_the_chart_and_its_data(page: AppTest) -> None:
    assert "Nothing has been generated yet" in text(section(page), "caption")
    assert charts(page) == []
    set_value(page, "selectbox", ".charts.w.category", "city")
    assert result(page) is None  # editing draws nothing
    click(page, ".charts.run")
    assert "Generated the bar chart." in text(section(page), "success")
    (figure,) = charts(page)
    assert '"toImageButtonOptions"' in figure.proto.config  # the browser's PNG download
    assert "Categories 1–20 of 30" in text(section(page), "caption")
    assert "10 categories not in the window are combined in Other" in text(section(page), "caption")
    assert "Applied: Bar chart · “Row count by city”" in text(section(page), "caption")


def test_only_fitting_columns_are_offered(page: AppTest) -> None:
    set_value(page, "radio", ".charts.w.type", ChartType.HISTOGRAM)
    assert widget(page, "selectbox", ".charts.w.value").options == ["amount"]  # numbers
    set_value(page, "radio", ".charts.w.type", ChartType.DONUT)
    assert widget(page, "selectbox", ".charts.w.function").options == [
        "Row count",
        "Non-null count",
        "Sum",
    ]


def test_the_window_pages_from_the_same_data_only(page: AppTest) -> None:
    bar_by_city(page)
    first = result(page).result_id
    click(page, ".charts.next")
    assert "Categories 21–30 of 30" in text(section(page), "caption")
    assert result(page).result_id != first  # current and unchanged: generated again
    store = Store(page.session_state)
    cleaning_manager.apply_preview(
        store, cleaning_manager.create_preview(store, RemoveDuplicateRows())
    )
    check(page.run())
    paged = result(page).result_id
    click(page, ".charts.previous")
    assert "The window moved in the settings only" in text(section(page), "info")
    assert result(page).result_id == paged  # never quietly recomputed from changed data


def test_leaving_out_the_rest_is_disclosed(page: AppTest) -> None:
    set_value(page, "selectbox", ".charts.w.category", "city")
    check(widget(page, "checkbox", ".charts.w.include_other").uncheck().run())
    click(page, ".charts.run")
    assert "10 categories (30 rows) are not shown" in text(section(page), "warning")


def test_draft_changes_do_not_touch_the_chart_and_reset_restores(page: AppTest) -> None:
    bar_by_city(page)
    chart_id = result(page).result_id
    set_value(page, "radio", ".charts.w.type", ChartType.DONUT)
    assert "The settings changed since this result was computed. Run the chart" in text(
        section(page), "info"
    )
    assert result(page).result_id == chart_id
    click(page, ".charts.reset")
    assert widget(page, "radio", ".charts.w.type").value == ChartType.BAR
    assert "settings changed" not in text(section(page), "info")


def test_saved_charts_are_drawn_from_their_snapshot(page: AppTest) -> None:
    bar_by_city(page)
    check(widget(page, "text_input", ".charts.save_name").input("Orders by city").run())
    click(page, ".charts.save")
    assert "Saved “Orders by city”" in text(section(page), "success")
    assert len(charts(page)) == 2  # the chart and the saved one
    store = Store(page.session_state)
    cleaning_manager.apply_preview(
        store, cleaning_manager.create_preview(store, RemoveDuplicateRows())
    )
    check(page.run())
    assert "This saved chart is Outdated." in text(section(page), "warning")
    assert "never recalculated" in text(section(page), "caption")
    assert len(charts(page)) == 2  # still drawn, as saved


def test_chart_data_export_matches_the_chart(page: AppTest, downloads) -> None:
    bar_by_city(page)
    name = next(n for n in downloads.names() if n.startswith("Chart_data") and n.endswith(".csv"))
    lines = downloads.fetch(name).decode("utf-8-sig").split("\r\n")
    assert lines[0] == "Category,Category kind,Row count"
    assert lines[21].startswith("Other (10 categories),other,")


def test_an_unexpected_failure_keeps_the_previous_chart(page, monkeypatch, caplog) -> None:
    bar_by_city(page)
    chart_id = result(page).result_id

    def broken(*_args, **_kwargs):
        raise RuntimeError("internal detail: boom")

    monkeypatch.setattr(workspace_manager, "chart_data", broken)
    click(page, ".charts.run")
    errors = text(section(page), "error")
    assert "The chart was not generated because of an unexpected error" in errors
    assert "boom" not in errors and "Chart generation failed" in caplog.text
    assert result(page).result_id == chart_id


def test_a_dataset_calculates_a_measure_by_default(page: AppTest) -> None:
    assert widget(page, "radio", ".charts.w.plot").value == PlotMode.MEASURE
    labels = [w.label for w in page.selectbox]
    assert "X axis (categories)" in labels and "Series (optional)" in labels  # in the popover


def test_a_group_by_result_plots_its_existing_values_by_default(page: AppTest) -> None:
    store = Store(page.session_state)
    revenue = GroupConfig(("city",), (Measure(AggFunction.SUM, "amount", "Sum of amount"),))
    workspace_manager.run_group_by(store, SourceRef.cleaned(), revenue)
    check(page.run())
    set_value(page, "selectbox", ".charts.w.source", ChartSource(SourceChoice.GROUP_BY))
    assert widget(page, "radio", ".charts.w.plot").value == PlotMode.VALUES
    set_value(page, "selectbox", ".charts.w.category", "city")
    set_value(page, "selectbox", ".charts.w.y", "Sum of amount")
    click(page, ".charts.run")
    assert "Applied: Bar chart · “Sum of amount by city”" in text(section(page), "caption")
    assert "existing values of Sum of amount, drawn as they are" in text(section(page), "caption")
    assert "never combined into Other" in text(section(page), "warning")  # 10 left out
    assert "Other" not in set(result(page).data["Category"])
    assert widget(page, "radio", ".charts.w.plot").value == PlotMode.VALUES  # kept on rerun
    set_value(page, "radio", ".charts.w.plot", PlotMode.MEASURE)
    check(page.run())
    assert widget(page, "radio", ".charts.w.plot").value == PlotMode.MEASURE  # the user's choice


def test_repeated_categories_are_refused_with_what_to_do(page: AppTest) -> None:
    set_value(page, "radio", ".charts.w.plot", PlotMode.VALUES)
    set_value(page, "selectbox", ".charts.w.category", "city")
    set_value(page, "selectbox", ".charts.w.y", "amount")
    click(page, ".charts.run")
    refused = text(section(page), "error")
    assert "Existing values cannot be plotted as they are" in refused
    assert "Calculate a measure" in refused
    assert result(page) is None
