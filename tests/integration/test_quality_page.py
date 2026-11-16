"""Quality page through the full app (AppTest)."""

import dataclasses
from collections.abc import Callable
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from core.common.data_types import DatasetSource, ImportOptions
from core.common.quality_types import CheckId, ReviewStatus
from core.ingestion.file_reader import SourceFile, read_dataset
from core.quality import runner
from core.quality.automatic_checks import CHECK_FUNCTIONS
from state import dataset_manager, quality_manager, session_manager

PAGE = "views/quality_page.py"
RUN = "quality.run"


def text(app: AppTest, kind: str) -> str:
    return "\n".join(str(element.value) for element in getattr(app, kind))


def check(app: AppTest) -> AppTest:
    assert not app.exception, [exception.value for exception in app.exception]
    return app


def metrics(app: AppTest) -> dict[str, str]:
    return {metric.label: metric.value for metric in app.metric}


def store_for(content: bytes, name: str = "data.csv") -> dict:
    store: dict = {}
    session_manager.initialize_session(store)
    parsed = read_dataset(SourceFile(name, content), ImportOptions())
    dataset_manager.import_dataset(store, parsed)
    return store


@pytest.fixture
def sample_store(project_root: Path) -> dict:
    path = project_root / "sample_data" / "ecommerce_sample.csv"
    return store_for(path.read_bytes(), path.name)


@pytest.fixture
def open_quality(make_app: Callable[[], AppTest], sample_store: dict):
    def factory(store: dict | None = None) -> AppTest:
        app = make_app()
        for key, value in (sample_store if store is None else store).items():
            app.session_state[key] = value
        app.run()
        app.switch_page(PAGE)
        return check(app.run())

    return factory


def run_checks(app: AppTest) -> AppTest:
    return check(app.button(key=RUN).click().run())


def explorer(app: AppTest) -> pd.DataFrame:
    return app.data_editor[0].value


def multiselect(app: AppTest, label: str):
    return next(widget for widget in app.multiselect if widget.label == label)


def select_rows(app: AppTest, rows: list[int]) -> AppTest:
    app.session_state[app.data_editor[0].key] = {
        "edited_rows": {row: {"Select": True} for row in rows},
        "added_rows": [],
        "deleted_rows": [],
    }
    return check(app.run())


def button(app: AppTest, starts: str):
    return next(widget for widget in app.button if widget.label.startswith(starts))


def statuses(app: AppTest, source: DatasetSource = DatasetSource.CLEANED) -> list[str]:
    run = quality_manager.get_run(app.session_state, source)
    return [state.status.value for state in quality_manager.review_states(app.session_state, run)]


# --- Entry, settings, and running ----------------------------------------------------


def test_without_a_dataset_the_page_explains_what_to_do(make_app) -> None:
    app = make_app().run()
    check(app.switch_page(PAGE).run())
    assert "Quality works on an imported dataset" in text(app, "markdown")
    assert not any(widget.key == RUN for widget in app.button)


def test_nothing_runs_on_page_entry_and_all_checks_are_selected(open_quality) -> None:
    app = open_quality()
    assert app.radio(key="quality.source").value is DatasetSource.CLEANED
    assert [(box.label, box.value) for box in app.checkbox] == [
        (check_id.label, True)
        for check_id in (
            CheckId.MISSING_VALUES,
            CheckId.MIXED_TYPES,
            CheckId.OUTLIERS,
            CheckId.DUPLICATE_ROWS,
            CheckId.INCONSISTENT_TEXT,
            CheckId.EMPTY_COLUMNS,
        )
    ]  # two columns, filled left to right
    assert "No results yet" in text(app, "info")
    assert len(app.metric) == 0
    assert quality_manager.get_run(app.session_state, DatasetSource.CLEANED) is None


def test_running_without_any_selected_check_is_not_possible(open_quality) -> None:
    app = open_quality()
    for box in app.checkbox:
        box.uncheck()
    check(app.run())
    assert app.button(key=RUN).disabled
    assert "Select at least one check to run." in text(app, "caption")


