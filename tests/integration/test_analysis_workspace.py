"""Analysis workspace state with the real dataset and cleaning managers."""

import dataclasses

import pandas as pd
import pytest

from core.cleaning.duplicates import RemoveDuplicateRows
from core.cleaning.pipeline import fingerprint
from core.cleaning.text import ChangeCase
from core.common.analysis_types import (
    AnalysisLimits,
    CalculatedColumn,
    SourceKind,
    SourceRef,
    WorkArea,
)
from core.common.data_types import ImportOptions
from core.common.exceptions import (
    AnalysisDependencyError,
    AnalysisError,
    AnalysisLimitError,
    AnalysisSourceError,
    ArtifactNameError,
)
from core.ingestion.file_reader import SourceFile, read_dataset
from state import cleaning_manager, dataset_manager, session_manager, workspace_manager

CSV = "order_id,city,amount\nO1,Paris,10\nO2,Rome,20\nO3,paris,30\nO1,Paris,10\n"
FILTERS, GROUP_BY = WorkArea.FILTERS, WorkArea.GROUP_BY


def parse(text: str = CSV, name: str = "orders.csv"):
    return read_dataset(SourceFile(name, text.encode()), ImportOptions())


@pytest.fixture
def store() -> dict:
    session: dict = {}
    session_manager.initialize_session(session)
    dataset_manager.import_dataset(session, parse())
    return session


def managed(store: dict) -> tuple[str, str]:
    dataset = dataset_manager.get_dataset(store)
    return fingerprint(dataset.original), fingerprint(dataset.cleaned)


def apply(store: dict, operation) -> None:
    cleaning_manager.apply_preview(store, cleaning_manager.create_preview(store, operation))


def run(store: dict, area: WorkArea, ref: SourceRef, config: dict | None = None, rows=2):
    """Stand in for a work area: keep the first ``rows`` rows of the source as its result."""
    table = workspace_manager.resolve_source(store, ref)
    return workspace_manager.set_result(
        store, area, table, config=config or {"rows": rows}, data=table.data.head(rows), label="R"
    )


# --- Sources -------------------------------------------------------------------------


def test_sources_default_to_cleaned_and_never_change_the_datasets(store: dict) -> None:
    before = managed(store)
    options = workspace_manager.list_sources(store)
    assert [o.label for o in options] == ["Cleaned · v1", "Original · v1"]
    assert options[0].ref == SourceRef.cleaned()
    table = workspace_manager.resolve_source(store, SourceRef.cleaned())
    table.data.iloc[0, 0] = "changed"  # the caller's copy
    table.data["amount"] = 0
    summary = workspace_manager.describe_source(store, SourceRef.original())
    assert (summary.label, summary.rows, summary.columns) == ("Original · v1", 4, 3)
    assert managed(store) == before


def test_saved_tables_and_the_enriched_workspace_become_sources(store: dict) -> None:
    run(store, FILTERS, SourceRef.cleaned())
    saved = workspace_manager.save_table(store, FILTERS, "Paid orders")
    workspace_manager.create_enriched(store, SourceRef.original())
    labels = [o.label for o in workspace_manager.list_sources(store)]
    assert labels == [
        "Cleaned · v1",
        "Original · v1",
        "Enriched workspace (based on Original · v1)",
        "Saved table: Paid orders",
    ]
    table = workspace_manager.resolve_source(store, SourceRef.saved_table(saved.artifact_id))
    assert len(table.data) == 2 and table.lineage.is_durable
    with pytest.raises(AnalysisSourceError):
        workspace_manager.resolve_source(store, SourceRef.saved_table("missing"))


# --- Results and isolation -----------------------------------------------------------


