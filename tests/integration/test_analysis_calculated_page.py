"""The Calculated Columns work area through the full app (AppTest)."""

import re
from collections.abc import Callable, MutableMapping

import pytest
from streamlit.testing.v1 import AppTest

from core.cleaning.duplicates import RemoveDuplicateRows
from core.common.analysis_types import CalculationKind, SourceRef, WorkArea
from core.common.calculation_types import Calculation, Operand, Operation
from core.common.data_types import ImportOptions
from core.ingestion.file_reader import SourceFile, read_dataset
from state import cleaning_manager, dataset_manager, session_manager, workspace_manager
from views.analysis_calculated import EXPORT_KEY, PREVIEW_KEY

PAGE = "views/analysis_page.py"
CSV = "id,city,amount,qty\nA,Paris,10,2\nB,Rome,20,3\nA,Paris,10,2\nC,Oslo,5,0\n"
Op = Operation
TOTAL = Calculation(Op.MULTIPLY, (Operand(column="amount"), Operand(column="qty")))
DOUBLE = Calculation(Op.MULTIPLY, (Operand(column="Total"), Operand(value="2")))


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


def store_of(app: AppTest) -> Store:
    return Store(app.session_state)


def section(app: AppTest):
    return next(e for e in app.expander if e.label == WorkArea.CALCULATED_COLUMNS.label)


def text(node, kind: str) -> str:
    joined = "\n".join(str(element.value) for element in getattr(node, kind))
    return re.sub(r"\\(.)", r"\1", joined)


def widget(app: AppTest, kind: str, suffix: str):
    return next(w for w in getattr(app, kind) if str(w.key).endswith(suffix))


def click(app: AppTest, suffix: str) -> AppTest:
    return check(widget(app, "button", suffix).click().run())


def set_value(app: AppTest, kind: str, suffix: str, value) -> AppTest:
    return check(widget(app, kind, suffix).set_value(value).run())


def create(app: AppTest) -> AppTest:
    return click(app, "calculated.create")


def build_total(app: AppTest, name: str = "Total") -> None:
    set_value(app, "selectbox", ".b.operation", Op.MULTIPLY)
    set_value(app, "selectbox", ".b.p0.column", "amount")
    set_value(app, "selectbox", ".b.p1.column", "qty")
    check(widget(app, "text_input", ".b.name").input(name).run())


def revision(app: AppTest) -> int:
    return workspace_manager.get_enriched_summary(app.session_state).revision


def test_creating_the_workspace_is_explicit_and_keeps_the_selected_source(page) -> None:
    assert "No Enriched workspace yet" in text(section(page), "caption")
    assert workspace_manager.get_enriched_summary(page.session_state) is None
    create(page)
    assert "Created the Enriched workspace on Cleaned · v1" in text(section(page), "success")
    source = widget(page, "selectbox", ".source")
    assert "Enriched workspace (based on Cleaned · v1)" in source.options  # at once
    assert source.value == SourceRef.cleaned()  # not switched
    assert "No calculated columns yet" in text(section(page), "caption")


def test_preview_changes_nothing_and_goes_stale_then_add_computes_every_row(page) -> None:
    create(page)
    build_total(page)
    click(page, ".b.preview")
    frame = section(page).dataframe[0].value
    assert list(frame.columns) == ["amount", "qty", "Total"]
    assert frame["Total"].tolist() == [20, 60, 20, 0]
    assert "Nothing has been added yet" in text(section(page), "caption")
    assert revision(page) == 1  # the preview changed nothing
    check(widget(page, "text_input", ".b.name").input("Revenue").run())
    assert "Preview again" in text(section(page), "caption")  # stale preview hidden
    assert not section(page).dataframe or len(section(page).dataframe) == 1  # data only
    click(page, ".b.apply")
    assert "Added “Revenue”." in text(section(page), "success")
    assert revision(page) == 2
    assert widget(page, "text_input", ".b.name").value == ""  # the builder is cleared
    assert PREVIEW_KEY not in page.session_state


def test_only_fitting_columns_are_offered(page) -> None:
    create(page)
    set_value(page, "selectbox", ".b.operation", Op.DIVIDE)
    assert widget(page, "selectbox", ".b.p0.column").options == ["amount", "qty"]
    set_value(page, "radio", ".b.category", CalculationKind.TEXT)
    set_value(page, "selectbox", ".b.operation", Op.UPPER)
    assert widget(page, "selectbox", ".b.p0.column").options == ["id", "city"]