def test_running_shows_the_overview_on_the_sample(open_quality) -> None:
    app = run_checks(open_quality())
    assert metrics(app) == {
        "Quality Score": "97.5",
        "Checks Run": "6 of 6",
        "Issues Found": "38",
        "Affected Rows": "327",
    }
    captions = text(app, "caption")
    assert "Results for **Cleaned · v1**" in captions
    run = quality_manager.get_run(app.session_state, DatasetSource.CLEANED)
    named = {column for t in run.findings for column in t.finding.columns}
    assert {"order_date", "customer_segment", "city", "discount_pct"} <= named
    assert (
        f"34 issues · 4 to review · {len(named)} of {run.column_count} columns affected · "
        "Based on 6 of 6 checks."
    ) in captions
    results = app.dataframe[1].value.set_index("Check")
    assert results.loc["Duplicate Rows", "Findings"] == 15
    assert results.loc["Outliers", "Score"] == "96.4"
    assert results.loc["Missing Values", "Outcome"] == "Findings Detected"
    breakdown = app.dataframe[0].value.set_index("Check")
    assert breakdown.loc["Empty Columns", "Relevant"] == 15
    assert (breakdown["Included"] == "Yes").all()


def test_deselected_checks_reduce_coverage(open_quality) -> None:
    app = open_quality()
    next(box for box in app.checkbox if box.label == "Outliers").uncheck()
    run_checks(app)
    assert metrics(app)["Checks Run"] == "5 of 6"
    assert "Based on 5 of 6 checks." in text(app, "caption")
    assert "Outliers" not in set(explorer(app)["Check"])


def test_a_failed_check_is_shown_and_left_out_of_the_score(open_quality, monkeypatch) -> None:
    def broken(data):
        raise RuntimeError("simulated failure")

    monkeypatch.setattr(runner, "CHECK_FUNCTIONS", {**CHECK_FUNCTIONS, CheckId.OUTLIERS: broken})
    app = run_checks(open_quality())
    assert "**Outliers failed.**" in text(app, "error")
    assert "Partial coverage" in text(app, "warning")
    results = app.dataframe[1].value.set_index("Check")
    assert results.loc["Outliers", "Outcome"] == "Failed"
    assert "Based on 5 of 6 checks." in text(app, "caption")


def test_sources_have_separate_results(open_quality) -> None:
    app = run_checks(open_quality())
    check(app.radio(key="quality.source").set_value(DatasetSource.ORIGINAL).run())
    assert "No results yet" in text(app, "info")
    run_checks(app)
    assert "Results for **Original · v1**" in text(app, "caption")
    for source in DatasetSource:
        assert quality_manager.get_run(app.session_state, source) is not None


def test_quality_never_changes_the_data(open_quality, sample_store) -> None:
    before = dataset_manager.get_original(sample_store)
    app = run_checks(open_quality())
    select_rows(app, [0, 1])
    check(button(app, "Apply to 2 selected").click().run())
    check(button(app, "Confirm").click().run())
    for source in DatasetSource:
        pd.testing.assert_frame_equal(
            dataset_manager.get_source(app.session_state, source).data, before
        )


# --- Issue Explorer ------------------------------------------------------------------


def test_findings_are_paginated_25_per_page(open_quality) -> None:
    app = run_checks(open_quality())
    assert len(explorer(app)) == 25
    assert "Showing 1–25 of 38 matching findings (38 in total)." in text(app, "caption")
    check(app.number_input[0].set_value(2).run())
    assert len(explorer(app)) == 13
    assert "Showing 26–38 of 38" in text(app, "caption")