def test_results_are_isolated_snapshots(store: dict) -> None:
    table = workspace_manager.resolve_source(store, SourceRef.cleaned())
    data = table.data.head(3)
    config = {"columns": ["city"]}
    stored = workspace_manager.set_result(
        store, FILTERS, table, config=config, data=data, label="Filtered"
    )
    data.loc[data.index[0], "city"] = "input changed"  # the caller's frame afterwards
    config["columns"].append("amount")  # and the caller's configuration
    stored.data.loc[stored.data.index[0], "city"] = "copy changed"  # a returned copy
    again = workspace_manager.get_result(store, FILTERS)
    assert again.data["city"].tolist() == ["Paris", "Rome", "paris"]
    assert again.config["columns"] == ("city",)
    assert again.provenance.steps[0].config["columns"] == ("city",)


def test_each_work_area_keeps_its_own_latest_result(store: dict) -> None:
    first = run(store, FILTERS, SourceRef.cleaned(), rows=1)
    grouped = run(store, GROUP_BY, SourceRef.result(first.result_id), rows=1)
    second = run(store, FILTERS, SourceRef.cleaned(), rows=3)  # replaces Filters only
    assert workspace_manager.get_result(store, FILTERS).result_id == second.result_id
    assert workspace_manager.get_result(store, GROUP_BY).result_id == grouped.result_id
    status = workspace_manager.get_result_status(
        store, GROUP_BY, selected_input=SourceRef.cleaned()
    )
    # Its applied-filters input was replaced: never shown as current.
    assert status.freshness.reasons == (
        "The Filters & Sorting result it used was replaced or cleared.",
    )
    assert not status.other_input  # computed from Cleaned's filters: Cleaned is selected
    workspace_manager.clear_result(store, GROUP_BY)
    assert workspace_manager.get_result(store, GROUP_BY) is None
    assert workspace_manager.get_result(store, FILTERS) is not None


def test_a_downstream_result_keeps_a_durable_lineage(store: dict) -> None:
    filters = run(store, FILTERS, SourceRef.cleaned(), {"logic": "and"}, rows=2)
    grouped = run(store, GROUP_BY, SourceRef.result(filters.result_id), {"by": ["city"]})
    assert not grouped.provenance.is_durable and grouped.lineage.is_durable
    assert [step.area for step in grouped.lineage.steps] == [FILTERS, GROUP_BY]
    saved = workspace_manager.save_table(store, GROUP_BY, "By city")
    run(store, FILTERS, SourceRef.cleaned(), {"logic": "or"})  # re-apply the filters
    # The saved table is a historical record of Cleaned v1: still current.
    assert workspace_manager.freshness(store, saved.provenance).is_current
    assert [step.config for step in saved.provenance.steps][0]["logic"] == "and"


# --- Freshness after cleaning --------------------------------------------------------


def test_apply_restore_and_reset_make_cleaned_results_outdated(store: dict) -> None:
    on_cleaned = run(store, FILTERS, SourceRef.cleaned())
    on_original = run(store, GROUP_BY, SourceRef.original())
    saved = workspace_manager.save_table(store, FILTERS, "Snapshot")

    def current(provenance) -> bool:
        return workspace_manager.freshness(store, provenance).is_current

    apply(store, RemoveDuplicateRows())  # Cleaned v2
    assert not current(on_cleaned.provenance) and not current(saved.provenance)
    assert current(on_original.provenance)  # Original never changes
    rows = len(workspace_manager.get_artifact(store, saved.artifact_id).data)
    assert rows == 2  # never recalculated
    apply(store, ChangeCase(("city",), "lower"))  # v3
    cleaning_manager.reset_to_original(store)  # v4: the data changed back
    assert dataset_manager.get_versions(store).cleaned == 4
    assert not current(on_cleaned.provenance)
    again = run(store, FILTERS, SourceRef.cleaned())
    cleaning_manager.reset_to_original(store)  # nothing to reset: same version
    assert current(again.provenance)


def test_restore_gives_a_new_version_and_outdated_results(store: dict) -> None:
    apply(store, RemoveDuplicateRows())
    result = run(store, FILTERS, SourceRef.cleaned())  # from Cleaned v2
    apply(store, ChangeCase(("city",), "lower"))  # v3
    step = cleaning_manager.get_history(store)[1].step_id
    cleaning_manager.restore_step(store, step)  # the v2 data again, as v4
    status = workspace_manager.freshness(store, result.provenance)
    assert status.reasons == ("Cleaned changed from v2 to v4.",)


