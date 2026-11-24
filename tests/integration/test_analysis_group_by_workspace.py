"""Group By & Aggregations through the workspace manager, with real data and cleaning."""

import pytest

from core.cleaning.duplicates import RemoveDuplicateRows
from core.cleaning.pipeline import fingerprint
from core.common.aggregation_types import AggFunction, GroupConfig, Measure
from core.common.analysis_types import (
    AnalysisLimits,
    InputChoice,
    ResultDependency,
    SourceKind,
    SourceRef,
    WorkArea,
)
from core.common.data_types import ImportOptions
from core.common.exceptions import AnalysisConfigError, AnalysisLimitError, AnalysisSourceError
from core.common.filter_types import FilterCondition, FilterConfig, FilterOperator
from core.exporting import tabular_export
from core.ingestion.file_reader import SourceFile, read_dataset
from state import cleaning_manager, dataset_manager, session_manager, workspace_manager

CSV = "order_id,city,amount\nO1,Paris,10\nO2,Rome,20\nO3,paris,30\nO1,Paris,10\nO4,Oslo,5\n"
FILTERS, GROUP_BY = WorkArea.FILTERS, WorkArea.GROUP_BY
CLEANED, ORIGINAL = SourceRef.cleaned(), SourceRef.original()
F = AggFunction
NOT_OSLO = FilterConfig(
    conditions=(FilterCondition("city", FilterOperator.NOT_EQUALS, value="Oslo"),)
)


def by_city(choice: InputChoice = InputChoice.SOURCE) -> GroupConfig:
    return GroupConfig(
        ("city",),
        (
            Measure(F.ROW_COUNT, None, "Orders"),
            Measure(F.SUM, "amount", "Total"),
            Measure(F.DISTINCT_COUNT, "order_id", "Distinct orders"),
        ),
        choice,
    )


@pytest.fixture
def store() -> dict:
    session: dict = {}
    session_manager.initialize_session(session)
    dataset_manager.import_dataset(
        session, read_dataset(SourceFile("orders.csv", CSV.encode()), ImportOptions())
    )
    return session


def apply(store: dict, operation) -> None:
    cleaning_manager.apply_preview(store, cleaning_manager.create_preview(store, operation))


def rows(result) -> list[tuple]:
    return [tuple(row) for row in result.data.itertuples(index=False)]


def test_group_by_the_selected_source(store: dict) -> None:
    before = fingerprint(dataset_manager.get_cleaned(store))
    result = workspace_manager.run_group_by(store, CLEANED, by_city())
    assert rows(result) == [
        ("Oslo", 1, 5, 1),
        ("Paris", 2, 20, 1),
        ("paris", 1, 30, 1),
        ("Rome", 1, 20, 1),
    ]
    summary = workspace_manager.get_result_summary(store, GROUP_BY)
    assert dict(summary.details) == {"input_rows": 5, "groups": 4, "unordered": False}
    assert GroupConfig.from_config(summary.config) == by_city()  # the applied settings
    assert summary.config["input"] == "source"
    assert summary.provenance.input == CLEANED
    assert fingerprint(dataset_manager.get_cleaned(store)) == before


def test_group_by_the_applied_filters_reads_that_exact_run(store: dict) -> None:
    filters = workspace_manager.run_filters(store, CLEANED, NOT_OSLO)
    result = workspace_manager.run_group_by(store, CLEANED, by_city(InputChoice.APPLIED_FILTERS))
    assert [row[0] for row in rows(result)] == ["Paris", "paris", "Rome"]  # never Oslo
    summary = workspace_manager.get_result_summary(store, GROUP_BY)
    assert summary.details["input_rows"] == 4
    assert summary.provenance.input == SourceRef.result(filters.result_id)
    assert ResultDependency(filters.result_id, FILTERS) in summary.provenance.dependencies
    assert [step.area for step in summary.lineage.steps] == [FILTERS, GROUP_BY]
    status = workspace_manager.get_result_status(store, GROUP_BY, selected_input=CLEANED)
    assert status.freshness.is_current and not status.other_input
    # Re-running the filters makes the grouped result Outdated, never silently refreshed.
    workspace_manager.run_filters(store, CLEANED, NOT_OSLO)
    status = workspace_manager.get_result_status(store, GROUP_BY, selected_input=CLEANED)
    assert not status.freshness.is_current
    assert workspace_manager.get_result(store, GROUP_BY).result_id == result.result_id


def test_switching_the_input_choice_is_a_settings_change(store: dict) -> None:
    workspace_manager.run_filters(store, CLEANED, NOT_OSLO)
    workspace_manager.run_group_by(store, CLEANED, by_city())
    status = workspace_manager.get_result_status(
        store,
        GROUP_BY,
        selected_input=CLEANED,
        draft_config=by_city(InputChoice.APPLIED_FILTERS).to_config(),
    )
    assert status.settings_changed and status.freshness.is_current