def test_filters_and_search_apply_to_all_findings(open_quality) -> None:
    app = run_checks(open_quality())
    check(multiselect(app, "Check").set_value(["Duplicate Rows"]).run())
    assert len(explorer(app)) == 15
    check(multiselect(app, "Check").set_value([]).run())
    check(multiselect(app, "Severity").set_value(["Review"]).run())
    assert set(explorer(app)["Severity"]) == {"Review"}
    assert len(explorer(app)) == 4
    check(multiselect(app, "Severity").set_value([]).run())
    check(multiselect(app, "Column").set_value(["payment_method"]).run())
    assert set(explorer(app)["Columns"]) == {"payment_method"}
    check(multiselect(app, "Column").set_value([]).run())
    check(app.text_input(key=next(w.key for w in app.text_input)).input("CONSUMER").run())
    assert explorer(app)["Finding"].str.contains("Consumer").all()
    check(app.text_input[0].input("no such finding").run())
    assert "No findings match the filters" in text(app, "caption")


def test_review_status_filter(open_quality) -> None:
    app = run_checks(open_quality())
    select_rows(app, [0])
    check(button(app, "Apply to 1 selected").click().run())
    check(button(app, "Confirm").click().run())
    check(multiselect(app, "Review status").set_value(["Reviewed"]).run())
    assert explorer(app)["Status"].tolist() == ["Reviewed"]


# --- Review actions ------------------------------------------------------------------


def test_bulk_actions_on_selected_findings_need_confirmation(open_quality) -> None:
    app = run_checks(open_quality())
    ids = explorer(app).index[[0, 2]].tolist()
    select_rows(app, [0, 2])
    check(button(app, "Apply to 2 selected").click().run())
    assert "Mark as Reviewed: 2 selected findings?" in text(app, "warning")
    assert set(statuses(app)) == {"Open"}  # nothing changed before confirmation
    check(button(app, "Confirm").click().run())
    assert "2 findings set to Reviewed." in text(app, "success")
    reviewed = explorer(app)
    assert reviewed.loc[ids, "Status"].tolist() == ["Reviewed", "Reviewed"]
    assert statuses(app).count("Reviewed") == 2
    assert metrics(app)["Quality Score"] == "97.5"  # statuses never change the score


def test_cancelling_a_bulk_action_changes_nothing(open_quality) -> None:
    app = run_checks(open_quality())
    select_rows(app, [0])
    check(button(app, "Apply to 1 selected").click().run())
    check(button(app, "Cancel").click().run())
    assert set(statuses(app)) == {"Open"}
    assert "selected findings?" not in text(app, "warning")


def test_bulk_actions_on_all_matching_findings_target_exactly_them(open_quality) -> None:
    app = run_checks(open_quality())
    check(multiselect(app, "Check").set_value(["Duplicate Rows"]).run())
    check(
        app.selectbox(key=next(w.key for w in app.selectbox if w.label == "Review action"))
        .set_value("Ignore")
        .run()
    )
    check(button(app, "Apply to all 15 matching").click().run())
    assert "Ignore: 15 matching findings?" in text(app, "warning")
    check(button(app, "Confirm").click().run())
    run = quality_manager.get_run(app.session_state, DatasetSource.CLEANED)
    ignored = {
        t.finding.kind for t, s in zip(run.findings, statuses(app), strict=True) if s == "Ignored"
    }
    assert statuses(app).count("Ignored") == 15
    assert ignored == {"duplicate_rows"}


def test_inspecting_a_finding_shows_details_rows_and_single_actions(open_quality) -> None:
    app = run_checks(open_quality())
    inspect = next(w for w in app.selectbox if w.label == "Finding on this page")
    run = quality_manager.get_run(app.session_state, DatasetSource.CLEANED)
    position = next(
        i
        for i, t in enumerate(run.findings)
        if t.finding.title == "customer_segment: 25 missing cells"
    )
    check(inspect.set_value(position).run())
    markdown = text(app, "markdown")
    assert "customer\\_segment\\: 25 missing cells" in markdown
    details = next(
        frame.value for frame in app.dataframe if list(frame.value.columns) == ["Detail", "Value"]
    )
    shown = dict(zip(details["Detail"], details["Value"], strict=True))
    assert shown["Affected Rows"] == "25"
    assert shown["Affected Cells"] == "25"
    assert shown["Total Dataset Rows"] == f"{run.row_count:,}"
    assert "Rows" not in shown and "Cells" not in shown
    assert "Suggested handling" in text(app, "markdown")
    assert r"Decide whether to fill\, keep\, or drop them" in text(app, "info")
    rows = next(
        frame.value
        for frame in app.dataframe
        if "Row" in frame.value.columns and "order_id" in frame.value.columns
    )
    assert rows["customer_segment"].isna().all()
    assert len(rows) == 25
    check(button(app, "Ignore").click().run())
    assert statuses(app)[position] == "Ignored"
    assert "1 finding set to Ignored." in text(app, "success")