# --- Saved artifacts -----------------------------------------------------------------


def test_saved_names_are_unique_and_required(store: dict) -> None:
    with pytest.raises(AnalysisSourceError):
        workspace_manager.save_table(store, FILTERS, "Nothing to save")
    run(store, FILTERS, SourceRef.cleaned())
    workspace_manager.save_table(store, FILTERS, " Paid ")
    assert workspace_manager.get_artifacts(store)[0].name == "Paid"
    for name in ("paid", "", "   "):
        with pytest.raises(ArtifactNameError):
            workspace_manager.save_table(store, FILTERS, name)
    copy = workspace_manager.get_artifacts(store)[0]
    copy.data.iloc[0, 0] = "changed"
    assert workspace_manager.get_artifacts(store)[0].data.iloc[0, 0] == "O1"


# --- Enriched workspace --------------------------------------------------------------


def add_total(data: pd.DataFrame, columns) -> pd.DataFrame:
    return data.assign(**{column.name: 1 for column in columns})


def test_the_enriched_workspace_is_explicit_and_never_built_on_itself(store: dict) -> None:
    before = managed(store)
    enriched = workspace_manager.create_enriched(store, SourceRef.cleaned())
    assert enriched.revision == 1 and enriched.columns == ()
    with pytest.raises(AnalysisError):
        workspace_manager.create_enriched(store, SourceRef.original())  # one per dataset
    run(store, FILTERS, SourceRef.enriched())
    from_enriched = workspace_manager.save_table(store, FILTERS, "From enriched")
    workspace_manager.discard_enriched(store)
    with pytest.raises(AnalysisDependencyError):
        workspace_manager.create_enriched(store, SourceRef.saved_table(from_enriched.artifact_id))
    with pytest.raises(AnalysisDependencyError):
        workspace_manager.create_enriched(store, SourceRef.enriched())
    assert managed(store) == before


def test_regeneration_is_explicit_validated_and_safe(store: dict) -> None:
    workspace_manager.create_enriched(store, SourceRef.cleaned())
    reader = run(store, FILTERS, SourceRef.enriched())
    apply(store, RemoveDuplicateRows())  # the base changes: Outdated, not rebuilt
    assert len(workspace_manager.get_enriched(store).data) == 4
    status = workspace_manager.freshness(store, reader.provenance)
    assert status.reasons[0] == "The Enriched workspace it used is Outdated."

    def failing(data, columns):
        raise ValueError("boom")

    with pytest.raises(AnalysisError, match="boom"):
        workspace_manager.regenerate_enriched(store, failing)
    assert workspace_manager.get_enriched(store).revision == 1  # kept as it was
    rebuilt = workspace_manager.regenerate_enriched(store, add_total)
    assert rebuilt.revision == 2 and len(rebuilt.data) == 3  # the current base
    assert workspace_manager.freshness(store, reader.provenance).reasons == (
        "The Enriched workspace it used was rebuilt (revision 1 to 2).",
    )


def test_regeneration_refuses_broken_definitions(store: dict) -> None:
    workspace_manager.create_enriched(store, SourceRef.cleaned())
    store_key = workspace_manager.WORKSPACE_KEY
    workspace = store[store_key]
    broken = (CalculatedColumn("total", "numeric", {}, ("missing",)),)
    store[store_key] = dataclasses.replace(
        workspace, enriched=dataclasses.replace(workspace.enriched, columns=broken)
    )
    with pytest.raises(AnalysisDependencyError, match='uses "missing"'):
        workspace_manager.regenerate_enriched(store, add_total)
    assert workspace_manager.get_enriched(store).revision == 1


# --- Memory, replacement, and sessions -----------------------------------------------