def test_name_collisions_are_shown_and_adding_is_disabled(page) -> None:
    create(page)
    build_total(page, name="CITY")
    assert "already used by the column “city”" in text(section(page), "error")
    assert widget(page, "button", ".b.apply").disabled


def test_an_outdated_workspace_must_be_regenerated_first(page) -> None:
    create(page)
    store = store_of(page)
    workspace_manager.add_calculated_column(store, "Total", TOTAL)
    cleaning_manager.apply_preview(
        store, cleaning_manager.create_preview(store, RemoveDuplicateRows())
    )
    check(page.run())
    assert "Outdated" in text(section(page), "warning")
    assert widget(page, "button", ".b.apply").disabled
    assert widget(page, "button", ".edit.0").disabled
    click(page, "calculated.regenerate")
    assert "Regenerated the Enriched workspace (revision 3)." in text(section(page), "success")
    assert widget(page, "button", "calculated.regenerate").disabled  # current again


def test_removal_names_dependents_and_downstream_results(page) -> None:
    create(page)
    store = store_of(page)
    workspace_manager.add_calculated_column(store, "Total", TOTAL)
    workspace_manager.add_calculated_column(store, "Double", DOUBLE)
    check(page.run())
    click(page, ".remove.0")
    warning = text(section(page), "warning")
    assert "It is used by “Double”" in warning
    assert revision(page) == 3  # nothing removed yet
    click(page, ".remove_yes")
    assert "Removed “Total”, “Double”." in text(section(page), "success")
    assert workspace_manager.get_enriched_summary(page.session_state).columns == ()


def test_editing_loads_the_definition_and_renames_references(page) -> None:
    create(page)
    store = store_of(page)
    workspace_manager.add_calculated_column(store, "Total", TOTAL)
    workspace_manager.add_calculated_column(store, "Double", DOUBLE)
    check(page.run())
    click(page, ".edit.0")
    assert widget(page, "selectbox", ".b.operation").value == Op.MULTIPLY
    assert widget(page, "selectbox", ".b.p1.column").value == "qty"
    assert widget(page, "text_input", ".b.name").value == "Total"
    check(widget(page, "text_input", ".b.name").input("Gross").run())
    click(page, ".b.apply")
    assert "Saved the changes to “Gross”." in text(section(page), "success")
    columns = workspace_manager.get_enriched_summary(page.session_state).columns
    assert [c.name for c in columns] == ["Gross", "Double"]
    assert columns[1].depends_on == ("Gross",)


def test_discarding_is_confirmed_and_names_what_becomes_outdated(page) -> None:
    create(page)
    store = store_of(page)
    workspace_manager.add_calculated_column(store, "Total", TOTAL)
    workspace_manager.save_enriched_table(store, "With totals")
    check(page.run())
    click(page, "calculated.discard")
    assert "the saved table “With totals”" in text(section(page), "warning")
    click(page, ".discard_yes")
    assert "Discarded the Enriched workspace." in text(section(page), "success")
    assert workspace_manager.get_enriched_summary(page.session_state) is None
    assert widget(page, "selectbox", ".source").value == SourceRef.cleaned()


def test_an_unexpected_failure_is_logged_and_changes_nothing(page, monkeypatch, caplog) -> None:
    create(page)
    build_total(page)

    def broken(*_args, **_kwargs):
        raise RuntimeError("internal detail: boom")

    monkeypatch.setattr(workspace_manager, "add_calculated_column", broken)
    click(page, ".b.apply")
    errors = text(section(page), "error")
    assert "The column was not saved. Nothing was changed" in errors and "boom" not in errors
    assert "Calculated Columns: The column was not saved." in caplog.text
    assert revision(page) == 1


def test_saving_and_exporting_the_enriched_data(page) -> None:
    create(page)
    workspace_manager.add_calculated_column(store_of(page), "Total", TOTAL)
    check(page.run())
    check(widget(page, "text_input", "calculated.save_name").input("Orders enriched").run())
    click(page, "calculated.save")
    assert "Saved “Orders enriched”" in text(section(page), "success")
    assert "Saved table: Orders enriched" in widget(page, "selectbox", ".source").options
    click(page, "calculated.prepare.csv")
    prepared = page.session_state[EXPORT_KEY]
    summary = workspace_manager.get_enriched_summary(page.session_state)
    assert prepared["result_id"] == f"{summary.workspace_id}:{summary.revision}"
    lines = prepared["files"]["csv"].data.decode("utf-8-sig").split("\r\n")
    assert lines[:2] == ["id,city,amount,qty,Total", "A,Paris,10,2,20"]