def test_outdated_results_stay_visible_but_cannot_be_reviewed(open_quality) -> None:
    app = run_checks(open_quality())
    dataset = app.session_state[session_manager.ACTIVE_DATASET_KEY]
    app.session_state[session_manager.ACTIVE_DATASET_KEY] = dataclasses.replace(
        dataset,
        cleaned=dataset.cleaned.iloc[:500],
        versions=dataset_manager.DatasetVersions(original=1, cleaned=2),
    )
    check(app.run())
    assert "**Outdated.**" in text(app, "warning")
    assert metrics(app)["Quality Score"] == "97.5"  # the historical result stays visible
    select_rows(app, [0])
    assert button(app, "Apply to 0 selected").disabled  # outdated results have no selection
    assert button(app, "Apply to all").disabled
    assert button(app, "Select all on this page").disabled
    assert "Review actions are unavailable for outdated results." in text(app, "caption")
    inspect = next(w for w in app.selectbox if w.label == "Finding on this page")
    run = quality_manager.get_run(app.session_state, DatasetSource.CLEANED)
    check(inspect.set_value(0).run())
    assert "Row details are not shown for outdated results" in text(app, "caption")
    assert all(button(app, label).disabled for label in ("Mark as Reviewed", "Ignore"))
    assert run is quality_manager.get_run(app.session_state, DatasetSource.CLEANED)


def test_key_duplicates_are_optional_and_suggested(open_quality) -> None:
    app = open_quality()
    assert len(app.multiselect) == 0  # no key analysis until it is turned on
    check(app.toggle[0].set_value(True).run())
    assert "Suggested: ` order_id `, ` customer_id `" in text(app, "caption")
    assert multiselect(app, "Key columns").value == ["order_id"]
    check(multiselect(app, "Key columns").set_value(["customer_id"]).run())
    run_checks(app)
    run = quality_manager.get_run(app.session_state, DatasetSource.CLEANED)
    repeated = [t for t in run.findings if t.finding.kind == "repeated_key"]
    assert repeated and all(t.finding.severity.value == "Review" for t in repeated)
    assert metrics(app)["Quality Score"] == "97.5"  # repeated keys are not scored


def test_untrusted_names_and_values_are_shown_literally(open_quality) -> None:
    content = (
        "**bold**,[link](x),:red[c]\n"
        + "".join(f"{n},v{n},:material/warning:\n" for n in range(25))
        + ",,\n"
    ).encode()
    app = run_checks(open_quality(store_for(content)))
    run = quality_manager.get_run(app.session_state, DatasetSource.CLEANED)
    position = next(i for i, t in enumerate(run.findings) if t.finding.kind == "missing_cells")
    inspect = next(w for w in app.selectbox if w.label == "Finding on this page")
    check(inspect.set_value(position).run())
    markdown = text(app, "markdown")
    assert "\\*\\*bold\\*\\*\\: 1 missing cell" in markdown
    assert "**bold**: 1 missing cell" not in markdown


def test_a_pending_bulk_action_is_dropped_when_results_become_outdated(open_quality) -> None:
    app = run_checks(open_quality())
    select_rows(app, [0])
    check(button(app, "Apply to 1 selected").click().run())
    assert "selected finding?" in text(app, "warning")
    dataset = app.session_state[session_manager.ACTIVE_DATASET_KEY]
    app.session_state[session_manager.ACTIVE_DATASET_KEY] = dataclasses.replace(
        dataset, versions=dataset_manager.DatasetVersions(original=1, cleaned=2)
    )
    check(app.run())
    assert "selected finding?" not in text(app, "warning")
    assert not any(widget.label == "Confirm" for widget in app.button)
    assert set(statuses(app)) == {"Open"}