def test_the_memory_budget_refuses_without_evicting(store: dict) -> None:
    run(store, FILTERS, SourceRef.cleaned())
    saved = workspace_manager.save_table(store, FILTERS, "Kept")
    usage = workspace_manager.get_usage(store)
    assert usage.artifacts == 1 and usage.retained_bytes > 0
    workspace_manager.set_limits(store, AnalysisLimits(usage.retained_bytes))
    before = store[workspace_manager.WORKSPACE_KEY]
    with pytest.raises(AnalysisLimitError, match="Nothing was changed") as refused:
        run(store, GROUP_BY, SourceRef.cleaned(), rows=4)
    assert store[workspace_manager.WORKSPACE_KEY] is before  # nothing changed
    message = str(refused.value)
    assert "nothing saved was removed" in message and "fewer rows or columns" in message
    assert "delete" not in message.lower()  # deletion is not available yet
    assert workspace_manager.get_artifact(store, saved.artifact_id).name == "Kept"


def test_a_saved_table_shares_its_results_memory(store: dict) -> None:
    run(store, FILTERS, SourceRef.cleaned(), rows=4)
    alone = workspace_manager.get_usage(store).retained_bytes
    workspace_manager.save_table(store, FILTERS, "Same data")
    assert workspace_manager.get_usage(store).retained_bytes == alone  # counted once


def test_a_new_dataset_clears_all_analysis_state(store: dict) -> None:
    run(store, FILTERS, SourceRef.cleaned())
    workspace_manager.save_table(store, FILTERS, "Old")
    workspace_manager.create_enriched(store, SourceRef.cleaned())
    dataset_manager.import_dataset(store, parse("a\n1\n", "other.csv"), confirm_replace=True)
    assert workspace_manager.WORKSPACE_KEY not in store
    assert workspace_manager.get_artifacts(store) == ()
    assert workspace_manager.get_enriched(store) is None
    kinds = [o.ref.kind for o in workspace_manager.list_sources(store)]
    assert kinds == [SourceKind.CLEANED, SourceKind.ORIGINAL]


def test_sessions_share_nothing(store: dict) -> None:
    other: dict = {}
    session_manager.initialize_session(other)
    dataset_manager.import_dataset(other, parse())
    run(store, FILTERS, SourceRef.cleaned())
    assert workspace_manager.get_result(other, FILTERS) is None
    assert workspace_manager.get_usage(other).results == 0


def test_results_name_the_input_they_were_computed_from(store: dict) -> None:
    filters = run(store, FILTERS, SourceRef.cleaned())
    label = workspace_manager.provenance_label
    assert label(filters.provenance) == "Cleaned · v1"
    apply(store, RemoveDuplicateRows())  # Cleaned moves on; the label does not
    assert label(filters.provenance) == "Cleaned · v1"
    grouped = run(store, GROUP_BY, SourceRef.result(filters.result_id))
    assert label(grouped.provenance) == "Filters & Sorting result"
    saved = workspace_manager.save_table(store, FILTERS, "Paid")
    from_saved = run(store, GROUP_BY, SourceRef.saved_table(saved.artifact_id))
    assert label(from_saved.provenance) == "Saved table: Paid"
    workspace_manager.create_enriched(store, SourceRef.original())
    from_enriched = run(store, GROUP_BY, SourceRef.enriched())
    assert label(from_enriched.provenance) == "Enriched workspace (revision 1)"


# --- Effective input through the real workspace (regression) -------------------------


