"""The Export page: tables (6.1), chart images (6.2), and the PDF report (6.3), AppTest."""

import re
from collections.abc import Callable, MutableMapping

import pytest
from streamlit.testing.v1 import AppTest

from core.cleaning.duplicates import RemoveDuplicateRows
from core.common.analysis_types import SourceRef, WorkArea
from core.common.data_types import ImportOptions
from core.common.filter_types import FilterCondition, FilterConfig, FilterOperator
from core.common.report_types import ReportSection
from core.exporting import chart_export, tabular_export
from core.ingestion.file_reader import SourceFile, read_dataset
from state import cleaning_manager, dataset_manager, session_manager, workspace_manager

PAGE = "views/export_page.py"
CSV = "order_id,city,amount\nO1,Paris,10\nO2,Rome,20\nO2,Rome,20\nO3,Oslo,5\n"
NOT_OSLO = FilterConfig(
    conditions=(FilterCondition("city", FilterOperator.NOT_EQUALS, value="Oslo"),)
)


class Store(MutableMapping):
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
    workspace_manager.run_filters(store, SourceRef.cleaned(), NOT_OSLO)  # temporary only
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


def overview(app: AppTest):
    (table,) = [d for d in app.dataframe if "Name" in d.value.columns]
    return table.value


def choose(app: AppTest, key: str) -> AppTest:
    return check(widget(app, "selectbox", ".choice").set_value(key).run())


def test_only_datasets_and_saved_artifacts_are_listed(page: AppTest) -> None:
    assert overview(page)["Name"].tolist() == ["Original", "Cleaned"]  # the filters: not yet
    workspace_manager.save_table(Store(page.session_state), WorkArea.FILTERS, "Not Oslo")
    check(page.run())
    assert overview(page)["Name"].tolist() == ["Original", "Cleaned", "Not Oslo"]
    check(widget(page, "selectbox", ".kind").set_value("Saved table").run())
    assert overview(page)["Name"].tolist() == ["Not Oslo"]
    assert "1 of 3 exportable items shown." in text(page, "caption")


def test_downloads_are_built_on_click_complete_and_named(page: AppTest, downloads) -> None:
    choose(page, "original")
    assert "CSV stores text only" in text(page, "caption")  # the notes, before the click
    data = downloads.fetch("orders_Original_v1.csv")
    assert data.decode("utf-8-sig").count("\r\n") == 5  # header and all four rows
    assert downloads.fetch("orders_Original_v1.xlsx")[:2] == b"PK"


def test_outdated_items_are_warned_and_named(page: AppTest, downloads) -> None:
    store = Store(page.session_state)
    saved = workspace_manager.save_table(store, WorkArea.FILTERS, "Not Oslo")
    cleaning_manager.apply_preview(
        store, cleaning_manager.create_preview(store, RemoveDuplicateRows())
    )
    check(page.run())
    choose(page, f"artifact:{saved.artifact_id}")
    assert "This item is Outdated." in text(page, "warning")
    assert "Cleaned changed from v1 to v2." in text(page, "warning")
    assert "Not_Oslo_Outdated.csv" in downloads.names()
    assert downloads.fetch("Not_Oslo_Outdated.csv").decode("utf-8-sig").count("\r\n") == 4


def test_a_refused_xlsx_is_explained_and_not_offered(page, downloads, monkeypatch) -> None:
    monkeypatch.setattr(tabular_export, "MAX_XLSX_CELLS", 5)
    choose(page, "cleaned")
    assert "XLSX is not available: XLSX export is limited to 5 cells" in text(page, "caption")
    (xlsx,) = [b for b in page.get("download_button") if b.proto.id.endswith(".item.download.xlsx")]
    assert xlsx.disabled and "orders_Cleaned_v1.xlsx" not in downloads.names()
    assert downloads.fetch("orders_Cleaned_v1.csv")  # CSV is still offered


# --- Chart images (Milestone 6.2) ----------------------------------------------------


def saved_chart(page: AppTest):
    from core.common.aggregation_types import AggFunction, Measure
    from core.common.chart_types import ChartConfig, ChartType

    store = Store(page.session_state)
    bar = ChartConfig(
        ChartType.BAR, category="city", measure=Measure(AggFunction.ROW_COUNT, None, "n")
    )
    workspace_manager.run_chart(store, SourceRef.cleaned(), bar)
    chart = workspace_manager.save_chart(store, "Orders by city")
    check(page.run())
    return chart


@pytest.mark.skipif(
    not chart_export.png_status().available,
    reason="Kaleido or a Chrome/Chromium browser is not available here",
)
def test_saved_charts_download_a_png_drawn_on_the_server(page: AppTest, downloads) -> None:
    chart = saved_chart(page)
    choose(page, f"artifact:{chart.artifact_id}")
    assert "Drawn on the server from the saved chart data" in text(page, "caption")
    image = downloads.fetch("Orders_by_city.png")
    assert image.startswith(b"\x89PNG")
    assert downloads.fetch("Orders_by_city_chart_data.csv")  # the data still downloads


def test_outdated_and_unavailable_images(page: AppTest, downloads, monkeypatch) -> None:
    chart = saved_chart(page)
    store = Store(page.session_state)
    cleaning_manager.apply_preview(
        store, cleaning_manager.create_preview(store, RemoveDuplicateRows())
    )
    monkeypatch.setattr(chart_export, "png_status", lambda: chart_export.PngStatus(True))
    check(page.run())
    choose(page, f"artifact:{chart.artifact_id}")
    assert "Orders_by_city_Outdated.png" in downloads.names()
    reason = "No Chrome or Chromium browser was found on the server."
    monkeypatch.setattr(chart_export, "png_status", lambda: chart_export.PngStatus(False, reason))
    check(page.run())
    (png,) = [b for b in page.get("download_button") if b.proto.id.endswith(".download.png")]
    assert png.disabled and f"PNG is not available: {reason}" in text(page, "caption")


# --- The PDF quality report (Milestone 6.3) ------------------------------------------


def test_the_quality_report_is_built_on_click(page: AppTest, downloads, report) -> None:
    check(page.run())  # registered while ``downloads`` records
    assert "not available in this build" not in text(page, "markdown")
    sections = widget(page, "multiselect", ".report.sections")
    assert len(sections.value) == 7  # all sections by default
    assert "No quality checks have been run on Cleaned: the report says so." in text(
        page, "caption"
    )
    pdf = downloads.fetch("orders_quality_report_v1.pdf")
    assert report.pages(pdf) >= 1


def test_the_report_needs_a_section(page: AppTest, downloads, report) -> None:
    check(widget(page, "multiselect", ".report.sections").set_value([]).run())
    (button,) = [b for b in page.get("download_button") if b.proto.id.endswith(".report.download")]
    assert button.disabled
    assert "The report cannot be made: Choose at least one section." in text(page, "caption")
    check(widget(page, "multiselect", ".report.sections").set_value([ReportSection.NOTES]).run())
    assert report.pages(downloads.fetch("orders_quality_report_v1.pdf")) >= 1


def test_the_report_names_the_version_it_describes(page: AppTest, downloads) -> None:
    store = Store(page.session_state)
    cleaning_manager.apply_preview(
        store, cleaning_manager.create_preview(store, RemoveDuplicateRows())
    )
    check(page.run())
    assert "orders_quality_report_v2.pdf" in downloads.names()
