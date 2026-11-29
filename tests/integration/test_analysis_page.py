"""The Analysis page through the full app (AppTest): sources, work areas, saved results."""

import dataclasses
import re
from collections.abc import Callable, MutableMapping

import pytest
from streamlit.testing.v1 import AppTest

from core.cleaning.duplicates import RemoveDuplicateRows
from core.cleaning.pipeline import fingerprint
from core.common.aggregation_types import AggFunction, Measure
from core.common.analysis_types import SourceRef, WorkArea
from core.common.chart_types import ChartConfig, ChartSource, ChartType, SourceChoice
from core.common.data_types import ImportOptions
from core.common.filter_types import FilterCondition, FilterConfig, FilterOperator
from core.ingestion.file_reader import SourceFile, read_dataset
from state import cleaning_manager, dataset_manager, session_manager, workspace_manager

PAGE = "views/analysis_page.py"
CSV = "order_id,city,amount\nO1,Paris,10\nO2,Rome,20\nO3,paris,30\nO1,Paris,10\n"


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
    parsed = read_dataset(SourceFile("orders.csv", CSV.encode()), ImportOptions())
    dataset_manager.import_dataset(store, parsed)
    app = make_app()
    for key, value in store.items():
        app.session_state[key] = value
    app.run()
    app.switch_page(PAGE)
    return check(app.run())


def text(node, kind: str) -> str:
    joined = "\n".join(str(element.value) for element in getattr(node, kind))
    return re.sub(r"\\(.)", r"\1", joined)  # Markdown escapes removed


def source_box(app: AppTest):
    return next(box for box in app.selectbox if str(box.key).endswith(".source"))


def area(app: AppTest, work_area: WorkArea):
    return next(e for e in app.expander if e.label == work_area.label)


def run(app: AppTest, work_area: WorkArea, ref: SourceRef, rows: int = 2):
    store = Store(app.session_state)
    table = workspace_manager.resolve_source(store, ref)
    return workspace_manager.set_result(
        store, work_area, table, config={"rows": rows}, data=table.data.head(rows), label="Top rows"
    )


def apply(app: AppTest, operation) -> None:
    store = Store(app.session_state)
    cleaning_manager.apply_preview(store, cleaning_manager.create_preview(store, operation))


def test_the_page_needs_a_dataset(make_app: Callable[[], AppTest]) -> None:
    app = make_app()
    app.run()
    app.switch_page(PAGE)
    check(app.run())
    assert "Analysis works on an imported dataset" in text(app, "markdown")
    assert not app.expander and not app.selectbox


def test_cleaned_is_the_default_source_with_its_context(page: AppTest) -> None:
    assert [title.value for title in page.title] == ["Analysis"]
    box = source_box(page)
    assert box.value == SourceRef.cleaned()
    assert box.options == ["Cleaned · v1", "Original · v1"]
    assert "Showing **Cleaned · v1** · 4 rows × 3 columns" in text(page, "caption")
    assert "Current" in text(page, "markdown")
    page_text = text(page.main, "markdown") + text(page.main, "caption")
    assert "phase" not in page_text.lower()  # no internal wording on the page itself


def test_the_five_work_areas_and_saved_results(page: AppTest) -> None:
    labels = [expander.label for expander in page.expander]
    assert labels == [area.label for area in WorkArea]
    for work_area in WorkArea:
        section = area(page, work_area)
        assert work_area.description in text(section, "caption")
        empty_state = {
            WorkArea.CALCULATED_COLUMNS: "No Enriched workspace yet",
            WorkArea.VISUALIZATIONS: "Nothing has been generated yet",
        }.get(work_area, "Nothing has been run yet")
        assert empty_state in text(section, "caption")  # nothing computed, nothing fake
    assert "Saved results" in [s.value for s in page.subheader]
    assert "No saved results yet" in text(page, "info")


def test_switching_source_and_new_cleaned_versions(page: AppTest) -> None:
    original = fingerprint(dataset_manager.get_original(page.session_state))
    check(source_box(page).set_value(SourceRef.original()).run())
    assert "Showing **Original · v1**" in text(page, "caption")
    apply(page, RemoveDuplicateRows())
    check(source_box(page).set_value(SourceRef.cleaned()).run())
    assert "Showing **Cleaned · v2** · 3 rows × 3 columns" in text(page, "caption")
    assert fingerprint(dataset_manager.get_original(page.session_state)) == original


