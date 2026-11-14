"""Profiling page through the full app (AppTest)."""

import dataclasses
from collections.abc import Callable
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from core.common.data_types import DatasetSource, ImportOptions
from core.ingestion.file_reader import SourceFile, read_dataset
from core.profiling import profiler
from state import dataset_manager, session_manager

PAGE = "views/profiling_page.py"


def text(app: AppTest, kind: str) -> str:
    return "\n".join(str(element.value) for element in getattr(app, kind))


def check(app: AppTest) -> AppTest:
    assert not app.exception, [exception.value for exception in app.exception]
    return app


def charts(app: AppTest) -> int:
    return len(app.get("plotly_chart"))


@pytest.fixture
def sample_store(project_root: Path) -> dict:
    """A session holding the imported sample dataset, as the Import page leaves it."""
    path = project_root / "sample_data" / "ecommerce_sample.csv"
    store: dict = {}
    session_manager.initialize_session(store)
    parsed = read_dataset(SourceFile(path.name, path.read_bytes()), ImportOptions())
    dataset_manager.import_dataset(store, parsed, is_sample=True)
    return store


@pytest.fixture
def open_profiling(make_app: Callable[[], AppTest], sample_store: dict):
    def factory(store: dict | None = None) -> AppTest:
        app = make_app()
        for key, value in (sample_store if store is None else store).items():
            app.session_state[key] = value
        app.run()
        app.switch_page(PAGE)
        return check(app.run())

    return factory


def select_column(app: AppTest, name: str) -> AppTest:
    option = next(option for option in app.selectbox[0].options if f". {name} —" in option)
    return check(app.selectbox[0].select(option).run())


# --- Empty state ---------------------------------------------------------------------


def test_without_a_dataset_the_page_explains_what_to_do(make_app) -> None:
    app = make_app().run()
    check(app.switch_page(PAGE).run())
    assert "Profiling works on an imported dataset" in text(app, "markdown")
    assert len(app.metric) == len(app.dataframe) == charts(app) == 0
    assert "not available in this build" not in text(app, "markdown")


# --- Overview and source -------------------------------------------------------------


def test_overview_shows_kpis_for_the_cleaned_dataset_by_default(open_profiling) -> None:
    app = open_profiling()
    assert app.radio(key="profiling.source").value is DatasetSource.CLEANED
    assert "Showing **Cleaned · v1** · 1,000 rows × 15 columns" in text(app, "caption")
    metrics = {metric.label: metric.value for metric in app.metric}
    assert metrics["Rows"] == "1,000"
    assert metrics["Columns"] == "15"
    assert metrics["Missing cells"] == "1,107"
    assert metrics["Duplicate rows"] == "15"
    assert "7.4% of 15,000 cells" in text(app, "caption")
    assert "30 rows are involved in duplicates" in text(app, "caption")
    stored, likely = app.dataframe[0].value, app.dataframe[1].value
    assert dict(zip(stored["Type"], stored["Columns"], strict=True)) == {
        "Text": 11,
        "Decimal": 3,
        "Empty": 1,
    }
    assert set(likely["Type"]) == {
        "Text",
        "Numeric",
        "Empty",
        "Likely Date",
        "Likely Numeric",
        "Likely Identifier",
    }


def test_switching_to_original_labels_results_and_changes_nothing(
    open_profiling, sample_store
) -> None:
    before = dataset_manager.get_original(sample_store)
    app = open_profiling()
    check(app.radio(key="profiling.source").set_value(DatasetSource.ORIGINAL).run())
    assert "Showing **Original · v1** · 1,000 rows × 15 columns" in text(app, "caption")
    for source in DatasetSource:
        data = dataset_manager.get_source(app.session_state, source).data
        pd.testing.assert_frame_equal(data, before)


# --- Column overview -----------------------------------------------------------------


def test_column_overview_lists_every_column_with_types(open_profiling) -> None:
    app = open_profiling()
    table = app.dataframe[2].value
    assert len(table) == 15
    assert list(table.columns) == [
        "#",
        "Column",
        "Stored type",
        "Likely type",
        "Recognized %",
        "Missing",
        "Missing %",
        "Distinct",
        "Distinct %",
    ]
    rows = table.set_index("Column")
    assert rows.loc["quantity", "Likely type"] == "Likely Numeric"
    assert rows.loc["quantity", "Recognized %"] == pytest.approx(99.2)
    assert rows.loc["order_date", "Stored type"] == "Text"
    assert rows.loc["order_date", "Recognized %"] == pytest.approx(98.0, abs=0.05)
    assert pd.isna(rows.loc["country", "Recognized %"])  # plain text: nothing inferred
    assert rows.loc["gift_message", "Missing %"] == 100.0
    assert "Showing 15 of 15 columns." in text(app, "caption")


