"""The Export Center (6.4): datasets and tables (6.1), charts (6.2), the report (6.3)."""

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


def overview(app: AppTest, section: int):
    """The overview table of a section: 0 Datasets, 1 Saved tables, 2 Saved charts."""
    tables = [d.value for d in app.dataframe if "Name" in d.value.columns]
    shown = [s.value for s in app.subheader]
    empty = {
        1: "No saved tables yet." in text(app, "markdown"),
        2: "No saved charts yet." in text(app, "markdown"),
    }
    assert "Datasets" in shown
    return tables[section - sum(1 for s in range(1, section) if empty[s])]


def choose(app: AppTest, section: str, key: str) -> AppTest:
    kind = "radio" if section == "datasets" else "selectbox"
    return check(widget(app, kind, f".{section}.choice").set_value(key).run())


def buttons(app: AppTest, suffix: str) -> list:
    return [b for b in app.get("download_button") if b.proto.id.endswith(suffix)]


SECTIONS = ["Datasets", "Saved analysis tables", "Saved charts", "Data quality report"]


def test_four_sections_and_their_empty_states(page: AppTest) -> None:
    assert [s.value for s in page.subheader] == SECTIONS
    assert overview(page, 0)["Name"].tolist() == ["Original", "Cleaned"]
    assert "Enriched: not built yet." in text(page, "caption")
    markdown = text(page, "markdown")
    assert "No saved tables yet." in markdown and "No saved charts yet." in markdown
    assert "Quick export" in markdown  # where temporary results are exported
    assert "0 saved tables · 0 saved charts" in text(page, "caption")
    assert len(page.selectbox) == 0  # nothing to choose in the empty sections


def test_only_saved_artifacts_are_listed_never_temporary_results(page: AppTest) -> None:
    store = Store(page.session_state)
    workspace_manager.save_table(store, WorkArea.FILTERS, "Not Oslo")
    workspace_manager.create_enriched(store, SourceRef.cleaned())
    check(page.run())
    assert overview(page, 0)["Name"].tolist() == ["Original", "Cleaned", "Enriched workspace"]
    tables = overview(page, 1)
    assert tables["Name"].tolist() == ["Not Oslo"]  # the temporary filter result: not listed
    assert tables["Rows × columns"].tolist() == ["3 × 3"]
    assert "Enriched: not built yet." not in text(page, "caption")
    assert "1 saved table · 0 saved charts" in text(page, "caption")


def test_downloads_are_built_on_click_complete_and_named(page: AppTest, downloads) -> None:
    choose(page, "datasets", "original")
    assert "CSV stores text only" in text(page, "caption")  # the notes, before the click
    data = downloads.fetch("orders_Original_v1.csv")
    assert data.decode("utf-8-sig").count("\r\n") == 5  # header and all four rows
    assert downloads.fetch("orders_Original_v1.xlsx")[:2] == b"PK"
    assert "orders_Cleaned_v1.csv" not in downloads.names()  # only the chosen item


def test_each_section_offers_its_own_chosen_item(page: AppTest, downloads) -> None:
    store = Store(page.session_state)
    saved = workspace_manager.save_table(store, WorkArea.FILTERS, "Not Oslo")
    check(page.run())
    assert {"orders_Original_v1.csv", "Not_Oslo.csv"} <= set(downloads.names())
    assert downloads.fetch("Not_Oslo.csv").decode("utf-8-sig").count("\r\n") == 4
    assert widget(page, "selectbox", ".tables.choice").value == f"artifact:{saved.artifact_id}"


def test_outdated_items_are_warned_and_named(page: AppTest, downloads) -> None:
    store = Store(page.session_state)
    workspace_manager.save_table(store, WorkArea.FILTERS, "Not Oslo")
    cleaning_manager.apply_preview(
        store, cleaning_manager.create_preview(store, RemoveDuplicateRows())
    )
    check(page.run())
    assert overview(page, 1)["Freshness"].tolist() == ["Outdated"]
    assert "This item is Outdated." in text(page, "warning")
    assert "Cleaned changed from v1 to v2." in text(page, "warning")
    assert "Not_Oslo_Outdated.csv" in downloads.names()
    assert downloads.fetch("Not_Oslo_Outdated.csv").decode("utf-8-sig").count("\r\n") == 4


def test_a_refused_xlsx_is_explained_and_not_offered(page, downloads, monkeypatch) -> None:
    monkeypatch.setattr(tabular_export, "MAX_XLSX_CELLS", 5)
    choose(page, "datasets", "cleaned")
    assert "XLSX is not available: XLSX export is limited to 5 cells" in text(page, "caption")
    (xlsx,) = buttons(page, ".datasets.item.download.xlsx")
    assert xlsx.disabled and "orders_Cleaned_v1.xlsx" not in downloads.names()
    assert downloads.fetch("orders_Cleaned_v1.csv")  # CSV is still offered