def test_running_checks_renders_the_issue_explorer_with_selection(open_quality) -> None:
    """Regression: the page path from Run to a selectable Issue Explorer (no TypeError)."""
    app = run_checks(open_quality())
    assert not app.exception
    assert [header.value for header in app.subheader][-2:] == ["Issue Explorer", "Custom Rules"]
    shown = explorer(app)
    assert list(shown.columns)[0] == "Select"
    assert len(shown) == 25 and not shown["Select"].any()
    edit_selection(app, {0: True, 1: True})
    assert selection(app) == set(shown.index[:2])
    assert not button(app, "Apply to 2 selected").disabled
    check(app.run())  # the next render seeds the Select column from the stored selection
    assert explorer(app)["Select"].tolist()[:3] == [True, True, False]


# --- Multi-selection (manual QA regression) -------------------------------------------

SELECTION_KEY = session_manager.dataset_scoped_key("quality.selection")


def edit_selection(app: AppTest, ticks: dict[int, bool]) -> AppTest:
    """Set the Select boxes of the current page as the browser reports them."""
    app.session_state[app.data_editor[0].key] = {
        "edited_rows": {row: {"Select": tick} for row, tick in ticks.items()},
        "added_rows": [],
        "deleted_rows": [],
    }
    return check(app.run())


def selection(app: AppTest) -> set[str]:
    try:
        return set(app.session_state[SELECTION_KEY]["ids"])
    except KeyError:
        return set()


def score_and_data(app: AppTest) -> tuple:
    run = quality_manager.get_run(app.session_state, DatasetSource.CLEANED)
    return run.score.value, dataset_manager.get_source(app.session_state, DatasetSource.CLEANED)


def changed_ids(app: AppTest) -> set[str]:
    run = quality_manager.get_run(app.session_state, DatasetSource.CLEANED)
    return {t.finding_id for t, s in zip(run.findings, statuses(app), strict=True) if s != "Open"}


def test_selecting_another_finding_keeps_the_first_selected(open_quality) -> None:
    app = run_checks(open_quality())
    ids = explorer(app).index.tolist()
    edit_selection(app, {0: True})
    assert button(app, "Apply to 1 selected")
    edit_selection(app, {0: True, 3: True})  # the second tick of the same table
    assert selection(app) == {ids[0], ids[3]}
    assert button(app, "Apply to 2 selected")
    check(app.run())  # an unrelated rerun keeps the selection
    assert selection(app) == {ids[0], ids[3]}
    assert explorer(app)["Select"].tolist() == [i in (0, 3) for i in range(25)]


def test_individual_findings_can_be_deselected(open_quality) -> None:
    app = run_checks(open_quality())
    ids = explorer(app).index.tolist()
    edit_selection(app, {0: True, 1: True, 2: True})
    edit_selection(app, {0: True, 1: False, 2: True})
    assert selection(app) == {ids[0], ids[2]}
    assert "2 selected" in text(app, "caption")
    assert button(app, "Apply to 2 selected")


def test_selection_spans_pages_and_applies_to_exactly_those_findings(open_quality) -> None:
    app = run_checks(open_quality())
    first_page = explorer(app).index.tolist()
    edit_selection(app, {1: True})
    check(app.number_input[0].set_value(2).run())
    second_page = explorer(app).index.tolist()
    assert not explorer(app)["Select"].any()
    edit_selection(app, {4: True})
    chosen = {first_page[1], second_page[4]}
    assert selection(app) == chosen
    assert "2 selected (1 on this page, 1 on other pages)" in text(app, "caption")
    check(app.number_input[0].set_value(1).run())
    assert explorer(app)["Select"].tolist() == [i == 1 for i in range(25)]
    before = score_and_data(app)
    check(button(app, "Apply to 2 selected").click().run())
    assert "Mark as Reviewed: 2 selected findings?" in text(app, "warning")
    check(button(app, "Confirm").click().run())
    assert changed_ids(app) == chosen
    assert selection(app) == set()  # a confirmed action ends the selection
    after = score_and_data(app)
    assert after[0] == before[0]
    pd.testing.assert_frame_equal(after[1].data, before[1].data)
    assert after[1].version == before[1].version