def test_search_filters_columns_by_name(open_profiling) -> None:
    app = open_profiling()
    check(app.text_input(key="profiling.search").input("ORDER").run())
    assert app.dataframe[2].value["Column"].tolist() == [
        "order_id",
        "order_date",
        "order_total",
        "order_status",
    ]
    assert "Showing 4 of 15 columns." in text(app, "caption")
    check(app.text_input(key="profiling.search").input("no such column").run())
    assert "No column name contains that text." in text(app, "markdown")


# --- Column details ------------------------------------------------------------------


def test_likely_numeric_details(open_profiling) -> None:
    app = select_column(open_profiling(), "quantity")
    markdown = text(app, "markdown")
    assert "Likely Numeric" in markdown
    assert "992 of 1,000 non-missing values (99.2%) are numbers." in markdown
    assert "**8 values do not match:** 8 not a number." in markdown
    examples = app.dataframe[3].value
    assert examples["Reason"].unique().tolist() == ["not a number"]
    assert examples["Value"].iloc[0].startswith('"')
    assert "Based on 992 of 1,000 non-missing values recognized as numbers; 8 excluded" in text(
        app, "caption"
    )
    recommendation = text(app, "info")
    assert "Recommendation for Cleaning: Convert to Numeric" in recommendation
    assert "8 values would not convert" in recommendation
    assert charts(app) == 1
    assert not any("Convert" in button.label for button in app.button)  # informational only


def test_likely_date_details(open_profiling) -> None:
    app = select_column(open_profiling(), "order_date")
    markdown = text(app, "markdown")
    assert "968 of 988 non-missing values (98.0%) are dates in the format YYYY-MM-DD." in markdown
    assert "13 different date format (MM/DD/YYYY)" in markdown
    metrics = {metric.label: metric.value for metric in app.metric}
    assert (metrics["Earliest"], metrics["Latest"]) == ("2025-01-01", "2025-12-31")
    assert "Based on 968 of 988 non-missing values in the format YYYY-MM-DD; 20 excluded" in text(
        app, "caption"
    )
    assert "13 different date format (MM/DD/YYYY), 7 ambiguous day/month order" in markdown
    recommendation = text(app, "info")
    assert "Convert to Date** using the format YYYY-MM-DD" in recommendation
    assert "968 values are dates in this format and would convert" in recommendation
    assert "13 values are dates in another recognizable format (MM/DD/YYYY: 13)" in (recommendation)
    assert "7 values have an ambiguous day/month order" in recommendation
    assert "never converted automatically" in recommendation
    assert "not a date in any recognized format" not in recommendation  # none here
    assert "Record count per month" in markdown
    assert charts(app) == 1
    # Every mismatch is reachable: 5 in the preview, all 20 in the expander.
    assert "All 20 values that do not match" in [expander.label for expander in app.expander]
    full = next(frame.value for frame in app.dataframe if len(frame.value) == 20)
    assert set(full["Reason"]) == {
        "different date format (MM/DD/YYYY)",
        "ambiguous day/month order (DD/MM/YYYY or MM/DD/YYYY)",
    }


def test_numeric_column_details(open_profiling) -> None:
    app = select_column(open_profiling(), "unit_price")
    stats = dict(
        zip(app.dataframe[3].value["Statistic"], app.dataframe[3].value["Value"], strict=True)
    )
    assert stats["Count"] == "1,000"
    assert stats["Maximum"] == "3,315"
    assert "Based on 1,000 non-missing values." in text(app, "caption")
    assert len(app.info) == 0  # stored numbers need no conversion
    assert charts(app) == 1


def test_text_column_details_show_top_values(open_profiling) -> None:
    app = select_column(open_profiling(), "customer_segment")
    assert "Top 5 of 11 distinct values (975 non-missing values)" in text(app, "caption")
    top = app.dataframe[3].value
    assert top["Value"].tolist()[:2] == ['"Consumer"', '"Corporate"']
    assert top["Count"].tolist()[:2] == [534, 295]
    assert charts(app) == 1


