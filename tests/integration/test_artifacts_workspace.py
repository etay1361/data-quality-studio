"""Saved analysis artifacts: rename, dependencies, deletion, snapshots, and memory."""

import pytest

from core.cleaning.duplicates import RemoveDuplicateRows
from core.common.aggregation_types import AggFunction, GroupConfig, Measure
from core.common.analysis_types import SourceRef, WorkArea
from core.common.chart_types import ChartConfig, ChartSource, ChartType, SourceChoice
from core.common.data_types import ImportOptions
from core.common.exceptions import (
    AnalysisDependencyError,
    AnalysisSourceError,
    ArtifactNameError,
)
from core.common.filter_types import FilterCondition, FilterConfig, FilterOperator
from core.ingestion.file_reader import SourceFile, read_dataset
from state import cleaning_manager, dataset_manager, session_manager, workspace_manager

CSV = "order_id,city,amount\nO1,Paris,10\nO2,Rome,20\nO2,Rome,20\nO3,Paris,30\nO4,Oslo,5\n"
CLEANED = SourceRef.cleaned()
F = AggFunction
NOT_OSLO = FilterConfig(
    conditions=(FilterCondition("city", FilterOperator.NOT_EQUALS, value="Oslo"),)
)
BY_CITY = GroupConfig(("city",), (Measure(F.SUM, "amount", "Revenue"),))


@pytest.fixture
def store() -> dict:
    session: dict = {}
    session_manager.initialize_session(session)
    dataset_manager.import_dataset(
        session, read_dataset(SourceFile("orders.csv", CSV.encode()), ImportOptions())
    )
    return session


@pytest.fixture
def chain(store: dict) -> dict:
    """Filters → table T1 → Group By on T1 → table T2 → chart C on T2; Enriched on T1."""
    workspace_manager.run_filters(store, CLEANED, NOT_OSLO)
    t1 = workspace_manager.save_table(store, WorkArea.FILTERS, "T1")
    workspace_manager.run_group_by(store, SourceRef.saved_table(t1.artifact_id), BY_CITY)
    t2 = workspace_manager.save_table(store, WorkArea.GROUP_BY, "T2")
    source = ChartSource(SourceChoice.SAVED_TABLE, t2.artifact_id)
    revenue = Measure(F.SUM, "Revenue", "Revenue")
    chart = ChartConfig(ChartType.BAR, source, category="city", measure=revenue)
    workspace_manager.run_chart(store, CLEANED, chart)
    c = workspace_manager.save_chart(store, "C")
    workspace_manager.create_enriched(store, SourceRef.saved_table(t1.artifact_id))
    return {"T1": t1, "T2": t2, "C": c}


def ids(users) -> list[str]:
    return [name for _, name in users.artifacts]


def test_renaming_keeps_identity_data_lineage_and_dependents(store, chain) -> None:
    t1, c = chain["T1"], chain["C"]
    renamed = workspace_manager.rename_artifact(store, t1.artifact_id, "Paid orders")
    assert renamed.artifact_id == t1.artifact_id and renamed.data.equals(t1.data)
    assert renamed.provenance == t1.provenance and renamed.config == t1.config
    assert workspace_manager.freshness(store, c.provenance).is_current  # nothing changed
    label = workspace_manager.source_label(store, SourceRef.saved_table(t1.artifact_id))
    assert label == "Saved table: Paid orders"
    # Dependents keep the name recorded when they were made, and say what it is now.
    (dependency,) = chain["T2"].provenance.dependencies
    assert dependency.name == "T1"
    assert workspace_manager.dependency_label(store, dependency) == (
        "Saved table “T1” (now named “Paid orders”)"
    )
    assert workspace_manager.rename_artifact(store, t1.artifact_id, "PAID ORDERS").name == (
        "PAID ORDERS"  # its own name in another case
    )


def test_rename_enforces_names_ignoring_case(store, chain) -> None:
    t2 = chain["T2"]
    with pytest.raises(ArtifactNameError, match='"t1" already exists \\("T1"; names are'):
        workspace_manager.rename_artifact(store, t2.artifact_id, "t1")
    with pytest.raises(ArtifactNameError, match="Give the saved result a name"):
        workspace_manager.rename_artifact(store, t2.artifact_id, "   ")
    with pytest.raises(ArtifactNameError, match="at most 100"):
        workspace_manager.rename_artifact(store, t2.artifact_id, "x" * 101)
    with pytest.raises(AnalysisSourceError):
        workspace_manager.rename_artifact(store, "missing", "Name")
    assert workspace_manager.get_artifact(store, t2.artifact_id).name == "T2"