def chart(app: AppTest, source: ChartSource | None = None):
    config = ChartConfig(
        ChartType.BAR,
        source or ChartSource(),
        category="city",
        measure=Measure(AggFunction.ROW_COUNT, None, "n"),
    )
    return workspace_manager.run_chart(Store(app.session_state), SourceRef.cleaned(), config)


def test_a_result_shows_its_input_and_status(page: AppTest) -> None:
    chart(page)
    check(page.run())
    section = area(page, WorkArea.VISUALIZATIONS)
    assert "Computed from Cleaned · v1" in text(section, "caption")
    assert "Nothing has been generated yet" not in text(section, "caption")
    assert len(section.get("plotly_chart")) == 1
    check(source_box(page).set_value(SourceRef.original()).run())
    info = text(area(page, WorkArea.VISUALIZATIONS), "info")
    assert "not from the source selected now" in info  # another input: said so
    apply(page, RemoveDuplicateRows())
    check(page.run())
    warning = text(area(page, WorkArea.VISUALIZATIONS), "warning")
    assert "This result is Outdated." in warning
    assert "Cleaned changed from v1 to v2." in warning
    assert "not recalculated" in warning


def test_saved_results_are_listed_with_their_freshness(page: AppTest) -> None:
    run(page, WorkArea.FILTERS, SourceRef.cleaned())
    store = Store(page.session_state)
    workspace_manager.save_table(store, WorkArea.FILTERS, "Paid orders")
    check(page.run())
    (table,) = [d for d in page.dataframe if "Name" in d.value.columns]
    row = table.value.iloc[0]
    assert (row["Name"], row["Type"], row["Freshness"]) == ("Paid orders", "Table", "Current")
    assert row["Work area"] == "Filters & Sorting"
    assert row["Computed from"] == "Cleaned · v1"
    assert "Saved table: Paid orders" in source_box(page).options
    apply(page, RemoveDuplicateRows())
    check(page.run())
    (table,) = [d for d in page.dataframe if "Name" in d.value.columns]
    assert table.value.iloc[0]["Freshness"] == "Outdated"
    assert table.value.iloc[0]["Computed from"] == "Cleaned · v1"  # as recorded, not v2
    assert "1 saved result is Outdated" in text(page, "caption")


def test_a_selected_saved_table_that_disappears_falls_back_to_cleaned(page: AppTest) -> None:
    run(page, WorkArea.FILTERS, SourceRef.cleaned())
    store = Store(page.session_state)
    saved = workspace_manager.save_table(store, WorkArea.FILTERS, "Gone soon")
    check(page.run())
    check(source_box(page).set_value(SourceRef.saved_table(saved.artifact_id)).run())
    assert "Showing **Saved table: Gone soon**" in text(page, "caption")
    workspace = store[workspace_manager.WORKSPACE_KEY]
    store[workspace_manager.WORKSPACE_KEY] = dataclasses.replace(workspace, artifacts=())
    check(page.run())
    assert source_box(page).value == SourceRef.cleaned()
    assert "Showing **Cleaned · v1**" in text(page, "caption")


def test_a_result_on_the_selected_sources_filters_is_not_flagged(page: AppTest) -> None:
    store = Store(page.session_state)
    city = FilterConfig(conditions=(FilterCondition("city", FilterOperator.IS_NOT_MISSING),))
    workspace_manager.run_filters(store, SourceRef.cleaned(), city)
    chart(page, ChartSource(SourceChoice.APPLIED_FILTERS))
    check(page.run())
    section = area(page, WorkArea.VISUALIZATIONS)
    assert "Computed from Filters & Sorting result" in text(section, "caption")
    assert "not from the source selected now" not in text(section, "info")
    assert "Current" in text(section, "markdown")
    check(source_box(page).set_value(SourceRef.original()).run())
    assert "not from the source selected now" in text(area(page, WorkArea.VISUALIZATIONS), "info")
