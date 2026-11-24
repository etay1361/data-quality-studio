"""Filters & Sorting through the workspace manager, with the real dataset and cleaning."""

import pytest

from core.cleaning.duplicates import RemoveDuplicateRows
from core.cleaning.pipeline import fingerprint
from core.common.analysis_types import AnalysisLimits, InputChoice, SourceRef, WorkArea
from core.common.data_types import ColumnKind, ImportOptions
from core.common.exceptions import (
    AnalysisConfigError,
    AnalysisLimitError,
    AnalysisSourceError,
    ArtifactNameError,
)
from core.common.filter_types import FilterCondition, FilterConfig, FilterOperator, SortKey
from core.ingestion.file_reader import SourceFile, read_dataset
from state import cleaning_manager, dataset_manager, session_manager, workspace_manager

CSV = "order_id,city,amount\nO1,Paris,10\nO2,Rome,20\nO3,paris,30\nO1,Paris,10\nO4,Oslo,5\n"
FILTERS, GROUP_BY = WorkArea.FILTERS, WorkArea.GROUP_BY
CLEANED, ORIGINAL = SourceRef.cleaned(), SourceRef.original()
PARIS = FilterConfig(
    conditions=(FilterCondition("city", FilterOperator.EQUALS, value="Paris", ignore_case=True),),
    sort=(SortKey("amount", descending=True),),
)


def parse(text: str = CSV, name: str = "orders.csv"):
    return read_dataset(SourceFile(name, text.encode()), ImportOptions())


@pytest.fixture
def store() -> dict:
    session: dict = {}
    session_manager.initialize_session(session)
    dataset_manager.import_dataset(session, parse())
    return session


def apply(store: dict, operation) -> None:
    cleaning_manager.apply_preview(store, cleaning_manager.create_preview(store, operation))


def downstream(store: dict, table) -> None:
    """Stand in for a downstream work area reading ``table``."""
    workspace_manager.set_result(
        store, GROUP_BY, table, config={"by": ("city",)}, data=table.data, label="G"
    )


# --- Running -------------------------------------------------------------------------


def test_running_keeps_the_result_and_applied_settings(store: dict) -> None:
    before = fingerprint(dataset_manager.get_cleaned(store))
    result = workspace_manager.run_filters(store, CLEANED, PARIS)
    assert result.data["amount"].tolist() == [30, 10, 10]  # sorted, descending
    assert result.data.index.tolist() == [2, 0, 3]  # source row labels kept
    summary = workspace_manager.get_result_summary(store, FILTERS)
    assert dict(summary.details) == {"input_rows": 5, "result_rows": 3}
    assert FilterConfig.from_config(summary.config) == PARIS  # the applied settings
    assert fingerprint(dataset_manager.get_cleaned(store)) == before


def test_a_failed_run_keeps_the_previous_result(store: dict) -> None:
    first = workspace_manager.run_filters(store, CLEANED, PARIS)
    broken = FilterConfig(conditions=(FilterCondition("gone", FilterOperator.IS_MISSING),))
    with pytest.raises(AnalysisConfigError, match='column "gone" is not in this source'):
        workspace_manager.run_filters(store, CLEANED, broken)
    usage = workspace_manager.get_usage(store)
    workspace_manager.set_limits(store, AnalysisLimits(1))
    with pytest.raises(AnalysisLimitError):
        workspace_manager.run_filters(store, CLEANED, FilterConfig())
    kept = workspace_manager.get_result_summary(store, FILTERS)
    assert kept.result_id == first.result_id and usage.results == 1


def test_filters_never_run_on_a_result(store: dict) -> None:
    result = workspace_manager.run_filters(store, CLEANED, PARIS)
    with pytest.raises(AnalysisConfigError, match="not on another result"):
        workspace_manager.run_filters(store, SourceRef.result(result.result_id), FilterConfig())


def test_empty_settings_return_every_row_in_source_order(store: dict) -> None:
    result = workspace_manager.run_filters(store, CLEANED, FilterConfig())
    assert result.data.index.tolist() == [0, 1, 2, 3, 4]


def test_draft_changes_are_separate_from_the_applied_settings(store: dict) -> None:
    workspace_manager.run_filters(store, CLEANED, PARIS)
    same = workspace_manager.get_result_status(
        store, FILTERS, selected_input=CLEANED, draft_config=PARIS.to_config()
    )
    assert not same.settings_changed and not same.other_input and same.freshness.is_current
    edited = FilterConfig(conditions=PARIS.conditions)  # sorting removed, not run
    status = workspace_manager.get_result_status(
        store, FILTERS, selected_input=CLEANED, draft_config=edited.to_config()
    )
    assert status.settings_changed
    assert workspace_manager.get_result_summary(store, FILTERS).config == PARIS.to_config()


def test_cleaning_makes_the_applied_filters_outdated(store: dict) -> None:
    result = workspace_manager.run_filters(store, CLEANED, PARIS)
    apply(store, RemoveDuplicateRows())
    status = workspace_manager.freshness(store, result.provenance)
    assert status.reasons == ("Cleaned changed from v1 to v2.",)
    assert len(workspace_manager.get_result(store, FILTERS).data) == 3  # not recomputed
    first = cleaning_manager.get_history(store)[0].step_id
    cleaning_manager.restore_step(store, first)  # back to the original data, as v3
    assert not workspace_manager.freshness(store, result.provenance).is_current


# --- Downstream input resolution -----------------------------------------------------