def test_mismatch_rows_are_numbered_from_one(open_profiling, sample_store) -> None:
    data = dataset_manager.get_original(sample_store)
    numbers = pd.to_numeric(data["quantity"], errors="coerce")
    expected = [i + 1 for i in range(len(data)) if pd.isna(numbers.iloc[i])][:5]
    app = select_column(open_profiling(), "quantity")
    examples = app.dataframe[3].value
    assert examples["Row"].tolist() == expected
    assert "Index label" not in examples.columns  # imported data: labels equal positions
    assert "Missing values are not mismatches" in text(app, "caption")


def test_row_references_survive_a_non_default_index(open_profiling) -> None:
    app = open_profiling()
    dataset = app.session_state[session_manager.ACTIVE_DATASET_KEY]
    app.session_state[session_manager.ACTIVE_DATASET_KEY] = dataclasses.replace(
        dataset,
        cleaned=dataset.cleaned.iloc[500:],
        versions=dataset_manager.DatasetVersions(original=1, cleaned=2),
    )
    check(app.run())
    select_column(app, "quantity")
    examples = app.dataframe[3].value
    labels = [int(label) for label in examples["Index label"]]
    assert all(label >= 500 for label in labels)
    assert examples["Row"].tolist() == [label - 500 + 1 for label in labels]


def test_identifier_columns_show_repeats_not_a_frequency_chart(open_profiling) -> None:
    app = select_column(open_profiling(), "order_id")
    assert "Likely Identifier" in text(app, "markdown")
    metrics = {metric.label: metric.value for metric in app.metric}
    assert metrics["Distinct identifiers"] == "985"
    assert metrics["Uniqueness"] == "98.5%"
    assert metrics["Repeated identifiers"] == "15"
    assert metrics["Repeat occurrences"] == "15"
    assert "A repeated identifier is not a duplicate row" in text(app, "caption")
    assert "Most frequent values" not in text(app, "markdown")
    assert charts(app) == 0
    repeated = app.dataframe[3].value
    assert list(repeated.columns) == ["Identifier", "Occurrences"]
    assert repeated["Occurrences"].tolist() == [2] * 5

    select_column(app, "customer_id")
    metrics = {metric.label: metric.value for metric in app.metric}
    assert metrics["Distinct identifiers"] == "306"
    assert metrics["Repeated identifiers"] == "257"
    assert metrics["Repeat occurrences"] == "694"


def range_radio(app: AppTest):
    return next(radio for radio in app.radio if radio.label == "Histogram range")


def test_focused_histogram_range_changes_only_the_chart(open_profiling, sample_store) -> None:
    before = dataset_manager.get_original(sample_store)
    app = select_column(open_profiling(), "unit_price")
    assert range_radio(app).value == "Full Range"
    assert "Full Range: all 1,000 values, from 10.85 to 3,315." in text(app, "caption")
    full_bins = app.dataframe[4].value
    assert full_bins["Frequency"].sum() == 1000
    stats_before = app.dataframe[3].value

    check(range_radio(app).set_value("Focused Range (P1–P99)").run())
    caption = text(app, "caption")
    assert "Focused Range: values from 11.4495 (P1) to 216.6821 (P99)." in caption
    assert (
        "20 of 1,000 values fall outside this range and are not drawn: 10 below and 10 above"
        in (caption)
    )
    focused_bins = app.dataframe[4].value
    assert focused_bins["Frequency"].sum() == 980
    assert focused_bins["To"].max() == pytest.approx(216.6821)
    pd.testing.assert_frame_equal(app.dataframe[3].value, stats_before)  # statistics unchanged
    assert charts(app) == 1
    for source in DatasetSource:
        pd.testing.assert_frame_equal(
            dataset_manager.get_source(app.session_state, source).data, before
        )


def test_focused_range_is_disabled_with_a_reason_when_not_meaningful(open_profiling) -> None:
    rows = "\n".join(f"{i},{2.5 if i % 50 else 7.5}" for i in range(12))
    parsed = read_dataset(SourceFile("few.csv", f"id,price\n{rows}\n".encode()), ImportOptions())
    store: dict = {}
    session_manager.initialize_session(store)
    dataset_manager.import_dataset(store, parsed)
    app = select_column(open_profiling(store), "price")
    assert range_radio(app).disabled
    assert "Focused Range is not available: it needs at least 20 values" in text(app, "caption")
    # Even a stale "Focused" choice is ignored while the focused view is unavailable.
    app.session_state[range_radio(app).key] = "Focused Range (P1–P99)"
    check(app.run())
    assert "Full Range: all 12 values" in text(app, "caption")
    assert charts(app) == 1