def test_select_all_on_page_and_clear_selection(open_quality) -> None:
    app = run_checks(open_quality())
    check(button(app, "Select all on this page").click().run())
    assert len(selection(app)) == 25
    assert explorer(app)["Select"].all()
    assert button(app, "Select all on this page").disabled
    edit_selection(app, {0: False})
    assert len(selection(app)) == 24
    check(button(app, "Clear selection").click().run())
    assert selection(app) == set()
    assert not explorer(app)["Select"].any()
    assert button(app, "Apply to 0 selected").disabled


def test_filter_changes_deselect_hidden_findings(open_quality) -> None:
    app = run_checks(open_quality())
    page = explorer(app)
    duplicate = page.index[page["Check"] == "Duplicate Rows"][0]
    missing = page.index[page["Check"] == "Missing Values"][0]
    edit_selection(app, {page.index.get_loc(duplicate): True, page.index.get_loc(missing): True})
    check(multiselect(app, "Check").set_value(["Duplicate Rows"]).run())
    assert selection(app) == {duplicate}
    assert "1 selected finding was deselected because it no longer matches the filters." in (
        text(app, "caption")
    )
    check(button(app, "Apply to 1 selected").click().run())
    check(button(app, "Confirm").click().run())
    assert changed_ids(app) == {duplicate}  # the hidden finding was never reached


def test_a_pending_action_is_cancelled_when_filters_change(open_quality) -> None:
    app = run_checks(open_quality())
    check(multiselect(app, "Check").set_value(["Duplicate Rows"]).run())
    check(button(app, "Apply to all 15 matching").click().run())
    assert "15 matching findings?" in text(app, "warning")
    check(multiselect(app, "Check").set_value([]).run())
    assert "matching findings?" not in text(app, "warning")
    assert "cancelled because the filters or the selection changed" in text(app, "caption")
    assert not any(widget.label == "Confirm" for widget in app.button)
    assert set(statuses(app)) == {"Open"}


def test_a_pending_action_is_cancelled_when_the_selection_changes(open_quality) -> None:
    app = run_checks(open_quality())
    edit_selection(app, {0: True})
    check(button(app, "Apply to 1 selected").click().run())
    assert "1 selected finding?" in text(app, "warning")
    edit_selection(app, {0: True, 1: True})
    assert "selected finding" not in text(app, "warning")
    assert "cancelled because the filters or the selection changed" in text(app, "caption")
    assert set(statuses(app)) == {"Open"}


def test_selection_does_not_survive_a_new_run_or_another_source(open_quality) -> None:
    app = run_checks(open_quality())
    edit_selection(app, {0: True, 1: True})
    run_checks(app)
    assert selection(app) == set()
    assert not explorer(app)["Select"].any()
    edit_selection(app, {2: True})
    check(app.radio(key="quality.source").set_value(DatasetSource.ORIGINAL).run())
    run_checks(app)
    assert selection(app) == set()
    assert button(app, "Apply to 0 selected").disabled


def test_cancel_after_selection_changes_nothing(open_quality) -> None:
    app = run_checks(open_quality())
    before = score_and_data(app)
    edit_selection(app, {0: True, 5: True})
    check(button(app, "Apply to 2 selected").click().run())
    check(button(app, "Cancel").click().run())
    assert set(statuses(app)) == {"Open"}
    assert len(selection(app)) == 2  # cancelling keeps the selection for another try
    after = score_and_data(app)
    assert after[0] == before[0]
    pd.testing.assert_frame_equal(after[1].data, before[1].data)


# --- Review statuses across runs, sources, filters ------------------------------------