def test_many_saved_tables_with_long_names_can_be_searched(page: AppTest) -> None:
    store = Store(page.session_state)
    long = "Quarterly revenue by region and product category " * 3
    for number in range(7):
        workspace_manager.save_table(store, WorkArea.FILTERS, f"{long.strip()} {number}"[-100:])
    workspace_manager.save_table(store, WorkArea.FILTERS, "Paid orders")
    check(page.run())
    assert len(overview(page, 1)) == 8
    assert len(overview(page, 1)["Name"].iloc[0]) > 90  # whole names, not cut
    check(widget(page, "text_input", ".tables.search").set_value("PAID").run())
    assert overview(page, 1)["Name"].tolist() == ["Paid orders"]
    assert "1 of 8 saved tables shown." in text(page, "caption")
    assert len(widget(page, "selectbox", ".tables.choice").options) == 1
    check(widget(page, "text_input", ".tables.search").set_value("nothing like it").run())
    assert "No saved tables match the search and filter." in text(page, "caption")
    assert not [w for w in page.selectbox if str(w.key).endswith(".tables.choice")]


def test_a_deleted_artifact_leaves_the_section(page: AppTest, downloads) -> None:
    store = Store(page.session_state)
    first = workspace_manager.save_table(store, WorkArea.FILTERS, "Not Oslo")
    second = workspace_manager.save_table(store, WorkArea.FILTERS, "Second")
    check(page.run())
    choose(page, "tables", f"artifact:{second.artifact_id}")
    workspace_manager.delete_artifact(store, second.artifact_id)
    check(page.run())
    assert overview(page, 1)["Name"].tolist() == ["Not Oslo"]
    assert widget(page, "selectbox", ".tables.choice").value == f"artifact:{first.artifact_id}"
    workspace_manager.delete_artifact(store, first.artifact_id)
    check(page.run())
    assert "No saved tables yet." in text(page, "markdown")


def test_a_replaced_dataset_starts_a_new_export_center(page: AppTest, downloads) -> None:
    store = Store(page.session_state)
    workspace_manager.save_table(store, WorkArea.FILTERS, "Not Oslo")
    check(page.run())
    choose(page, "datasets", "cleaned")
    dataset_manager.import_dataset(
        store,
        read_dataset(SourceFile("customers.csv", b"id,name\n1,Ann\n"), ImportOptions()),
        confirm_replace=True,
    )
    check(page.run())
    assert overview(page, 0)["Rows × columns"].tolist() == ["1 × 2", "1 × 2"]
    assert widget(page, "radio", ".datasets.choice").value == "original"  # a new choice
    assert "No saved tables yet." in text(page, "markdown")
    assert "customers_Original_v1.csv" in downloads.names()
    assert "customers_quality_report_v1.pdf" in downloads.names()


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
    choose(page, "charts", f"artifact:{chart.artifact_id}")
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
    choose(page, "charts", f"artifact:{chart.artifact_id}")
    assert "Orders_by_city_Outdated.png" in downloads.names()
    reason = "No Chrome or Chromium browser was found on the server."
    monkeypatch.setattr(chart_export, "png_status", lambda: chart_export.PngStatus(False, reason))
    check(page.run())
    (png,) = buttons(page, ".charts.item.download.png")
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
    (button,) = buttons(page, ".report.download")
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


def test_the_report_says_what_each_section_will_contain(page: AppTest) -> None:
    (contents,) = [d.value for d in page.dataframe if "Section" in d.value.columns]
    assert contents["Section"].tolist()[3] == "4. Custom Validation Results"
    assert contents["Included"].tolist() == ["Yes"] * 7
    rows = dict(zip(contents["Section"], contents["What it will contain"], strict=True))
    assert rows["3. Automatic Quality Findings"].startswith("No quality checks have been run")
    assert rows["4. Custom Validation Results"].startswith("No custom rules are defined")
    assert rows["2. Dataset Profile"].startswith("Cleaned v1: 4 rows × 3 columns")
    chosen = [ReportSection.EXECUTIVE_SUMMARY, ReportSection.NOTES]
    check(widget(page, "multiselect", ".report.sections").set_value(chosen).run())
    (contents,) = [d.value for d in page.dataframe if "Section" in d.value.columns]
    assert contents["Included"].tolist() == ["Yes", "No", "No", "No", "No", "No", "Yes"]