def test_dependents_are_found_transitively(store, chain) -> None:
    users = workspace_manager.artifact_users(store, chain["T1"].artifact_id)
    assert ids(users) == ["T2", "C"]  # C through T2
    assert users.enriched  # built on T1
    assert set(users.results) == {"Group By & Aggregations", "Visualizations"}
    assert ids(workspace_manager.artifact_users(store, chain["T2"].artifact_id)) == ["C"]
    # Through the Enriched workspace: a table saved from it depends on T1 too.
    workspace_manager.save_enriched_table(store, "Enriched copy")
    assert ids(workspace_manager.artifact_users(store, chain["T1"].artifact_id)) == [
        "T2",
        "C",
        "Enriched copy",
    ]
    leaf = workspace_manager.artifact_users(store, chain["C"].artifact_id)
    assert leaf.artifacts == () and leaf.results == () and not leaf.enriched


def test_deletion_removes_only_the_artifact_and_dependents_become_outdated(store, chain) -> None:
    t1, t2, c = chain["T1"], chain["T2"], chain["C"]
    t2_data, c_data = t2.data.copy(), c.data.copy()
    assert workspace_manager.delete_artifact(store, t1.artifact_id) == "T1"
    names = [a.name for a in workspace_manager.get_artifacts(store)]
    assert names == ["T2", "C"]  # never cascaded
    kept_t2 = workspace_manager.get_artifact(store, t2.artifact_id)
    kept_c = workspace_manager.get_artifact(store, c.artifact_id)
    assert kept_t2.data.equals(t2_data) and kept_c.data.equals(c_data)  # snapshots kept
    assert kept_t2.provenance == t2.provenance  # never relinked
    assert workspace_manager.freshness(store, t2.provenance).reasons == (
        'The saved table "T1" it used was deleted.',
    )
    assert workspace_manager.freshness(store, c.provenance).reasons == (
        'The saved table "T2" it used is Outdated.',
        'The saved table "T1" it used was deleted.',
    )
    (dependency,) = t2.provenance.dependencies
    assert workspace_manager.dependency_label(store, dependency) == "Saved table “T1” (deleted)"
    # The Enriched workspace is Outdated, kept, and cannot be rebuilt from a deleted base.
    enriched = workspace_manager.get_enriched_summary(store)
    assert not enriched.freshness.is_current
    with pytest.raises(AnalysisDependencyError, match="not available"):
        workspace_manager.regenerate_enriched(store)
    # Results that read it are kept, Outdated, never recomputed.
    result = workspace_manager.get_result_summary(store, WorkArea.GROUP_BY)
    assert not workspace_manager.freshness(store, result.provenance).is_current
    # It can no longer be chosen as a source.
    with pytest.raises(AnalysisSourceError):
        workspace_manager.resolve_source(store, SourceRef.saved_table(t1.artifact_id))
    with pytest.raises(AnalysisSourceError):
        workspace_manager.delete_artifact(store, t1.artifact_id)


def test_deletion_impact_reports_exactly_the_memory_released(store: dict) -> None:
    workspace_manager.run_filters(store, CLEANED, NOT_OSLO)
    shared = workspace_manager.save_table(store, WorkArea.FILTERS, "Shared")
    impact = workspace_manager.deletion_impact(store, shared.artifact_id)
    assert impact.freed_bytes == 0  # its data is the Filters result's snapshot
    workspace_manager.run_filters(store, CLEANED, FilterConfig())  # replaces that result
    impact = workspace_manager.deletion_impact(store, shared.artifact_id)
    before = workspace_manager.get_usage(store).retained_bytes
    assert impact.freed_bytes > 0 and impact.retained_bytes == before
    workspace_manager.delete_artifact(store, shared.artifact_id)
    after = workspace_manager.get_usage(store)
    assert after.retained_bytes == before - impact.freed_bytes
    assert after.artifacts == 0


def test_saved_snapshots_are_paged_and_isolated(store: dict) -> None:
    workspace_manager.run_filters(store, CLEANED, FilterConfig())
    table = workspace_manager.save_table(store, WorkArea.FILTERS, "All orders")
    page = workspace_manager.get_artifact_rows(store, table.artifact_id, 1, 3)
    assert page["order_id"].tolist() == ["O2", "O2"]
    page.loc[page.index[0], "order_id"] = "changed"
    assert workspace_manager.get_artifact(store, table.artifact_id).data["order_id"][1] == "O2"
    cleaning_manager.apply_preview(
        store, cleaning_manager.create_preview(store, RemoveDuplicateRows())
    )
    kept = workspace_manager.get_artifact(store, table.artifact_id)
    assert len(kept.data) == 5  # the historical snapshot, not the current data
    with pytest.raises(ValueError):
        workspace_manager.get_artifact_rows(store, table.artifact_id, 3, 1)


def test_dataset_replacement_clears_saved_artifacts(store, chain) -> None:
    dataset_manager.import_dataset(
        store,
        read_dataset(SourceFile("other.csv", b"x\n1\n"), ImportOptions()),
        confirm_replace=True,
    )
    assert workspace_manager.get_artifacts(store) == ()
    assert workspace_manager.get_usage(store).retained_bytes == 0