def test_all_mismatches_are_paginated(open_profiling) -> None:
    values = [str(i) for i in range(2500)] + [f"w{i}" for i in range(250)]
    content = ("amount\n" + "\n".join(values) + "\n").encode()
    parsed = read_dataset(SourceFile("many.csv", content), ImportOptions())
    store: dict = {}
    session_manager.initialize_session(store)
    dataset_manager.import_dataset(store, parsed)
    app = select_column(open_profiling(store), "amount")
    assert "**250 values do not match:** 250 not a number." in text(app, "markdown")
    assert "All 250 values that do not match" in [expander.label for expander in app.expander]
    page = app.number_input[0]
    assert (page.min, page.max) == (1, 3)
    assert "Values 1–100 of 250, in row order." in text(app, "caption")
    check(page.set_value(3).run())
    assert "Values 201–250 of 250, in row order." in text(app, "caption")
    last = next(frame.value for frame in app.dataframe if len(frame.value) == 50)
    assert last["Value"].tolist()[-1] == '"w249"'
    assert last["Row"].tolist()[-1] == 2750


def test_empty_column_details(open_profiling) -> None:
    app = select_column(open_profiling(), "gift_message")
    assert "Every value in this column is missing" in text(app, "markdown")
    assert charts(app) == 0


# --- Caching, freshness, and errors --------------------------------------------------


def test_profile_is_computed_once_per_source_and_version(open_profiling, monkeypatch) -> None:
    calls: list[int] = []
    original = profiler.profile_dataset

    def counting(data):
        calls.append(len(data))
        return original(data)

    monkeypatch.setattr(profiler, "profile_dataset", counting)
    app = open_profiling()
    check(app.run())
    select_column(app, "quantity")
    assert len(calls) == 1

    app.radio(key="profiling.source").set_value(DatasetSource.ORIGINAL)
    check(app.run())
    app.radio(key="profiling.source").set_value(DatasetSource.CLEANED)
    check(app.run())
    assert len(calls) == 2  # one profile per source, reused afterwards


def test_a_new_cleaned_version_is_profiled_again(open_profiling, sample_store) -> None:
    app = open_profiling()
    dataset = app.session_state[session_manager.ACTIVE_DATASET_KEY]
    app.session_state[session_manager.ACTIVE_DATASET_KEY] = dataclasses.replace(
        dataset,
        cleaned=dataset.cleaned.iloc[:10],
        versions=dataset_manager.DatasetVersions(original=1, cleaned=2),
    )
    check(app.run())
    assert "Showing **Cleaned · v2** · 10 rows × 15 columns" in text(app, "caption")
    assert {metric.label: metric.value for metric in app.metric}["Rows"] == "10"


def test_replacing_the_dataset_clears_the_profile_cache(open_profiling, sample_store) -> None:
    app = open_profiling()
    assert session_manager.dataset_scoped_key("profiling.cache") in app.session_state
    parsed = read_dataset(SourceFile("small.csv", b"a,b\n1,x\n2,y\n"), ImportOptions())
    store = dict(sample_store)
    store[session_manager.dataset_scoped_key("profiling.cache")] = {"stale": True}
    dataset_manager.import_dataset(store, parsed, confirm_replace=True)
    assert session_manager.dataset_scoped_key("profiling.cache") not in store


def test_unexpected_profiling_errors_are_reported_without_a_crash(
    open_profiling, monkeypatch
) -> None:
    def broken(data):
        raise RuntimeError("simulated failure")

    monkeypatch.setattr(profiler, "profile_dataset", broken)
    app = open_profiling()
    assert "Profiling failed because of an unexpected error" in text(app, "error")
    assert len(app.metric) == 0


def test_untrusted_column_names_are_shown_literally(open_profiling) -> None:
    content = b"_em_,[link](x),$x$\n1,a,b\n2,c,d\n3,e,f\n"
    parsed = read_dataset(SourceFile("odd.csv", content), ImportOptions())
    store: dict = {}
    session_manager.initialize_session(store)
    dataset_manager.import_dataset(store, parsed)
    app = select_column(open_profiling(store), "[link](x)")
    assert "**` [link](x) `** · column 2" in text(app, "markdown")
    assert app.dataframe[2].value["Column"].tolist() == ["_em_", "[link](x)", "$x$"]