def test_single_actions_change_neither_data_nor_score(open_quality) -> None:
    app = run_checks(open_quality())
    before = score_and_data(app)
    inspect = next(w for w in app.selectbox if w.label == "Finding on this page")
    check(inspect.set_value(0).run())
    for label in ("Mark as Reviewed", "Ignore", "Reopen"):
        check(button(app, label).click().run())
        after = score_and_data(app)
        assert after[0] == before[0]
        assert metrics(app)["Quality Score"] == "97.5"
        pd.testing.assert_frame_equal(after[1].data, before[1].data)
    assert statuses(app)[0] == "Open"


def test_statuses_persist_across_an_identical_rerun(open_quality) -> None:
    app = run_checks(open_quality())
    edit_selection(app, {0: True, 4: True})
    check(button(app, "Apply to 2 selected").click().run())
    check(button(app, "Confirm").click().run())
    reviewed = [s == "Reviewed" for s in statuses(app)]
    run_checks(app)
    assert [s == "Reviewed" for s in statuses(app)] == reviewed
    assert sum(reviewed) == 2


def test_a_finding_whose_evidence_changed_is_reopened(open_quality) -> None:
    app = run_checks(open_quality())
    run = quality_manager.get_run(app.session_state, DatasetSource.CLEANED)
    target = next(t for t in run.findings if t.finding.title == "order_date: 12 missing cells")
    edit_selection(app, {explorer(app).index.get_loc(target.finding_id): True})
    check(button(app, "Apply to 1 selected").click().run())
    check(button(app, "Confirm").click().run())
    assert changed_ids(app) == {target.finding_id}
    dataset = app.session_state[session_manager.ACTIVE_DATASET_KEY]
    cleaned = dataset.cleaned.copy()
    row = int(target.finding.row_positions[0])
    cleaned.iloc[row, cleaned.columns.get_loc("order_id")] = "changed-record"
    app.session_state[session_manager.ACTIVE_DATASET_KEY] = dataclasses.replace(
        dataset, cleaned=cleaned, versions=dataset_manager.DatasetVersions(original=1, cleaned=2)
    )
    run_checks(app)
    run = quality_manager.get_run(app.session_state, DatasetSource.CLEANED)
    states = dict(
        zip(
            (t.finding_id for t in run.findings),
            quality_manager.review_states(app.session_state, run),
            strict=True,
        )
    )
    assert states[target.finding_id].status is ReviewStatus.OPEN  # same identity...
    assert states[target.finding_id].changed_since_review  # ...but changed evidence
    check(multiselect(app, "Column").set_value(["order_date"]).run())
    assert explorer(app).loc[target.finding_id, "Status"] == "Open (changed since review)"


def test_original_and_cleaned_keep_separate_statuses(open_quality) -> None:
    app = run_checks(open_quality())
    edit_selection(app, {0: True})
    check(button(app, "Apply to 1 selected").click().run())
    check(button(app, "Confirm").click().run())
    check(app.radio(key="quality.source").set_value(DatasetSource.ORIGINAL).run())
    run_checks(app)
    assert set(statuses(app, DatasetSource.ORIGINAL)) == {"Open"}
    check(app.radio(key="quality.source").set_value(DatasetSource.CLEANED).run())
    assert statuses(app).count("Reviewed") == 1


def test_filters_and_pages_reflect_status_changes(open_quality) -> None:
    app = run_checks(open_quality())
    check(button(app, "Select all on this page").click().run())
    check(button(app, "Apply to 25 selected").click().run())
    check(button(app, "Confirm").click().run())
    check(multiselect(app, "Review status").set_value(["Open"]).run())
    assert len(explorer(app)) == 13
    assert not app.number_input  # a single page remains
    assert "Showing 1–13 of 13 matching findings (38 in total)." in text(app, "caption")
    check(multiselect(app, "Review status").set_value(["Reviewed"]).run())
    assert len(explorer(app)) == 25
    check(multiselect(app, "Severity").set_value(["Review"]).run())
    assert set(explorer(app)["Status"]) == {"Reviewed"}
    assert set(explorer(app)["Severity"]) == {"Review"}