def test_downstream_results_compare_their_effective_input(store: dict) -> None:
    on_original = run(store, FILTERS, SourceRef.original())
    run(store, GROUP_BY, SourceRef.result(on_original.result_id))
    status = workspace_manager.get_result_status(
        store, GROUP_BY, selected_input=SourceRef.cleaned()
    )
    assert status.other_input and status.freshness.is_current  # Original's filters
    on_cleaned = run(store, FILTERS, SourceRef.cleaned())
    run(store, GROUP_BY, SourceRef.result(on_cleaned.result_id))
    status = workspace_manager.get_result_status(
        store, GROUP_BY, selected_input=SourceRef.cleaned()
    )
    assert not status.other_input and status.freshness.is_current
    saved = workspace_manager.save_table(store, FILTERS, "Saved")
    run(store, GROUP_BY, SourceRef.saved_table(saved.artifact_id))
    selected_saved = workspace_manager.get_result_status(
        store, GROUP_BY, selected_input=SourceRef.saved_table(saved.artifact_id)
    )
    assert not selected_saved.other_input  # the saved table itself, not its Cleaned origin
    assert workspace_manager.get_result_status(
        store, GROUP_BY, selected_input=SourceRef.cleaned()
    ).other_input


# --- Summaries and previews ----------------------------------------------------------


def test_summaries_describe_results_and_artifacts_without_their_data(store: dict) -> None:
    result = run(store, FILTERS, SourceRef.cleaned(), {"logic": "and"}, rows=3)
    summary = workspace_manager.get_result_summary(store, FILTERS)
    assert (summary.result_id, summary.label, summary.rows, summary.columns) == (
        result.result_id,
        "R",
        3,
        3,
    )
    assert summary.provenance == result.provenance and summary.lineage == result.lineage
    assert summary.config["logic"] == "and"
    assert not hasattr(summary, "data")
    assert workspace_manager.get_result_summary(store, GROUP_BY) is None
    saved = workspace_manager.save_table(store, FILTERS, "Three rows")
    (artifact,) = workspace_manager.list_artifact_summaries(store)
    assert (artifact.artifact_id, artifact.name, artifact.rows, artifact.columns) == (
        saved.artifact_id,
        "Three rows",
        3,
        3,
    )
    assert artifact.provenance == saved.provenance and not hasattr(artifact, "data")
    assert workspace_manager.freshness(store, artifact.provenance).is_current


def test_previews_are_isolated_copies_of_only_the_requested_rows(store: dict) -> None:
    run(store, FILTERS, SourceRef.cleaned(), rows=4)
    preview = workspace_manager.get_result_preview(store, FILTERS, 2)
    assert preview["order_id"].tolist() == ["O1", "O2"]
    preview.iloc[0, 0] = "changed"
    preview["amount"] = 0
    full = workspace_manager.get_result(store, FILTERS).data
    assert full["order_id"].tolist() == ["O1", "O2", "O3", "O1"]
    assert full["amount"].tolist() == [10, 20, 30, 10]
    saved = workspace_manager.save_table(store, FILTERS, "All")
    artifact_preview = workspace_manager.get_artifact_preview(store, saved.artifact_id, 1)
    assert len(artifact_preview) == 1
    artifact_preview.iloc[0, 0] = "changed"
    assert workspace_manager.get_artifact_preview(store, saved.artifact_id, 1).iloc[0, 0] == "O1"
    assert workspace_manager.get_result_preview(store, GROUP_BY, 2) is None
    with pytest.raises(ValueError):
        workspace_manager.get_result_preview(store, FILTERS, -1)
    with pytest.raises(AnalysisSourceError):
        workspace_manager.get_artifact_preview(store, "missing", 1)


def test_summaries_and_previews_copy_no_full_frames(store: dict, monkeypatch) -> None:
    run(store, FILTERS, SourceRef.cleaned(), rows=4)
    workspace_manager.save_table(store, FILTERS, "Four rows")
    copied: list[int] = []
    real = workspace_manager.isolated_copy

    def counting(frame):
        copied.append(len(frame))
        return real(frame)

    monkeypatch.setattr(workspace_manager, "isolated_copy", counting)
    workspace_manager.get_result_summary(store, FILTERS)
    workspace_manager.list_artifact_summaries(store)
    workspace_manager.get_result_status(store, FILTERS, selected_input=SourceRef.cleaned())
    assert copied == []  # metadata and status copy nothing
    workspace_manager.get_result_preview(store, FILTERS, 2)
    assert copied == [2]  # only the requested rows