def test_downstream_reads_the_source_or_its_applied_filters(store: dict) -> None:
    unfiltered = workspace_manager.resolve_analysis_input(store, CLEANED, InputChoice.SOURCE)
    assert len(unfiltered.data) == 5
    with pytest.raises(AnalysisSourceError, match="No filters are applied"):
        workspace_manager.resolve_analysis_input(store, CLEANED, InputChoice.APPLIED_FILTERS)
    result = workspace_manager.run_filters(store, CLEANED, PARIS)
    filtered = workspace_manager.resolve_analysis_input(store, CLEANED, InputChoice.APPLIED_FILTERS)
    assert len(filtered.data) == 3  # filtered once, by the applied filters
    assert filtered.provenance.input == SourceRef.result(result.result_id)
    assert filtered.lineage.input == CLEANED and filtered.lineage.steps[0].area is FILTERS


def test_another_sources_filters_are_never_used(store: dict) -> None:
    workspace_manager.run_filters(store, ORIGINAL, PARIS)
    with pytest.raises(AnalysisSourceError, match="run on Original · v1, not on Cleaned · v1"):
        workspace_manager.resolve_analysis_input(store, CLEANED, InputChoice.APPLIED_FILTERS)
    assert workspace_manager.resolve_analysis_input(store, ORIGINAL, InputChoice.APPLIED_FILTERS)


def test_outdated_applied_filters_are_refused(store: dict) -> None:
    workspace_manager.run_filters(store, CLEANED, PARIS)
    apply(store, RemoveDuplicateRows())
    with pytest.raises(AnalysisSourceError, match="Outdated: Cleaned changed from v1 to v2"):
        workspace_manager.resolve_analysis_input(store, CLEANED, InputChoice.APPLIED_FILTERS)


def test_rerunning_or_removing_filters_affects_dependent_results(store: dict) -> None:
    workspace_manager.run_filters(store, CLEANED, PARIS)
    downstream(store, workspace_manager.resolve_analysis_input(store, CLEANED, "applied_filters"))
    workspace_manager.save_table(store, FILTERS, "Paris orders")
    grouped = workspace_manager.get_result(store, GROUP_BY)
    workspace_manager.run_filters(store, CLEANED, FilterConfig())  # filters re-applied
    assert workspace_manager.freshness(store, grouped.provenance).reasons == (
        "The Filters & Sorting result it used was replaced or cleared.",
    )
    workspace_manager.remove_applied_filters(store)
    assert workspace_manager.get_result(store, FILTERS) is None
    (saved,) = workspace_manager.list_artifact_summaries(store)
    assert workspace_manager.freshness(store, saved.provenance).is_current  # history kept
    assert saved.rows == 3


# --- Pages, discovery, and saving ----------------------------------------------------


def test_pages_of_the_result_are_isolated(store: dict) -> None:
    workspace_manager.run_filters(store, CLEANED, FilterConfig())
    page = workspace_manager.get_result_rows(store, FILTERS, 1, 3)
    assert page["order_id"].tolist() == ["O2", "O3"]
    page.iloc[0, 0] = "changed"
    assert workspace_manager.get_result_rows(store, FILTERS, 1, 2).iloc[0, 0] == "O2"
    assert workspace_manager.get_result_rows(store, FILTERS, 4, 99)["order_id"].tolist() == ["O4"]


def test_discovery_reads_without_copying_and_follows_versions(store: dict, monkeypatch) -> None:
    copies: list[int] = []
    real = workspace_manager.isolated_copy
    monkeypatch.setattr(workspace_manager, "isolated_copy", lambda f: copies.append(1) or real(f))
    columns = workspace_manager.source_columns(store, CLEANED)
    assert [(c.name, c.kind) for c in columns] == [
        ("order_id", ColumnKind.TEXT),
        ("city", ColumnKind.TEXT),
        ("amount", ColumnKind.INTEGER),
    ]
    assert workspace_manager.distinct_values(store, CLEANED, "city") == (
        "Oslo",
        "Paris",  # ignoring case, then the case-sensitive tiebreak: upper case first
        "paris",
        "Rome",
    )
    assert workspace_manager.distinct_values(store, CLEANED, "city", limit=3) is None
    assert copies == []  # nothing was copied to discover these
    cache = store[workspace_manager.DISCOVERY_KEY]
    assert len(cache) == 3
    apply(store, RemoveDuplicateRows())
    workspace_manager.source_columns(store, CLEANED)  # the new version replaces the old
    tokens = {key[0] for key in store[workspace_manager.DISCOVERY_KEY]}
    assert all(token[3] == 2 for token in tokens if token[2] == "cleaned")


def test_saving_names_and_outdated_results(store: dict) -> None:
    workspace_manager.run_filters(store, CLEANED, PARIS)
    with pytest.raises(ArtifactNameError, match="at most 100 characters"):
        workspace_manager.save_table(store, FILTERS, "x" * 101)
    workspace_manager.save_table(store, FILTERS, "x" * 100)
    with pytest.raises(ArtifactNameError, match="already exists"):
        workspace_manager.save_table(store, FILTERS, "X" * 100)  # unique ignoring case
    apply(store, RemoveDuplicateRows())
    saved = workspace_manager.save_table(store, FILTERS, "Outdated copy")  # allowed (D10)
    assert not workspace_manager.freshness(store, saved.provenance).is_current
    ref = SourceRef.saved_table(saved.artifact_id)
    assert ref in [o.ref for o in workspace_manager.list_sources(store)]


def test_a_new_dataset_clears_discovery_and_results(store: dict) -> None:
    workspace_manager.run_filters(store, CLEANED, PARIS)
    workspace_manager.source_columns(store, CLEANED)
    dataset_manager.import_dataset(store, parse("a\n1\n", "other.csv"), confirm_replace=True)
    assert workspace_manager.DISCOVERY_KEY not in store
    assert workspace_manager.get_result(store, FILTERS) is None