@pytest.mark.parametrize("situation", ["no filters", "another source", "outdated filters"])
def test_unusable_applied_filters_are_refused_never_replaced(store: dict, situation) -> None:
    previous = workspace_manager.run_group_by(store, CLEANED, by_city())
    if situation == "another source":
        workspace_manager.run_filters(store, ORIGINAL, NOT_OSLO)
    elif situation == "outdated filters":
        workspace_manager.run_filters(store, CLEANED, NOT_OSLO)
        apply(store, RemoveDuplicateRows())
    with pytest.raises(AnalysisSourceError):
        workspace_manager.run_group_by(store, CLEANED, by_city(InputChoice.APPLIED_FILTERS))
    with pytest.raises(AnalysisSourceError):
        workspace_manager.analysis_input_ref(store, CLEANED, InputChoice.APPLIED_FILTERS)
    assert workspace_manager.get_result(store, GROUP_BY).result_id == previous.result_id


def test_a_failed_run_keeps_the_previous_result(store: dict) -> None:
    previous = workspace_manager.run_group_by(store, CLEANED, by_city())
    broken = GroupConfig(("city",), (Measure(F.SUM, "city", "Sum of city"),))
    with pytest.raises(AnalysisConfigError, match="Sum does not apply"):
        workspace_manager.run_group_by(store, CLEANED, broken)
    with pytest.raises(AnalysisConfigError, match="not another result"):
        workspace_manager.run_group_by(store, SourceRef.result(previous.result_id), by_city())
    workspace_manager.set_limits(store, AnalysisLimits(max_retained_bytes=1))
    with pytest.raises(AnalysisLimitError):
        workspace_manager.run_group_by(store, ORIGINAL, by_city())
    assert workspace_manager.get_result(store, GROUP_BY).result_id == previous.result_id


def test_results_of_cleaned_become_outdated_and_keep_their_input(store: dict) -> None:
    workspace_manager.run_group_by(store, CLEANED, by_city())
    apply(store, RemoveDuplicateRows())
    status = workspace_manager.get_result_status(store, GROUP_BY, selected_input=CLEANED)
    assert not status.freshness.is_current
    summary = workspace_manager.get_result_summary(store, GROUP_BY)
    assert workspace_manager.provenance_label(summary.provenance) == "Cleaned · v1"


def test_saved_grouped_tables_are_sources_and_stay_as_saved(store: dict) -> None:
    workspace_manager.run_filters(store, CLEANED, NOT_OSLO)
    result = workspace_manager.run_group_by(store, CLEANED, by_city(InputChoice.APPLIED_FILTERS))
    saved = workspace_manager.save_table(store, GROUP_BY, "Orders by city")
    assert saved.area is GROUP_BY
    ref = SourceRef.saved_table(saved.artifact_id)
    assert ref in [option.ref for option in workspace_manager.list_sources(store)]
    columns = workspace_manager.aggregation_source_columns(store, ref)
    assert [c.name for c in columns] == ["city", "Orders", "Total", "Distinct orders"]
    # Group the saved table again: a saved table is a source like the others.
    again = GroupConfig(("Orders",), (Measure(F.SUM, "Total", "Sum of totals"),))
    regrouped = workspace_manager.run_group_by(store, ref, again)
    assert rows(regrouped) == [(1, 50), (2, 20)]
    assert workspace_manager.get_artifact(store, saved.artifact_id).data.equals(result.data)
    # Its lineage is durable: replacing the temporary filter run does not affect it, a
    # change of Cleaned makes it Outdated, and its data and history stay as saved.
    workspace_manager.run_filters(store, CLEANED, NOT_OSLO)
    assert workspace_manager.freshness(store, saved.provenance).is_current
    apply(store, RemoveDuplicateRows())
    assert not workspace_manager.freshness(store, saved.provenance).is_current
    assert workspace_manager.get_artifact(store, saved.artifact_id).data.equals(result.data)
    assert [step.area for step in saved.provenance.steps] == [FILTERS, GROUP_BY]
    assert saved.provenance.input.kind is SourceKind.CLEANED  # durable lineage


def test_columns_of_the_applied_filters_are_read_without_copying(store: dict) -> None:
    filters = workspace_manager.run_filters(store, CLEANED, NOT_OSLO)
    ref = workspace_manager.analysis_input_ref(store, CLEANED, InputChoice.APPLIED_FILTERS)
    assert ref == SourceRef.result(filters.result_id)
    assert workspace_manager.analysis_input_ref(store, CLEANED, InputChoice.SOURCE) == CLEANED
    names = [c.name for c in workspace_manager.aggregation_source_columns(store, ref)]
    assert names == ["order_id", "city", "amount"]


def test_grouped_results_export_completely(store: dict) -> None:
    result = workspace_manager.run_group_by(store, CLEANED, by_city())
    text = tabular_export.csv_export(result.data, "x").data.decode("utf-8-sig")
    assert text.split("\r\n")[:2] == ["city,Orders,Total,Distinct orders", "Oslo,1,5,1"]
    assert tabular_export.xlsx_export(result.data, "x").data
